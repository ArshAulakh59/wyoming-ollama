FROM python:3.13-slim

WORKDIR /app

COPY pyproject.toml README.md ./
COPY wyoming_ollama ./wyoming_ollama

RUN pip install --no-cache-dir .

# TTS and STT, reachable from Home Assistant's Wyoming integration.
EXPOSE 11500 11501

# Ollama runs on the host by default; override with OLLAMA_URL.
ENV OLLAMA_URL=http://host.docker.internal:11434 \
    OLLAMA_TTS_MODEL=phonon:40m-de \
    OLLAMA_TTS_VOICE=default \
    OLLAMA_STT_MODEL=lfm3-audio

ENTRYPOINT ["wyoming-ollama-tts"]
