"""Command line entry point for the Wyoming Ollama TTS server."""

import argparse
import asyncio
import logging
import os
from functools import partial
from typing import List

from wyoming.info import Attribution, Info, TtsProgram, TtsVoice
from wyoming.server import AsyncServer

from .. import __version__
from .handler import OllamaTtsEventHandler
from ..ollama import SAMPLE_RATE, OllamaSpeechClient

_LOGGER = logging.getLogger(__name__)

DEFAULT_URI = "tcp://0.0.0.0:11500"
DEFAULT_OLLAMA_URL = "http://localhost:11434"
DEFAULT_MODEL = "phonon:40m-de"

# Language of the phonon-* model variants, derived from their tag.
LANGUAGE_BY_TAG = {
    "de": ["de-DE"],
    "en": ["en-US"],
    "es": ["es-ES"],
    "fr": ["fr-FR"],
    "pt": ["pt-PT"],
    "multilingual": ["de-DE", "en-US", "es-ES", "fr-FR", "pt-PT"],
}


def languages_for_model(model: str) -> List[str]:
    """Guess the languages of a model from its tag (phonon:40m-de -> de-DE)."""
    tag = model.split(":", 1)[1] if ":" in model else ""
    for part in reversed(tag.split("-")):
        if part in LANGUAGE_BY_TAG:
            return LANGUAGE_BY_TAG[part]

    # phonon:latest is the English checkpoint.
    return LANGUAGE_BY_TAG["en"]


def get_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="wyoming-ollama-tts",
        description="Wyoming text-to-speech server backed by the Ollama speech API.",
    )
    parser.add_argument(
        "--uri",
        default=os.getenv("WYOMING_URI", DEFAULT_URI),
        help=f"Address to serve on (default: {DEFAULT_URI})",
    )
    parser.add_argument(
        "--ollama-url",
        default=os.getenv("OLLAMA_URL", os.getenv("OLLAMA_HOST", DEFAULT_OLLAMA_URL)),
        help=f"Base URL of the Ollama server (default: {DEFAULT_OLLAMA_URL})",
    )
    parser.add_argument(
        "--model",
        default=os.getenv("OLLAMA_TTS_MODEL", DEFAULT_MODEL),
        help=f"Ollama speech model (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--voice",
        default=os.getenv("OLLAMA_TTS_VOICE", "default"),
        help="Voice to use when Home Assistant does not request a specific one",
    )
    parser.add_argument(
        "--voices",
        default=os.getenv("OLLAMA_TTS_VOICES"),
        help="Comma-separated voice list to advertise (default: ask Ollama)",
    )
    parser.add_argument(
        "--language",
        action="append",
        default=None,
        help="Language code to advertise, repeatable (default: from the model tag)",
    )
    parser.add_argument(
        "--max-chars",
        type=int,
        default=1000,
        help="Maximum characters per synthesis request (default: 1000, API limit: 4096)",
    )
    parser.add_argument(
        "--sample-rate",
        type=int,
        default=SAMPLE_RATE,
        help=f"Sample rate of the model's audio (default: {SAMPLE_RATE})",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=60.0,
        help="Seconds to wait for audio data from Ollama (default: 60)",
    )
    parser.add_argument(
        "--api-key",
        default=os.getenv("OLLAMA_API_KEY"),
        help="Bearer token, if Ollama sits behind an authenticating proxy",
    )
    parser.add_argument(
        "--no-streaming",
        action="store_true",
        help="Do not advertise streaming synthesis (synthesize whole sentences only)",
    )
    parser.add_argument("--debug", action="store_true", help="Log DEBUG messages")
    parser.add_argument("--version", action="version", version=__version__)

    args = parser.parse_args()
    args.voices = (
        [voice.strip() for voice in args.voices.split(",") if voice.strip()]
        if args.voices
        else []
    )

    return args


def build_info(args: argparse.Namespace) -> Info:
    """Describe this service for Home Assistant."""
    attribution = Attribution(name="Ollama", url="https://ollama.com")

    return Info(
        tts=[
            TtsProgram(
                name="ollama",
                description=f"Ollama speech ({args.model})",
                attribution=Attribution(
                    name="wyoming-ollama-tts",
                    url="https://github.com/dwyschka/wyoming-ollama",
                ),
                installed=True,
                version=__version__,
                voices=[
                    TtsVoice(
                        name=voice,
                        description=f"{voice} ({args.model})",
                        attribution=attribution,
                        installed=True,
                        version=None,
                        languages=args.language,
                    )
                    for voice in args.voices
                ],
                supports_synthesize_streaming=not args.no_streaming,
            )
        ],
    )


async def main() -> None:
    args = get_args()
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    client = OllamaSpeechClient(
        url=args.ollama_url,
        model=args.model,
        api_key=args.api_key,
        timeout=args.timeout,
    )

    try:
        available_voices = await client.check_model()
        if not args.voices:
            args.voices = available_voices or ["default"]

        if not args.language:
            args.language = languages_for_model(args.model)

        if args.voice not in args.voices:
            _LOGGER.warning(
                "Default voice '%s' is not offered by %s - known voices: %s",
                args.voice,
                args.model,
                ", ".join(args.voices),
            )

        _LOGGER.info(
            "Voices: %s | languages: %s", ", ".join(args.voices), ", ".join(args.language)
        )

        server = AsyncServer.from_uri(args.uri)
        _LOGGER.info("Wyoming TTS server ready on %s", args.uri)
        await server.run(
            partial(OllamaTtsEventHandler, build_info(args), args, client)
        )
    finally:
        await client.aclose()


def run() -> None:
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    run()
