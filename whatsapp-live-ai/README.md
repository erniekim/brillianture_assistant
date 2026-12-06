# WhatsApp Live AI

A local skeleton for connecting AI to real-time WhatsApp voice calls.
WhatsApp call media is handled by the **Go bridge** (whatsmeow + meowcaller),
while speech recognition and generation are handled by the **Python pipeline**
(VAD → faster-whisper STT → LLM → Piper/EdgeTTS TTS).
The two processes communicate over a local WebSocket.

**English** | [한국어](README.ko.md)

```
Caller ⇄ WhatsApp network ⇄ [Go bridge] ⇄ WebSocket ⇄ [Python pipeline] ⇄ LLM HTTP
                              meowcaller              VAD/STT/TTS          (existing service)
```

## Components

| Path | Description |
|------|-------------|
| `go-bridge/` | WhatsApp login (QR), auto-answer for incoming calls, whitelist, audio relay |
| `python-pipeline/` | VAD, STT, LLM calls, TTS, turn-taking management (barge-in handling) |
| `shared/protocol.md` | Go ⇄ Python WebSocket protocol specification |

## Requirements

- macOS (verified on Apple Silicon), Go 1.26+, Python 3.11+
- System: `ffmpeg` (used only for MP3 decoding in the EdgeTTS fallback)
- Python packages: `python-pipeline/requirements.txt`
- Go modules: `whatsmeow` fork (`hypermeow`) + `meowcaller`

```bash
brew install go ffmpeg
```

## Installation

```bash
cd python-pipeline
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

The Go bridge downloads its dependencies automatically at build time.

```bash
cd go-bridge
go build -o bridge .
```

## Configuration

### 1) `go-bridge/config.yaml`

- `whitelist`: Phone numbers allowed to call (format `+8210...`, separators are ignored). Leave empty to allow all calls.
- `whitelist_lids`: List of raw LIDs to use when no LID→phone number mapping exists (optional).
- `auto_answer`: If `true`, automatically answer calls from whitelisted numbers.
- `reject_unknown`: Reject calls from numbers not on the whitelist.
- `python.ws_url`: Python pipeline address (default `ws://127.0.0.1:8765/audio`).

The phone number whitelist and default outbound number are configured in the
project root `.env`, which overrides the YAML values at startup.

```dotenv
WHATSAPP_WHITELIST=+821012345678
WHATSAPP_WHITELIST_LIDS=33999732887554
WHATSAPP_OUTBOUND_NUMBER=+821012345678
```

When running locally, load the environment variables first (e.g.
`set -a; source ../.env; set +a`) before starting the bridge.

### 2) `python-pipeline/config.yaml`

- `stt.model`: `tiny`–`large-v3` (default `small`). The model is downloaded on first run.
- `tts.piper.*`: Piper voices (Korean `ko_KR-kss-medium`, English `en_US-lessac-medium`). Downloaded automatically if missing.
- `llm`: Integration with an existing LLM HTTP service.
  - `mode`: `custom` (default, POST as-is) | `openai` (`/chat/completions`) | `ollama` (`/api/chat`)
  - `url`: default `http://localhost:8000/chat`
  - `response_path`: Dot-path for extracting the answer from the response JSON (e.g. `data.reply`). If empty, tries `response`, `message.content`, `choices.0.message.content`, etc. automatically.
- `vad.*`: Speech detection sensitivity (`aggressiveness`), end silence (`end_silence_ms`), barge-in (`barge_in_ms`).
- `llm.system_prompt_ko/en`: Per-language system prompts.

## Running

1) Start the Python pipeline first:

```bash
cd python-pipeline
.venv/bin/python -m main -config config.yaml
```

2) Start the Go bridge (QR pairing on first run):

```bash
cd go-bridge
./bridge -config config.yaml
```

Scan the QR code shown in the terminal from your phone's WhatsApp → **Linked devices**.
The session is stored in `go-bridge/data/wa-voip.db` (SQLite), so no re-login is needed afterward.

3) Make a WhatsApp voice call from a whitelisted number; the call is answered automatically and the pipeline handles the conversation.

## Testing

```bash
cd python-pipeline
.venv/bin/python -m unittest discover -s tests -t . -v
```

Go:

```bash
cd go-bridge
go vet ./...
```

## How It Works

- Incoming call → whitelist check → `Answer()` → Go sends 16 kHz mono PCM over WebSocket.
- Python: 20 ms frame VAD → end-of-utterance detection → STT → LLM → TTS (resampled to 16 kHz) → real-time paced streaming.
- If the user starts speaking during a call (longer than `barge_in_ms`), Python sends `flush`, which clears Go's playback queue and cancels the in-progress response.
- See `shared/protocol.md` for the detailed message protocol.

## Caveats / Limitations

- Uses the unofficial WhatsApp library (whatsmeow). There is a risk of account restrictions; use it for personal testing only.
- Recordings/transcripts are saved under `python-pipeline/logs/` (handle personal data with care; disable via `session.save_transcript`).
- The default LLM endpoint (`http://localhost:8000/chat`) is an example. Configure `llm.mode`/`llm.url`/`llm.response_path` to match your actual service's request/response format.
- The first run may take a while as it downloads the Whisper model and Piper voices.
