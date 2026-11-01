#!/usr/bin/env python3
"""Smoke test: transcribe a WAV file through a running Wyoming STT server.

    python scripts/listen.py recording.wav --language de

Files that are not 16 kHz mono 16-bit are converted with ffmpeg if available.
"""

import argparse
import asyncio
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncClient
from wyoming.error import Error
from wyoming.info import Describe, Info

RATE, WIDTH, CHANNELS = 16000, 2, 1


def read_wav(path: Path) -> bytes:
    """Return 16 kHz mono 16-bit PCM for a WAV file, converting if needed."""
    with wave.open(str(path), "rb") as wav_file:
        params = (
            wav_file.getframerate(),
            wav_file.getsampwidth(),
            wav_file.getnchannels(),
        )
        if params == (RATE, WIDTH, CHANNELS):
            return wav_file.readframes(wav_file.getnframes())

    if not shutil.which("ffmpeg"):
        raise SystemExit(
            f"{path} is {params[0]} Hz / {params[2]} channel(s); "
            "install ffmpeg or convert it to 16 kHz mono 16-bit first"
        )

    with tempfile.TemporaryDirectory() as tmp_dir:
        converted = Path(tmp_dir) / "16k.wav"
        subprocess.run(
            [
                "ffmpeg", "-loglevel", "error", "-y",
                "-i", str(path),
                "-ar", str(RATE), "-ac", str(CHANNELS), "-sample_fmt", "s16",
                str(converted),
            ],
            check=True,
        )
        with wave.open(str(converted), "rb") as wav_file:
            return wav_file.readframes(wav_file.getnframes())


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("wav", type=Path, help="WAV file to transcribe")
    parser.add_argument("--uri", default="tcp://localhost:11501")
    parser.add_argument("--language", help="Language code, e.g. de")
    parser.add_argument(
        "--chunk-ms", type=int, default=100, help="Audio chunk size (default: 100 ms)"
    )
    parser.add_argument("--info", action="store_true", help="Only print the info event")
    args = parser.parse_args()

    audio = read_wav(args.wav)

    async with AsyncClient.from_uri(args.uri, connect_timeout=10) as client:
        await client.write_event(Describe().event())
        while True:
            event = await client.read_event()
            if event is None:
                print("Connection closed", file=sys.stderr)
                return 1

            if Info.is_type(event.type):
                program = Info.from_event(event).asr[0]
                print(f"Service: {program.description}")
                print(f"Languages: {', '.join(program.models[0].languages)}")
                break

        if args.info:
            return 0

        seconds = len(audio) / (RATE * WIDTH * CHANNELS)
        started = time.monotonic()

        await client.write_event(Transcribe(language=args.language).event())
        await client.write_event(
            AudioStart(rate=RATE, width=WIDTH, channels=CHANNELS).event()
        )

        chunk_size = int(RATE * WIDTH * CHANNELS * args.chunk_ms / 1000)
        for offset in range(0, len(audio), chunk_size):
            await client.write_event(
                AudioChunk(
                    rate=RATE,
                    width=WIDTH,
                    channels=CHANNELS,
                    audio=audio[offset : offset + chunk_size],
                ).event()
            )

        await client.write_event(AudioStop().event())

        while True:
            event = await client.read_event()
            if event is None:
                print("Connection closed before a transcript arrived", file=sys.stderr)
                return 1

            if Error.is_type(event.type):
                print(f"Error: {Error.from_event(event).text}", file=sys.stderr)
                return 1

            if Transcript.is_type(event.type):
                transcript = Transcript.from_event(event)
                print(f'Transcript: "{transcript.text}"')
                print(
                    f"{seconds:.2f}s of audio in {time.monotonic() - started:.2f}s"
                )
                return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
