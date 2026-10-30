#!/usr/bin/env python3
"""Smoke test: speak text through a running Wyoming TTS server and save a WAV.

    python scripts/say.py "Hallo aus Home Assistant." --voice Annika -o test.wav
"""

import argparse
import asyncio
import sys
import time
import wave

from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncClient
from wyoming.error import Error
from wyoming.info import Describe, Info
from wyoming.tts import (
    Synthesize,
    SynthesizeChunk,
    SynthesizeStart,
    SynthesizeStop,
    SynthesizeVoice,
)


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("text", nargs="?", default="Hallo, dies ist ein Test.")
    parser.add_argument("--uri", default="tcp://localhost:11500")
    parser.add_argument("--voice")
    parser.add_argument("-o", "--output", default="test.wav")
    parser.add_argument(
        "--stream",
        action="store_true",
        help="Send the text word by word (streaming synthesis)",
    )
    parser.add_argument("--info", action="store_true", help="Only print the info event")
    args = parser.parse_args()

    async with AsyncClient.from_uri(args.uri, connect_timeout=10) as client:
        await client.write_event(Describe().event())
        while True:
            event = await client.read_event()
            if event is None:
                print("Connection closed", file=sys.stderr)
                return 1

            if Info.is_type(event.type):
                info = Info.from_event(event)
                program = info.tts[0]
                print(f"Service: {program.description}")
                print(f"Streaming: {program.supports_synthesize_streaming}")
                print("Voices: " + ", ".join(voice.name for voice in program.voices))
                break

        if args.info:
            return 0

        started = time.monotonic()

        if args.stream:
            await client.write_event(SynthesizeStart(voice=_voice(args.voice)).event())
            for word in args.text.split(" "):
                await client.write_event(SynthesizeChunk(text=word + " ").event())
            await client.write_event(SynthesizeStop().event())
        else:
            await client.write_event(
                Synthesize(text=args.text, voice=_voice(args.voice)).event()
            )

        audio = bytearray()
        rate, width, channels = 24000, 2, 1
        first_audio = None

        while True:
            event = await client.read_event()
            if event is None:
                break

            if Error.is_type(event.type):
                print(f"Error: {Error.from_event(event).text}", file=sys.stderr)
                return 1

            if AudioStart.is_type(event.type):
                start = AudioStart.from_event(event)
                rate, width, channels = start.rate, start.width, start.channels
                continue

            if AudioChunk.is_type(event.type):
                if first_audio is None:
                    first_audio = time.monotonic() - started

                audio += AudioChunk.from_event(event).audio
                continue

            if AudioStop.is_type(event.type):
                break

        with wave.open(args.output, "wb") as wav_file:
            wav_file.setnchannels(channels)
            wav_file.setsampwidth(width)
            wav_file.setframerate(rate)
            wav_file.writeframes(audio)

        seconds = len(audio) / (rate * width * channels)
        print(
            f"Wrote {args.output}: {seconds:.2f}s audio, "
            f"first chunk after {first_audio:.2f}s, "
            f"total {time.monotonic() - started:.2f}s"
        )

    return 0


def _voice(name):
    return SynthesizeVoice(name=name) if name else None


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
