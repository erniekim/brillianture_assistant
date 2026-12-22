# Brillianture Assistant

[![GitHub stars](https://img.shields.io/github/stars/erniekim/brillianture_assistant?style=social)](https://github.com/erniekim/brillianture_assistant)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/erniekim/brillianture_assistant/blob/main/LICENSE)
![Self-hosted](https://img.shields.io/badge/self--hosted-local%20LLM-blue)

> **하루 전체를, 하나의 대화로.**
>
> 텔레그램 메시지 하나로 오늘 하루가 계획됩니다. 목표 하나를 주면 작은 에이전트 팀이 리포트를 만듭니다.
> 데이터는 집을 떠나지 않습니다 — 로컬 LLM, 내 컴퓨터에서 직접 호스팅합니다.
>
> 직접 호스팅한다면 스타를 눌러주세요. 다른 사람들이 찾는 데 도움이 됩니다.

## 영상으로 보기

| | | |
|---|---|---|
| [![User Assist — 메시지 하나로 하루 계획](https://i.ytimg.com/vi/slhTA_0InFQ/hqdefault.jpg)](https://www.youtube.com/shorts/slhTA_0InFQ) | [![Company Mode — 목표 하나, 에이전트 팀](https://i.ytimg.com/vi/jM7qYpU6F_Q/hqdefault.jpg)](https://www.youtube.com/shorts/jM7qYpU6F_Q) | [![WhatsApp 아침 전화 — 받기만 하세요](https://i.ytimg.com/vi/LL-fMQ5SpEA/hqdefault.jpg)](https://www.youtube.com/shorts/LL-fMQ5SpEA) |
| **/user_assist** — 10초 | **Company Mode** — 10초 | **WhatsApp 통화** — 10초 |

전체 영상 (3:40): [Brillianture Assistant — Your Whole Day, in One Conversation](https://www.youtube.com/watch?v=VnAogNIwYh4)

## 3단계로 실행하기

1. 클론: `git clone https://github.com/erniekim/brillianture_assistant.git && cd brillianture_assistant`
2. `./first_run.sh` — `.env.example`에서 `.env`를 만들고 멈춥니다. 값(텔레그램 토큰, Ollama 호스트, DB 비밀번호)을 채우세요.
3. `.env`를 수정한 뒤 `./first_run.sh`를 다시 실행 — Docker가 MySQL, Redis, Memgraph, SearXNG, 에이전트를 띄웁니다.

맥을 쓰나요? [Brillianture Assistant-1.0.0.dmg 다운로드](https://github.com/erniekim/brillianture_assistant/raw/main/mac_app/Brillianture%20Assistant-1.0.0.dmg) (2.63 MB) — 열고 앱을 /Applications로 드래그하세요. 자세한 맥 앱 설정은 아래 [§14](#14-맥-앱-brillianture-assistant)를 보세요.

전체 설정, 모든 환경 변수, 문제 해결은 아래에 있습니다 — [빠른 시작](#3-빠른-시작-docker-권장)부터 보세요.

이 문서는 **처음 설치하는 사람**과 **각 환경 변수를 직접 설정해야 하는 사람**을 기준으로 작성되었습니다. 예시 값은 모두 플레이스홀더이므로 실제 값으로 바꿔 사용하세요.

[English](README.md) | **한국어**

---

## 목차

1. [주요 기능](#1-주요-기능)
2. [아키텍처](#2-아키텍처)
3. [빠른 시작 (Docker 권장)](#3-빠른-시작-docker-권장)
4. [로컬에서 실행하기](#4-로컬에서-실행하기)
5. [환경 변수 상세](#5-환경-변수-상세)
6. [Telegram 명령어](#6-telegram-명령어)
7. [WhatsApp 음성 통화 설정](#7-whatsapp-음성-통화-설정)
8. [데이터 저장 위치와 백업](#8-데이터-저장-위치와-백업)
9. [보안 체크리스트 (공개 전 필수)](#9-보안-체크리스트-공개-전-필수)
10. [문제 해결](#10-문제-해결)
11. [개발과 테스트](#11-개발과-테스트)
12. [라이선스와 기여](#12-라이선스와-기여)
13. [오픈소스 의존성](#13-오픈소스-의존성)
14. [맥 앱 (Brillianture Assistant)](#14-맥-앱-brillianture-assistant)

---

## 1. 주요 기능

| 영역 | 설명 |
|------|------|
| 대화형 에이전트 | 텔레그램, Streamlit 웹 UI, 음성 통화에서 자연어로 명령 |
| 멀티 LLM/에이전트 | 채팅, 플래너, 코딩, 주식, 위키, 도서, 비디오 등 에이전트별 서버·모델 지정 |
| 가계부 | 지출/수입 저장, 조회, 수정, 삭제 |
| 재고 관리 | 재료 등록, 입고/출고, 부족 재고, 유통기한 조회 |
| 일정 | iCloud CalDAV 캘린더 읽기/추가/수정 |
| 메일 | Gmail 검색·발송, Naver 메일 조회, SMTP 메일 발송 |
| 주식 | 시세·차트·뉴스·재무제표 조회, 한국투자증권(KIS) 모의/실전 주문 |
| 검색 | 자체 호스팅 SearXNG 기반 웹 검색 및 페이지 읽기 |
| 위키/지식 | Markdown 위키, MySQL 색인, Qdrant 벡터 검색, Memgraph 지식 그래프 |
| 자율 에이전트 | Heartbeat, Company, Book, Stock 등 스케줄 기반 자율 작업 |
| 음성 통화 | WhatsApp 통화 → STT → LLM/에이전트 → TTS 파이프라인 |
| 미디어 생성 | ComfyUI를 통한 이미지/영상 생성 |
| 브라우저 자동화 | Chrome DevTools Protocol(CDP) 기반 브라우저 제어 |
| 에이전트 제어 API | 맥 앱용 HTTP/JSON 제어 API 및 OpenAI 호환 LLM 프록시 (`agent_http_api.py`) |
| 다국어 | 한국어/영어 UI 및 응답 (`LANGUAGE`) |

### 핵심 동작 흐름

```text
Telegram / Streamlit / WhatsApp voice
                |
                v
        chat_agent_runners
      (ReAct / LOOPS planner)
                |
    +-----------+-----------+
    |           |           |
  Ollama     Tools        MCP
 (LLM)    (DB, web,     (git 등)
           stock, ...)
                |
                v
      MySQL / Qdrant / Memgraph / SearXNG
```

---

## 2. 아키텍처

### 주요 구성 요소

| 구성 | 역할 | 기본 포트 |
|------|------|-----------|
| `chat_agent.py` | 메인 진입점. Telegram bot, Streamlit, HTML 서버 시작 | - |
| `chat_agent_runners.py` | LLM 오케스트레이션, ReAct/LOOPS 실행 | - |
| `chat_agent_tools.py` | 에이전트 도구 구현 | - |
| `shared_env.py` | 환경 변수, 도구 스키마, 세션/메모리, 스케줄러 | - |
| `llm_agent_config.py` | 에이전트별 LLM 서버/모델/호스트 설정 | - |
| `web_ui.py` | Streamlit 웹 UI | 8501 |
| `html_server.py` | 정적 HTML 대시보드 서버 | 8000 |
| `voice_api.py` | 음성 통화용 HTTP/NDJSON 브리지 | 5000 (호스트 5001) |
| `agent_http_api.py` | 맥 앱 제어용 HTTP/JSON API + OpenAI 호환 LLM 프록시 | 8790 |
| `whatsapp-live-ai/` | WhatsApp 통화 브리지(Go) + 음성 파이프라인(Python) | 내부 8765, 8770 |
| MySQL | 가계부, 재고, 위키, 스케줄 저장 | 3306 |
| Redis | 프로세스/컨테이너 간 LLM 락 | 내부 6379 |
| Memgraph | 위키 지식 그래프 | 7687 |
| Qdrant | 로컬 벡터 저장소 (`storage/qdrant`) | 파일 기반 |
| SearXNG | 메타 검색 엔진 | 8888 |

### 주요 파일

```text
.
├── chat_agent.py                 # 메인 진입점
├── chat_agent_runners.py        # 에이전트 실행 엔진
├── chat_agent_tools.py          # 도구 구현
├── chat_tool_map.py             # 도구 이름 -> 함수 매핑
├── chat_telegram_handlers.py    # Telegram 명령/메시지 처리
├── chat_bot_service.py          # Telegram 앱 수명주기, 스케줄러
├── agent_playbook.py            # 에이전트별 학습 플레이북(파일 기반)
├── agent_improvement_loop.py    # 야간 자기개선/롤백/주간 안정화 루프
├── chat_tasks.py                # 예약/자율 작업
├── chat_stock_tasks.py          # 주식 자율 작업
├── chat_user_assistant.py       # 사용자 어시스턴트
├── shared_env.py                # 환경 변수/도구/메모리
├── llm_agent_config.py          # 에이전트별 LLM 설정
├── web_ui.py                    # Streamlit UI
├── html_server.py               # 정적 HTML 서버
├── voice_api.py                 # 음성 API
├── agent_http_api.py            # 에이전트 제어 HTTP API (포트 8790)
├── docker-compose.yml
├── Dockerfile
├── mysql/init.sql               # MySQL 초기 스키마
├── searxng/settings.yml         # SearXNG 설정
├── mcp_config.json              # MCP 서버 설정
├── requirements.txt
├── whatsapp-live-ai/            # WhatsApp 통화 연동
├── stock_information/           # KIS/Yahoo Finance
├── location_information/        # 장소/날씨
├── ingredient_manager/          # 재고 관리
├── agents/                      # 에이전트 페르소나 Markdown
└── skills/                      # 에이전트 스킬
```

---

## 3. 빠른 시작 (Docker 권장)

Docker를 사용하면 MySQL, Redis, Memgraph, SearXNG를 한 번에 띄울 수 있습니다.

### 3.0 최초 실행 스크립트 (권장)

부트스트랩 스크립트 `first_run.sh`가 `.env` 생성, 디렉터리/파일 준비, Python 의존성 설치, 인프라 실행, 앱 실행을 자동화합니다.

```bash
# 1) Docker가 실행 중인 상태에서:
./first_run.sh
```

최초 실행 시 `.env.example`에서 `.env`를 만들어준 뒤 종료하므로, 필요한 값을 채운 후(텔레그램 토큰, 허용 사용자, Ollama 주소, DB 비밀번호, ...) 다시 실행합니다.

```bash
./first_run.sh
```

동작 순서:
1. `.env`가 없으면 `.env.example`에서 생성하고 종료(편집 대기).
2. 필요한 디렉터리(`storage/common/wiki`, `Business/Execution_Dashboard`, `whatsapp-live-ai/python-pipeline/voices`, `.../logs`)와 마커 파일(`TOPICS.md`, `MEMORY.md`) 생성.
3. 핵심 Docker 서비스(`memgraph`, `searxng`, `mysql`, `redis`, `chat-agent`)를 빌드하고 실행.
4. MySQL과 앱이 준비될 때까지 대기한 뒤 접속 주소를 출력.

이후 전체 서비스(WhatsApp 음성 통화 포함)를 실행하려면:

```bash
docker compose up -d --build
```

### 3.1 사전 준비

- Docker Desktop (Apple Silicon 권장)
- Docker 메모리 최소 8GB 권장
- [Ollama](https://ollama.com/)가 호스트(macOS)에서 실행 중이어야 함
- 사용할 LLM 모델을 미리 내려받아야 함
- 이 프로젝트는 **Mac Studio M4 Max 48GB** 환경에서 Ollama를 실행하는 구성을 기준으로 작성되었습니다.
- (선택) Chrome/Chromium + 원격 디버깅: 브라우저 자동화 사용 시
- (선택) ComfyUI: 이미지/영상 생성 사용 시
- (선택) Go 1.25+, ffmpeg: WhatsApp 음성 통화를 로컬에서 직접 실행할 때

Ollama 실행 예시 (Mac Studio M4 Max 48GB 기준):

```bash
# OLLAMA_HOST=0.0.0.0       : Docker/다른 Mac에서 접속할 수 있도록 모든 인터페이스에 바인딩
# OLLAMA_CONTEXT_LENGTH=232144: 컨텍스트 길이. 메모리가 부족하면 32768~65536 정도로 낮춰 사용
# OLLAMA_FLASH_ATTENTION=1   : Flash Attention 사용 (메모리 절약/속도 향상)
OLLAMA_HOST=0.0.0.0 OLLAMA_CONTEXT_LENGTH=232144 OLLAMA_FLASH_ATTENTION=1 ollama serve
```

다른 터미널에서 확인:

```bash
ollama list
curl http://localhost:11434/api/tags
```

> `OLLAMA_CONTEXT_LENGTH=232144`는 매우 큰 컨텍스트입니다. Mac Studio M4 Max 48GB에서도 모델 크기와 동시 요청 수에 따라 메모리가 부족할 수 있으므로, OOM(메모리 부족)이 발생하면 `32768` 또는 `65536`으로 낮추세요.
>
> 이 구성은 Ollama를 **Mac Studio 한 대**에서 운영하는 것을 전제로 합니다. Docker가 실행되는 Mac에서는 Ollama를 띄우지 않으며 `llm-gateway-mini` 서비스도 사용하지 않습니다. Studio Ollama 주소는 `.env`의 `OLLAMA_HOST`/`OLLAMA_HOST_STUDIO`/`LLM_SERVER_STUDIO_HOST` 또는 `STUDIO_OLLAMA_URL`을 Mac Studio의 LAN IP(예: `http://192.168.0.10:11434`)로 지정하세요.

모델 예시:

```bash
# 실제 사용할 모델로 교체하세요.
ollama pull qwen2.5:7b
ollama pull qwen3:14b
```

> 이 저장소의 `.env`에 적힌 `gemma4`, `qwen3.5`, `qwen3.6` 등의 모델명은 예시입니다. 사용하는 Ollama 서버에 실제로 존재하는 모델 태그로 바꿔야 합니다. 존재하지 않는 모델을 지정하면 에이전트 호출이 실패합니다.

### 3.2 저장소 받기

```bash
git clone <YOUR_REPOSITORY_URL>
cd brillianture_assistant
```

### 3.3 `.env` 파일 만들기

프로젝트 루트에 `.env` 파일을 만들고 아래 템플릿을 채웁니다.

> `.env`는 절대 Git에 커밋하지 마세요. `.gitignore`에 이미 포함되어 있습니다.

```dotenv
# =====================================================================
# 기본
# =====================================================================
TIMEZONE=Asia/Seoul
LANGUAGE=kor

# Docker에서 호스트 Mac 사용자명을 SSH 작업에 사용할 때
MAC_USER=<YOUR_MAC_USERNAME>

# =====================================================================
# Telegram (필수)
# =====================================================================
TELEGRAM_BOT_TOKEN=<YOUR_TELEGRAM_BOT_TOKEN>
TELEGRAM_CHAT_ID=<YOUR_TELEGRAM_CHAT_ID>
# 쉼표로 구분. 여기에 없는 사용자는 접근 거부됩니다.
ALLOWED_USERS=123456789,987654321

# =====================================================================
# LLM 서버 (필수)
# =====================================================================
# Ollama는 Mac Studio에서만 운영합니다 (llm-gateway-mini 미사용)
# Docker에서 접근 가능한 Studio LAN IP를 사용하세요.
OLLAMA_HOST=http://192.168.0.10:11434
OLLAMA_HOST_STUDIO=http://192.168.0.10:11434
LLM_SERVER_STUDIO_HOST=http://192.168.0.10:11434
STUDIO_OLLAMA_URL=http://192.168.0.10:11434

# Docker 내부 SearXNG. 로컬 실행 시 http://localhost:8888/search
WEB_SEARCH_HOST=http://searxng:8080/search

# 에이전트가 사용할 기본 모델. 실제 Ollama 모델 태그로 변경하세요.
MODEL=qwen2.5:7b
MODEL_STUDIO=qwen2.5:7b
MODEL_HEARTBEAT=qwen2.5:7b
MODEL_STOCK_HEARTBEAT=qwen2.5:7b

# =====================================================================
# 데이터베이스
# =====================================================================
MYSQL_ROOT_PASSWORD=<STRONG_MYSQL_ROOT_PASSWORD>
MYSQL_DATABASE=spending_manager
MYSQL_USER=app_user
MYSQL_PASSWORD=<STRONG_APP_USER_PASSWORD>

REDIS_PASSWORD=<STRONG_REDIS_PASSWORD>

# =====================================================================
# Google (Gmail / Calendar)
# =====================================================================
# 현재 코드는 시작 시 GoogleAssistantTools를 무조건 초기화합니다.
# 유효한 토큰이 없으면 client_secret.json을 이용한 OAuth 인증을 시도하므로
# Docker/headless 환경에서는 아래 더미 토큰으로 시작만 시킬 수 있습니다.
# 실제 Gmail/Calendar를 사용하려면 정상 OAuth 토큰으로 교체하세요.
GOOGLE_TOKEN_JSON={"token":"dummy","refresh_token":"dummy","client_id":"dummy","client_secret":"dummy","token_uri":"https://oauth2.googleapis.com/token","scopes":["https://www.googleapis.com/auth/gmail.readonly","https://www.googleapis.com/auth/calendar"],"expiry":"2099-01-01T00:00:00Z"}

# =====================================================================
# iCloud Calendar (선택)
# =====================================================================
ICLOUD_APPLE_ID=<YOUR_APPLE_ID>
ICLOUD_APP_PASSWORD=<YOUR_APP_SPECIFIC_PASSWORD>

# =====================================================================
# Notion (선택)
# =====================================================================
NOTION_TOKEN=<YOUR_NOTION_TOKEN>
NOTION_DATABASE_ID=<YOUR_NOTION_DATABASE_ID>
NOTION_DATABASE_ID_TASK=<YOUR_NOTION_TASK_DATABASE_ID>
NOTION_DATABASE_ID_CODING=<YOUR_NOTION_CODING_DATABASE_ID>

# =====================================================================
# Naver / Kakao (선택)
# =====================================================================
# 장소 검색(네이버 오픈 API)
NAVER_ID=<YOUR_NAVER_CLIENT_ID>
NAVER_SECRET=<YOUR_NAVER_CLIENT_SECRET>
KAKAO_KEY=<YOUR_KAKAO_REST_API_KEY>

# 네이버 메일 IMAP (선택, NAVER_ID/SECRET와 다름)
NAVER_USER=<YOUR_NAVER_EMAIL>
NAVER_PW=<YOUR_NAVER_APP_PASSWORD>

# =====================================================================
# Gmail SMTP (선택)
# =====================================================================
EMAIL_SENDER=<YOUR_GMAIL_ADDRESS>
EMAIL_RECEIVER=<YOUR_RECEIVER_ADDRESS>
EMAIL_PASSWORD=<YOUR_GMAIL_APP_PASSWORD>

# =====================================================================
# 한국투자증권 KIS (선택)
# =====================================================================
# 모의투자
KIS_APP_KEY=<YOUR_KIS_DEMO_APP_KEY>
KIS_APP_SECRET=<YOUR_KIS_DEMO_APP_SECRET>
KIS_CANO=<YOUR_KIS_DEMO_ACCOUNT_NUMBER>

# 실전투자 (실제 주문 권한이 있으므로 주의)
KIS_APP_REAL_KEY=<YOUR_KIS_REAL_APP_KEY>
KIS_APP_REAL_SECRET=<YOUR_KIS_REAL_APP_SECRET>
KIS_REAL_CANO=<YOUR_KIS_REAL_ACCOUNT_NUMBER>

# =====================================================================
# Gemini (선택: 이미지/스윙 분석 등)
# =====================================================================
GEMINI_API_KEY=<YOUR_GEMINI_API_KEY>

# =====================================================================
# ComfyUI (선택: 이미지/영상 생성)
# =====================================================================
COMFY_UI_HOST=http://host.docker.internal:8188

# =====================================================================
# 브라우저 자동화 (선택)
# =====================================================================
BROWSER_CDP_URL=http://host.docker.internal:9222
CHROME_HITL_TIMEOUT=600

# =====================================================================
# 에이전트 HTTP API (선택: 맥 앱 제어)
# =====================================================================
# 기본값은 loopback(127.0.0.1:8790). LAN 접근 시 host 0.0.0.0 + token 설정.
AGENT_API_HOST=127.0.0.1
AGENT_API_PORT=8790
AGENT_API_TOKEN=

# =====================================================================
# 음성 통화 (선택)
# =====================================================================
# ALLOWED_USERS에 포함된 사용자 ID여야 합니다.
VOICE_USER_ID=123456789
VOICE_API_PORT=5000
VOICE_ROUTER_SERVER=studio
VOICE_ROUTER_DEFAULT=agent
VOICE_FAST_SERVER=studio
VOICE_DAILY_CALL_ENABLED=1
VOICE_DAILY_CALL_USER_ID=123456789
VOICE_DAILY_CALL_SUMMARY=1
VOICE_DAILY_CALL_MAX_CHARS=240
VOICE_BRIDGE_URL=http://whatsapp-bridge:8770
VOICE_CALL_TARGET=
# 사용자별 매핑(선택): <telegram_user_id>:<phone>, 쉼표로 구분.
# VOICE_CALL_TARGET과 아래 JSON 파일보다 우선합니다.
VOICE_CALL_TARGETS=
# 사용자별 JSON 매핑 파일(선택). 기본값 storage/voice_call_targets.json
VOICE_CALL_TARGETS_FILE=
VOICE_CALL_TIMEOUT_SEC=

# =====================================================================
# 세션 / Heartbeat (선택)
# =====================================================================
SESSION_MAX_FILE_MB=2
SESSION_MAX_MESSAGES=500
SESSION_MAX_TOOL_CALLS=500
SESSION_MAX_THINKING_MB=1
SESSION_UI_MAX_MESSAGES=300

HEARTBEAT_CRON_HOURS=10-18/2
HEARTBEAT_CRON_MINUTE=0
HEARTBEAT_STATE_PATH=storage/heartbeat_notifications.json

MAX_CONCURRENT_TASKS=2
ENABLE_SPEND_LOGGING=false
```

### 3.4 최소 필수 값

처음 실행할 때 최소한 아래 값은 반드시 채우세요.

| 변수 | 설명 |
|------|------|
| `TELEGRAM_BOT_TOKEN` | BotFather에서 발급한 토큰 |
| `ALLOWED_USERS` | 봇을 사용할 Telegram 사용자 ID 목록 |
| `OLLAMA_HOST` | Ollama가 실행 중인 주소 |
| `MODEL` | 실제로 내려받은 Ollama 모델 태그 |
| `MYSQL_ROOT_PASSWORD` | MySQL root 비밀번호. 비워 두지 마세요 |
| `MYSQL_DATABASE` | 기본 `spending_manager` |
| `REDIS_PASSWORD` | Redis 비밀번호. 비워 두지 마세요 |
| `GOOGLE_TOKEN_JSON` | Google 미사용 시 더미 토큰(위 예시). 미설정 시 OAuth 인증을 시도합니다 |

> Telegram 사용자 ID 확인: 봇에게 메시지를 보낸 뒤 `@userinfobot` 등으로 확인할 수 있습니다. `ALLOWED_USERS`에 없는 사용자는 모든 명령에서 거부됩니다.

### 3.5 필수 디렉터리와 파일 만들기

`docker-compose.yml`이 아래 경로를 마운트합니다. 없으면 Docker가 디렉터리로 만들어 버릴 수 있으므로 미리 생성하세요.

```bash
mkdir -p \
  storage/common/wiki \
  Business/Execution_Dashboard \
  whatsapp-live-ai/python-pipeline/voices \
  whatsapp-live-ai/python-pipeline/logs

touch TOPICS.md
touch MEMORY.md
```

### 3.5.1 경로 설정

`docker-compose.yml`에는 환경에 맞게 수정해야 하는 경로가 있습니다.

```yaml
# SSH 기반 /opencode 기능을 쓰지 않으면 이 줄을 주석 처리하세요.
# 자동화용 무암호 키(opencode_agent)를 사용합니다. 3.5.2 참고.
- ~/.ssh/opencode_agent:/root/.ssh/opencode_agent:ro

# 본인의 프로젝트 경로로 변경하거나, 사용하지 않으면 주석 처리하세요.
- /Users/<YOUR_MAC_USERNAME>/LLM_Auto_generation_project:/workspace/coding
```

또한 `TOPICS.md`, `MEMORY.md`가 없으면 Docker가 디렉터리를 만들 수 있으므로 반드시 파일로 생성합니다.

### 3.5.2 SSH 기반 /opencode 호스트(Mac) 설정

`/opencode` 명령은 컨테이너에서 SSH로 호스트 Mac에 접속해 `opencode run`을 실행합니다. 아래 설정은 **opencode를 실제로 실행할 Mac**(SSH 대상)에서 수행하세요.

> SSH 대상은 `HOST_MAC_IP`(기본 `host.docker.internal`)로 결정됩니다. `host.docker.internal`은 **Docker Desktop이 실행 중인 Mac 자신**을 가리킵니다. 다른 Mac에서 opencode를 실행하려면 `HOST_MAC_IP`를 해당 Mac의 LAN/Tailscale IP로 지정하고, 그 Mac에서 아래 설정을 하세요.

#### 1) 원격 로그인(SSH) 켜기

```bash
sudo systemsetup -setremotelogin on
# 또는: 시스템 설정 → 일반 → 공유 → 원격 로그인
```

#### 2) 자동화용 무암호 SSH 키 생성

컨테이너에는 ssh-agent가 없고 `BatchMode`로 실행되므로 **passphrase가 없는 키**가 필요합니다. 개인 키 대신 전용 키를 사용하세요.

```bash
ssh-keygen -t ed25519 -N '' -C opencode-automation -f ~/.ssh/opencode_agent
chmod 700 ~/.ssh
chmod 600 ~/.ssh/opencode_agent ~/.ssh/opencode_agent.pub
```

#### 3) 공개키 등록

```bash
mkdir -p ~/.ssh
touch ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys
grep -qxF "$(cat ~/.ssh/opencode_agent.pub)" ~/.ssh/authorized_keys \
  || cat ~/.ssh/opencode_agent.pub >> ~/.ssh/authorized_keys
```

#### 4) `.env`의 사용자명 확인

`MAC_USER`는 **SSH 대상 Mac의 실제 계정명**과 정확히 일치해야 합니다. 오타가 있으면 sshd가 `Invalid user`로 거부합니다.

```bash
echo "$USER"    # 실제 계정명 확인
```

```bash
# .env
MAC_USER=<YOUR_MAC_USERNAME>
```

#### 5) opencode 설치 및 경로 확인

원격 명령은 `/opt/homebrew/bin`, `/usr/local/bin`을 PATH에 추가한 뒤 opencode를 실행합니다.

```bash
which opencode        # 예: /opt/homebrew/bin/opencode
opencode --version
```

#### 6) docker-compose 설정

```yaml
environment:
  - HOST_MAC_USER=${MAC_USER}
  - HOST_MAC_IP=host.docker.internal   # 다른 Mac이면 해당 IP
  - HOST_SSH_KEY=/root/.ssh/opencode_agent
  - OPENCODE_MODEL=                     # 기본 모델(선택)
volumes:
  - ~/.ssh/opencode_agent:/root/.ssh/opencode_agent:ro
  - /Users/<YOUR_MAC_USERNAME>/LLM_Auto_generation_project:/workspace/coding
```

> `~`는 `docker compose`를 실행하는 사용자의 홈입니다. `sudo docker compose`로 실행하면 root 홈(`/var/root`)을 가리키므로 반드시 일반 계정으로 실행하세요.

#### 7) 검증

호스트에서:

```bash
ssh -o BatchMode=yes -o IdentitiesOnly=yes -i ~/.ssh/opencode_agent "$USER@localhost" true \
  && echo LOCAL_SSH_OK
```

컨테이너에서:

```bash
docker compose exec chat-agent ssh -o BatchMode=yes \
  -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
  -i /root/.ssh/opencode_agent "$MAC_USER@host.docker.internal" true \
  && echo CONTAINER_SSH_OK
```

#### 8) 모델 지정

`.env`의 `OPENCODE_MODEL`로 기본 모델을 정하거나, Telegram 명령에서 `--model`로 지정합니다.

```text
/opencode --model openai/gpt-5 "로그인 버그 수정해줘"
/opencode -m anthropic/claude-sonnet-4 "테스트 작성"
/opencode "모델은 .env 기본값 사용"
```

실제로 실행되는 원격 명령 예시:

```bash
opencode run "hello" --model openai/gpt-5 --continue
```

#### 자주 발생하는 오류

| 증상 | 원인 / 해결 |
|------|-------------|
| `Permission denied (publickey)` | 공개키 미등록, passphrase 있는 키 사용, `MAC_USER` 오타 확인 |
| `Invalid user <name>` | `MAC_USER`가 실제 계정명과 다름 |
| `Host key verification failed` | 수동 테스트 시 `-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null` 누락 |
| `Connection refused` | 대상 Mac의 원격 로그인 꺼짐 |
| `cd: no such file or directory` | 대상 Mac에 프로젝트 경로가 없음 |
| `opencode: command not found` | 대상 Mac에 opencode 미설치 또는 PATH 문제 |

### 3.6 실행

처음에는 핵심 서비스만 실행하는 것을 권장합니다.

```bash
docker compose up -d --build memgraph searxng mysql redis chat-agent
```

전체 서비스(WhatsApp 음성 통화 포함)를 실행하려면:

```bash
docker compose up -d --build
```

> WhatsApp 브리지는 최초 실행 시 QR 페어링이 필요하므로, 음성 통화를 쓰지 않는다면 먼저 핵심 서비스만 실행하세요.

### 3.7 상태 확인

```bash
docker compose ps
docker compose logs -f chat-agent
```

접속 주소:

| 서비스 | 주소 |
|--------|------|
| Streamlit 웹 UI | http://localhost:8501 |
| 정적 HTML 대시보드 | http://localhost:8000 |
| 음성 API health | http://localhost:5001/health |
| 에이전트 HTTP API | http://localhost:8790 |
| 에이전트 HTTP API health | http://localhost:8790/api/health |
| SearXNG | http://localhost:8888 |
| MySQL | localhost:3306 |
| Memgraph | localhost:7687 |
| Memgraph Lab | http://localhost:3000 |

음성 API 확인:

```bash
curl http://localhost:5001/health
# {"status": "ok"}

curl http://localhost:8790/api/health
# {"status": "ok"}
```

### 3.8 종료

```bash
docker compose down
```

데이터까지 모두 삭제하려면:

```bash
docker compose down -v
```

> `-v`는 MySQL, Redis, Memgraph, Qdrant 등의 Docker 볼륨을 삭제합니다. `./storage`, `./sessions` 같은 바인드 마운트 데이터는 삭제되지 않으므로 별도로 정리해야 합니다. 백업 없이 실행하지 마세요.

---

## 4. 로컬에서 실행하기

Docker 없이 실행하려면 MySQL, Redis, Memgraph, SearXNG를 직접 준비해야 합니다. 가장 쉬운 방법은 인프라만 Docker로 띄우고 앱은 로컬에서 실행하는 것입니다.

```bash
# 인프라만 Docker로 실행
docker compose up -d memgraph searxng mysql redis

# Python 3.12 가상환경
python3.12 -m venv venv
source venv/bin/activate

pip install --upgrade pip setuptools wheel
pip install uv

uv pip install --no-cache -r requirements.txt

# 로컬 실행용 환경 변수 예시
export MYSQL_ROOT_PASSWORD="<YOUR_PASSWORD>"
export MYSQL_DATABASE="spending_manager"
export REDIS_URL="redis://:<YOUR_REDIS_PASSWORD>@localhost:6379/0"
export MEMGRAPH_URI="bolt://127.0.0.1:7687"
export OLLAMA_HOST="http://localhost:11434"
export WEB_SEARCH_HOST="http://localhost:8888/search"
export PROJECT_DIR="$(pwd)"

python chat_agent.py
```

`chat_agent.py`는 다음을 시작합니다.

1. Telegram bot 프로세스
2. 정적 HTML 서버 (`HTML_SERVER_PORT`, 기본 8000)
3. Streamlit 웹 UI (기본 8501)

편의 스크립트도 있습니다.

```bash
./run_agent_chat.sh
```

> `run_agent_chat.sh`는 `python3.12`를 사용하며 일부 패키지를 재설치합니다. 환경에 따라 스크립트를 직접 수정해 사용하세요.

---

## 5. 환경 변수 상세

### 5.1 로딩 우선순위

- 로컬 실행: 프로젝트 루트의 `.env`를 `python-dotenv`가 로드합니다.
- Docker: `docker-compose.yml`이 `.env`를 읽어 컨테이너 환경 변수로 전달하고, 동시에 `./.env`를 `/app/.env`에 바인드 마운트합니다.
- Streamlit의 환경 설정 화면에서 값을 바꾸면 `.env` 파일을 직접 갱신합니다. 바인드 마운트 환경에서는 rename 대신 in-place 쓰기를 사용합니다.

> `.env`에 같은 키를 두 번 정의하지 마세요. 중복 정의는 어떤 값이 적용되는지 헷갈리게 만듭니다. 이 저장소의 기존 `.env`에도 `MODEL`, `OLLAMA_HOST_STUDIO`가 중복되어 있으므로 하나만 남기세요.

### 5.2 LLM 서버 주소 결정 규칙

`llm_agent_config.get_server_host(server_name)`는 호스트를 결정합니다. 이 구성은 Ollama 게이트웨이를 하나(Studio)만 사용한다고 가정하므로, 모든 에이전트는 Studio 호스트로 해석됩니다.

```text
1. LLM_SERVER_STUDIO_HOST   (예: http://192.168.0.10:11434)
2. OLLAMA_HOST_STUDIO
3. OLLAMA_HOST
4. http://localhost:11434
```

> `llm-gateway-mini`는 사용하지 않습니다. `OLLAMA_HOST` / `OLLAMA_HOST_STUDIO` / `LLM_SERVER_STUDIO_HOST` (또는 `STUDIO_OLLAMA_URL`)을 Studio 게이트웨이 주소로 지정하면 모든 에이전트가 이를 사용합니다.

### 5.3 에이전트별 LLM 설정 규칙

에이전트 이름은 `AGENT_<NAME>_...` 형태의 환경 변수로 제어합니다.

| 변수 | 설명 |
|------|------|
| `AGENT_<NAME>_SERVER` | 사용할 서버 프로필 이름 (`studio`, 또는 임의 이름) |
| `AGENT_<NAME>_MODEL` | 사용할 모델 태그 |
| `AGENT_<NAME>_HOST` | 서버 프로필을 무시하고 직접 지정할 Ollama URL |
| `AGENT_<NAME>_TEMPERATURE` | 샘플링 온도 (기본 0.1) |
| `AGENT_<NAME>_NUM_CTX` | 컨텍스트 윈도우 크기 (선택) |

모델 결정 우선순위:

```text
AGENT_<NAME>_MODEL
  -> preset에 정의된 대체 키 (예: AGENT_STUDIO_MODEL, MODEL_STUDIO)
  -> 코드 기본값
```

### 5.4 에이전트 목록과 예시 값

아래 값은 코드의 기본값입니다. 실제 사용 시 `.env`에서 원하는 모델로 덮어쓰세요.

> 모든 에이전트는 Studio 게이트웨이를 사용합니다. 모델은 Studio에 실제로 존재하는 태그로 `.env`에서 덮어쓰세요.

| 에이전트 이름 | 기본 서버 | 기본 모델 | 주요 용도 |
|---------------|-----------|-----------|-----------|
| `chat` | `studio` | `qwen3.5:4b-mlx` | Telegram/웹 메인 대화 |
| `planner` | `studio` | `qwen2.5:1.5b` | 작업 계획 |
| `studio` | `studio` | `gemma4:31b-mlx` | 스튜디오 코딩 |
| `browser` | `studio` | `gemma4:e4b-mlx` | 브라우저 자동화 |
| `coder` | `studio` | `gemma4:31b-mlx` | 코드 작업 |
| `heartbeat` | `studio` | `qwen3.6:35b-mlx` | 자율 Heartbeat |
| `stock` | `studio` | `gemma4:31b-mlx` | 주식 분석 |
| `stock_heartbeat` | `studio` | `gemma4:31b-mlx` | 주식 자율 작업 |
| `user_assist` | `studio` | `qwen3.6:35b-mlx` | 사용자 어시스턴트 |
| `company` | `studio` | `gemma4:31b-mlx` | 에이전트 컴퍼니 |
| `loops` | `studio` | `gemma4:31b-mlx` | 반복/자율 루프 |
| `book` | `studio` | `gemma4:31b-mlx` | 도서 집필 |
| `wiki` | `studio` | `gemma4:31b-mlx` | 위키/HTML |
| `video` | `studio` | `gemma4:31b-mlx` | 이미지/영상 |
| `schedule` | `studio` | `qwen3.5:4b-mlx` | 스케줄 처리 |
| `review` | `studio` | `qwen3.5:4b-mlx` | 리뷰 |
| `daily` | `studio` | `qwen3.5:4b-mlx` | 일일 작업 |

백그라운드 Chrome 워커는 `AGENT_BROWSER_MODEL`이 설정되어 있으면 해당 모델을 사용하고, 비어 있으면 작업을 시작한 채팅의 모델을 사용합니다. 브라우저 자동화에만 다른 모델을 쓰려면 명시적으로 지정하세요:

```dotenv
AGENT_BROWSER_MODEL=qwen3.6:35b-mlx
```

예시:

```dotenv
AGENT_CHAT_SERVER=studio
AGENT_CHAT_MODEL=qwen2.5:7b

AGENT_PLANNER_SERVER=studio
AGENT_PLANNER_MODEL=qwen2.5:3b

AGENT_STUDIO_SERVER=studio
AGENT_STUDIO_MODEL=qwen2.5-coder:14b

AGENT_STOCK_SERVER=studio
AGENT_STOCK_MODEL=qwen2.5:14b
```

### 5.5 핵심 런타임 변수

| 변수 | 기본값 | 설명 |
|------|--------|------|
| `TIMEZONE` | `Asia/Seoul` | 프로세스 타임존 |
| `LANGUAGE` | `kor` | `kor` 또는 `eng` |
| `HTML_SERVER_PORT` | `8000` | 정적 HTML 서버 포트 |
| `PROJECT_DIR` | 현재 디렉터리 | 프로젝트 루트 |
| `CODE_WORK_DIR` | `/Users/.../LLM_Auto_generation_project` | 코딩 에이전트 작업 디렉터리 |
| `MAC_USER` | - | Docker에서 호스트 Mac 사용자명 |
| `HOST_MAC_USER` | `<YOUR_MAC_USERNAME>` | SSH 기반 `/opencode`에 사용할 사용자명 |
| `HOST_MAC_IP` | `host.docker.internal` | SSH 대상 호스트 |
| `HOST_SSH_KEY` | `/root/.ssh/opencode_agent` | 컨테이너 내 SSH 개인키 경로 |
| `OPENCODE_MODEL` | - | `/opencode` 기본 모델 (`opencode --model` 값) |
| `ENABLE_SPEND_LOGGING` | `false` | 지출 로깅 사용 여부 |
| `MAX_CONCURRENT_TASKS` | `2` | Company 에이전트 동시 실행 수 |

### 5.6 데이터베이스

#### MySQL

| 변수 | 설명 |
|------|------|
| `MYSQL_ROOT_PASSWORD` | **필수.** 앱이 실제로 root 계정으로 접속합니다 |
| `MYSQL_DATABASE` | 데이터베이스 이름. 기본 `spending_manager` |
| `MYSQL_USER` | MySQL 컨테이너 초기화용 사용자 (`app_user`) |
| `MYSQL_PASSWORD` | MySQL 컨테이너 초기화용 비밀번호 |

#### Redis

| 변수 | 설명 |
|------|------|
| `REDIS_PASSWORD` | **필수.** Docker Compose에서 Redis 비밀번호로 사용 |
| `REDIS_URL` | 앱이 사용할 Redis URL. Docker에서는 Compose가 자동 설정 |

Docker에서는 `redis://:<REDIS_PASSWORD>@redis:6379/0` 형태로 전달됩니다. 로컬 실행 시 직접 설정하세요.

#### Memgraph

| 변수 | 기본값 | 설명 |
|------|--------|------|
| `MEMGRAPH_URI` | `bolt://127.0.0.1:7687` | 지식 그래프 Bolt 주소 |
| `MEMGRAPH_URI` (Docker) | `bolt://memgraph:7687` | Compose가 자동 설정 |

#### Qdrant / Chroma

| 변수 | 기본값 | 설명 |
|------|--------|------|
| `QDRANT_PATH` | `./storage/qdrant` | 로컬 벡터 DB 경로 |
| `CHROMA_PATH` | `./storage/chroma` | 레거시 Chroma 경로 |

### 5.7 검색(SearXNG)

| 변수 | Docker 예시 | 로컬 예시 |
|------|-------------|-----------|
| `WEB_SEARCH_HOST` | `http://searxng:8080/search` | `http://localhost:8888/search` |

`searxng/settings.yml`에서 JSON 응답과 사용할 엔진을 설정합니다. 내부 에이전트 호출이 차단되지 않도록 limiter를 비활성화한 구성입니다.

Docker Compose의 `SEARXNG_SECRET`은 반드시 임의의 긴 문자열로 바꾸세요.

```yaml
environment:
  - SEARXNG_SECRET=<RANDOM_SECRET>
```

### 5.8 Telegram

| 변수 | 필수 | 설명 |
|------|------|------|
| `TELEGRAM_BOT_TOKEN` | 예 | BotFather 토큰 |
| `TELEGRAM_CHAT_ID` | 아니오 | 현재 코드에서 참조만 하고 주요 흐름에는 사용되지 않음 |
| `ALLOWED_USERS` | 예 | 쉼표로 구분한 Telegram 사용자 ID |
| `VOICE_USER_ID` | 음성 사용 시 | 음성 통화가 사용할 사용자 ID. `ALLOWED_USERS`에 포함되어야 함 |

### 5.9 Google / iCloud / Notion / 메일

| 변수 | 설명 |
|------|------|
| `GOOGLE_TOKEN_JSON` | Google OAuth 토큰 JSON. Gmail/Calendar 연동에 사용 |
| `client_secret.json` | Google OAuth 클라이언트 파일. 최초 인증 시 필요 |

> 현재 구조에서는 Google 연동을 사용하지 않더라도 `shared_env.py`가 import 시 `GoogleAssistantTools`를 초기화합니다. `GOOGLE_TOKEN_JSON`이 없거나 형식이 잘못되면 `client_secret.json`을 이용한 OAuth 인증을 시도하므로, Docker/headless 환경에서는 시작이 멈추거나 실패할 수 있습니다. Google을 쓰지 않는다면 3.3의 더미 토큰을 넣고, 실제 Gmail/Calendar를 쓸 때만 정상 토큰으로 교체하세요.
| `ICLOUD_APPLE_ID` | iCloud CalDAV 계정 |
| `ICLOUD_APP_PASSWORD` | Apple 앱 전용 비밀번호 |
| `NOTION_TOKEN` | Notion Integration 토큰 |
| `NOTION_DATABASE_ID_CODING` | Notion 코딩/작업 DB ID (실제 도구에서 주로 사용) |
| `NOTION_DATABASE_ID_TASK` | Notion 작업 DB ID (선택/레거시) |
| `NOTION_DATABASE_ID` | Notion 기본 DB ID (선택/레거시) |
| `NAVER_ID` / `NAVER_SECRET` | 네이버 장소 검색 API |
| `KAKAO_KEY` | 카카오 장소 검색 API |
| `NAVER_USER` / `NAVER_PW` | 네이버 메일 IMAP 계정/앱 비밀번호 |
| `EMAIL_SENDER` / `EMAIL_RECEIVER` / `EMAIL_PASSWORD` | Gmail SMTP 발송 설정 |

#### Google 최초 인증

1. Google Cloud Console에서 OAuth 클라이언트(Desktop)를 만듭니다.
2. `client_secret.json`을 프로젝트 루트에 둡니다.
3. 앱을 처음 실행하면 브라우저 인증이 열립니다.
4. 인증 후 토큰이 `.env`의 `GOOGLE_TOKEN_JSON`에 저장됩니다.

Docker에서는 브라우저 인증이 어려우므로, 호스트에서 토큰을 먼저 발급한 뒤 `.env`에 넣는 방식을 권장합니다.

### 5.10 주식(KIS)

| 변수 | 설명 |
|------|------|
| `KIS_APP_KEY` / `KIS_APP_SECRET` / `KIS_CANO` | 모의투자 키/계좌 |
| `KIS_APP_REAL_KEY` / `KIS_APP_REAL_SECRET` / `KIS_REAL_CANO` | 실전투자 키/계좌 |

- `KIS_CANO`, `KIS_REAL_CANO`에는 계좌번호를 넣습니다.
- 토큰은 `kis_token.json`(모의), `kis_token_real.json`(실전)에 저장됩니다.
- 이 파일들은 절대 커밋하지 마세요.
- 실전 키는 실제 주문 권한을 가집니다. 처음에는 모의투자 키만 설정하고, 주문 도구 사용 전 `tool_validator.py`의 검증 로직을 반드시 확인하세요.

### 5.11 음성 통화(Voice)

| 변수 | 기본값 | 설명 |
|------|--------|------|
| `VOICE_API_HOST` | `0.0.0.0` | 음성 API 바인드 주소 |
| `VOICE_API_PORT` | `5000` | 음성 API 포트. Docker 호스트는 5001 |
| `VOICE_USER_ID` | `0` | 음성 통화 사용자 ID. `ALLOWED_USERS`에 포함 |
| `VOICE_MODEL` | - | 에이전트 경로 모델 오버라이드 |
| `VOICE_FAST_SERVER` | `studio` | 빠른 응답 경로 서버 |
| `VOICE_FAST_MODEL` | `gemma4:e4b-mlx` | 빠른 응답 모델 |
| `VOICE_ROUTER_SERVER` | `studio` | 라우터(nimble) 서버 |
| `VOICE_ROUTER_HOST` | - | 라우터 호스트 직접 지정 |
| `VOICE_ROUTER_MODEL` | `nimble` | 라우터 모델 |
| `VOICE_ROUTER_DEFAULT` | `fast` | 라우터 실패 시 `fast` 또는 `agent` |
| `VOICE_FAST_PROMPT_<LANG>` | 내장 | ISO-639-1 언어별 빠른 경로 시스템 프롬프트 (ko/en/ja/zh/es/fr/de) |
| `VOICE_AGENT_GUIDE_KO` / `EN` | 잠시만요... | 에이전트 실행 전 안내 멘트 (그 외 언어는 내장 문구) |
| `VOICE_PROGRESS_SEC` | `15` | 진행 안내 주기. 0이면 비활성 |
| `VOICE_PROGRESS_KO` / `EN` | - | 진행 안내 멘트 (그 외 언어는 내장 문구) |
| `VOICE_HISTORY_TURNS` | `6` | 빠른 경로 대화 기억 턴 수 |
| `VOICE_TTS_CLEAN` | `1` | 대상 TTS 음성에 맞게 기호/외국어 문자 정리 |
| `VOICE_TTS_CLEAN_MODEL` | `gemma4:e4b-mlx` | 정리용 모델 |
| `VOICE_TTS_PROMPT_<LANG>` | 내장 | ISO-639-1 언어별 TTS 정리 프롬프트 (ko/en/ja/zh/es/fr/de) |
| `VOICE_TUTOR_ENABLED` | `1` | 최고급 언어 강사 모드 사용 |
| `VOICE_TUTOR_SERVER` | `studio` | 강사 모드용 Ollama 서버 프로필 |
| `VOICE_TUTOR_MODEL` | `MODEL_STUDIO` | 강사 모델. 비우면 `MODEL_STUDIO`, 그다음 studio 에이전트 모델 사용 |
| `VOICE_TUTOR_TEMPERATURE` | `0.6` | 강사 모드 샘플링 온도 |
| `VOICE_TUTOR_HISTORY_TURNS` | `24` | 강사 모드 대화 기억 턴 수 |
| `VOICE_TUTOR_LEVEL` | `intermediate` | 기본 학습자 수준 힌트 |
| `VOICE_TUTOR_NATIVE_LANGUAGE` | `LANGUAGE` 기준 | 교정 설명·수업 요약 언어 (ISO-639-1) |
| `VOICE_TUTOR_PROMPT` | 내장 | 강사 시스템 프롬프트 재정의. `{target_language}`, `{level}` 치환 |
| `VOICE_TUTOR_WELCOME` | 내장 | 수업 시작 시 첫 인사말 |
| `VOICE_TUTOR_ACK_KO` | 내장 | 수업 시작 전 한국어 확인 멘트 |
| `VOICE_TUTOR_ANALYSIS_PROMPT` | 내장 | 수업 정리/학습자 프로필 JSON 추출 프롬프트 |
| `VOICE_TUTOR_SUMMARY_TELEGRAM` | `1` | 수업 종료 시 텔레그램으로 정리 전송 |
| `VOICE_TUTOR_SUMMARY_CHAT_ID` | `VOICE_USER_ID` | 정리를 받을 텔레그램 채팅 |
| `VOICE_TUTOR_PROFILE_ENABLED` | `1` | 학습자 프로필을 수업 간에 저장 |
| `VOICE_TUTOR_PROFILE_DIR` | `storage/voice_tutor` | 학습자 프로필·수업 기록 디렉터리 |
| `VOICE_DAILY_CALL_ENABLED` | `1` | 아침 브리핑 전화 발신 |
| `VOICE_DAILY_CALL_USER_ID` | `<YOUR_TELEGRAM_USER_ID>` | 브리핑 전화 대상 |
| `VOICE_DAILY_CALL_SUMMARY` | `1` | 통화 브리핑을 핵심·일정 중심으로 압축 |
| `VOICE_DAILY_CALL_MAX_CHARS` | `240` | 통화 브리핑 최대 글자 수(약 80초) |
| `VOICE_DAILY_CALL_SUMMARY_MODEL` | - | 압축용 모델. 비우면 TTS 정리 모델 사용 |
| `VOICE_DAILY_CALL_SUMMARY_PROMPT_KO` / `EN` | - | 통화 브리핑 압축 프롬프트 |
| `VOICE_BRIDGE_URL` | `http://whatsapp-bridge:8770` | WhatsApp 브리지 제어 API |
| `VOICE_CALL_TARGET` | - | `VOICE_DAILY_CALL_USER_ID`에만 쓰이는 기존 단일 발신 번호 |
| `VOICE_CALL_TARGETS` | - | 사용자별 전화번호 매핑: `<telegram_user_id>:<phone>,...` |
| `VOICE_CALL_TARGETS_FILE` | `storage/voice_call_targets.json` | 사용자별 전화번호 매핑 JSON 파일 |
| `VOICE_CALL_TIMEOUT_SEC` | 자동 | 통화 타임아웃 |

> `VOICE_ROUTER_DEFAULT`의 코드 기본값은 `fast`이고, `docker-compose.yml`에서는 `agent`로 설정되어 있습니다. 두 값이 다르므로 실제 동작을 확인하세요.

#### 사용자별 발신 번호

`/user_assist`와 예약된 아침 브리핑 전화는 전화번호가 매핑된 사용자에게만 발신합니다. `storage/voice_call_targets.json`(git 무시 대상)에 매핑을 추가하세요.

```json
{
  "123456789": "+821012345678",
  "987654321": "+821098765432"
}
```

또는 `VOICE_CALL_TARGETS=123456789:+821012345678,987654321:+821098765432`처럼 환경 변수로 지정할 수 있으며, 환경 변수가 파일보다 우선합니다. 매핑이 없으면 `VOICE_DAILY_CALL_USER_ID`만 기존 `VOICE_CALL_TARGET` 값으로 발신합니다. 전화번호는 개인정보이므로 이 파일을 버전 관리에 커밋하지 마세요.

#### 최고급 언어 강사 모드

전화로 "영어 선생님 해줘", "영어 강사 역할 해줘", "영어 회화 연습하자", "Be my English tutor"처럼 요청하면 해당 통화가 끝날 때까지 강사 모드로 전환됩니다. 시작/종료 여부와 연습할 언어는 nimble 라우터(`VOICE_ROUTER_*`)가 발화와 통화 상태를 보고 판단하며, 키워드나 정규식 매칭은 사용하지 않습니다.

- 워밍업 → 주제 하나 → 이어지는 대화 → 미니 드릴 → 다시 말해 보기 순으로 수업을 이끌고, 매 턴 반드시 질문 하나로 끝내 대화가 끊기지 않습니다.
- 한 턴에 중요한 오류 하나만 교정하고, 문법 포인트의 이름과 이유를 한 문장으로 설명한 뒤 직접 고쳐 말해 보게 합니다. 반복되는 실수는 수업 후반에 다시 다룹니다.
- `VOICE_TUTOR_*` 모델(기본 studio 모델)과 대상 언어의 Piper/Edge 음성(영어·한국어·일본어·중국어·스페인어·프랑스어·독일어)을 사용합니다. 한국어로 요청한 경우 시작 확인 멘트만 한국어 음성으로 먼저 나옵니다.
- 학습자 프로필(`storage/voice_tutor/profile_<user_id>.json`)에 레벨, 강점, 반복 문법 오류, 최근 주제, 지난 목표, 수업 횟수, 누적 시간을 저장하고 다음 수업 프롬프트에 넣어 이어서 지도합니다.
- "그만", "수업 끝", "오늘은 여기까지", "I'm done", "that's enough" 등으로 끝내거나 전화를 끊으면, 라우터가 종료 의도를 판단해 짧은 음성 마무리와 함께 텔레그램으로 오늘의 주제·잘한 점·문법 교정·새 표현·다음 목표·누적 진행 상황을 정리해 전송합니다. 명시적으로 끝내지 않고 끊어도 `POST /voice/end`로 동일한 정리가 전송됩니다.
- 강사 모드 발화는 `hangup_phrases` 검사를 하지 않으므로 마무리 멘트 때문에 통화가 끊기지 않습니다.
- "영어 선생님 추천해줘", "find me an English teacher" 같은 요청은 강사 모드를 시작하지 않습니다. 라우터가 수업 시작 요청과 추천/검색 요청을 구분합니다.
- 연습 가능한 언어는 영어·한국어·일본어·중국어·스페인어·프랑스어·독일어입니다. 음성 선택은 `whatsapp-live-ai/python-pipeline/config.yaml`의 `tts.piper.voices` / `tts.edge.voices`에 있으며, Piper 모델은 처음 사용할 때 내려받고 Piper 음성이 없으면 Edge로 대체합니다.

### 5.12 브라우저 자동화

| 변수 | 기본값 | 설명 |
|------|--------|------|
| `BROWSER_CDP_URL` | `http://host.docker.internal:9222` | 백그라운드 브라우저 워커가 사용하는 Chrome DevTools Protocol 주소 |
| `CHROME_DEVTOOLS_MCP_SLIM` | `1` | `chrome-devtools-mcp` 슬림 도구 세트 사용 |
| `CHROME_DEVTOOLS_MCP_ALLOW_UNRESTRICTED_PATHS` | `1` | `--allow-unrestricted-paths`를 전달해 파일 도구가 OS 임시 디렉터리로 제한되지 않게 함 (MCP roots 경고 제거) |
| `CHROME_JOB_TIMEOUT` | `1800` | 브라우저 작업 1건의 최대 실행 시간(초) |
| `CHROME_CONNECT_TIMEOUT` | `120` | MCP/CDP 연결 타임아웃(초) |
| `CHROME_MAX_ATTEMPTS` | `5` | 목표 완료 보고 전까지 같은 작업을 이어서 재시도하는 최대 횟수 |
| `CHROME_MAX_ITERATIONS` | `40` | 재시도 1회당 허용되는 도구 반복 횟수 |
| `CHROME_HITL_TIMEOUT` | `600` | 캡차/2FA/로그인 일시정지 후 텔레그램 답장을 기다리는 시간(초) |
| `CHROME_CDP_PROBE_TIMEOUT` | `3` | 작업 시작 전 CDP 상태 확인 타임아웃(초) |

> 복잡한 사이트에서는 `CHROME_DEVTOOLS_MCP_SLIM=0`을 권장합니다. `take_snapshot`, `click`, `fill`, `wait_for`가 노출되어 selector 추측 없이 동작할 수 있습니다. 스크린샷 도구는 이미지가 모델로 전달되지 않으므로 워커에서 자동으로 제외됩니다.

> 속도를 위해 워커는 `read_page` + `fill_selector`/`click_selector`를 우선 사용하고, `take_snapshot`은 selector가 불안정하거나 a11y uid가 필요할 때만 사용합니다. `take_snapshot`은 접근성 트리를 생성하므로 큰 페이지에서 느릴 수 있습니다.

백그라운드 워커는 **headed** Chrome의 **영구 프로필**에 연결합니다. 컨테이너가 아니라 호스트에서 실행하세요:

```bash
python3 launch_agent_chrome.py
# 영구 프로필: ~/.chrome-agent-profile
# Chrome CDP:  127.0.0.1:9223
# Docker 브리지: 0.0.0.0:9222 -> 127.0.0.1:9223 (socat 필요: brew install socat)

python3 launch_agent_chrome.py --check   # 두 엔드포인트 확인
```

해당 Chrome 창에서 대상 사이트에 한 번 로그인해 두세요. 이후 작업과 재시작 후에도 세션이 유지됩니다. 캡차, 2FA/OTP, 간편인증이 나타나면 에이전트가 일시정지하고 텔레그램으로 도움을 요청합니다. 같은 채팅에 답장하면 이어서 진행합니다.

각 브라우저 작업은 목표 달성 기준으로 동작합니다. 워커가 `finish_chrome_task`를 호출하지 않고 멈추면, 같은 브라우저 세션에서 이전 결과를 컨텍스트로 삼아 최대 `CHROME_MAX_ATTEMPTS`회까지, `CHROME_JOB_TIMEOUT` 범위 안에서 이어서 재시도합니다. 목표 완료가 확인된 뒤에만 성공으로 보고합니다.

### 5.13 세션 / Heartbeat / 자율 작업

| 변수 | 기본값 | 설명 |
|------|--------|------|
| `SESSION_MAX_FILE_MB` | `2` | 세션 파일 최대 크기 |
| `SESSION_MAX_MESSAGES` | `500` | 세션 최대 메시지 수 |
| `SESSION_MAX_TOOL_CALLS` | `500` | 최대 도구 호출 기록 |
| `SESSION_MAX_THINKING_MB` | `1` | thinking 로그 최대 크기 |
| `SESSION_UI_MAX_MESSAGES` | `300` | UI에 표시할 최대 메시지 |
| `HEARTBEAT_CRON_HOURS` | `10-18/2` | Heartbeat 실행 시각(cron) |
| `HEARTBEAT_CRON_MINUTE` | `0` | Heartbeat 실행 분 |
| `HEARTBEAT_STATE_PATH` | `storage/heartbeat_notifications.json` | 알림 중복 방지 상태 파일 |
| `HEARTBEAT_NIMBLE_ENABLED` | `1` | nimble 판단 사용 |
| `HEARTBEAT_NIMBLE_SERVER` | `studio` | nimble 서버 |
| `HEARTBEAT_NIMBLE_HOST` | - | nimble 호스트 직접 지정 |
| `HEARTBEAT_NIMBLE_MODEL` | `nimble` | nimble 모델 |
| `HEARTBEAT_NIMBLE_TIMEOUT` | `5` | nimble 타임아웃 |

#### 에이전트 개선 루프

매일 새벽 지난 24시간의 trace/세션/알림 기록을 분석해 에이전트별 플레이북 규칙을 자동 추가합니다. 코드, 도구 권한, 보안 설정, 핵심 프롬프트는 변경하지 않으며 `storage/agent_improvement/` 아래 파일로만 관리합니다.

| 변수 | 기본값 | 설명 |
|------|--------|------|
| `AGENT_IMPROVEMENT_ENABLED` | `1` | 야간 개선 루프 ON/OFF |
| `AGENT_IMPROVEMENT_MODE` | `auto` | `observe`(분석만), `propose`(제안만), `auto`(플레이북 자동 반영) |
| `AGENT_IMPROVEMENT_CRON_HOUR` | `3` | 야간 실행 시각 |
| `AGENT_IMPROVEMENT_CRON_MINUTE` | `30` | 야간 실행 분 |
| `AGENT_IMPROVEMENT_WINDOW_HOURS` | `24` | 분석 대상 기간(시간) |
| `AGENT_IMPROVEMENT_MIN_EVIDENCE` | `3` | 규칙 반영에 필요한 최소 근거 수 |
| `AGENT_IMPROVEMENT_MAX_RULES_PER_RUN` | `2` | 1회 실행당 최대 신규 규칙 수 |
| `AGENT_IMPROVEMENT_COOLDOWN_DAYS` | `3` | 동일 에이전트 변경 쿨다운(일) |
| `AGENT_IMPROVEMENT_ROLLBACK_DROP` | `0.05` | 성과 하락 시 롤백 기준 |
| `AGENT_IMPROVEMENT_BLOCK_DAYS` | `14` | 롤백된 규칙 재등록 차단 기간(일) |
| `AGENT_IMPROVEMENT_FREEZE_DAYS` | `7` | 반복 변경/롤백 시 동결 기간(일) |
| `AGENT_IMPROVEMENT_LLM_ENABLED` | `1` | LLM 리뷰어로 개선안 보강 |
| `AGENT_IMPROVEMENT_TELEGRAM` | `1` | 야간 리포트 Telegram 전송 |
| `AGENT_IMPROVEMENT_MAX_RUNTIME_SEC` | `1200` | 1회 실행 최대 시간(초). 락 만료 판정에도 사용 |
| `AGENT_IMPROVEMENT_WEEKLY_ENABLED` | `1` | 주간 플레이북 안정화 ON/OFF |
| `AGENT_IMPROVEMENT_WEEKLY_HOUR` | `4` | 주간 안정화 실행 시각 |
| `AGENT_IMPROVEMENT_WEEKLY_MINUTE` | `0` | 주간 안정화 실행 분 |
| `AGENT_IMPROVEMENT_CHURN_WINDOW_DAYS` | `14` | 변경 빈도 계산 기간(일) |
| `AGENT_IMPROVEMENT_CHURN_LIMIT` | `3` | 동결 기준 변경 횟수 |
| `AGENT_PLAYBOOK_MAX_RULES` | `15` | 플레이북 최대 규칙 수 |
| `AGENT_PLAYBOOK_MAX_CHARS` | `2400` | 플레이북 최대 문자 수 |
| `AGENT_PLAYBOOK_RETENTION_DAYS` | `28` | 주간 리포트의 검토 후보 기준(일) |

> 주간 안정화는 일요일 04:00에 실행되며, 플레이북 중복/초과 규칙을 압축하고 최근 14일 내 3회 이상 변경된 에이전트를 7일간 동결합니다. 규칙은 삭제하지 않고 `playbook_archive/`에 백업합니다.

### 5.14 미디어 / 기타

| 변수 | 기본값 | 설명 |
|------|--------|------|
| `COMFY_UI_HOST` | `http://localhost:8188` | ComfyUI 서버 주소 |
| `GEMINI_API_KEY` | - | Gemini API 키. 스윙 분석 등에 사용 |

### 5.15 Docker 전용 변수

| 변수 | 설명 |
|------|------|
| `STUDIO_OLLAMA_URL` | Compose에서 `OLLAMA_HOST_STUDIO`, `LLM_SERVER_STUDIO_HOST`를 덮어쓸 때 사용 |
| `SEARXNG_SECRET` | SearXNG 시크릿. `docker-compose.yml`에서 변경 |
| `BROWSER_CDP_URL` | Compose 기본값은 `http://host.docker.internal:9222` |
| `SPENDING_API_URL` | 음성 파이프라인이 호출할 Brillianture Assistant 음성 API |

### 5.16 에이전트 HTTP API (맥 앱 제어)

`agent_http_api.py`는 에이전트 프로세스 내부에서 실행되며, 맥 앱 제어용 얇은 HTTP/JSON API와 OpenAI 호환 LLM 프록시를 제공합니다.

| 변수 | 기본값 | 설명 |
|------|--------|------|
| `AGENT_API_HOST` | `127.0.0.1` | 바인드 주소. LAN 접근 시 `0.0.0.0` |
| `AGENT_API_PORT` | `8790` | 리슨 포트 |
| `AGENT_API_TOKEN` | - | Bearer 토큰. 설정 시 `/api/health`를 제외한 모든 엔드포인트에 인증 요구 |
| `AGENT_API_ACCESS_LOG` | `0` | `1`로 설정 시 요청 로그 출력 |
| `AGENT_BASE_DIR` | 프로젝트 루트 | storage/env 파일에 사용할 프로젝트 루트 |
| `OPENAI_PROXY_SERVER` | `studio` | `/v1` 업스트림 Ollama 서버 프로파일 |
| `OPENAI_PROXY_MODEL` | - | 요청에 `model`이 없을 때 기본 모델 |
| `OPENAI_PROXY_TIMEOUT` | `600` | 업스트림 타임아웃(초) |

주요 엔드포인트:

| 그룹 | 엔드포인트 |
|------|-----------|
| Health | `GET /api/health` |
| Config | `GET /api/capabilities`, `GET /api/config`, `POST /api/language`, `GET/PUT /api/env[/{key}]`, `PUT /api/config/agents/{name}` |
| Chat | `POST /api/chat`, `GET/DELETE /api/jobs/{id}` |
| Projects | `GET/POST /api/projects`, `GET /api/projects/{id}`, `POST /api/projects/{id}/start`, `POST /api/projects/{id}/stop` |
| Company agents | `GET/POST /api/company-agents`, `PUT/DELETE /api/company-agents/{key}` |
| Sessions | `GET /api/sessions`, `GET /api/sessions/{id}` |
| OpenAI proxy | `GET /v1/models`, `GET /v1/models/{id}`, `POST /v1/chat/completions`, `POST /v1/completions`, `POST /v1/embeddings` (`stream=true` 시 SSE) |

> 기본값은 loopback 전용입니다. LAN 접근 시 `AGENT_API_HOST=0.0.0.0`과 `AGENT_API_TOKEN`을 함께 설정하세요. API가 `.env`를 읽고 쓸 수 있으므로 토큰 없이 외부에 노출하지 마세요.

---

## 6. Telegram 명령어

모든 명령은 `ALLOWED_USERS`에 포함된 사용자만 사용할 수 있습니다.

| 명령 | 설명 |
|------|------|
| `/start` | 봇 시작 |
| `/model [모델명]` | 현재 세션에서 사용할 모델 변경 |
| `/reasoning` | 추론 모드 토글 |
| `/heartbeat` | Heartbeat 기능 ON/OFF |
| `/business` | Company(Business) 모드 ON/OFF |
| `/business_goal <목표>` | 비즈니스 목표 설정 |
| `/business_status` | 에이전트 작업 현황 조회 |
| `/book [목표]` | Book 모드 시작/중지 |
| `/code` | 코드 개발 작업 실행 |
| `/opencode [--model provider/model] "작업"` | SSH를 통해 호스트에서 opencode 실행 (모델 생략 시 `OPENCODE_MODEL`) |
| `/opencode_log [줄 수]` | opencode 로그 확인 |
| `/create_video <주제>` | ComfyUI로 영상 생성 |
| `/create_image <프롬프트>` | ComfyUI로 이미지 생성 |
| `/refresh_index` | HTML index 페이지 갱신 |
| `/user_log <내용>` | 사용자 로그 기록 |
| `/user_assist` | 스마트 어시스턴트 실행 |

일반 텍스트, 사진, 비디오 메시지는 통합 에이전트(`handle_unified_message`)로 전달됩니다. 사진은 이미지 분석, 비디오는 골프 스윙 분석 등에 사용됩니다.

---

## 7. WhatsApp 음성 통화 설정

WhatsApp 연동은 선택 사항입니다. 비공식 라이브러리(whatsmeow)를 사용하므로 계정 제재 위험이 있으며, 개인 테스트 용도로만 사용하세요.

### 구성

```text
전화 발신자
   ⇄ WhatsApp
   ⇄ Go bridge (whatsmeow/meowcaller)
   ⇄ WebSocket
   ⇄ Python pipeline (VAD → STT → LLM/Agent → TTS)
   ⇄ Brillianture Assistant voice API
```

### 7.1 Go 브리지 설정

Docker에서는 `whatsapp-live-ai/go-bridge/config.docker.yaml`을 사용합니다.
전화번호 화이트리스트와 기본 발신 번호는 프로젝트 루트 `.env`에서 설정합니다.

```dotenv
# 쉼표로 구분. 비우면 모든 통화 허용
WHATSAPP_WHITELIST=+821012345678
WHATSAPP_WHITELIST_LIDS=33999732887554
WHATSAPP_OUTBOUND_NUMBER=+821012345678
```

이 환경 변수들은 시작 시 YAML 값을 덮어씁니다. 로컬 실행 시에는 브리지를
띄우기 전에 export 하세요 (예: `set -a; source .env; set +a`).

| 항목 | 설명 |
|------|------|
| `WHATSAPP_WHITELIST` | 자동 응답을 허용할 전화번호 (쉼표 구분). 비우면 모든 통화 허용 |
| `WHATSAPP_WHITELIST_LIDS` | 전화번호 매핑이 없을 때 사용할 LID 목록 (쉼표 구분) |
| `WHATSAPP_OUTBOUND_NUMBER` | `/call` 요청에 대상이 없을 때 사용할 번호 |
| `auto_answer` | 화이트리스트 통화 자동 응답 |
| `reject_unknown` | 화이트리스트 외 통화 거절 |
| `python.ws_url` | Python 파이프라인 WebSocket 주소 |
| `control.listen` | 발신 전화 제어 API 주소 |
| `outbound.number` | `/call` 요청에 대상이 없을 때 사용할 번호 |

### 7.2 Python 파이프라인 설정

`whatsapp-live-ai/python-pipeline/config.yaml`:

| 항목 | 설명 |
|------|------|
| `server.host` / `port` | WebSocket 서버 주소/포트 |
| `vad.*` | 발화 감지 민감도, 종료 침묵, barge-in |
| `stt.model` | `tiny`, `base`, `small`, `medium`, `large-v3` |
| `stt.language` | `auto`, `ko`, `en` |
| `tts.provider` | `piper` 또는 `edge` |
| `tts.fallback_to_edge` | Piper 실패 시 EdgeTTS 사용 |
| `llm.mode` | `spending`, `openai`, `ollama`, `custom` |
| `llm.url` | Spending 모드에서는 `http://chat-agent:5000/voice` |
| `session.save_transcript` | 통화 전사 저장 여부. 개인정보 주의 |
| `hangup_phrases` | 이 문구가 포함되면 통화 종료 |

### 7.3 최초 실행과 QR 페어링

```bash
docker compose up -d --build voice-pipeline whatsapp-bridge
docker compose logs -f whatsapp-bridge
```

로그에 표시되는 QR 코드를 휴대폰 WhatsApp → **연결된 기기**에서 스캔합니다. 세션은 `whatsapp-live-ai/go-bridge/data/wa-voip.db`에 저장됩니다.

### 7.4 통화 흐름

1. 수신 통화 → 화이트리스트 확인 → 자동 응답
2. Go 브리지가 16kHz mono PCM을 WebSocket으로 전송
3. Python: VAD → STT → Brillianture Assistant 음성 API → TTS
4. 사용자가 말을 시작하면 barge-in 설정에 따라 재생 중단

### 7.5 앱 음성 호출 (AgentChat, APNs 경유)

WhatsApp은 비공식 라이브러리를 써서 언제든 거부될 수 있다(10절 `Client outdated (405)` 참고). 서버 발신 음성 통화는 AgentChat 아이폰 앱이 우선 경로다. 서버가 Apple Push Notification을 보내면 앱이 해당 세션의 보이스 모드를 열고, 대화는 기존 `POST /voice` NDJSON 흐름(`voice_api.py`)으로 이어진다. STT/TTS는 폰에서 그대로 하고, 별도 통화 화면은 만들지 않는다.

```text
트리거(예: 아침 브리프)
   → POST /api/voice/call (8790)
   → APNs 푸시 (apns_push.py)
   → AgentChat 앱 → 보이스 모드 → POST /voice
```

설정:

1. Apple Developer 포털에서 APNs 키(.p8)를 만들고 Key ID와 Team ID를 확인한다. .p8 파일은 한 번만 다운로드할 수 있으니 잘 보관한다.
2. `storage/apns/AuthKey_<KEYID>.p8`에 둔다 (`storage/`는 gitignore 대상이고 컨테이너에 bind-mount된다).
3. `.env`에 아래를 넣고 에이전트를 재빌드한다 (`docker compose up -d --build chat-agent`):

```dotenv
APNS_KEY_ID=<KEYID>
APNS_TEAM_ID=<TEAMID>
APNS_KEY_FILE=storage/apns/AuthKey_<KEYID>.p8
APNS_BUNDLE_ID=com.brillianture.agentchat
APNS_ENV=sandbox      # 직접 설치한 개발 빌드는 sandbox, TestFlight/App Store는 production
APNS_PUSH_TYPE=alert  # alert(기본) 또는 voip (앱에 PushKit + CallKit이 있을 때만)
```

4. 앱이 device token을 `POST /api/push/register`로 한 번 등록한다 (`AGENT_API_TOKEN`이 설정돼 있으면 Bearer 필요). 토큰은 `storage/push_tokens.json`에 저장되고, Apple이 410 Gone을 돌려준 토큰은 자동으로 지워진다.

확인:

```bash
curl -s -X POST http://<LAN-IP>:8790/api/voice/call \
  -H "Authorization: Bearer $AGENT_API_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"text": "안녕, 오늘 일정 알려줄게", "lang": "ko"}'
# → {"status": "ok", "pushed": 1, ...} 이면 성공, 폰에 배너가 와야 한다.
# pushed 0이면 등록된 토큰이 아직 없다는 뜻, 503이면 APNs 미설정이다.
```

폴링 폴백 (개발자 등록 없이도 됨): `POST /api/voice/call`은 APNs 시도 전에 대기 중인 전화 기록(`storage/voice_calls_pending.json`, 유효 60분, 세션별로 따로 보관해서 한 사람의 브리프가 다른 사람의 기록을 덮지 않는다)도 남긴다. 앱이 백그라운드 새로고침으로 `GET /api/voice/pending`(자기 전화만 보려면 `?session_id=user_assistant_<id>`)을 확인하고, 대기 중인 전화가 있으면 로컬 알림을 띄운 뒤 보이스 모드를 열면 `POST /api/voice/pending/ack`로 기록을 지운다. 깨우는 시간은 iOS가 정해서 정시 보장은 안 된다. 놓친 전화를 뒤늦게라도 잡아주는 그물이다.

아침 브리프: `chat_user_assistant.py`의 `announce_daily_update_by_call`(`process_user_assistant`에서 호출)이 압축한 브리프를 전화로 읽어준다. `VOICE_DAILY_CALL_VIA_APP=1`이면 WhatsApp 대신 앱으로 걸고, 기본값 0은 앱의 푸시+폴링 업데이트를 확인할 때까지 WhatsApp을 유지한다. 앱 세션은 `user_assistant_<텔레그램 user_id>`다.

제한: 푸시는 어디서든 앱을 깨우지만, 그 뒤의 보이스 세션은 아이폰이 서버와 같은 LAN에 있을 때만 된다(집 와이파이). VPN이나 공개 엔드포인트 없이는 외출 중에는 안 된다.

---

## 8. 데이터 저장 위치와 백업

| 경로 | 내용 |
|------|------|
| `storage/` | 위키, 프로젝트, 도서, 벡터 DB, Heartbeat 상태 |
| `storage/common/wiki/` | 공용 위키 Markdown |
| `storage/projects/` | Company 프로젝트 작업물 |
| `storage/books/` | Book 모드 산출물 |
| `sessions/` | 세션별 `conversation.jsonl`, `thinking.md`, `tool_calls.jsonl`, `metadata.json` |
| `Business/Execution_Dashboard/` | 정적 HTML 대시보드 |
| `MEMORY.md`, `TOPICS.md` | 루트 메모리/주제 파일 |
| `kis_token.json`, `kis_token_real.json` | KIS 액세스 토큰 |
| `whatsapp-live-ai/go-bridge/data/` | WhatsApp 세션 SQLite |
| `whatsapp-live-ai/python-pipeline/logs/` | 통화 전사/로그 |
| `whatsapp-live-ai/python-pipeline/voices/` | Piper 음성 모델 |
| Docker volumes | `mysql_data`, `redis_data`, `memgraph_data`, `memgraph_logs`, `qdrant_data`, `chroma_data`, `hf_cache` |

백업 예시:

```bash
# 중요 데이터 백업
tar -czf brillianture-assistant-backup.tar.gz \
  .env \
  storage \
  sessions \
  MEMORY.md \
  TOPICS.md \
  Business \
  mysql \
  whatsapp-live-ai/go-bridge/data
```

> `.env`, 토큰 파일, WhatsApp 세션 DB에는 민감 정보가 포함됩니다. 백업 파일도 안전하게 보관하세요.

---

## 9. 보안 체크리스트 (공개 전 필수)

이 프로젝트는 로컬 LLM과 개인 계정을 적극적으로 사용합니다. 공개 저장소로 올리기 전에 아래 항목을 반드시 확인하세요.

### 9.1 절대 커밋하면 안 되는 파일

- `.env`
- `client_secret.json`
- `kis_token.json`, `kis_token_real.json`
- `whatsapp-live-ai/go-bridge/data/` (WhatsApp 세션)
- `whatsapp-live-ai/python-pipeline/logs/` (통화 전사)
- `sessions/`, `storage/`
- 개인 메모리(`MEMORY.md`, `TOPICS.md`)에 개인정보가 있다면
- 백업 파일(`*.tar.gz`)

`.gitignore`에 추가:

```gitignore
.env
.env.*
client_secret*.json
kis_token*.json
storage/
sessions/
whatsapp-live-ai/go-bridge/data/
whatsapp-live-ai/python-pipeline/logs/
whatsapp-live-ai/python-pipeline/voices/
*.tar.gz
```

### 9.2 기본 비밀번호 변경

- `mysql/init.sql`의 예시 계정/비밀번호를 변경하세요.
- `docker-compose.yml`의 `SEARXNG_SECRET`을 변경하세요.
- `.env`의 `MYSQL_ROOT_PASSWORD`, `REDIS_PASSWORD`를 강력한 값으로 설정하세요.
- `admin` 계정의 예시 비밀번호 해시도 교체하세요.

### 9.3 접근 제어

- `ALLOWED_USERS`를 최소 인원으로 제한하세요.
- 음성 API(`5001`), Streamlit(`8501`), 에이전트 HTTP API(`8790`)를 인터넷에 직접 노출하지 마세요.
- 외부 공개가 필요하면 리버스 프록시 + TLS + 인증을 추가하세요.
- `safe_bash`, `write_file`, `order_domestic_stock_cash` 등은 강력한 도구입니다. 신뢰할 수 없는 사용자에게 권한을 주지 마세요.
- Docker 컨테이너를 root가 아닌 사용자로 실행하고, 호스트 파일 마운트 범위를 최소화하세요.

### 9.4 외부 서비스

- KIS 실전 키는 실제 주문 권한이 있습니다. 모의투자로 먼저 검증하세요.
- WhatsApp 연동은 비공식 라이브러리이며 계정 제재 위험이 있습니다.
- Google/Notion/Naver/Kakao 토큰은 최소 권한으로 발급하세요.
- 통화 전사와 세션 로그에는 개인정보가 포함될 수 있습니다. 보관 기간과 접근 권한을 정하세요.

### 9.5 라이선스

이 프로젝트는 [MIT 라이선스](LICENSE)로 배포됩니다. 전체 내용은 `LICENSE` 파일을 참고하세요.

---

## 10. 문제 해결

### Ollama 연결 실패

증상: `Connection refused`, `model not found`, `timed out`

확인:

```bash
# 호스트에서
ollama list
curl http://localhost:11434/api/tags

# Docker 컨테이너 안에서
docker compose exec chat-agent curl http://host.docker.internal:11434/api/tags
```

해결:

- `OLLAMA_HOST`가 Docker에서 접근 가능한 주소인지 확인
- 다른 Mac의 Ollama를 쓸 때 `169.254.x.x` 링크 로컬 주소 대신 LAN IP 사용
- `LLM_SERVER_STUDIO_HOST` 또는 `STUDIO_OLLAMA_URL` 설정 확인
- 모델명이 실제 태그와 정확히 일치하는지 확인 (`ollama list`)

### `host.docker.internal`이 해석되지 않음

- Docker Desktop(macOS/Windows)에서는 기본 제공됩니다.
- Linux에서는 `docker-compose.yml`의 `extra_hosts` 설정을 확인하세요.
- 그래도 안 되면 호스트의 LAN IP를 직접 사용하세요.

### MySQL 접속 실패

증상: `Access denied`, `Unknown database`

확인:

```bash
docker compose logs mysql
docker compose exec mysql mysql -uroot -p
```

해결:

- `MYSQL_ROOT_PASSWORD`가 비어 있지 않은지 확인
- `MYSQL_DATABASE`가 `spending_manager`인지 확인
- 기존 볼륨에 이전 비밀번호가 남아 있을 수 있음 → 백업 후 `docker compose down -v`
- `mysql/init.sql`의 하드코딩된 계정과 환경 변수가 충돌하지 않는지 확인

### MySQL 초기화가 반영되지 않을 때

증상: init.sql을 수정했는데도 테이블이나 계정이 바뀌지 않거나, MySQL 접속이 거부된다.
원인: MySQL 볼륨이 한 번 생성된 뒤에는 init.sql이 다시 실행되지 않는다. db.py는 app_user가 아니라 root 계정으로 접속한다.
해결: docker compose down -v로 볼륨까지 지우고 다시 올린다. 단, 기존 데이터가 전부 삭제되니 백업부터 확인한다. .env의 MYSQL_ROOT_PASSWORD가 설정돼 있는지, docker-compose.yml의 MySQL 환경에 MYSQL_ROOT_HOST=%가 있는지도 확인한다.

### MySQL 접속 거부(Access denied)가 날 때

- .env의 MYSQL_ROOT_PASSWORD와 실제 MySQL root 비밀번호가 같은지 확인한다. MYSQL_USER/MYSQL_PASSWORD는 컨테이너 초기화용 계정이라, 앱 접속 비밀번호가 아니다.

### .env API가 외부에 노출되지 않게

- AGENT_API_TOKEN을 비워두면 GET/PUT /api/env는 401로 거부된다. .env를 API로 읽고 쓰려면 토큰을 설정해야 하고, 8790번 포트를 외부에 노출하지 않는다.

### Redis 인증 오류

증상: `NOAUTH`, `WRONGPASS`

- `REDIS_PASSWORD`를 설정했는지 확인
- `REDIS_URL`이 `redis://:<PASSWORD>@redis:6379/0` 형식인지 확인
- 로컬 실행 시 `redis://localhost:6379/0` 또는 인증 포함 URL 사용

### Google 인증 오류

증상: `invalid_grant`, `client_secret.json not found`

- `client_secret.json`이 프로젝트 루트에 있는지 확인
- `GOOGLE_TOKEN_JSON`이 유효한 JSON인지 확인
- refresh token이 만료/폐기되면 토큰을 비우고 재인증
- Docker에서는 호스트에서 토큰을 발급해 `.env`에 넣는 방식 권장

### `.env` 수정이 컨테이너에 반영되지 않음

- Docker Compose는 컨테이너 생성 시 환경 변수를 주입합니다. `.env`를 바꾼 뒤에는 재생성하세요.

```bash
docker compose up -d --force-recreate chat-agent
```

- Streamlit 설정 화면에서 바꾸는 값은 바인드 마운트된 `.env`에 직접 반영됩니다.

### 포트 충돌

| 포트 | 서비스 |
|------|--------|
| 3306 | MySQL |
| 6379 | Redis (기본적으로 호스트 미노출) |
| 7687 | Memgraph |
| 8888 | SearXNG |
| 8501 | Streamlit |
| 8000 | HTML 서버 |
| 5001 | Voice API (호스트) |
| 3000 | Memgraph Lab |

사용 중인 포트를 바꾸려면 `docker-compose.yml`의 `ports`를 수정하세요.

### SearXNG 검색이 실패함

- `WEB_SEARCH_HOST`가 Docker 내부에서는 `http://searxng:8080/search`인지 확인
- 로컬에서는 `http://localhost:8888/search`인지 확인
- `searxng/settings.yml`의 `formats`에 `json`이 포함되어 있는지 확인
- `server.limiter: false`인지 확인
- `docker compose logs searxng` 확인

### WhatsApp 통화가 응답하지 않음

- `whitelist`에 발신 번호가 올바른 형식(`+82...`)으로 있는지 확인
- QR 페어링이 완료되었는지 확인
- `docker compose logs -f whatsapp-bridge voice-pipeline`
- `python.ws_url`이 컨테이너 이름(`ws://voice-pipeline:8765/audio`)인지 확인
- Python 파이프라인의 `llm.mode`가 `spending`이고 `url`이 `http://chat-agent:5000/voice`인지 확인

### WhatsApp 브리지가 `Client outdated (405)`로 실패

증상: 브리지 로그에 `Client outdated (405) connect failure (client version: 2.3000.xxxxxxxxxx)`가 뜨고, `whatsapp disconnected` 후 60초 만에 `not connected`로 종료됩니다.

원인: WhatsApp이 `go.mod`에 고정된 hypermeow 라이브러리에 박힌 WhatsApp Web 클라이언트 버전을 거부한 것입니다. WhatsApp은 최소 허용 버전을 몇 주마다 올리기 때문에, 고정된 버전은 결국 낡습니다.

해결: 라이브러리를 업데이트하고 다시 빌드합니다. `@latest`가 아니라 `@main`으로 받아야 합니다 — hypermeow의 버전 태그는 전부 철회된 상태입니다.

```bash
cd whatsapp-live-ai/go-bridge
docker run --rm -v "$PWD:/src" -w /src golang:1.26-alpine sh -c "go get github.com/polymorfa/hypermeow@main github.com/purpshell/meowcaller@main && go mod tidy"
cd ../..
docker compose up -d --build whatsapp-bridge
docker compose logs -f whatsapp-bridge
```

QR을 다시 찍을 필요는 없습니다. 세션은 `/data` 볼륨에 있어 리빌드 후에도 유지됩니다.

재발 방지: 2026년 12월부터 브리지는 시작할 때마다 `web.whatsapp.com`에서 현재 WhatsApp Web 버전을 가져와 적용합니다 (`whatsapp.go`: `GetLatestVersion` + `SetWAVersion`, 실패 시 내장 버전으로 폴백). 따라서 고정된 버전이 낡아도 405가 나지 않습니다. 다만 WhatsApp이 프로토콜 자체를 바꾸면 라이브러리 업데이트가 여전히 필요합니다.

### 빌드가 너무 느리거나 메모리 부족

- Docker Desktop 메모리를 8GB 이상으로 설정
- 첫 빌드에서 `sentence-transformers` 모델을 내려받기 때문에 시간이 걸릴 수 있습니다
- Apple Silicon에서는 ARM64 이미지 사용 여부 확인

### `client_secret.json`이 Git에 포함됨

```bash
git rm --cached client_secret.json
```

그리고 Google Cloud Console에서 해당 OAuth 클라이언트를 삭제/재발급하세요. 이미 공개된 비밀은 Git 이력에서 제거해도 안전하지 않습니다.

---

## 11. 개발과 테스트

### Python 문법 확인

```bash
python -m compileall -q .
```

### WhatsApp 파이프라인 테스트

```bash
cd whatsapp-live-ai/python-pipeline
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -t . -v
```

### Go 브리지 검사

```bash
cd whatsapp-live-ai/go-bridge
go vet ./...
go build -o bridge .
```

### 주요 개발 포인트

- 도구 추가: `chat_agent_tools.py`에 함수 구현 → `chat_tool_map.py`의 `TOOL_MAP`에 등록 → 필요 시 `shared_env.py`의 도구 스키마 추가
- 에이전트 추가: `llm_agent_config.py`의 `DEFAULT_AGENT_CONFIGS`에 프로필 추가
- Telegram 명령 추가: `chat_telegram_handlers.py`에 핸들러 작성 → `chat_bot_service.py`에 `CommandHandler` 등록
- 스키마 변경: `mysql/init.sql` 수정 후 새 볼륨으로 초기화
- 도구 안전성: `tool_validator.py`의 카테고리/검증 규칙 확인

---

## 12. 라이선스와 기여

### 라이선스

이 프로젝트는 [MIT 라이선스](LICENSE)로 배포됩니다. 전체 내용은 `LICENSE` 파일을 참고하세요.

### 기여

1. 이슈에서 변경 사항을 논의합니다.
2. 개인 키/토큰/전화번호/계정 정보가 포함되지 않았는지 확인합니다.
3. 변경 범위를 작게 유지하고, 관련 문서를 함께 갱신합니다.
4. 테스트 또는 재현 방법을 PR에 포함합니다.

### 공개 전 최종 체크리스트

- [ ] `.env`가 커밋되지 않았는가?
- [ ] `client_secret.json`, `kis_token*.json`이 제거되었는가?
- [ ] WhatsApp 세션 DB와 통화 로그가 제외되었는가?
- [ ] `mysql/init.sql`의 예시 비밀번호를 변경했는가?
- [ ] `SEARXNG_SECRET`을 변경했는가?
- [ ] `ALLOWED_USERS`와 전화번호 화이트리스트를 실제 값으로 제한했는가?
- [ ] README의 예시 값이 실제 비밀 값이 아닌가?
- [ ] `LICENSE` 파일을 추가했는가?
- [ ] 노출된 키를 모두 재발급했는가?

---

## 13. 오픈소스 의존성

이 프로젝트는 여러 오픈소스 컴포넌트 위에 구축되었습니다. 주요 항목:

| 컴포넌트 | 역할 | 라이선스 | 출처 |
|----------|------|----------|------|
| Ollama | 로컬 LLM 런타임 | MIT | https://github.com/ollama/ollama |
| MySQL | 관계형 DB | GPL-2.0 | https://www.mysql.com/ |
| Redis | 인메모리 저장소/락 | BSD-3-Clause | https://redis.io/ |
| Memgraph | 지식 그래프 | BSL 1.1 | https://memgraph.com/ |
| Qdrant | 벡터 저장소 | Apache-2.0 | https://qdrant.tech/ |
| SearXNG | 메타 검색 엔진 | AGPL-3.0 | https://github.com/searxng/searxng |
| Streamlit | 웹 UI | Apache-2.0 | https://streamlit.io/ |
| ComfyUI | 이미지/영상 생성 | GPL-3.0 | https://github.com/comfyanonymous/ComfyUI |
| whatsmeow | WhatsApp 브리지(Go) | MPL-2.0 | https://github.com/tulir/whatsmeow |
| Faster-Whisper | 음성-텍스트 변환 | MIT | https://github.com/SYSTRAN/faster-whisper |
| Piper | 텍스트-음성 변환 | MIT | https://github.com/rhasspy/piper |
| Chrome DevTools Protocol | 브라우저 자동화 | BSD-3-Clause | https://chromedevtools.github.io/devtools-protocol/ |

전체 Python 의존성 목록은 `requirements.txt`에 있습니다. WhatsApp 브리지의 Go 모듈 의존성은 `whatsapp-live-ai/go-bridge/go.mod`에 있습니다. 각 의존성은 자체 라이선스를 따르므로 재배포 전에 확인하세요.

---

## 14. 맥 앱 (Brillianture Assistant)

저장소에는 네이티브 macOS 클라이언트 `mac_app/Brillianture Assistant-1.0.0.dmg`가 포함되어 있습니다. 에이전트 HTTP API(포트 8790)와 통신하며, 맥 데스크톱에서 에이전트를 제어할 수 있습니다.

### 설치

1. `mac_app/Brillianture Assistant-1.0.0.dmg`를 엽니다.
2. **Brillianture Assistant**를 `Applications`로 드래그합니다.
3. `Applications`에서 실행합니다. macOS가 차단하면 **시스템 설정 → 개인 정보 보호 및 보안**에서 허용합니다.
4. 앱 설정에서 다음을 입력합니다:
   - 서버 URL: `http://<host>:8790` (예: `http://localhost:8790` 또는 맥의 LAN IP)
   - 토큰: `AGENT_API_TOKEN` 값 (설정한 경우)

### 요구 사항

- 에이전트 HTTP API가 실행 중이어야 합니다 (`agent_http_api.py`, 포트 8790). Docker에서는 호스트 포트 8790으로 노출됩니다.
- 다른 맥에서 접근하려면 `.env`에 `AGENT_API_HOST=0.0.0.0`과 비어 있지 않은 `AGENT_API_TOKEN`을 설정한 뒤 컨테이너를 재시작하세요. 토큰 없이 API를 외부에 노출하지 마세요.