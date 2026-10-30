FROM python:3.13-slim

WORKDIR /app

COPY pyproject.toml README.md ./
COPY wyoming_ollama_tts ./wyoming_ollama_tts

RUN pip install --no-cache-dir .

# Reachable from Home Assistant's Wyoming integration.
EXPOSE 11500

# Ollama runs on the host by default; override with OLLAMA_URL.
ENV OLLAMA_URL=http://host.docker.internal:11434 \
    OLLAMA_TTS_MODEL=phonon:40m-de \
    OLLAMA_TTS_VOICE=default

ENTRYPOINT ["wyoming-ollama-tts"]
CMD ["--uri", "tcp://0.0.0.0:11500"]
