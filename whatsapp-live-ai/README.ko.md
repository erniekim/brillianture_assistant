# WhatsApp Live AI

WhatsApp 실시간 음성 통화에 AI를 연결하는 로컬 스켈레톤입니다.
WhatsApp 통화 미디어는 **Go 브리지**(whatsmeow + meowcaller)가 담당하고,
음성 인식/생성은 **Python 파이프라인**(VAD → faster-whisper STT → LLM → Piper/EdgeTTS TTS)이 담당합니다.
두 프로세스는 로컬 WebSocket으로 연결됩니다.

[English](README.md) | **한국어**

```
전화 발신자 ⇄ WhatsApp 네트워크 ⇄ [Go bridge] ⇄ WebSocket ⇄ [Python pipeline] ⇄ LLM HTTP
                                    meowcaller              VAD/STT/TTS          (기존 서비스)
```

## 구성 요소

| 경로 | 설명 |
|------|------|
| `go-bridge/` | WhatsApp 로그인(QR), 수신 통화 자동 응답, 화이트리스트, 오디오 중계 |
| `python-pipeline/` | VAD, STT, LLM 호출, TTS, 발화 턴 관리(바지인 대응) |
| `shared/protocol.md` | Go ⇄ Python WebSocket 프로토콜 명세 |

## 요구 사항

- macOS (Apple Silicon 기준 검증), Go 1.26+, Python 3.11+
- 시스템: `ffmpeg` (EdgeTTS 폴백에서 MP3 디코딩에만 사용)
- Python 패키지: `python-pipeline/requirements.txt`
- Go 모듈: `whatsmeow` 포크(`hypermeow`) + `meowcaller`

```bash
brew install go ffmpeg
```

## 설치

```bash
cd python-pipeline
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Go 브리지는 빌드 시 의존성을 자동으로 내려받습니다.

```bash
cd go-bridge
go build -o bridge .
```

## 설정

### 1) `go-bridge/config.yaml`

- `whitelist`: 통화를 허용할 전화번호 (`+8210...` 형식, 구분 문자 무시됨). 비워 두면 모든 통화 허용.
- `whitelist_lids`: LID→전화번호 매핑이 없을 때 사용할 원시 LID 목록(선택).
- `auto_answer`: `true`면 화이트리스트 통화를 자동 응답.
- `reject_unknown`: 화이트리스트 외 통화를 거절.
- `python.ws_url`: Python 파이프라인 주소(기본 `ws://127.0.0.1:8765/audio`).

전화번호 화이트리스트와 기본 발신 번호는 프로젝트 루트 `.env`에서 설정하며,
시작 시 YAML 값을 덮어씁니다.

```dotenv
WHATSAPP_WHITELIST=+821012345678
WHATSAPP_WHITELIST_LIDS=33999732887554
WHATSAPP_OUTBOUND_NUMBER=+821012345678
```

로컬 실행 시에는 `set -a; source ../.env; set +a` 처럼 환경 변수를 먼저
불러온 뒤 브리지를 실행하세요.

### 2) `python-pipeline/config.yaml`

- `stt.model`: `tiny`~`large-v3` (기본 `small`). 첫 실행 시 모델을 내려받습니다.
- `tts.piper.*`: Piper 음성(한국어 `ko_KR-kss-medium`, 영어 `en_US-lessac-medium`). 없으면 자동 다운로드.
- `llm`: 기존 LLM HTTP 서비스 연동.
  - `mode`: `custom`(기본, 그대로 POST) | `openai`(`/chat/completions`) | `ollama`(`/api/chat`)
  - `url`: 기본 `http://localhost:8000/chat`
  - `response_path`: 응답 JSON에서 답변을 꺼낼 dot-path (예: `data.reply`). 비워 두면 `response`, `message.content`, `choices.0.message.content` 등을 자동 시도.
- `vad.*`: 발화 감지 민감도(`aggressiveness`), 종료 침묵(`end_silence_ms`), 바지인(`barge_in_ms`).
- `llm.system_prompt_ko/en`: 언어별 시스템 프롬프트.

## 실행

1) Python 파이프라인 먼저 시작:

```bash
cd python-pipeline
.venv/bin/python -m main -config config.yaml
```

2) Go 브리지 실행 (최초 실행 시 QR 페어링):

```bash
cd go-bridge
./bridge -config config.yaml
```

터미널에 표시되는 QR 코드를 휴대폰 WhatsApp → **연결된 기기**에서 스캔합니다.
세션은 `go-bridge/data/wa-voip.db`(SQLite)에 저장되어 다음부터는 재로그인 불필요합니다.

3) 화이트리스트된 번호로 WhatsApp 음성 통화를 걸면 자동 응답되고 파이프라인이 대화합니다.

## 테스트

```bash
cd python-pipeline
.venv/bin/python -m unittest discover -s tests -t . -v
```

Go:

```bash
cd go-bridge
go vet ./...
```

## 동작 개요

- 수신 통화 → 화이트리스트 확인 → `Answer()` → Go가 16kHz mono PCM을 WebSocket으로 전송.
- Python: 20ms 프레임 VAD → 발화 종료 감지 → STT → LLM → TTS(16kHz로 리샘플) → 실시간 페이싱 전송.
- 통화 중 사용자가 말을 시작하면(`barge_in_ms` 이상) Python이 `flush`를 보내 Go의 재생 큐를 비우고 진행 중인 응답을 취소합니다.
- 자세한 메시지 규약은 `shared/protocol.md` 참고.

## 주의 사항 / 한계

- WhatsApp 비공식 라이브러리(whatsmeow)를 사용합니다. 계정 제재 가능성이 있으며 개인 테스트 용도로만 사용하세요.
- 녹음/전사 데이터가 `python-pipeline/logs/`에 저장됩니다(개인정보 처리 주의, `session.save_transcript`로 끌 수 있음).
- 기본 LLM 엔드포인트(`http://localhost:8000/chat`)는 예시입니다. 실제 서비스의 요청/응답 형식에 맞게 `llm.mode`/`llm.url`/`llm.response_path`를 설정하세요.
- 첫 실행 시 Whisper 모델과 Piper 음성을 내려받느라 시간이 걸릴 수 있습니다.
