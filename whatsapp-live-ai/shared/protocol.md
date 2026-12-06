# Audio Bridge Protocol (Go bridge ⇄ Python pipeline)

Transport: a single WebSocket connection **per WhatsApp call**.

- Python listens on `ws://127.0.0.1:8765/audio` (configurable).
- Go dials one connection when a call is answered and closes it when the call ends.
- Query parameters on connect:
  - `call_id` – opaque call identifier from the WhatsApp media engine.
  - `peer` – peer JID (usually a LID, e.g. `12345...@lid`).
  - `peer_pn` – resolved phone-number JID if available (e.g. `8210...@s.whatsapp.net`).

## Audio format

All PCM is **raw little-endian signed 16-bit, mono, 16000 Hz**.

- A binary frame may contain any number of samples; receivers must re-chunk into
  fixed frames internally (Go uses 960 samples / 60 ms, Python uses 320 samples / 20 ms).
- Go ⇄ Python both send binary frames for audio and text frames for JSON control.

## Control messages (text/JSON)

### Go → Python

| type | fields | meaning |
|------|--------|---------|
| `call_started` | `call_id`, `peer`, `peer_pn`, `sample_rate` | sent immediately after connect |
| `call_ended` | `call_id`, `reason` | call is over; Python should stop generating and drop the session |
| `pong` | – | reply to Python `ping` |

### Python → Go

| type | fields | meaning |
|------|--------|---------|
| `ready` | `call_id` | pipeline is ready to send/receive audio |
| `flush` | – | barge-in: immediately drop any queued TTS audio that has not been played |
| `speaking_start` | – | assistant started talking (informational) |
| `speaking_end` | – | assistant finished talking (informational) |
| `hangup` | `reason` | ask Go to hang up the call |
| `ping` | – | keepalive |

## Turn / barge-in semantics

1. Go streams caller audio to Python continuously.
2. Python runs VAD; when the caller finishes an utterance it runs STT → LLM → TTS
   and streams TTS audio back to Go.
3. While the assistant is speaking, if VAD detects caller speech Python sends
   `flush` and cancels the in-progress TTS, then starts a new turn.
4. On `flush`, Go empties its playback queue; audio already handed to the media
   engine may still play for up to one 60 ms frame.
