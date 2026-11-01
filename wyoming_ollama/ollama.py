"""Async client for Ollama's audio API."""

import logging
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, List, Optional

import aiohttp

_LOGGER = logging.getLogger(__name__)

# Ollama's speech models return 16-bit little-endian mono PCM at this rate.
SAMPLE_RATE = 24000
SAMPLE_WIDTH = 2
CHANNELS = 1

# The audio encoder of Ollama's audio models operates at this rate.
TRANSCRIBE_SAMPLE_RATE = 16000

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
class OllamaClient:
    """Shared HTTP plumbing for Ollama's audio endpoints."""

    url: str
    model: str
    api_key: Optional[str] = None
    timeout: float = 60.0

    _session: Optional[aiohttp.ClientSession] = field(default=None, init=False)

    def __post_init__(self) -> None:
        self.url = normalize_url(self.url)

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

    async def show(self) -> Dict[str, Any]:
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

    async def _require_capability(self, capability: str) -> Dict[str, Any]:
        info = await self.show()
        if capability not in (info.get("capabilities") or []):
            raise OllamaError(
                f"Model '{self.model}' has no '{capability}' capability"
            )

        return info


@dataclass
class OllamaSpeechClient(OllamaClient):
    """Streams speech audio from Ollama's OpenAI-compatible speech endpoint."""

    chunk_bytes: int = 2048

    @property
    def speech_url(self) -> str:
        return f"{self.url}/v1/audio/speech"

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

    async def get_voices(self) -> List[str]:
        """Return the voices the model offers, as reported by Ollama."""
        info = await self._require_capability("speech")

        return [str(voice) for voice in info.get("voices") or []]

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


@dataclass
class OllamaTranscribeClient(OllamaClient):
    """Transcribes audio with Ollama's OpenAI-compatible transcription endpoint."""

    @property
    def transcribe_url(self) -> str:
        return f"{self.url}/v1/audio/transcriptions"

    async def transcribe(
        self,
        wav_bytes: bytes,
        language: Optional[str] = None,
        prompt: Optional[str] = None,
    ) -> str:
        """Return the transcript of a WAV file."""
        form = aiohttp.FormData()
        form.add_field("model", self.model)
        form.add_field("response_format", "json")
        if language:
            form.add_field("language", language)
        if prompt:
            form.add_field("prompt", prompt)

        form.add_field(
            "file", wav_bytes, filename="audio.wav", content_type="audio/wav"
        )

        _LOGGER.debug(
            "Transcribing %s byte(s) of audio (language=%s)", len(wav_bytes), language
        )
        session = await self._get_session()

        try:
            async with session.post(self.transcribe_url, data=form) as response:
                if response.status != 200:
                    body = (await response.text())[:500]
                    raise OllamaError(
                        f"Ollama transcription request failed "
                        f"({response.status}): {body}"
                    )

                data = await response.json()
        except (aiohttp.ClientError, ValueError) as err:
            raise OllamaError(
                f"Cannot reach Ollama at {self.transcribe_url}: {err}"
            ) from err

        return str(data.get("text") or "").strip()

    async def check_model(self) -> None:
        """Warn if the model is missing or cannot transcribe."""
        try:
            await self._require_capability("audio")
        except OllamaError as err:
            _LOGGER.warning("%s", err)
            _LOGGER.warning(
                "Continuing anyway - if '%s' is missing, run: ollama pull %s",
                self.model,
                self.model,
            )
            return

        _LOGGER.info("Using Ollama model '%s' at %s", self.model, self.url)
