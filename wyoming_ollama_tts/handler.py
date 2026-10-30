"""Wyoming event handler that synthesizes speech with Ollama."""

import argparse
import asyncio
import logging
import time
from typing import List, Optional

from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.error import Error
from wyoming.event import Event
from wyoming.info import Describe, Info
from wyoming.server import AsyncEventHandler
from wyoming.tts import (
    Synthesize,
    SynthesizeChunk,
    SynthesizeStart,
    SynthesizeStop,
    SynthesizeStopped,
)

from .ollama import CHANNELS, SAMPLE_RATE, SAMPLE_WIDTH, OllamaError, OllamaTtsClient
from .text import chunk_text, merge_pieces, split_sentences

_LOGGER = logging.getLogger(__name__)


class OllamaTtsEventHandler(AsyncEventHandler):
    """Handles one Wyoming client connection."""

    def __init__(
        self,
        wyoming_info: Info,
        cli_args: argparse.Namespace,
        client: OllamaTtsClient,
        *args,
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)

        self.cli_args = cli_args
        self.client = client
        self.wyoming_info_event = wyoming_info.event()

        self._voice: Optional[str] = None
        self._text_buffer = ""
        self._is_streaming = False
        self._audio_started = False
        self._samples = 0

    # -- Wyoming events ---------------------------------------------------

    async def run(self) -> None:
        """Serve the client, treating a dropped connection as a normal end."""
        try:
            await super().run()
        except (
            ConnectionResetError,
            BrokenPipeError,
            asyncio.IncompleteReadError,
        ):
            _LOGGER.debug("Client disconnected")

    async def handle_event(self, event: Event) -> bool:
        if Describe.is_type(event.type):
            await self.write_event(self.wyoming_info_event)
            return True

        if Synthesize.is_type(event.type):
            synthesize = Synthesize.from_event(event)
            if self._is_streaming:
                # Final text of a streamed request; chunks were already handled.
                return True

            await self._handle_synthesize(synthesize)
            return True

        if SynthesizeStart.is_type(event.type):
            start = SynthesizeStart.from_event(event)
            self._reset()
            self._is_streaming = True
            self._voice = self._resolve_voice(start.voice.name if start.voice else None,
                                              start.voice.speaker if start.voice else None)
            _LOGGER.debug("Text stream started (voice=%s)", self._voice)
            return True

        if SynthesizeChunk.is_type(event.type):
            if not self._is_streaming:
                return True

            chunk = SynthesizeChunk.from_event(event)
            self._text_buffer += chunk.text
            await self._flush_sentences()
            return True

        if SynthesizeStop.is_type(event.type):
            await self._finish_stream()
            return True

        return True

    # -- Synthesis --------------------------------------------------------

    async def _handle_synthesize(self, synthesize: Synthesize) -> None:
        text = synthesize.text.strip()
        voice = self._resolve_voice(
            synthesize.voice.name if synthesize.voice else None,
            synthesize.voice.speaker if synthesize.voice else None,
        )
        _LOGGER.debug("Synthesize: voice=%s, text=%s", voice, text)

        try:
            for piece in chunk_text(text, self.cli_args.max_chars):
                await self._stream_piece(piece, voice)

            await self._stop_audio()
        except OllamaError as err:
            await self._fail(err)

    async def _flush_sentences(self) -> None:
        """Synthesize every finished sentence in the buffer."""
        sentences, self._text_buffer = split_sentences(self._text_buffer)
        if not sentences:
            return

        try:
            for piece in merge_pieces(sentences, self.cli_args.max_chars):
                await self._stream_piece(piece, self._voice)
        except OllamaError as err:
            await self._fail(err)

    async def _finish_stream(self) -> None:
        if not self._is_streaming:
            return

        try:
            remainder = self._text_buffer.strip()
            self._text_buffer = ""
            if remainder:
                for piece in merge_pieces([remainder], self.cli_args.max_chars):
                    await self._stream_piece(piece, self._voice)

            await self._stop_audio()
        except OllamaError as err:
            await self._fail(err)
        finally:
            self._is_streaming = False
            await self.write_event(SynthesizeStopped().event())

    async def _stream_piece(self, text: str, voice: Optional[str]) -> None:
        """Send one synthesis request and forward its audio to the client."""
        started = time.monotonic()
        first_chunk_at: Optional[float] = None

        async for audio_bytes in self.client.synthesize(text, voice):
            if first_chunk_at is None:
                first_chunk_at = time.monotonic()

            await self._start_audio()
            await self.write_event(
                AudioChunk(
                    rate=self.cli_args.sample_rate,
                    width=SAMPLE_WIDTH,
                    channels=CHANNELS,
                    audio=audio_bytes,
                ).event()
            )
            self._samples += len(audio_bytes) // (SAMPLE_WIDTH * CHANNELS)

        if first_chunk_at is not None:
            _LOGGER.debug(
                "Synthesized %s char(s) in %.2fs (first audio after %.2fs)",
                len(text),
                time.monotonic() - started,
                first_chunk_at - started,
            )

    # -- Audio stream state ----------------------------------------------

    async def _start_audio(self) -> None:
        if self._audio_started:
            return

        await self.write_event(
            AudioStart(
                rate=self.cli_args.sample_rate,
                width=SAMPLE_WIDTH,
                channels=CHANNELS,
            ).event()
        )
        self._audio_started = True

    async def _stop_audio(self) -> None:
        # Home Assistant expects a complete stream even if nothing was spoken.
        await self._start_audio()
        await self.write_event(AudioStop().event())
        _LOGGER.debug(
            "Completed audio stream (%.2fs of audio)",
            self._samples / self.cli_args.sample_rate,
        )
        self._audio_started = False
        self._samples = 0

    async def _fail(self, err: Exception) -> None:
        _LOGGER.error("%s", err)
        await self.write_event(Error(text=str(err), code="ollama_error").event())
        if self._audio_started:
            await self.write_event(AudioStop().event())
            self._audio_started = False

    def _reset(self) -> None:
        self._text_buffer = ""
        self._samples = 0
        self._audio_started = False

    # -- Voices -----------------------------------------------------------

    def _resolve_voice(
        self, name: Optional[str], speaker: Optional[str]
    ) -> Optional[str]:
        """Map a Wyoming voice request onto an Ollama voice name."""
        voices: List[str] = self.cli_args.voices
        lookup = {voice.casefold(): voice for voice in voices}

        # A multi-speaker voice: the program is selected, the speaker is the voice.
        for candidate in (speaker, name):
            if candidate and candidate.casefold() in lookup:
                return lookup[candidate.casefold()]

        if name and (name.casefold() not in {"ollama", self.cli_args.model.casefold()}):
            # Unknown name: pass it through, Ollama rejects it with a clear error.
            return name

        return self.cli_args.voice
