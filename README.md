# wyoming-ollama-tts

Wyoming protocol server that turns Ollama's speech models into a Text-to-Speech
engine for Home Assistant.

Ollama gained speech synthesis in v0.40.9 (`/v1/audio/speech`, OpenAI-compatible)
with the [Phonon](https://ollama.com/library/phonon) model family. Home Assistant
talks [Wyoming](https://github.com/OHF-Voice/wyoming); this server bridges the two:
it answers Wyoming `synthesize` requests by streaming raw PCM out of Ollama.

- German by default (`phonon:40m-de`, 14 voices) — any Phonon variant works
- **Streaming synthesis**: finished sentences are spoken while the rest of the
  text is still arriving, so a conversation agent's reply starts within ~100 ms
- Voices are discovered from Ollama at startup, so Home Assistant's voice
  dropdown always matches the model
- No model files, no Python ML stack — Ollama does the work

## Requirements

- Ollama ≥ 0.40.9 with a speech model: `ollama pull phonon:40m-de`
- Python ≥ 3.11 (or Docker)

## Install and run

```bash
python3 -m venv .venv
.venv/bin/pip install .
.venv/bin/wyoming-ollama-tts --uri tcp://0.0.0.0:11500
```

The server listens on **port 11500** by default:

```
INFO wyoming_ollama_tts.ollama: Using Ollama model 'phonon:40m-de' at http://localhost:11434 (14 voice(s))
INFO __main__: Voices: Annika, Anton, default, Henrik, Jette, ... | languages: de-DE
INFO __main__: Wyoming TTS server ready on tcp://0.0.0.0:11500
```

### Docker

```bash
docker compose up -d --build
```

Adjust `OLLAMA_URL` in `docker-compose.yml` if Ollama does not run on the Docker
host (`host.docker.internal` works on Docker Desktop, `host-gateway` on Linux).

### macOS: run it as a service

`launchd` cannot read TCC-protected folders such as `~/Documents` or `~/Desktop`
without a GUI consent prompt - an agent whose interpreter lives there hangs on
start. So install the runtime outside of those folders, independently of the
git checkout:

```bash
uv venv /Users/you/Services/wyoming-ollama-tts/.venv
uv pip install --python /Users/you/Services/wyoming-ollama-tts/.venv/bin/python .

cp scripts/de.sensou.wyoming-ollama-tts.plist ~/Library/LaunchAgents/
launchctl enable gui/$(id -u)/de.sensou.wyoming-ollama-tts
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/de.sensou.wyoming-ollama-tts.plist
```

The plist holds absolute paths - adjust them to your install location. It logs
to `<install dir>/service.log`, restarts on crashes (`KeepAlive`) and starts at
login (`RunAtLoad`). To stop it:

```bash
launchctl bootout gui/$(id -u)/de.sensou.wyoming-ollama-tts
launchctl disable gui/$(id -u)/de.sensou.wyoming-ollama-tts   # also at login
```

The same two commands disable another Wyoming TTS service that would otherwise
compete for Home Assistant's attention, e.g.
`launchctl bootout gui/$(id -u)/com.openhoster.wyoming-macos-tts`.

After upgrading the checkout, reinstall into the runtime venv and restart:

```bash
uv pip install --python /Users/you/Services/wyoming-ollama-tts/.venv/bin/python .
launchctl kickstart -k gui/$(id -u)/de.sensou.wyoming-ollama-tts
```

## Add it to Home Assistant

1. **Settings → Devices & Services → Add Integration → Wyoming Protocol**
2. Host: the machine running this server, Port: `11500`
3. The new TTS entity appears as *Ollama speech (phonon:40m-de)*. Pick a voice
   under **Settings → Voice assistants → your assistant → Text-to-speech**.

Try it from Developer Tools → Actions:

```yaml
action: tts.speak
target:
  entity_id: tts.ollama_speech
data:
  media_player_entity_id: media_player.living_room
  message: Good morning, the living room light is on.
  options:
    voice: Annika
```

The default model is German; use `--model phonon:40m-en` (or another tag below)
for other languages.

## Options

| Option | Env | Default | Meaning |
| --- | --- | --- | --- |
| `--uri` | `WYOMING_URI` | `tcp://0.0.0.0:11500` | Where to listen (`tcp://`, `unix://`, `stdio://`) |
| `--ollama-url` | `OLLAMA_URL` / `OLLAMA_HOST` | `http://localhost:11434` | Ollama base URL |
| `--model` | `OLLAMA_TTS_MODEL` | `phonon:40m-de` | Ollama speech model |
| `--voice` | `OLLAMA_TTS_VOICE` | `default` | Voice used when Home Assistant asks for none |
| `--voices` | `OLLAMA_TTS_VOICES` | from Ollama | Comma-separated voice list to advertise |
| `--language` | — | from the model tag | Advertised language code, repeatable |
| `--max-chars` | — | `1000` | Characters per request (API limit: 4096) |
| `--sample-rate` | — | `24000` | Sample rate of the model's audio |
| `--timeout` | — | `60` | Seconds to wait for audio from Ollama |
| `--api-key` | `OLLAMA_API_KEY` | — | Bearer token for an authenticating proxy |
| `--no-streaming` | — | off | Don't advertise streaming synthesis |
| `--debug` | — | off | Log every request with timings |

### Models and languages

`phonon` ships per-language checkpoints: `40m-de`, `40m-en`, `40m-es`, `40m-fr`,
`40m-pt`, `40m-multilingual` (plus the smaller `31m-en`, which is `phonon:latest`).
The language advertised to Home Assistant is derived from the tag, so
`--model phonon:40m-fr` announces `fr-FR`. Override with `--language` when needed.

List a model's voices yourself with `ollama show phonon:40m-de`.

## Test without Home Assistant

```bash
.venv/bin/python scripts/say.py --info
.venv/bin/python scripts/say.py "Hello from Home Assistant." --voice Annika -o test.wav
.venv/bin/python scripts/say.py --stream "First sentence. Second sentence." -o test.wav
```

`--stream` feeds the text in word by word, the way a conversation agent does,
and reports when the first audio chunk arrived.

## How it works

```
Home Assistant ──Wyoming/TCP:11500──▶ wyoming-ollama-tts ──HTTP──▶ Ollama
   synthesize / synthesize-chunk         sentence splitter       /v1/audio/speech
   audio-start/chunk/stop ◀────────── PCM passthrough ◀────── pcm, 24 kHz, 16 bit
```

Ollama's `pcm` response format is exactly Wyoming's audio format (16-bit
little-endian, mono, 24 kHz), so chunks are forwarded without resampling or
buffering the whole utterance.

Text longer than `--max-chars` is split on sentence boundaries (abbreviations
such as "e.g." or German "z. B." are not treated as sentence ends) and merged back up to the
limit, so prosody stays natural and the number of requests stays low. In
streaming mode each finished sentence is synthesized as soon as it is complete,
while all pieces are emitted as a single Wyoming audio stream.

## Development

```bash
uv venv && uv pip install -e '.[dev]'
.venv/bin/python -m pytest
```
