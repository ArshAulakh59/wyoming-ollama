#!/usr/bin/env python3
"""Compare Ollama audio models on the same recordings.

    python scripts/compare_models.py samples/*.wav \
        --models lfm3-audio,lfm3-omni --language de --expect samples/expected.txt

Prints one row per model and file with the transcript, the wall time and - if
expected texts are given - the word error rate. Only models that are already
installed are used; missing ones are reported, not pulled.
"""

import argparse
import json
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
import wave
from pathlib import Path
from typing import Dict, List, Optional, Tuple

RATE, WIDTH, CHANNELS = 16000, 2, 1


def installed_models(url: str) -> List[str]:
    with urllib.request.urlopen(f"{url}/api/tags", timeout=10) as response:
        data = json.load(response)

    return [model["name"] for model in data.get("models", [])]


def as_16k_wav(path: Path, tmp_dir: Path) -> Path:
    """Return path to a 16 kHz mono 16-bit copy of a WAV file."""
    with wave.open(str(path), "rb") as wav_file:
        if (
            wav_file.getframerate(),
            wav_file.getsampwidth(),
            wav_file.getnchannels(),
        ) == (RATE, WIDTH, CHANNELS):
            return path

    if not shutil.which("ffmpeg"):
        raise SystemExit(f"{path} is not 16 kHz mono 16-bit and ffmpeg is missing")

    converted = tmp_dir / f"{path.stem}-16k.wav"
    subprocess.run(
        [
            "ffmpeg", "-loglevel", "error", "-y", "-i", str(path),
            "-ar", str(RATE), "-ac", str(CHANNELS), "-sample_fmt", "s16",
            str(converted),
        ],
        check=True,
    )
    return converted


def duration(path: Path) -> float:
    with wave.open(str(path), "rb") as wav_file:
        return wav_file.getnframes() / wav_file.getframerate()


def transcribe(
    url: str, model: str, wav_path: Path, language: Optional[str], timeout: float
) -> Tuple[str, float]:
    """POST one file to /v1/audio/transcriptions and time it."""
    boundary = uuid.uuid4().hex
    fields = {"model": model, "response_format": "json"}
    if language:
        fields["language"] = language

    body = bytearray()
    for name, value in fields.items():
        body += (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
        ).encode()

    body += (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{wav_path.name}"\r\n'
        f"Content-Type: audio/wav\r\n\r\n"
    ).encode()
    body += wav_path.read_bytes() + b"\r\n"
    body += f"--{boundary}--\r\n".encode()

    request = urllib.request.Request(
        f"{url}/v1/audio/transcriptions",
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )

    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            text = json.load(response).get("text", "")
    except urllib.error.HTTPError as err:
        return f"<error {err.code}: {err.read()[:120].decode(errors='replace')}>", (
            time.monotonic() - started
        )

    return str(text).strip(), time.monotonic() - started


def words(text: str) -> List[str]:
    """Normalize for comparison: lowercase, no punctuation."""
    return re.findall(r"\w+", text.lower(), flags=re.UNICODE)


def word_error_rate(expected: str, actual: str) -> float:
    """Levenshtein distance over words, divided by the expected word count."""
    reference, hypothesis = words(expected), words(actual)
    if not reference:
        return 0.0

    previous = list(range(len(hypothesis) + 1))
    for i, ref_word in enumerate(reference, start=1):
        current = [i]
        for j, hyp_word in enumerate(hypothesis, start=1):
            current.append(
                min(
                    previous[j] + 1,
                    current[j - 1] + 1,
                    previous[j - 1] + (ref_word != hyp_word),
                )
            )

        previous = current

    return previous[-1] / len(reference)


def read_expected(path: Optional[Path]) -> Dict[str, str]:
    """Read "<file stem>: <expected text>" lines."""
    if path is None:
        return {}

    expected = {}
    for line in path.read_text().splitlines():
        if ":" in line and not line.startswith("#"):
            stem, text = line.split(":", 1)
            expected[stem.strip()] = text.strip()

    return expected


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("wavs", nargs="+", type=Path)
    parser.add_argument("--models", required=True, help="Comma-separated model names")
    parser.add_argument("--ollama-url", default="http://localhost:11434")
    parser.add_argument("--language")
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument(
        "--expect", type=Path, help='File with "<wav stem>: expected text" lines'
    )
    args = parser.parse_args()

    url = args.ollama_url.rstrip("/")
    models = [model.strip() for model in args.models.split(",") if model.strip()]
    available = installed_models(url)
    expected = read_expected(args.expect)

    for model in models:
        if model not in available and f"{model}:latest" not in available:
            print(f"! {model} is not installed (ollama pull {model})", file=sys.stderr)

    models = [
        model
        for model in models
        if model in available or f"{model}:latest" in available
    ]
    if not models:
        return 1

    with tempfile.TemporaryDirectory() as tmp_name:
        tmp_dir = Path(tmp_name)
        files = [as_16k_wav(path, tmp_dir) for path in args.wavs]
        audio_seconds = sum(duration(path) for path in files)

        for model in models:
            print(f"\n=== {model} ===")
            times, rates = [], []

            for original, wav_path in zip(args.wavs, files):
                text, seconds = transcribe(
                    url, model, wav_path, args.language, args.timeout
                )
                times.append(seconds)
                line = f"  {original.stem:<24} {seconds:6.2f}s  {text}"

                reference = expected.get(original.stem)
                if reference:
                    rate = word_error_rate(reference, text)
                    rates.append(rate)
                    line = (
                        f"  {original.stem:<24} {seconds:6.2f}s  "
                        f"WER {rate:5.1%}  {text}"
                    )

                print(line)

            summary = (
                f"  total {sum(times):.2f}s for {audio_seconds:.2f}s of audio "
                f"({audio_seconds / sum(times):.1f}x realtime), "
                f"median {statistics.median(times):.2f}s"
            )
            if rates:
                summary += f", mean WER {statistics.mean(rates):.1%}"

            print(summary)

    return 0


if __name__ == "__main__":
    sys.exit(main())
