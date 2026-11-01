"""Wyoming event handler that transcribes speech with Ollama."""

import argparse
import asyncio
import io
import logging
import time
import wave
from typing import List, Optional

from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.error import Error
from wyoming.event import Event
from wyoming.info import Describe, Info
from wyoming.server import AsyncEventHandler

from ..ollama import TRANSCRIBE_SAMPLE_RATE, OllamaError, OllamaTranscribeClient

_LOGGER = logging.getLogger(__name__)


def to_wav(audio: bytes, rate: int, width: int, channels: int) -> bytes:
    """Wrap raw PCM in a WAV container, which is what Ollama expects."""
    with io.BytesIO() as wav_io:
        with wave.open(wav_io, "wb") as wav_file:
            wav_file.setframerate(rate)
            wav_file.setsampwidth(width)
            wav_file.setnchannels(channels)
            wav_file.writeframes(audio)

        return wav_io.getvalue()


class OllamaSttEventHandler(AsyncEventHandler):
    """Handles one Wyoming client connection."""

    def __init__(
        self,
        wyoming_info: Info,
        cli_args: argparse.Namespace,
        client: OllamaTranscribeClient,
        *args,
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)

        self.cli_args = cli_args
        self.client = client
        self.wyoming_info_event = wyoming_info.event()

        self._audio = bytearray()
        self._rate = TRANSCRIBE_SAMPLE_RATE
        self._width = 2
        self._channels = 1
        self._language: Optional[str] = cli_args.language
        self._prompt: Optional[str] = None
        self._truncated = False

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

        if Transcribe.is_type(event.type):
            transcribe = Transcribe.from_event(event)
            if transcribe.language:
                self._language = normalize_language(transcribe.language)

            if self.cli_args.send_prompt:
                self._prompt = build_prompt(
                    transcribe.transcript_names, transcribe.transcript_terms
                )
            _LOGGER.debug("Transcribe requested (language=%s)", self._language)
            return True

        if AudioStart.is_type(event.type):
            start = AudioStart.from_event(event)
            self._rate, self._width, self._channels = (
                start.rate,
                start.width,
                start.channels,
            )
            self._audio = bytearray()
            self._truncated = False
            return True

        if AudioChunk.is_type(event.type):
            chunk = AudioChunk.from_event(event)
            if not self._audio:
                # Some clients send chunks without an audio-start event.
                self._rate, self._width, self._channels = (
                    chunk.rate,
                    chunk.width,
                    chunk.channels,
                )

            limit = int(
                self.cli_args.max_seconds * self._rate * self._width * self._channels
            )
            if len(self._audio) < limit:
                self._audio += chunk.audio
            elif not self._truncated:
                self._truncated = True
                _LOGGER.warning(
                    "Audio longer than %.0fs, dropping the rest",
                    self.cli_args.max_seconds,
                )

            return True

        if AudioStop.is_type(event.type):
            await self._transcribe()
            return True

        return True

    async def _transcribe(self) -> None:
        audio = bytes(self._audio)
        self._audio = bytearray()

        seconds = len(audio) / (self._rate * self._width * self._channels)
        if seconds < self.cli_args.min_seconds:
            _LOGGER.debug("Ignoring %.2fs of audio", seconds)
            await self.write_event(Transcript(text="").event())
            return

        started = time.monotonic()
        try:
            text = await self.client.transcribe(
                to_wav(audio, self._rate, self._width, self._channels),
                language=self._language,
                prompt=self._prompt,
            )
        except OllamaError as err:
            _LOGGER.error("%s", err)
            await self.write_event(Error(text=str(err), code="ollama_error").event())
            await self.write_event(Transcript(text="").event())
            return

        _LOGGER.info(
            "Transcribed %.2fs of audio in %.2fs: %s",
            seconds,
            time.monotonic() - started,
            text,
        )
        await self.write_event(Transcript(text=text, language=self._language).event())


def normalize_language(language: str) -> str:
    """Turn a Home Assistant language code into what the API expects (de-DE -> de)."""
    return language.replace("_", "-").split("-")[0].lower()


def build_prompt(
    names: Optional[List[str]], terms: Optional[List[str]]
) -> Optional[str]:
    """Bias the transcription towards the names and terms Home Assistant sends."""
    hints = [hint for hint in (names or []) + (terms or []) if hint]
    if not hints:
        return None

    return ", ".join(dict.fromkeys(hints))
