# wyoming-ollama

Wyoming protocol servers that turn Ollama's audio models into a Text-to-Speech
**and** Speech-to-Text engine for Home Assistant.

Ollama gained speech synthesis in v0.40.9 and speaks the OpenAI-compatible
`/v1/audio/speech` and `/v1/audio/transcriptions` endpoints. Home Assistant talks
[Wyoming](https://github.com/OHF-Voice/wyoming); this project bridges the two with
two small servers:

| Service | Port | Ollama model | Endpoint |
| --- | --- | --- | --- |
| `wyoming-ollama-tts` | 11500 | [`phonon:40m-de`](https://ollama.com/library/phonon) | `/v1/audio/speech` |
| `wyoming-ollama-stt` | 11501 | [`lfm3-audio`](https://ollama.com/library/lfm3-audio) | `/v1/audio/transcriptions` |

- German by default, 14 Phonon voices and 18 transcription languages
- **Streaming synthesis**: finished sentences are spoken while the rest of the
  text is still arriving, so a conversation agent's reply starts within ~100 ms
- Voices are discovered from Ollama at startup, so Home Assistant's voice
  dropdown always matches the model
- No model files, no Python ML stack - Ollama does the work

## Requirements

- Ollama ≥ 0.40.9
- `ollama pull phonon:40m-de` for speech, `ollama pull lfm3-audio` for recognition
- Python ≥ 3.11 (or Docker)

## Install and run

```bash
python3 -m venv .venv
.venv/bin/pip install .

.venv/bin/wyoming-ollama-tts     # port 11500
.venv/bin/wyoming-ollama-stt     # port 11501
```

```
INFO wyoming_ollama.ollama: Using Ollama model 'phonon:40m-de' at http://localhost:11434 (14 voice(s))
INFO wyoming_ollama.tts.__main__: Voices: Annika, Anton, default, Henrik, Jette, ... | languages: de-DE
INFO wyoming_ollama.tts.__main__: Wyoming TTS server ready on tcp://0.0.0.0:11500
```

Both servers start even when Ollama is unreachable or the model is missing: they
log a warning and report the problem per request, so they recover on their own
once Ollama is back.

### Docker

```bash
docker compose up -d --build        # both services
docker compose up -d --build stt    # only speech recognition
```

Adjust `OLLAMA_URL` in `docker-compose.yml` if Ollama does not run on the Docker
host (`host.docker.internal` works on Docker Desktop, `host-gateway` on Linux).

### macOS: run them as services

`launchd` cannot read TCC-protected folders such as `~/Documents` or `~/Desktop`
without a GUI consent prompt - an agent whose interpreter lives there hangs on
start. So install the runtime outside of those folders, independently of the
git checkout:

```bash
uv venv /Users/you/Services/wyoming-ollama/.venv
uv pip install --python /Users/you/Services/wyoming-ollama/.venv/bin/python .

cp scripts/de.sensou.wyoming-ollama-*.plist ~/Library/LaunchAgents/
for kind in tts stt; do
  launchctl enable gui/$(id -u)/de.sensou.wyoming-ollama-$kind
  launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/de.sensou.wyoming-ollama-$kind.plist
done
```

Both agents share that one runtime. The plists hold absolute paths - adjust them
to your install location. They log to `<install dir>/tts.log` and
`<install dir>/stt.log`, restart on crashes (`KeepAlive`) and start at login
(`RunAtLoad`). To stop one:

```bash
launchctl bootout gui/$(id -u)/de.sensou.wyoming-ollama-stt
launchctl disable gui/$(id -u)/de.sensou.wyoming-ollama-stt   # also at login
```

The same two commands disable another Wyoming service that would otherwise
compete for Home Assistant's attention, e.g.
`launchctl bootout gui/$(id -u)/com.openhoster.wyoming-macos-tts`.

After upgrading the checkout, reinstall into the runtime venv and restart:

```bash
uv pip install --python /Users/you/Services/wyoming-ollama/.venv/bin/python .
launchctl kickstart -k gui/$(id -u)/de.sensou.wyoming-ollama-tts
launchctl kickstart -k gui/$(id -u)/de.sensou.wyoming-ollama-stt
```

## Add it to Home Assistant

1. **Settings → Devices & Services → Add Integration → Wyoming Protocol**
2. Host: the machine running the servers, Port: `11500` for TTS
3. Repeat for port `11501` to add speech recognition
4. Pick both under **Settings → Voice assistants → your assistant**:
   *Ollama speech recognition (lfm3-audio)* as Speech-to-text and
   *Ollama speech (phonon:40m-de)* as Text-to-speech, then choose a voice

Each port needs its own integration entry - one Wyoming entry is one service.

Try the TTS side from Developer Tools → Actions:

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

The default models are German; use `--model phonon:40m-en` (or another tag
below) for other languages.

## Options

### `wyoming-ollama-tts`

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

### `wyoming-ollama-stt`

| Option | Env | Default | Meaning |
| --- | --- | --- | --- |
| `--uri` | `WYOMING_STT_URI` | `tcp://0.0.0.0:11501` | Where to listen |
| `--ollama-url` | `OLLAMA_URL` / `OLLAMA_HOST` | `http://localhost:11434` | Ollama base URL |
| `--model` | `OLLAMA_STT_MODEL` | `lfm3-audio` | Ollama audio model |
| `--language` | `OLLAMA_STT_LANGUAGE` | auto | Language assumed when Home Assistant sends none |
| `--languages` | `OLLAMA_STT_LANGUAGES` | LFM3-Audio's 18 | Comma-separated language list to advertise |
| `--min-seconds` | — | `0.3` | Ignore audio shorter than this |
| `--max-seconds` | — | `120` | Stop buffering audio after this many seconds |
| `--send-prompt` | — | off | Pass Home Assistant's entity names to Ollama as a prompt |
| `--timeout` | — | `120` | Seconds to wait for a transcript |
| `--api-key` | `OLLAMA_API_KEY` | — | Bearer token for an authenticating proxy |
| `--debug` | — | off | Log every request with timings |

### Models and languages

`phonon` ships per-language checkpoints: `40m-de`, `40m-en`, `40m-es`, `40m-fr`,
`40m-pt`, `40m-multilingual` (plus the smaller `31m-en`, which is `phonon:latest`).
The language advertised to Home Assistant is derived from the tag, so
`--model phonon:40m-fr` announces `fr-FR`. Override with `--language` when needed.

`lfm3-audio` transcribes 18 languages with one model, so there is nothing to
switch. It also has 38 speech voices, so `wyoming-ollama-tts --model lfm3-audio`
works too - Phonon is just much smaller and faster for synthesis.

List a model's voices yourself with `ollama show phonon:40m-de`.

### Which model for recognition?

Every Ollama model with the `audio` capability can be used with `--model`, but
only some actually transcribe:

| Model | Size | Verdict |
| --- | --- | --- |
| `lfm3-audio:2b` | 1.7-4.2 GB | Default. 18 languages, dedicated audio model |
| `lfm3-omni:2b` | 2.0-2.4 GB | Same 18 speech languages, plus image/video understanding |
| `gemma4:e2b` / `e4b` | 4.6-9.5 GB | Takes audio, but transcription is not an advertised task |
| `nemotron3:33b` | 21-28 GB | Transcribes, far too heavy for a voice pipeline |
| `d1-omni` | 0.85 GB | Classifies utterances, does **not** transcribe |

`lfm3-audio` also ships quantizations that trade size for quality:
`2b-q4_K_M` (1.7 GB), `2b-nvfp4` (2.1 GB, what `latest` resolves to),
`2b-q8_0` (2.4 GB), `2b-mxfp8` (2.7 GB), `2b-bf16` (4.0 GB) and
`2b-mlx-bf16` (4.2 GB, Apple silicon).

Measure instead of guessing - `compare_models.py` runs the same recordings
through several models and reports time and word error rate:

```bash
mkdir samples
.venv/bin/python scripts/say.py "Schalte das Licht im Wohnzimmer ein." -o samples/s1.wav
printf 's1: Schalte das Licht im Wohnzimmer ein\n' > samples/expected.txt

.venv/bin/python scripts/compare_models.py samples/*.wav \
    --models lfm3-audio,lfm3-omni --language de --expect samples/expected.txt
```

```
=== lfm3-audio ===
  s1                         0.27s  WER  0.0%  Schalte das Licht im Wohnzimmer ein.
  total 1.57s for 11.92s of audio (7.6x realtime), median 0.37s, mean WER 3.1%
```

Models that are not installed are reported, never pulled. Note that synthesized
samples are clean audio: numbers come back as digits ("21" for "einundzwanzig"),
which counts as an error here but is not one. Real microphone recordings with
room noise are the honest benchmark.

## Test without Home Assistant

```bash
.venv/bin/python scripts/say.py --info
.venv/bin/python scripts/say.py "Hello from Home Assistant." --voice Annika -o test.wav
.venv/bin/python scripts/say.py --stream "First sentence. Second sentence." -o test.wav

.venv/bin/python scripts/listen.py test.wav --language de
```

`say.py --stream` feeds the text in word by word, the way a conversation agent
does, and reports when the first audio chunk arrived. `listen.py` converts the
file to 16 kHz mono with ffmpeg if needed, so the two scripts chain into a round
trip.

## How it works

```
                    ┌─ synthesize / synthesize-chunk ─▶ sentence splitter ─▶ /v1/audio/speech
Home Assistant ─────┤                                                        (pcm, 24 kHz)
  Wyoming/TCP       │   audio-start/chunk/stop ◀───── PCM passthrough ◀──────┘
   11500 TTS        │
   11501 STT        └─ audio-chunk+ ─▶ buffer ─▶ WAV ─▶ /v1/audio/transcriptions
                                                        └─▶ transcript ─▶ Home Assistant
```

**TTS.** Ollama's `pcm` response format is exactly Wyoming's audio format
(16-bit little-endian, mono, 24 kHz), so chunks are forwarded without resampling
or buffering the whole utterance. Text longer than `--max-chars` is split on
sentence boundaries (abbreviations such as "e.g." or German "z. B." are not
treated as sentence ends) and merged back up to the limit, so prosody stays
natural and the number of requests stays low. In streaming mode each finished
sentence is synthesized as soon as it is complete, while all pieces are emitted
as a single Wyoming audio stream.

**STT.** Transcription needs the complete utterance, so incoming audio is
buffered (capped by `--max-seconds`), wrapped in a WAV container and sent in one
request when Home Assistant's VAD reports the end of the command. Home
Assistant's language code is reduced to what the API expects (`de-DE` → `de`),
and a failed request still answers with an empty transcript so the voice
pipeline never hangs.

## Development

```bash
uv venv && uv pip install -e '.[dev]'
.venv/bin/python -m pytest
```

## License

MIT
