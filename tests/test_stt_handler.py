"""Tests for the speech-to-text handler, with Ollama stubbed out."""

import argparse
import wave
from io import BytesIO
from typing import List, Optional, Tuple

from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.error import Error
from wyoming.event import Event
from wyoming.info import AsrModel, AsrProgram, Attribution, Describe, Info

from wyoming_ollama.ollama import OllamaError
from wyoming_ollama.stt.handler import (
    OllamaSttEventHandler,
    build_prompt,
    normalize_language,
    to_wav,
)

RATE, WIDTH, CHANNELS = 16000, 2, 1


def pcm(seconds: float) -> bytes:
    return b"\x00\x01" * int(seconds * RATE)


class FakeClient:
    """Records transcription calls and returns a canned transcript."""

    def __init__(self, text: str = "licht an", fail: bool = False) -> None:
        self.calls: List[Tuple[bytes, Optional[str], Optional[str]]] = []
        self.text = text
        self.fail = fail

    async def transcribe(
        self,
        wav_bytes: bytes,
        language: Optional[str] = None,
        prompt: Optional[str] = None,
    ) -> str:
        self.calls.append((wav_bytes, language, prompt))
        if self.fail:
            raise OllamaError("boom")

        return self.text


class RecordingHandler(OllamaSttEventHandler):
    """Collects written events instead of sending them over a socket."""

    def __init__(self, client: FakeClient, **kwargs) -> None:
        options = {
            "model": "lfm3-audio",
            "language": None,
            "languages": ["de", "en"],
            "min_seconds": 0.3,
            "max_seconds": 5.0,
            "send_prompt": False,
        }
        options.update(kwargs)
        args = argparse.Namespace(**options)
        info = Info(
            asr=[
                AsrProgram(
                    name="ollama",
                    description="test",
                    attribution=Attribution(name="t", url="t"),
                    installed=True,
                    version="1",
                    models=[
                        AsrModel(
                            name="lfm3-audio",
                            description=None,
                            attribution=Attribution(name="t", url="t"),
                            installed=True,
                            version=None,
                            languages=["de", "en"],
                        )
                    ],
                )
            ]
        )
        super().__init__(info, args, client, reader=None, writer=None)
        self.events: List[Event] = []

    async def write_event(self, event: Event) -> None:
        self.events.append(event)

    async def speak(self, seconds: float = 1.0, chunks: int = 4) -> None:
        await self.handle_event(
            AudioStart(rate=RATE, width=WIDTH, channels=CHANNELS).event()
        )
        chunk = pcm(seconds / chunks)
        for _ in range(chunks):
            await self.handle_event(
                AudioChunk(
                    rate=RATE, width=WIDTH, channels=CHANNELS, audio=chunk
                ).event()
            )

        await self.handle_event(AudioStop().event())

    @property
    def transcripts(self) -> List[Transcript]:
        return [
            Transcript.from_event(event)
            for event in self.events
            if Transcript.is_type(event.type)
        ]


async def test_audio_is_transcribed():
    client = FakeClient("mach das licht an")
    handler = RecordingHandler(client)

    await handler.speak(seconds=1.0)

    assert [transcript.text for transcript in handler.transcripts] == [
        "mach das licht an"
    ]
    assert len(client.calls) == 1


async def test_audio_is_sent_as_wav_with_the_right_format():
    client = FakeClient()
    handler = RecordingHandler(client)

    await handler.speak(seconds=1.0, chunks=4)

    wav_bytes = client.calls[0][0]
    with wave.open(BytesIO(wav_bytes), "rb") as wav_file:
        assert wav_file.getframerate() == RATE
        assert wav_file.getsampwidth() == WIDTH
        assert wav_file.getnchannels() == CHANNELS
        # All four chunks arrived, nothing was lost between them.
        assert wav_file.getnframes() == RATE


async def test_language_from_transcribe_event_is_normalized():
    client = FakeClient()
    handler = RecordingHandler(client)

    await handler.handle_event(Transcribe(language="de-DE").event())
    await handler.speak()

    assert client.calls[0][1] == "de"
    assert handler.transcripts[0].language == "de"


async def test_too_short_audio_is_not_sent():
    client = FakeClient()
    handler = RecordingHandler(client)

    await handler.speak(seconds=0.1)

    # Home Assistant still needs a transcript, otherwise the pipeline hangs.
    assert [transcript.text for transcript in handler.transcripts] == [""]
    assert not client.calls


async def test_audio_is_capped_at_max_seconds():
    client = FakeClient()
    handler = RecordingHandler(client, max_seconds=1.0)

    await handler.speak(seconds=4.0, chunks=8)

    wav_bytes = client.calls[0][0]
    with wave.open(BytesIO(wav_bytes), "rb") as wav_file:
        assert wav_file.getnframes() <= RATE * 1.5


async def test_prompt_is_only_sent_when_enabled():
    client = FakeClient()
    handler = RecordingHandler(client)

    await handler.handle_event(
        Transcribe(transcript_names=["Esstisch"], transcript_terms=["dimmen"]).event()
    )
    await handler.speak()

    assert client.calls[0][2] is None

    client = FakeClient()
    handler = RecordingHandler(client, send_prompt=True)
    await handler.handle_event(
        Transcribe(transcript_names=["Esstisch"], transcript_terms=["dimmen"]).event()
    )
    await handler.speak()

    assert client.calls[0][2] == "Esstisch, dimmen"


async def test_error_still_returns_a_transcript():
    handler = RecordingHandler(FakeClient(fail=True))

    await handler.speak()

    errors = [event for event in handler.events if Error.is_type(event.type)]
    assert errors and Error.from_event(errors[0]).code == "ollama_error"
    assert [transcript.text for transcript in handler.transcripts] == [""]


async def test_two_utterances_on_one_connection():
    client = FakeClient()
    handler = RecordingHandler(client)

    await handler.speak()
    await handler.speak()

    assert len(client.calls) == 2
    # The second utterance does not contain audio from the first one.
    assert len(client.calls[0][0]) == len(client.calls[1][0])


async def test_describe_returns_info():
    handler = RecordingHandler(FakeClient())

    await handler.handle_event(Describe().event())

    info = Info.from_event(handler.events[0])
    assert info.asr[0].models[0].languages == ["de", "en"]


def test_normalize_language():
    assert normalize_language("de-DE") == "de"
    assert normalize_language("en_US") == "en"
    assert normalize_language("nl") == "nl"


def test_build_prompt_deduplicates_and_skips_empty():
    assert build_prompt(["Küche", "Küche"], ["dimmen", ""]) == "Küche, dimmen"
    assert build_prompt(None, None) is None


def test_to_wav_roundtrip():
    audio = pcm(0.5)
    with wave.open(BytesIO(to_wav(audio, RATE, WIDTH, CHANNELS)), "rb") as wav_file:
        assert wav_file.readframes(wav_file.getnframes()) == audio
