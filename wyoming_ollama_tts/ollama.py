"""Async client for the Ollama speech API."""

import logging
from dataclasses import dataclass, field
from typing import AsyncIterator, List, Optional

import aiohttp

_LOGGER = logging.getLogger(__name__)

# Ollama's speech models return 16-bit little-endian mono PCM at this rate.
SAMPLE_RATE = 24000
SAMPLE_WIDTH = 2
CHANNELS = 1

# Hard limit of the /v1/audio/speech endpoint.
MAX_INPUT_CHARS = 4096


class OllamaError(Exception):
    """Ollama returned an error or could not be reached."""


def normalize_url(url: str) -> str:
    """Return the Ollama base URL without a trailing slash or /v1 suffix."""
    url = url.strip().rstrip("/")
    if url.endswith("/v1"):
        url = url[: -len("/v1")]

    return url


@dataclass
class OllamaTtsClient:
    """Streams speech audio from Ollama's OpenAI-compatible speech endpoint."""

    url: str
    model: str
    api_key: Optional[str] = None
    timeout: float = 60.0
    chunk_bytes: int = 2048

    _session: Optional[aiohttp.ClientSession] = field(default=None, init=False)

    def __post_init__(self) -> None:
        self.url = normalize_url(self.url)

    @property
    def speech_url(self) -> str:
        return f"{self.url}/v1/audio/speech"

    async def _get_session(self) -> aiohttp.ClientSession:
        if (self._session is None) or self._session.closed:
            headers = {}
            if self.api_key:
                headers["Authorization"] = f"Bearer {self.api_key}"

            self._session = aiohttp.ClientSession(
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=None, sock_read=self.timeout),
            )

        return self._session

    async def aclose(self) -> None:
        if (self._session is not None) and not self._session.closed:
            await self._session.close()

        self._session = None

    async def synthesize(
        self, text: str, voice: Optional[str] = None
    ) -> AsyncIterator[bytes]:
        """Yield raw PCM audio for text as it is generated."""
        payload = {
            "model": self.model,
            "input": text,
            "response_format": "pcm",
        }
        if voice:
            payload["voice"] = voice

        _LOGGER.debug("Synthesizing %s char(s) with voice %s", len(text), voice)
        session = await self._get_session()

        try:
            async with session.post(self.speech_url, json=payload) as response:
                if response.status != 200:
                    body = (await response.text())[:500]
                    raise OllamaError(
                        f"Ollama speech request failed ({response.status}): {body}"
                    )

                async for chunk in response.content.iter_chunked(self.chunk_bytes):
                    if chunk:
                        yield chunk
        except aiohttp.ClientError as err:
            raise OllamaError(f"Cannot reach Ollama at {self.speech_url}: {err}") from err

    async def show(self) -> dict:
        """Return Ollama's metadata for the configured model."""
        session = await self._get_session()

        try:
            async with session.post(
                f"{self.url}/api/show", json={"model": self.model}
            ) as response:
                if response.status != 200:
                    body = (await response.text())[:300]
                    raise OllamaError(
                        f"Cannot read model '{self.model}' ({response.status}): {body}"
                    )

                return await response.json()
        except (aiohttp.ClientError, ValueError) as err:
            raise OllamaError(f"Cannot reach Ollama at {self.url}: {err}") from err

    async def get_voices(self) -> List[str]:
        """Return the voices the model offers, as reported by Ollama."""
        info = await self.show()
        voices = info.get("voices") or []
        if "speech" not in (info.get("capabilities") or []):
            raise OllamaError(
                f"Model '{self.model}' has no 'speech' capability "
                "- pick a speech model such as phonon:40m-de"
            )

        return [str(voice) for voice in voices]

    async def list_models(self) -> List[str]:
        """Return the names of the models installed in Ollama."""
        session = await self._get_session()

        try:
            async with session.get(f"{self.url}/api/tags") as response:
                response.raise_for_status()
                data = await response.json()
        except (aiohttp.ClientError, ValueError) as err:
            raise OllamaError(f"Cannot list Ollama models: {err}") from err

        return [model["name"] for model in data.get("models", [])]

    async def check_model(self) -> List[str]:
        """Verify the model is installed and return its voices."""
        try:
            voices = await self.get_voices()
        except OllamaError as err:
            _LOGGER.warning("%s", err)
            _LOGGER.warning(
                "Continuing anyway - if '%s' is missing, run: ollama pull %s",
                self.model,
                self.model,
            )
            return []

        _LOGGER.info(
            "Using Ollama model '%s' at %s (%s voice(s))",
            self.model,
            self.url,
            len(voices),
        )
        return voices
