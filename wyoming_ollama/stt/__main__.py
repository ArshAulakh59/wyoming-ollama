"""Command line entry point for the Wyoming Ollama STT server."""

import argparse
import asyncio
import logging
import os
from functools import partial

from wyoming.info import AsrModel, AsrProgram, Attribution, Info
from wyoming.server import AsyncServer

from .. import __version__
from ..ollama import OllamaTranscribeClient
from .handler import OllamaSttEventHandler

_LOGGER = logging.getLogger(__name__)

DEFAULT_URI = "tcp://0.0.0.0:11501"
DEFAULT_OLLAMA_URL = "http://localhost:11434"
DEFAULT_MODEL = "lfm3-audio"

# Languages LFM3-Audio transcribes.
DEFAULT_LANGUAGES = [
    "ar",
    "da",
    "de",
    "el",
    "en",
    "es",
    "fi",
    "fr",
    "he",
    "it",
    "ja",
    "ko",
    "nl",
    "pl",
    "pt",
    "sv",
    "tr",
    "zh",
]


def get_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="wyoming-ollama-stt",
        description="Wyoming speech-to-text server backed by the Ollama audio API.",
    )
    parser.add_argument(
        "--uri",
        default=os.getenv("WYOMING_STT_URI", DEFAULT_URI),
        help=f"Address to serve on (default: {DEFAULT_URI})",
    )
    parser.add_argument(
        "--ollama-url",
        default=os.getenv("OLLAMA_URL", os.getenv("OLLAMA_HOST", DEFAULT_OLLAMA_URL)),
        help=f"Base URL of the Ollama server (default: {DEFAULT_OLLAMA_URL})",
    )
    parser.add_argument(
        "--model",
        default=os.getenv("OLLAMA_STT_MODEL", DEFAULT_MODEL),
        help=f"Ollama audio model (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--language",
        default=os.getenv("OLLAMA_STT_LANGUAGE"),
        help="Language to assume when Home Assistant sends none (default: auto)",
    )
    parser.add_argument(
        "--languages",
        default=os.getenv("OLLAMA_STT_LANGUAGES"),
        help="Comma-separated language list to advertise (default: LFM3-Audio's 18)",
    )
    parser.add_argument(
        "--min-seconds",
        type=float,
        default=0.3,
        help="Ignore audio shorter than this (default: 0.3)",
    )
    parser.add_argument(
        "--max-seconds",
        type=float,
        default=120.0,
        help="Stop buffering audio after this many seconds (default: 120)",
    )
    parser.add_argument(
        "--send-prompt",
        action="store_true",
        help="Pass Home Assistant's entity names to Ollama as a transcription prompt",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=120.0,
        help="Seconds to wait for a transcript from Ollama (default: 120)",
    )
    parser.add_argument(
        "--api-key",
        default=os.getenv("OLLAMA_API_KEY"),
        help="Bearer token, if Ollama sits behind an authenticating proxy",
    )
    parser.add_argument("--debug", action="store_true", help="Log DEBUG messages")
    parser.add_argument("--version", action="version", version=__version__)

    args = parser.parse_args()
    args.languages = (
        [language.strip() for language in args.languages.split(",") if language.strip()]
        if args.languages
        else list(DEFAULT_LANGUAGES)
    )

    return args


def build_info(args: argparse.Namespace) -> Info:
    """Describe this service for Home Assistant."""
    return Info(
        asr=[
            AsrProgram(
                name="ollama",
                description=f"Ollama speech recognition ({args.model})",
                attribution=Attribution(
                    name="wyoming-ollama",
                    url="https://github.com/dwyschka/wyoming-ollama",
                ),
                installed=True,
                version=__version__,
                models=[
                    AsrModel(
                        name=args.model,
                        description=args.model,
                        attribution=Attribution(name="Ollama", url="https://ollama.com"),
                        installed=True,
                        version=None,
                        languages=args.languages,
                    )
                ],
                # Transcription runs once on the complete utterance, so Home
                # Assistant's VAD has to tell us when the command ended.
                supports_transcript_streaming=False,
                requires_external_vad=True,
            )
        ],
    )


async def main() -> None:
    args = get_args()
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    client = OllamaTranscribeClient(
        url=args.ollama_url,
        model=args.model,
        api_key=args.api_key,
        timeout=args.timeout,
    )

    try:
        await client.check_model()
        _LOGGER.info("Languages: %s", ", ".join(args.languages))

        server = AsyncServer.from_uri(args.uri)
        _LOGGER.info("Wyoming STT server ready on %s", args.uri)
        await server.run(
            partial(OllamaSttEventHandler, build_info(args), args, client)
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
