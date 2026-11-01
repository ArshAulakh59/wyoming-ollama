"""Tests for the Wyoming event handler, with Ollama stubbed out."""

import argparse
from typing import AsyncIterator, List, Optional, Tuple

import pytest
from wyoming.audio import AudioChunk
from wyoming.error import Error
from wyoming.event import Event
from wyoming.info import Attribution, Info, TtsProgram, TtsVoice
from wyoming.tts import (
    Synthesize,
    SynthesizeChunk,
    SynthesizeStart,
    SynthesizeStop,
    SynthesizeVoice,
)

from wyoming_ollama.tts.handler import OllamaTtsEventHandler
from wyoming_ollama.ollama import OllamaError

VOICES = ["default", "Annika", "Anton"]


class FakeClient:
    """Returns a fixed amount of audio per request and records the calls."""

    def __init__(self, fail: bool = False) -> None:
        self.requests: List[Tuple[str, Optional[str]]] = []
        self.fail = fail

    async def synthesize(
        self, text: str, voice: Optional[str] = None
    ) -> AsyncIterator[bytes]:
        self.requests.append((text, voice))
        if self.fail:
            raise OllamaError("boom")

        # 2 chunks of 100 samples each.
        for _ in range(2):
            yield b"\x00\x01" * 100


class RecordingHandler(OllamaTtsEventHandler):
    """Collects written events instead of sending them over a socket."""

    def __init__(self, client: FakeClient, **kwargs) -> None:
        options = {
            "model": "phonon:40m-de",
            "voice": "default",
            "voices": list(VOICES),
            "max_chars": 100,
            "sample_rate": 24000,
            "no_streaming": False,
        }
        options.update(kwargs)
        args = argparse.Namespace(**options)
        info = Info(
            tts=[
                TtsProgram(
                    name="ollama",
                    description="test",
                    attribution=Attribution(name="t", url="t"),
                    installed=True,
                    version="1",
                    voices=[
                        TtsVoice(
                            name=voice,
                            description=None,
                            attribution=Attribution(name="t", url="t"),
                            installed=True,
                            version=None,
                            languages=["de-DE"],
                        )
                        for voice in VOICES
                    ],
                    supports_synthesize_streaming=True,
                )
            ]
        )
        super().__init__(info, args, client, reader=None, writer=None)
        self.events: List[Event] = []

    async def write_event(self, event: Event) -> None:
        self.events.append(event)

    @property
    def types(self) -> List[str]:
        return [event.type for event in self.events]

    def audio(self) -> bytes:
        return b"".join(
            AudioChunk.from_event(event).audio
            for event in self.events
            if AudioChunk.is_type(event.type)
        )


async def test_synthesize_streams_audio():
    client = FakeClient()
    handler = RecordingHandler(client)

    await handler.handle_event(Synthesize(text="Hallo Welt.").event())

    assert handler.types[0] == "audio-start"
    assert handler.types[-1] == "audio-stop"
    assert len(handler.audio()) == 400
    assert client.requests == [("Hallo Welt.", "default")]


async def test_synthesize_sends_audio_stop_without_text():
    handler = RecordingHandler(FakeClient())

    await handler.handle_event(Synthesize(text="   ").event())

    # An empty but complete stream, so Home Assistant does not wait forever.
    assert handler.types == ["audio-start", "audio-stop"]


async def test_long_text_is_split_into_several_requests():
    client = FakeClient()
    handler = RecordingHandler(client)

    text = " ".join(f"Satz nummer {index}." for index in range(12))
    await handler.handle_event(Synthesize(text=text).event())

    assert len(client.requests) > 1
    assert all(len(request[0]) <= 100 for request in client.requests)
    # One continuous audio stream, no matter how many requests it took.
    assert handler.types.count("audio-start") == 1
    assert handler.types.count("audio-stop") == 1


async def test_requested_voice_is_used():
    client = FakeClient()
    handler = RecordingHandler(client)

    await handler.handle_event(
        Synthesize(text="Hallo.", voice=SynthesizeVoice(name="Annika")).event()
    )

    assert client.requests[0][1] == "Annika"


async def test_speaker_selects_voice():
    client = FakeClient()
    handler = RecordingHandler(client)

    await handler.handle_event(
        Synthesize(
            text="Hallo.", voice=SynthesizeVoice(name="ollama", speaker="Anton")
        ).event()
    )

    assert client.requests[0][1] == "Anton"


async def test_voice_name_is_case_insensitive():
    client = FakeClient()
    handler = RecordingHandler(client)

    await handler.handle_event(
        Synthesize(text="Hallo.", voice=SynthesizeVoice(name="annika")).event()
    )

    assert client.requests[0][1] == "Annika"


async def test_streaming_synthesizes_each_finished_sentence():
    client = FakeClient()
    handler = RecordingHandler(client)

    await handler.handle_event(
        SynthesizeStart(voice=SynthesizeVoice(name="Anton")).event()
    )
    for chunk in ["Hallo Welt. ", "Wie geht ", "es dir? Noch nicht fertig"]:
        await handler.handle_event(SynthesizeChunk(text=chunk).event())

    # Two finished sentences were already synthesized before the stream ended.
    assert [request[0] for request in client.requests] == [
        "Hallo Welt.",
        "Wie geht es dir?",
    ]
    assert handler.types[0] == "audio-start"

    await handler.handle_event(SynthesizeStop().event())

    assert [request[0] for request in client.requests] == [
        "Hallo Welt.",
        "Wie geht es dir?",
        "Noch nicht fertig",
    ]
    assert all(request[1] == "Anton" for request in client.requests)
    assert handler.types.count("audio-start") == 1
    assert handler.types[-2:] == ["audio-stop", "synthesize-stopped"]


async def test_synthesize_after_stream_is_ignored():
    """Home Assistant repeats the full text as a synthesize event."""
    client = FakeClient()
    handler = RecordingHandler(client)

    await handler.handle_event(SynthesizeStart().event())
    await handler.handle_event(SynthesizeChunk(text="Hallo Welt.").event())
    await handler.handle_event(Synthesize(text="Hallo Welt.").event())

    assert [request[0] for request in client.requests] == ["Hallo Welt."]


async def test_ollama_error_is_reported():
    handler = RecordingHandler(FakeClient(fail=True))

    await handler.handle_event(Synthesize(text="Hallo.").event())

    errors = [event for event in handler.events if Error.is_type(event.type)]
    assert errors and Error.from_event(errors[0]).code == "ollama_error"


async def test_describe_returns_info():
    handler = RecordingHandler(FakeClient())

    from wyoming.info import Describe

    await handler.handle_event(Describe().event())

    info = Info.from_event(handler.events[0])
    assert [voice.name for voice in info.tts[0].voices] == VOICES
    assert info.tts[0].supports_synthesize_streaming
