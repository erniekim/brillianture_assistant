# Brillianture Assistant

[![GitHub stars](https://img.shields.io/github/stars/erniekim/brillianture_assistant?style=social)](https://github.com/erniekim/brillianture_assistant)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/erniekim/brillianture_assistant/blob/main/LICENSE)
![Self-hosted](https://img.shields.io/badge/self--hosted-local%20LLM-blue)

> **Your whole day, in one conversation.**
>
> One Telegram message plans your day. Give it one goal, and a small team of agents builds the report.
> Your data never leaves your home — local LLM, self-hosted on your own machine.
>
> If you self-host, star it — it helps others find it.

## Watch it in action

| | | |
|---|---|---|
| [![User Assist — one message plans your day](https://i.ytimg.com/vi/slhTA_0InFQ/hqdefault.jpg)](https://www.youtube.com/shorts/slhTA_0InFQ) | [![Company Mode — one goal, a team of agents](https://i.ytimg.com/vi/jM7qYpU6F_Q/hqdefault.jpg)](https://www.youtube.com/shorts/jM7qYpU6F_Q) | [![WhatsApp morning call — just answer](https://i.ytimg.com/vi/LL-fMQ5SpEA/hqdefault.jpg)](https://www.youtube.com/shorts/LL-fMQ5SpEA) |
| **/user_assist** — 10 seconds | **Company Mode** — 10 seconds | **WhatsApp call** — 10 seconds |

Full walkthrough (3:40): [Brillianture Assistant — Your Whole Day, in One Conversation](https://www.youtube.com/watch?v=VnAogNIwYh4)

## Run it in 3 steps

1. Clone it: `git clone https://github.com/erniekim/brillianture_assistant.git && cd brillianture_assistant`
2. `./first_run.sh` — creates `.env` from `.env.example`, then stops so you can fill in your values (Telegram token, Ollama host, DB passwords).
3. Edit `.env`, then run `./first_run.sh` again — Docker brings up MySQL, Redis, Memgraph, SearXNG, and the agent.

On a Mac? [Download Brillianture Assistant-1.0.0.dmg](https://github.com/erniekim/brillianture_assistant/raw/main/mac_app/Brillianture%20Assistant-1.0.0.dmg) (2.63 MB) — open it and drag the app to /Applications. Full Mac app setup is in [§14 below](#14-mac-app-brillianture-assistant).

Full setup, every environment variable, and troubleshooting are below — start with [Quick Start](#3-quick-start-docker-recommended).

This document is written for **people installing the project for the first time** and for **people who need to configure each environment variable themselves**. All example values are placeholders, so replace them with your own.

**English** | [한국어](README.ko.md)

---

## Table of Contents

1. [Key Features](#1-key-features)
2. [Architecture](#2-architecture)
3. [Quick Start (Docker recommended)](#3-quick-start-docker-recommended)
4. [Running Locally](#4-running-locally)
5. [Environment Variables in Detail](#5-environment-variables-in-detail)
6. [Telegram Commands](#6-telegram-commands)
7. [WhatsApp Voice Call Setup](#7-whatsapp-voice-call-setup)
8. [Data Locations and Backup](#8-data-locations-and-backup)
9. [Security Checklist (required before publishing)](#9-security-checklist-required-before-publishing)
10. [Troubleshooting](#10-troubleshooting)
11. [Development and Testing](#11-development-and-testing)
12. [License and Contributing](#12-license-and-contributing)
13. [Open Source Dependencies](#13-open-source-dependencies)
14. [Mac App (Brillianture Assistant)](#14-mac-app-brillianture-assistant)

---

## 1. Key Features

| Area | Description |
|------|-------------|
| Conversational agent | Give commands in natural language from Telegram, the Streamlit web UI, or voice calls |
| Multi-LLM/agent | Assign servers and models per agent: chat, planner, coding, stocks, wiki, books, video, and more |
| Household budget | Store, query, edit, and delete expenses and income |
| Inventory management | Register ingredients, stock in/out, low-stock and expiration queries |
| Schedule | Read, add, and edit iCloud CalDAV calendars |
| Mail | Gmail search/send, Naver Mail retrieval, SMTP sending |
| Stocks | Quotes, charts, news, financial statements, and Korea Investment & Securities (KIS) paper/live orders |
| Search | Self-hosted SearXNG-based web search and page reading |
| Wiki/knowledge | Markdown wiki, MySQL indexing, Qdrant vector search, Memgraph knowledge graph |
| Autonomous agents | Schedule-based autonomous work such as Heartbeat, Company, Book, and Stock |
| Voice calls | WhatsApp call → STT → LLM/agent → TTS pipeline |
| Media generation | Image/video generation via ComfyUI |
| Browser automation | Browser control based on the Chrome DevTools Protocol (CDP) |
| Agent control API | HTTP/JSON control API and OpenAI-compatible LLM proxy for Mac apps (`agent_http_api.py`) |
| Multilingual | Korean/English UI and responses (`LANGUAGE`) |

### Core Flow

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
 (LLM)    (DB, web,     (git, etc.)
           stock, ...)
                |
                v
      MySQL / Qdrant / Memgraph / SearXNG
```

---

## 2. Architecture

### Main Components

| Component | Role | Default port |
|-----------|------|--------------|
| `chat_agent.py` | Main entry point. Starts the Telegram bot, Streamlit, and the HTML server | - |
| `chat_agent_runners.py` | LLM orchestration, ReAct/LOOPS execution | - |
| `chat_agent_tools.py` | Agent tool implementations | - |
| `shared_env.py` | Environment variables, tool schemas, sessions/memory, scheduler | - |
| `llm_agent_config.py` | Per-agent LLM server/model/host configuration | - |
| `web_ui.py` | Streamlit web UI | 8501 |
| `html_server.py` | Static HTML dashboard server | 8000 |
| `voice_api.py` | HTTP/NDJSON bridge for voice calls | 5000 (host 5001) |
| `agent_http_api.py` | Mac app control HTTP/JSON API + OpenAI-compatible LLM proxy | 8790 |
| `whatsapp-live-ai/` | WhatsApp call bridge (Go) + voice pipeline (Python) | internal 8765, 8770 |
| MySQL | Stores budget, inventory, wiki, and schedules | 3306 |
| Redis | LLM locks across processes/containers | internal 6379 |
| Memgraph | Wiki knowledge graph | 7687 |
| Qdrant | Local vector store (`storage/qdrant`) | file-based |
| SearXNG | Meta search engine | 8888 |

### Key Files

```text
.
├── chat_agent.py                 # Main entry point
├── chat_agent_runners.py        # Agent execution engine
├── chat_agent_tools.py          # Tool implementations
├── chat_tool_map.py             # Tool name -> function mapping
├── chat_telegram_handlers.py    # Telegram command/message handling
├── chat_bot_service.py          # Telegram app lifecycle, scheduler
├── agent_playbook.py            # File-based per-agent learned playbooks
├── agent_improvement_loop.py    # Nightly self-improvement/rollback/weekly loop
├── chat_tasks.py                # Scheduled/autonomous tasks
├── chat_stock_tasks.py          # Stock autonomous tasks
├── chat_user_assistant.py       # User assistant
├── shared_env.py                # Environment variables/tools/memory
├── llm_agent_config.py          # Per-agent LLM configuration
├── web_ui.py                    # Streamlit UI
├── html_server.py               # Static HTML server
├── voice_api.py                 # Voice API
├── agent_http_api.py            # Agent control HTTP API (port 8790)
├── docker-compose.yml
├── Dockerfile
├── mysql/init.sql               # MySQL initial schema
├── searxng/settings.yml         # SearXNG configuration
├── mcp_config.json              # MCP server configuration
├── requirements.txt
├── whatsapp-live-ai/            # WhatsApp call integration
├── stock_information/           # KIS/Yahoo Finance
├── location_information/        # Places/weather
├── ingredient_manager/          # Inventory management
├── agents/                      # Agent persona Markdown
└── skills/                      # Agent skills
```

---

## 3. Quick Start (Docker recommended)

With Docker you can bring up MySQL, Redis, Memgraph, and SearXNG all at once.

### 3.0 First-run script (recommended)

A bootstrap script `first_run.sh` automates `.env` creation, directory/file setup, Python dependency installation, infrastructure startup, and app launch.

```bash
# 1) Make sure Docker is running, then:
./first_run.sh
```

On the first run it creates `.env` from `.env.example` and exits so you can fill in required values (Telegram token, allowed users, Ollama host, DB passwords, ...). After editing `.env`, run it again:

```bash
./first_run.sh
```

What it does:
1. Creates `.env` from `.env.example` if missing (then stops for you to edit).
2. Creates required directories (`storage/common/wiki`, `Business/Execution_Dashboard`, `whatsapp-live-ai/python-pipeline/voices`, `.../logs`) and marker files (`TOPICS.md`, `MEMORY.md`).
3. Builds and starts the core Docker services (`memgraph`, `searxng`, `mysql`, `redis`, `chat-agent`).
4. Waits for MySQL and the app to become ready, then prints access URLs.

To run all services (including WhatsApp voice calls) afterwards:

```bash
docker compose up -d --build
```

### 3.1 Prerequisites

- Docker Desktop (Apple Silicon recommended)
- At least 8GB of Docker memory recommended
- [Ollama](https://ollama.com/) must be running on the host (macOS)
- The LLM models you plan to use must be downloaded in advance
- This project is configured for running Ollama on a **Mac Studio M4 Max 48GB**
- (Optional) Chrome/Chromium + remote debugging: for browser automation
- (Optional) ComfyUI: for image/video generation
- (Optional) Go 1.25+, ffmpeg: for running WhatsApp voice calls locally

Example Ollama startup (for Mac Studio M4 Max 48GB):

```bash
# OLLAMA_HOST=0.0.0.0       : Bind to all interfaces so Docker/other Macs can connect
# OLLAMA_CONTEXT_LENGTH=232144: Context length. Lower to 32768-65536 if memory is insufficient
# OLLAMA_FLASH_ATTENTION=1   : Enable Flash Attention (saves memory/improves speed)
OLLAMA_HOST=0.0.0.0 OLLAMA_CONTEXT_LENGTH=232144 OLLAMA_FLASH_ATTENTION=1 ollama serve
```

Verify in another terminal:

```bash
ollama list
curl http://localhost:11434/api/tags
```

> `OLLAMA_CONTEXT_LENGTH=232144` is a very large context. Even on a Mac Studio M4 Max 48GB, memory may run out depending on model size and concurrent requests, so lower it to `32768` or `65536` if you hit OOM (out of memory).
>
> This setup assumes Ollama runs on a **single Mac Studio**. Do not run Ollama on the Docker host, and do not use the `llm-gateway-mini` service. Set `OLLAMA_HOST` / `OLLAMA_HOST_STUDIO` / `LLM_SERVER_STUDIO_HOST` (or `STUDIO_OLLAMA_URL`) in `.env` to the Mac Studio's LAN IP (e.g. `http://192.168.0.10:11434`).

Example models:

```bash
# Replace with the models you will actually use.
ollama pull qwen2.5:7b
ollama pull qwen3:14b
```

> Model names such as `gemma4`, `qwen3.5`, and `qwen3.6` in this repository's `.env` are examples. Replace them with model tags that actually exist on your Ollama server. Specifying a non-existent model causes agent calls to fail.

### 3.2 Clone the Repository

```bash
git clone <YOUR_REPOSITORY_URL>
cd brillianture_assistant
```

### 3.3 Create the `.env` File

Create a `.env` file in the project root and fill in the template below.

> Never commit `.env` to Git. It is already included in `.gitignore`.

```dotenv
# =====================================================================
# Basics
# =====================================================================
TIMEZONE=Asia/Seoul
LANGUAGE=kor

# When using the host Mac username for SSH tasks from Docker
MAC_USER=<YOUR_MAC_USERNAME>

# =====================================================================
# Telegram (required)
# =====================================================================
TELEGRAM_BOT_TOKEN=<YOUR_TELEGRAM_BOT_TOKEN>
TELEGRAM_CHAT_ID=<YOUR_TELEGRAM_CHAT_ID>
# Comma-separated. Users not listed here are denied access.
ALLOWED_USERS=123456789,987654321

# =====================================================================
# LLM server (required)
# =====================================================================
# Ollama runs only on the Mac Studio (llm-gateway-mini is not used)
# Use a Studio LAN IP reachable from Docker.
OLLAMA_HOST=http://192.168.0.10:11434
OLLAMA_HOST_STUDIO=http://192.168.0.10:11434
LLM_SERVER_STUDIO_HOST=http://192.168.0.10:11434
STUDIO_OLLAMA_URL=http://192.168.0.10:11434

# SearXNG inside Docker. For local runs use http://localhost:8888/search
WEB_SEARCH_HOST=http://searxng:8080/search

# Default model used by agents. Change to a real Ollama model tag.
MODEL=qwen2.5:7b
MODEL_STUDIO=qwen2.5:7b
MODEL_HEARTBEAT=qwen2.5:7b
MODEL_STOCK_HEARTBEAT=qwen2.5:7b

# =====================================================================
# Databases
# =====================================================================
MYSQL_ROOT_PASSWORD=<STRONG_MYSQL_ROOT_PASSWORD>
MYSQL_DATABASE=spending_manager
MYSQL_USER=app_user
MYSQL_PASSWORD=<STRONG_APP_USER_PASSWORD>

REDIS_PASSWORD=<STRONG_REDIS_PASSWORD>

# =====================================================================
# Google (Gmail / Calendar)
# =====================================================================
# The current code always initializes GoogleAssistantTools on startup.
# Without a valid token it tries OAuth using client_secret.json, so in a
# Docker/headless environment you can start with the dummy token below.
# To actually use Gmail/Calendar, replace it with a real OAuth token.
GOOGLE_TOKEN_JSON={"token":"dummy","refresh_token":"dummy","client_id":"dummy","client_secret":"dummy","token_uri":"https://oauth2.googleapis.com/token","scopes":["https://www.googleapis.com/auth/gmail.readonly","https://www.googleapis.com/auth/calendar"],"expiry":"2099-01-01T00:00:00Z"}

# =====================================================================
# iCloud Calendar (optional)
# =====================================================================
ICLOUD_APPLE_ID=<YOUR_APPLE_ID>
ICLOUD_APP_PASSWORD=<YOUR_APP_SPECIFIC_PASSWORD>

# =====================================================================
# Notion (optional)
# =====================================================================
NOTION_TOKEN=<YOUR_NOTION_TOKEN>
NOTION_DATABASE_ID=<YOUR_NOTION_DATABASE_ID>
NOTION_DATABASE_ID_TASK=<YOUR_NOTION_TASK_DATABASE_ID>
NOTION_DATABASE_ID_CODING=<YOUR_NOTION_CODING_DATABASE_ID>

# =====================================================================
# Naver / Kakao (optional)
# =====================================================================
# Place search (Naver Open API)
NAVER_ID=<YOUR_NAVER_CLIENT_ID>
NAVER_SECRET=<YOUR_NAVER_CLIENT_SECRET>
KAKAO_KEY=<YOUR_KAKAO_REST_API_KEY>

# Naver Mail IMAP (optional, different from NAVER_ID/SECRET)
NAVER_USER=<YOUR_NAVER_EMAIL>
NAVER_PW=<YOUR_NAVER_APP_PASSWORD>

# =====================================================================
# Gmail SMTP (optional)
# =====================================================================
EMAIL_SENDER=<YOUR_GMAIL_ADDRESS>
EMAIL_RECEIVER=<YOUR_RECEIVER_ADDRESS>
EMAIL_PASSWORD=<YOUR_GMAIL_APP_PASSWORD>

# =====================================================================
# Korea Investment & Securities KIS (optional)
# =====================================================================
# Paper trading
KIS_APP_KEY=<YOUR_KIS_DEMO_APP_KEY>
KIS_APP_SECRET=<YOUR_KIS_DEMO_APP_SECRET>
KIS_CANO=<YOUR_KIS_DEMO_ACCOUNT_NUMBER>

# Live trading (has real order permissions, be careful)
KIS_APP_REAL_KEY=<YOUR_KIS_REAL_APP_KEY>
KIS_APP_REAL_SECRET=<YOUR_KIS_REAL_APP_SECRET>
KIS_REAL_CANO=<YOUR_KIS_REAL_ACCOUNT_NUMBER>

# =====================================================================
# Gemini (optional: image/swing analysis, etc.)
# =====================================================================
GEMINI_API_KEY=<YOUR_GEMINI_API_KEY>

# =====================================================================
# ComfyUI (optional: image/video generation)
# =====================================================================
COMFY_UI_HOST=http://host.docker.internal:8188

# =====================================================================
# Browser automation (optional)
# =====================================================================
BROWSER_CDP_URL=http://host.docker.internal:9222
CHROME_HITL_TIMEOUT=600

# =====================================================================
# Agent HTTP API (optional: Mac app control)
# =====================================================================
# Defaults to loopback (127.0.0.1:8790). Set host 0.0.0.0 + token for LAN access.
AGENT_API_HOST=127.0.0.1
AGENT_API_PORT=8790
AGENT_API_TOKEN=

# =====================================================================
# Voice calls (optional)
# =====================================================================
# Must be a user ID included in ALLOWED_USERS.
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
# Optional per-user mapping: <telegram_user_id>:<phone>, comma-separated.
# Takes precedence over VOICE_CALL_TARGET and the JSON file below.
VOICE_CALL_TARGETS=
# Optional JSON mapping file. Defaults to storage/voice_call_targets.json.
VOICE_CALL_TARGETS_FILE=
VOICE_CALL_TIMEOUT_SEC=

# =====================================================================
# Session / Heartbeat (optional)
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

### 3.4 Minimum Required Values

At minimum, fill in the following values on your first run.

| Variable | Description |
|----------|-------------|
| `TELEGRAM_BOT_TOKEN` | Token issued by BotFather |
| `ALLOWED_USERS` | List of Telegram user IDs allowed to use the bot |
| `OLLAMA_HOST` | Address where Ollama is running |
| `MODEL` | An Ollama model tag you actually downloaded |
| `MYSQL_ROOT_PASSWORD` | MySQL root password. Do not leave empty |
| `MYSQL_DATABASE` | Defaults to `spending_manager` |
| `REDIS_PASSWORD` | Redis password. Do not leave empty |
| `GOOGLE_TOKEN_JSON` | Dummy token (see example above) if not using Google. If unset, OAuth is attempted |

> To find your Telegram user ID, send a message to the bot and check it with `@userinfobot` or similar. Users not in `ALLOWED_USERS` are denied for all commands.

### 3.5 Create Required Directories and Files

`docker-compose.yml` mounts the following paths. Create them in advance, otherwise Docker may create them as directories.

```bash
mkdir -p \
  storage/common/wiki \
  Business/Execution_Dashboard \
  whatsapp-live-ai/python-pipeline/voices \
  whatsapp-live-ai/python-pipeline/logs

touch TOPICS.md
touch MEMORY.md
```

### 3.5.1 Path Configuration

`docker-compose.yml` contains paths you must adjust for your environment.

```yaml
# Comment out this line if you do not use the SSH-based /opencode feature.
# Uses the passphrase-less automation key (opencode_agent). See 3.5.2.
- ~/.ssh/opencode_agent:/root/.ssh/opencode_agent:ro

# Change to your project path, or comment it out if unused.
- /Users/<YOUR_MAC_USERNAME>/LLM_Auto_generation_project:/workspace/coding
```

Also, if `TOPICS.md` and `MEMORY.md` do not exist, Docker may create them as directories, so always create them as files.

### 3.5.2 Host Mac Setup for SSH-based /opencode

The `/opencode` command runs `opencode run` on the host Mac over SSH from inside the container. Perform the steps below **on the Mac where opencode will actually run** (the SSH target).

> The SSH target is determined by `HOST_MAC_IP` (default `host.docker.internal`). `host.docker.internal` points to the **Mac running Docker Desktop itself**. To run opencode on a different Mac, set `HOST_MAC_IP` to that Mac's LAN/Tailscale IP and perform the setup there.

#### 1) Enable Remote Login (SSH)

```bash
sudo systemsetup -setremotelogin on
# or: System Settings → General → Sharing → Remote Login
```

#### 2) Create a passphrase-less automation SSH key

The container has no ssh-agent and runs with `BatchMode`, so the key **must not have a passphrase**. Use a dedicated key instead of your personal key.

```bash
ssh-keygen -t ed25519 -N '' -C opencode-automation -f ~/.ssh/opencode_agent
chmod 700 ~/.ssh
chmod 600 ~/.ssh/opencode_agent ~/.ssh/opencode_agent.pub
```

#### 3) Register the public key

```bash
mkdir -p ~/.ssh
touch ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys
grep -qxF "$(cat ~/.ssh/opencode_agent.pub)" ~/.ssh/authorized_keys \
  || cat ~/.ssh/opencode_agent.pub >> ~/.ssh/authorized_keys
```

#### 4) Verify the username in `.env`

`MAC_USER` must exactly match the **actual account name on the SSH target Mac**. A typo makes sshd reject the login with `Invalid user`.

```bash
echo "$USER"    # confirm the real account name
```

```bash
# .env
MAC_USER=<YOUR_MAC_USERNAME>
```

#### 5) Install opencode and check the path

The remote command prepends `/opt/homebrew/bin` and `/usr/local/bin` to `PATH` before running opencode.

```bash
which opencode        # e.g. /opt/homebrew/bin/opencode
opencode --version
```

#### 6) docker-compose configuration

```yaml
environment:
  - HOST_MAC_USER=${MAC_USER}
  - HOST_MAC_IP=host.docker.internal   # use the IP if opencode runs on another Mac
  - HOST_SSH_KEY=/root/.ssh/opencode_agent
  - OPENCODE_MODEL=                     # default model (optional)
volumes:
  - ~/.ssh/opencode_agent:/root/.ssh/opencode_agent:ro
  - /Users/<YOUR_MAC_USERNAME>/LLM_Auto_generation_project:/workspace/coding
```

> `~` is the home directory of the user running `docker compose`. If you run `sudo docker compose`, it points to root's home (`/var/root`), so always run as a regular user.

#### 7) Verify

On the host:

```bash
ssh -o BatchMode=yes -o IdentitiesOnly=yes -i ~/.ssh/opencode_agent "$USER@localhost" true \
  && echo LOCAL_SSH_OK
```

Inside the container:

```bash
docker compose exec chat-agent ssh -o BatchMode=yes \
  -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
  -i /root/.ssh/opencode_agent "$MAC_USER@host.docker.internal" true \
  && echo CONTAINER_SSH_OK
```

#### 8) Select a model

Set a default via `OPENCODE_MODEL` in `.env`, or pass `--model` per Telegram command.

```text
/opencode --model openai/gpt-5 "Fix the login bug"
/opencode -m anthropic/claude-sonnet-4 "Write tests"
/opencode "Use the .env default model"
```

Example remote command that gets executed:

```bash
opencode run "hello" --model openai/gpt-5 --continue
```

#### Common errors

| Symptom | Cause / fix |
|---------|-------------|
| `Permission denied (publickey)` | Public key not registered, key has a passphrase, or `MAC_USER` typo |
| `Invalid user <name>` | `MAC_USER` does not match the real account name |
| `Host key verification failed` | Missing `-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null` in manual tests |
| `Connection refused` | Remote Login is disabled on the target Mac |
| `cd: no such file or directory` | Project path does not exist on the target Mac |
| `opencode: command not found` | opencode is not installed or not on `PATH` on the target Mac |

### 3.6 Run

On the first run, start only the core services.

```bash
docker compose up -d --build memgraph searxng mysql redis chat-agent
```

To run all services (including WhatsApp voice calls):

```bash
docker compose up -d --build
```

> The WhatsApp bridge requires QR pairing on first launch, so if you are not using voice calls, start only the core services first.

### 3.7 Check Status

```bash
docker compose ps
docker compose logs -f chat-agent
```

Access URLs:

| Service | URL |
|---------|-----|
| Streamlit web UI | http://localhost:8501 |
| Static HTML dashboard | http://localhost:8000 |
| Voice API health | http://localhost:5001/health |
| Agent HTTP API | http://localhost:8790 |
| Agent HTTP API health | http://localhost:8790/api/health |
| SearXNG | http://localhost:8888 |
| MySQL | localhost:3306 |
| Memgraph | localhost:7687 |
| Memgraph Lab | http://localhost:3000 |

Check the voice API:

```bash
curl http://localhost:5001/health
# {"status": "ok"}

curl http://localhost:8790/api/health
# {"status": "ok"}
```

### 3.8 Shutdown

```bash
docker compose down
```

To delete all data as well:

```bash
docker compose down -v
```

> `-v` deletes Docker volumes for MySQL, Redis, Memgraph, Qdrant, etc. Bind-mounted data such as `./storage` and `./sessions` is not deleted and must be cleaned up separately. Do not run this without a backup.

---

## 4. Running Locally

To run without Docker, you must prepare MySQL, Redis, Memgraph, and SearXNG yourself. The easiest approach is to run only the infrastructure in Docker and run the app locally.

```bash
# Run infrastructure only in Docker
docker compose up -d memgraph searxng mysql redis

# Python 3.12 virtual environment
python3.12 -m venv venv
source venv/bin/activate

pip install --upgrade pip setuptools wheel
pip install uv

uv pip install --no-cache -r requirements.txt

# Example environment variables for local runs
export MYSQL_ROOT_PASSWORD="<YOUR_PASSWORD>"
export MYSQL_DATABASE="spending_manager"
export REDIS_URL="redis://:<YOUR_REDIS_PASSWORD>@localhost:6379/0"
export MEMGRAPH_URI="bolt://127.0.0.1:7687"
export OLLAMA_HOST="http://localhost:11434"
export WEB_SEARCH_HOST="http://localhost:8888/search"
export PROJECT_DIR="$(pwd)"

python chat_agent.py
```

`chat_agent.py` starts the following:

1. Telegram bot process
2. Static HTML server (`HTML_SERVER_PORT`, default 8000)
3. Streamlit web UI (default 8501)

There is also a convenience script:

```bash
./run_agent_chat.sh
```

> `run_agent_chat.sh` uses `python3.12` and reinstalls some packages. Modify the script as needed for your environment.

---

## 5. Environment Variables in Detail

### 5.1 Loading Priority

- Local runs: `python-dotenv` loads `.env` from the project root.
- Docker: `docker-compose.yml` reads `.env` and passes it as container environment variables, while also bind-mounting `./.env` to `/app/.env`.
- Changing values in the Streamlit settings screen updates the `.env` file directly. In a bind-mounted environment it writes in place instead of renaming.

> Do not define the same key twice in `.env`. Duplicate definitions make it unclear which value applies. The existing `.env` in this repository also duplicates `MODEL` and `OLLAMA_HOST_STUDIO`, so keep only one of each.

### 5.2 LLM Server Address Resolution Rules

`llm_agent_config.get_server_host(server_name)` resolves the host. This setup assumes a single Ollama gateway (studio), so every agent resolves to the Studio host:

```text
1. LLM_SERVER_STUDIO_HOST   (e.g. http://192.168.0.10:11434)
2. OLLAMA_HOST_STUDIO
3. OLLAMA_HOST
4. http://localhost:11434
```

> `llm-gateway-mini` is not used. Configure `OLLAMA_HOST` / `OLLAMA_HOST_STUDIO` / `LLM_SERVER_STUDIO_HOST` (or `STUDIO_OLLAMA_URL`) to point at your Studio gateway, and all agents will use it.

### 5.3 Per-Agent LLM Configuration Rules

Agent names are controlled by environment variables in the form `AGENT_<NAME>_...`.

| Variable | Description |
|----------|-------------|
| `AGENT_<NAME>_SERVER` | Server profile name to use (`studio`, or an arbitrary name) |
| `AGENT_<NAME>_MODEL` | Model tag to use |
| `AGENT_<NAME>_HOST` | Ollama URL to use directly, ignoring the server profile |
| `AGENT_<NAME>_TEMPERATURE` | Sampling temperature (default 0.1) |
| `AGENT_<NAME>_NUM_CTX` | Context window size (optional) |

Model resolution priority:

```text
AGENT_<NAME>_MODEL
  -> fallback key defined in the preset (e.g. AGENT_STUDIO_MODEL, MODEL_STUDIO)
  -> code default
```

### 5.4 Agent List and Example Values

The values below are the code defaults. Override them in `.env` with the models you want to use.

> All agents use the Studio gateway. Override their models in `.env` with tags that actually exist on the Studio.

| Agent name | Default server | Default model | Main purpose |
|------------|----------------|---------------|--------------|
| `chat` | `studio` | `qwen3.5:4b-mlx` | Main Telegram/web conversation |
| `planner` | `studio` | `qwen2.5:1.5b` | Task planning |
| `studio` | `studio` | `gemma4:31b-mlx` | Studio coding |
| `browser` | `studio` | `gemma4:e4b-mlx` | Browser automation |
| `coder` | `studio` | `gemma4:31b-mlx` | Code work |
| `heartbeat` | `studio` | `qwen3.6:35b-mlx` | Autonomous Heartbeat |
| `stock` | `studio` | `gemma4:31b-mlx` | Stock analysis |
| `stock_heartbeat` | `studio` | `gemma4:31b-mlx` | Stock autonomous tasks |
| `user_assist` | `studio` | `qwen3.6:35b-mlx` | User assistant |
| `company` | `studio` | `gemma4:31b-mlx` | Agent company |
| `loops` | `studio` | `gemma4:31b-mlx` | Repeat/autonomous loops |
| `book` | `studio` | `gemma4:31b-mlx` | Book writing |
| `wiki` | `studio` | `gemma4:31b-mlx` | Wiki/HTML |
| `video` | `studio` | `gemma4:31b-mlx` | Image/video |
| `schedule` | `studio` | `qwen3.5:4b-mlx` | Schedule handling |
| `review` | `studio` | `qwen3.5:4b-mlx` | Review |
| `daily` | `studio` | `qwen3.5:4b-mlx` | Daily tasks |

The background Chrome worker uses `AGENT_BROWSER_MODEL` when it is set. If it is empty, the worker uses the model of the chat that started the job. Set it explicitly when you want browser automation to use a different model than the main conversation:

```dotenv
AGENT_BROWSER_MODEL=qwen3.6:35b-mlx
```

Example:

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

### 5.5 Core Runtime Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `TIMEZONE` | `Asia/Seoul` | Process timezone |
| `LANGUAGE` | `kor` | `kor` or `eng` |
| `HTML_SERVER_PORT` | `8000` | Static HTML server port |
| `PROJECT_DIR` | Current directory | Project root |
| `CODE_WORK_DIR` | `/Users/.../LLM_Auto_generation_project` | Working directory for the coding agent |
| `MAC_USER` | - | Host Mac username for Docker |
| `HOST_MAC_USER` | `<YOUR_MAC_USERNAME>` | Username used for SSH-based `/opencode` |
| `HOST_MAC_IP` | `host.docker.internal` | SSH target host |
| `HOST_SSH_KEY` | `/root/.ssh/opencode_agent` | SSH private key path inside the container |
| `OPENCODE_MODEL` | - | Default `/opencode` model (passed to `opencode --model`) |
| `ENABLE_SPEND_LOGGING` | `false` | Whether to enable spending logging |
| `MAX_CONCURRENT_TASKS` | `2` | Number of concurrent Company agent runs |

### 5.6 Databases

#### MySQL

| Variable | Description |
|----------|-------------|
| `MYSQL_ROOT_PASSWORD` | **Required.** The app actually connects as the root account |
| `MYSQL_DATABASE` | Database name. Defaults to `spending_manager` |
| `MYSQL_USER` | User for MySQL container initialization (`app_user`) |
| `MYSQL_PASSWORD` | Password for MySQL container initialization |

#### Redis

| Variable | Description |
|----------|-------------|
| `REDIS_PASSWORD` | **Required.** Used as the Redis password in Docker Compose |
| `REDIS_URL` | Redis URL used by the app. Compose sets this automatically in Docker |

In Docker, it is passed as `redis://:<REDIS_PASSWORD>@redis:6379/0`. Set it manually for local runs.

#### Memgraph

| Variable | Default | Description |
|----------|---------|-------------|
| `MEMGRAPH_URI` | `bolt://127.0.0.1:7687` | Knowledge graph Bolt address |
| `MEMGRAPH_URI` (Docker) | `bolt://memgraph:7687` | Set automatically by Compose |

#### Qdrant / Chroma

| Variable | Default | Description |
|----------|---------|-------------|
| `QDRANT_PATH` | `./storage/qdrant` | Local vector DB path |
| `CHROMA_PATH` | `./storage/chroma` | Legacy Chroma path |

### 5.7 Search (SearXNG)

| Variable | Docker example | Local example |
|----------|----------------|---------------|
| `WEB_SEARCH_HOST` | `http://searxng:8080/search` | `http://localhost:8888/search` |

Configure JSON responses and engines in `searxng/settings.yml`. The limiter is disabled so internal agent calls are not blocked.

Be sure to change `SEARXNG_SECRET` in Docker Compose to a long random string.

```yaml
environment:
  - SEARXNG_SECRET=<RANDOM_SECRET>
```

### 5.8 Telegram

| Variable | Required | Description |
|----------|----------|-------------|
| `TELEGRAM_BOT_TOKEN` | Yes | BotFather token |
| `TELEGRAM_CHAT_ID` | No | Only referenced in the current code; not used in main flows |
| `ALLOWED_USERS` | Yes | Comma-separated Telegram user IDs |
| `VOICE_USER_ID` | If using voice | User ID used for voice calls. Must be included in `ALLOWED_USERS` |

### 5.9 Google / iCloud / Notion / Mail

| Variable | Description |
|----------|-------------|
| `GOOGLE_TOKEN_JSON` | Google OAuth token JSON. Used for Gmail/Calendar integration |
| `client_secret.json` | Google OAuth client file. Required for initial authentication |
| `ICLOUD_APPLE_ID` | iCloud CalDAV account |
| `ICLOUD_APP_PASSWORD` | Apple app-specific password |
| `NOTION_TOKEN` | Notion integration token |
| `NOTION_DATABASE_ID_CODING` | Notion coding/task DB ID (mainly used by actual tools) |
| `NOTION_DATABASE_ID_TASK` | Notion task DB ID (optional/legacy) |
| `NOTION_DATABASE_ID` | Notion default DB ID (optional/legacy) |
| `NAVER_ID` / `NAVER_SECRET` | Naver place search API |
| `KAKAO_KEY` | Kakao place search API |
| `NAVER_USER` / `NAVER_PW` | Naver Mail IMAP account/app password |
| `EMAIL_SENDER` / `EMAIL_RECEIVER` / `EMAIL_PASSWORD` | Gmail SMTP sending configuration |

> In the current structure, `shared_env.py` initializes `GoogleAssistantTools` on import even if you do not use Google integration. If `GOOGLE_TOKEN_JSON` is missing or malformed, it attempts OAuth using `client_secret.json`, which can hang or fail startup in a Docker/headless environment. If you do not use Google, put the dummy token from 3.3; replace it with a real token only when you actually use Gmail/Calendar.

#### Initial Google Authentication

1. Create an OAuth client (Desktop) in the Google Cloud Console.
2. Place `client_secret.json` in the project root.
3. On first launch, browser authentication opens.
4. After authentication, the token is stored in `GOOGLE_TOKEN_JSON` in `.env`.

Since browser authentication is difficult in Docker, it is recommended to issue the token on the host first and put it in `.env`.

### 5.10 Stocks (KIS)

| Variable | Description |
|----------|-------------|
| `KIS_APP_KEY` / `KIS_APP_SECRET` / `KIS_CANO` | Paper trading key/account |
| `KIS_APP_REAL_KEY` / `KIS_APP_REAL_SECRET` / `KIS_REAL_CANO` | Live trading key/account |

- Put account numbers in `KIS_CANO` and `KIS_REAL_CANO`.
- Tokens are stored in `kis_token.json` (paper) and `kis_token_real.json` (live).
- Never commit these files.
- Live keys have real order permissions. Start with paper trading keys only, and always review the validation logic in `tool_validator.py` before using order tools.

### 5.11 Voice Calls

| Variable | Default | Description |
|----------|---------|-------------|
| `VOICE_API_HOST` | `0.0.0.0` | Voice API bind address |
| `VOICE_API_PORT` | `5000` | Voice API port. Docker host uses 5001 |
| `VOICE_USER_ID` | `0` | Voice call user ID. Must be in `ALLOWED_USERS` |
| `VOICE_MODEL` | - | Model override for the agent path |
| `VOICE_FAST_SERVER` | `studio` | Fast response path server |
| `VOICE_FAST_MODEL` | `gemma4:e4b-mlx` | Fast response model |
| `VOICE_ROUTER_SERVER` | `studio` | Router (nimble) server |
| `VOICE_ROUTER_HOST` | - | Router host specified directly |
| `VOICE_ROUTER_MODEL` | `nimble` | Router model |
| `VOICE_ROUTER_DEFAULT` | `fast` | `fast` or `agent` when the router fails |
| `VOICE_FAST_PROMPT_<LANG>` | built-in | Fast-path system prompt per ISO-639-1 language (ko/en/ja/zh/es/fr/de) |
| `VOICE_AGENT_GUIDE_KO` / `EN` | Just a moment... | Message before agent execution (other languages use built-ins) |
| `VOICE_PROGRESS_SEC` | `15` | Progress notification interval. 0 disables |
| `VOICE_PROGRESS_KO` / `EN` | - | Progress notification message (other languages use built-ins) |
| `VOICE_HISTORY_TURNS` | `6` | Conversation memory turns for the fast path |
| `VOICE_TTS_CLEAN` | `1` | Rewrite symbols/foreign scripts for the target TTS voice |
| `VOICE_TTS_CLEAN_MODEL` | `gemma4:e4b-mlx` | Model for cleaning |
| `VOICE_TTS_PROMPT_<LANG>` | built-in | TTS cleaning prompt per ISO-639-1 language (ko/en/ja/zh/es/fr/de) |
| `VOICE_TUTOR_ENABLED` | `1` | Enable the premium language-instructor mode |
| `VOICE_TUTOR_SERVER` | `studio` | Ollama server profile for the tutor |
| `VOICE_TUTOR_MODEL` | `MODEL_STUDIO` | Tutor model. Falls back to `MODEL_STUDIO`, then the studio agent model |
| `VOICE_TUTOR_TEMPERATURE` | `0.6` | Tutor sampling temperature |
| `VOICE_TUTOR_HISTORY_TURNS` | `24` | Tutor conversation memory, in turns |
| `VOICE_TUTOR_LEVEL` | `intermediate` | Default learner level hint |
| `VOICE_TUTOR_NATIVE_LANGUAGE` | from `LANGUAGE` | Language used for corrections/lesson summaries (ISO-639-1) |
| `VOICE_TUTOR_PROMPT` | built-in | Overrides the tutor system prompt. `{target_language}` and `{level}` are substituted |
| `VOICE_TUTOR_WELCOME` | built-in | Opening line spoken when the lesson starts |
| `VOICE_TUTOR_ACK_KO` | built-in | Korean confirmation spoken before the lesson |
| `VOICE_TUTOR_ANALYSIS_PROMPT` | built-in | Prompt used to extract the lesson summary/profile JSON |
| `VOICE_TUTOR_SUMMARY_TELEGRAM` | `1` | Send the lesson summary to Telegram when the lesson ends |
| `VOICE_TUTOR_SUMMARY_CHAT_ID` | `VOICE_USER_ID` | Telegram chat that receives the summary |
| `VOICE_TUTOR_PROFILE_ENABLED` | `1` | Persist the learner profile between lessons |
| `VOICE_TUTOR_PROFILE_DIR` | `storage/voice_tutor` | Learner profile and lesson-record directory |
| `VOICE_DAILY_CALL_ENABLED` | `1` | Outbound morning briefing call |
| `VOICE_DAILY_CALL_USER_ID` | `<YOUR_TELEGRAM_USER_ID>` | Briefing call target |
| `VOICE_DAILY_CALL_SUMMARY` | `1` | Condense call briefing around key points and schedule |
| `VOICE_DAILY_CALL_MAX_CHARS` | `240` | Maximum briefing length (about 80 seconds) |
| `VOICE_DAILY_CALL_SUMMARY_MODEL` | - | Model for condensing. Uses the TTS cleaning model if empty |
| `VOICE_DAILY_CALL_SUMMARY_PROMPT_KO` / `EN` | - | Briefing condensing prompt |
| `VOICE_BRIDGE_URL` | `http://whatsapp-bridge:8770` | WhatsApp bridge control API |
| `VOICE_CALL_TARGET` | - | Legacy fallback number used only for `VOICE_DAILY_CALL_USER_ID` |
| `VOICE_CALL_TARGETS` | - | Per-user phone mapping: `<telegram_user_id>:<phone>,...` |
| `VOICE_CALL_TARGETS_FILE` | `storage/voice_call_targets.json` | JSON file with per-user phone mappings |
| `VOICE_CALL_TIMEOUT_SEC` | Automatic | Call timeout |

> The code default for `VOICE_ROUTER_DEFAULT` is `fast`, while `docker-compose.yml` sets it to `agent`. Verify actual behavior since the two values differ.

#### Per-user outbound call numbers

`/user_assist` and the scheduled daily brief place a call only for users that have a phone mapping. Add mappings in `storage/voice_call_targets.json` (ignored by git):

```json
{
  "123456789": "+821012345678",
  "987654321": "+821098765432"
}
```

Alternatively set `VOICE_CALL_TARGETS=123456789:+821012345678,987654321:+821098765432`; the env value overrides the file. Without a mapping, only `VOICE_DAILY_CALL_USER_ID` falls back to the legacy `VOICE_CALL_TARGET` value. Phone numbers are personal data: keep this file out of version control.

#### Premium language instructor mode

When you call and ask for language practice ("영어 선생님 해줘", "Be my English tutor", "영어 회화 연습하자", …), the call switches into instructor mode for the rest of that call. The nimble router (`VOICE_ROUTER_*`) decides from the utterance and call state whether to start, stop, or stay out of the mode and which language to practise; no keyword or regex matching is used.

- The tutor runs a structured lesson: warm-up → one theme → connected conversation → micro-drills → retell. It leads every step and always ends its turn with exactly one question, so the conversation never stalls.
- It corrects at most one important error per turn, names the grammar point, explains why in one short sentence, and asks you to say the corrected sentence again. Recurring issues are revisited later in the lesson.
- Replies use the `VOICE_TUTOR_*` model (studio model by default) and the target language's own Piper/Edge voice (English, Korean, Japanese, Chinese, Spanish, French, German). The Korean confirmation is spoken with the Korean voice first when the request was made in Korean.
- The learner profile (`storage/voice_tutor/profile_<user_id>.json`) stores level, strengths, recurring grammar issues, recent topics, last focus, lesson count, and total minutes. It is injected into the next lesson so the tutor picks up where you left off.
- The mode stays active until the caller asks to stop ("그만", "수업 끝", "오늘은 여기까지", "I'm done", "that's enough", …) or hangs up; the router judges the stop intent. It then speaks a short wrap-up and, in the same step, sends a Telegram summary with today's topics, strengths, grammar corrections, new expressions, next goal, and cumulative progress. The same summary is sent when the call drops without an explicit stop (`POST /voice/end`).
- Tutor turns never trigger the `hangup_phrases` check, so a wrap-up cannot accidentally end the call.
- Requests like "영어 선생님 추천해줘" or "find me an English teacher" do **not** start the mode; the router distinguishes them from an explicit request to begin a lesson.
- Supported practice languages are English, Korean, Japanese, Chinese, Spanish, French, and German. Voice selection lives in `whatsapp-live-ai/python-pipeline/config.yaml` (`tts.piper.voices` / `tts.edge.voices`); Piper models are downloaded on first use and Edge is the fallback when a Piper voice is missing.

### 5.12 Browser Automation

| Variable | Default | Description |
|----------|---------|-------------|
| `BROWSER_CDP_URL` | `http://host.docker.internal:9222` | Chrome DevTools Protocol endpoint used by the background browser worker |
| `CHROME_DEVTOOLS_MCP_SLIM` | `1` | Expose the slim `chrome-devtools-mcp` toolset |
| `CHROME_DEVTOOLS_MCP_ALLOW_UNRESTRICTED_PATHS` | `1` | Pass `--allow-unrestricted-paths` so file tools are not limited to the OS temp dir (silences the MCP roots warning) |
| `CHROME_JOB_TIMEOUT` | `1800` | Hard limit for one browser job (seconds) |
| `CHROME_CONNECT_TIMEOUT` | `120` | MCP/CDP connection timeout (seconds) |
| `CHROME_MAX_ATTEMPTS` | `5` | Resume attempts for one job until the worker reports the goal complete |
| `CHROME_MAX_ITERATIONS` | `40` | Tool iterations allowed per resume attempt |
| `CHROME_HITL_TIMEOUT` | `600` | How long a CAPTCHA/2FA/login pause waits for the user's Telegram reply |
| `CHROME_CDP_PROBE_TIMEOUT` | `3` | CDP health probe timeout before each job |

> For complex sites, set `CHROME_DEVTOOLS_MCP_SLIM=0`. This exposes `take_snapshot`, `click`, `fill`, and `wait_for` so the model does not have to guess selectors. Screenshot tools are filtered out by the worker because image results are not passed back to the model.

> For speed, the worker prefers `read_page` + `fill_selector`/`click_selector`, and uses `take_snapshot` only when selectors are unreliable or a11y uids are needed. `take_snapshot` builds the accessibility tree and can be slow on large pages.

The background worker attaches to a real, **headed** Chrome with a **persistent profile**. Start it on the host (not inside the container):

```bash
python3 launch_agent_chrome.py
# persistent profile: ~/.chrome-agent-profile
# Chrome CDP:        127.0.0.1:9223
# Docker bridge:     0.0.0.0:9222 -> 127.0.0.1:9223 (requires socat: brew install socat)

python3 launch_agent_chrome.py --check   # verify both endpoints
```

Log in to the target sites once in that Chrome window. The profile keeps the session across jobs and restarts. If a CAPTCHA, 2FA/OTP, or simple authentication (간편인증) appears, the agent pauses and asks for help in Telegram; reply in the same chat to resume.

Each browser job is goal-driven: if the worker stops before calling `finish_chrome_task`, it resumes in the same browser session with the previous result as context, up to `CHROME_MAX_ATTEMPTS` times and within `CHROME_JOB_TIMEOUT`. It only reports success after the goal is confirmed complete.

### 5.13 Sessions / Heartbeat / Autonomous Tasks

| Variable | Default | Description |
|----------|---------|-------------|
| `SESSION_MAX_FILE_MB` | `2` | Maximum session file size |
| `SESSION_MAX_MESSAGES` | `500` | Maximum messages per session |
| `SESSION_MAX_TOOL_CALLS` | `500` | Maximum recorded tool calls |
| `SESSION_MAX_THINKING_MB` | `1` | Maximum thinking log size |
| `SESSION_UI_MAX_MESSAGES` | `300` | Maximum messages shown in the UI |
| `HEARTBEAT_CRON_HOURS` | `10-18/2` | Heartbeat execution hours (cron) |
| `HEARTBEAT_CRON_MINUTE` | `0` | Heartbeat execution minute |
| `HEARTBEAT_STATE_PATH` | `storage/heartbeat_notifications.json` | State file to prevent duplicate notifications |
| `HEARTBEAT_NIMBLE_ENABLED` | `1` | Use nimble decision-making |
| `HEARTBEAT_NIMBLE_SERVER` | `studio` | nimble server |
| `HEARTBEAT_NIMBLE_HOST` | - | nimble host specified directly |
| `HEARTBEAT_NIMBLE_MODEL` | `nimble` | nimble model |
| `HEARTBEAT_NIMBLE_TIMEOUT` | `5` | nimble timeout |

#### Agent Improvement Loop

Every night the system analyzes the last 24 hours of traces, sessions, and notification state, then appends evidence-backed rules to per-agent playbooks. It never modifies code, tool permissions, security settings, or core prompts; all state is file-based under `storage/agent_improvement/`.

| Variable | Default | Description |
|----------|---------|-------------|
| `AGENT_IMPROVEMENT_ENABLED` | `1` | Enable the nightly improvement loop |
| `AGENT_IMPROVEMENT_MODE` | `auto` | `observe`, `propose`, or `auto` (playbook auto-apply) |
| `AGENT_IMPROVEMENT_CRON_HOUR` | `3` | Nightly run hour |
| `AGENT_IMPROVEMENT_CRON_MINUTE` | `30` | Nightly run minute |
| `AGENT_IMPROVEMENT_WINDOW_HOURS` | `24` | Analysis window in hours |
| `AGENT_IMPROVEMENT_MIN_EVIDENCE` | `3` | Minimum evidence count before applying a rule |
| `AGENT_IMPROVEMENT_MAX_RULES_PER_RUN` | `2` | Maximum new rules per run |
| `AGENT_IMPROVEMENT_COOLDOWN_DAYS` | `3` | Per-agent change cooldown (days) |
| `AGENT_IMPROVEMENT_ROLLBACK_DROP` | `0.05` | Capability drop that triggers rollback |
| `AGENT_IMPROVEMENT_BLOCK_DAYS` | `14` | Block period for rolled-back rules (days) |
| `AGENT_IMPROVEMENT_FREEZE_DAYS` | `7` | Freeze period after churn/rollback (days) |
| `AGENT_IMPROVEMENT_LLM_ENABLED` | `1` | Enrich proposals with an LLM reviewer |
| `AGENT_IMPROVEMENT_TELEGRAM` | `1` | Send the nightly report to Telegram |
| `AGENT_IMPROVEMENT_MAX_RUNTIME_SEC` | `1200` | Maximum runtime per run (also used for stale-lock detection) |
| `AGENT_IMPROVEMENT_WEEKLY_ENABLED` | `1` | Enable weekly playbook maintenance |
| `AGENT_IMPROVEMENT_WEEKLY_HOUR` | `4` | Weekly maintenance hour |
| `AGENT_IMPROVEMENT_WEEKLY_MINUTE` | `0` | Weekly maintenance minute |
| `AGENT_IMPROVEMENT_CHURN_WINDOW_DAYS` | `14` | Churn calculation window (days) |
| `AGENT_IMPROVEMENT_CHURN_LIMIT` | `3` | Change count that triggers a freeze |
| `AGENT_PLAYBOOK_MAX_RULES` | `15` | Maximum rules per playbook |
| `AGENT_PLAYBOOK_MAX_CHARS` | `2400` | Maximum characters per playbook |
| `AGENT_PLAYBOOK_RETENTION_DAYS` | `28` | Review-candidate threshold for weekly report (days) |

> Weekly maintenance runs on Sunday at 04:00. It compacts duplicate/overflow rules and freezes agents changed three or more times in 14 days for seven days. Removed rules are archived under `playbook_archive/`, not deleted.

### 5.14 Media / Miscellaneous

| Variable | Default | Description |
|----------|---------|-------------|
| `COMFY_UI_HOST` | `http://localhost:8188` | ComfyUI server address |
| `GEMINI_API_KEY` | - | Gemini API key. Used for swing analysis, etc. |

### 5.15 Docker-Only Variables

| Variable | Description |
|----------|-------------|
| `STUDIO_OLLAMA_URL` | Used by Compose to override `OLLAMA_HOST_STUDIO` and `LLM_SERVER_STUDIO_HOST` |
| `SEARXNG_SECRET` | SearXNG secret. Change in `docker-compose.yml` |
| `BROWSER_CDP_URL` | Compose default is `http://host.docker.internal:9222` |
| `SPENDING_API_URL` | Brillianture Assistant voice API called by the voice pipeline |

### 5.16 Agent HTTP API (Mac app control)

`agent_http_api.py` runs inside the agent process and exposes a thin HTTP/JSON control API plus an OpenAI-compatible LLM proxy.

| Variable | Default | Description |
|----------|---------|-------------|
| `AGENT_API_HOST` | `127.0.0.1` | Bind address. Use `0.0.0.0` for LAN access |
| `AGENT_API_PORT` | `8790` | Listen port |
| `AGENT_API_TOKEN` | - | Bearer token. Required for all endpoints except `/api/health` when set |
| `AGENT_API_ACCESS_LOG` | `0` | Set to `1` to log requests |
| `AGENT_BASE_DIR` | project root | Project root used for storage/env files |
| `OPENAI_PROXY_SERVER` | `studio` | Upstream Ollama server profile for `/v1` |
| `OPENAI_PROXY_MODEL` | - | Default model when request omits `model` |
| `OPENAI_PROXY_TIMEOUT` | `600` | Upstream timeout (seconds) |

Endpoints (selected):

| Group | Endpoints |
|-------|-----------|
| Health | `GET /api/health` |
| Config | `GET /api/capabilities`, `GET /api/config`, `POST /api/language`, `GET/PUT /api/env[/{key}]`, `PUT /api/config/agents/{name}` |
| Chat | `POST /api/chat`, `GET/DELETE /api/jobs/{id}` |
| Projects | `GET/POST /api/projects`, `GET /api/projects/{id}`, `POST /api/projects/{id}/start`, `POST /api/projects/{id}/stop` |
| Company agents | `GET/POST /api/company-agents`, `PUT/DELETE /api/company-agents/{key}` |
| Sessions | `GET /api/sessions`, `GET /api/sessions/{id}` |
| OpenAI proxy | `GET /v1/models`, `GET /v1/models/{id}`, `POST /v1/chat/completions`, `POST /v1/completions`, `POST /v1/embeddings` (SSE when `stream=true`) |

> Default is loopback-only. For LAN access set `AGENT_API_HOST=0.0.0.0` together with `AGENT_API_TOKEN`. The API can read/write `.env`, so never expose it without a token.

---

## 6. Telegram Commands

All commands can only be used by users included in `ALLOWED_USERS`.

| Command | Description |
|---------|-------------|
| `/start` | Start the bot |
| `/model [model name]` | Change the model used in the current session |
| `/reasoning` | Toggle reasoning mode |
| `/heartbeat` | Turn the Heartbeat feature ON/OFF |
| `/business` | Turn Company (Business) mode ON/OFF |
| `/business_goal <goal>` | Set the business goal |
| `/business_status` | Check agent task status |
| `/book [goal]` | Start/stop Book mode |
| `/code` | Run a code development task |
| `/opencode [--model provider/model] "task"` | Run opencode on the host via SSH (uses `OPENCODE_MODEL` if omitted) |
| `/opencode_log [lines]` | Check opencode logs |
| `/create_video <topic>` | Generate a video with ComfyUI |
| `/create_image <prompt>` | Generate an image with ComfyUI |
| `/refresh_index` | Refresh the HTML index page |
| `/user_log <content>` | Record a user log |
| `/user_assist` | Run the smart assistant |

Plain text, photo, and video messages are passed to the unified agent (`handle_unified_message`). Photos are used for image analysis, and videos for golf swing analysis, etc.

---

## 7. WhatsApp Voice Call Setup

WhatsApp integration is optional. It uses an unofficial library (whatsmeow), so there is a risk of account restrictions. Use it for personal testing only.

### Structure

```text
Caller
   ⇄ WhatsApp
   ⇄ Go bridge (whatsmeow/meowcaller)
   ⇄ WebSocket
   ⇄ Python pipeline (VAD → STT → LLM/Agent → TTS)
   ⇄ Brillianture Assistant voice API
```

### 7.1 Go Bridge Configuration

In Docker, `whatsapp-live-ai/go-bridge/config.docker.yaml` is used. The phone
whitelist and default outbound number are configured in the project root `.env`:

```dotenv
# Comma-separated. Empty allows all callers.
WHATSAPP_WHITELIST=+821012345678
WHATSAPP_WHITELIST_LIDS=33999732887554
WHATSAPP_OUTBOUND_NUMBER=+821012345678
```

These environment variables override the YAML values at startup. For local runs,
export them first (e.g. `set -a; source .env; set +a`) before launching the bridge.

| Item | Description |
|------|-------------|
| `WHATSAPP_WHITELIST` | Phone numbers allowed for auto-answer (comma-separated). Empty allows all calls |
| `WHATSAPP_WHITELIST_LIDS` | LID list used when there is no phone number mapping (comma-separated) |
| `WHATSAPP_OUTBOUND_NUMBER` | Number used when a `/call` request has no target |
| `auto_answer` | Automatically answer whitelisted calls |
| `reject_unknown` | Reject calls not on the whitelist |
| `python.ws_url` | Python pipeline WebSocket address |
| `control.listen` | Outbound call control API address |

### 7.2 Python Pipeline Configuration

`whatsapp-live-ai/python-pipeline/config.yaml`:

| Item | Description |
|------|-------------|
| `server.host` / `port` | WebSocket server address/port |
| `vad.*` | Speech detection sensitivity, end silence, barge-in |
| `stt.model` | `tiny`, `base`, `small`, `medium`, `large-v3` |
| `stt.language` | `auto`, `ko`, `en` |
| `tts.provider` | `piper` or `edge` |
| `tts.fallback_to_edge` | Use EdgeTTS if Piper fails |
| `llm.mode` | `spending`, `openai`, `ollama`, `custom` |
| `llm.url` | `http://chat-agent:5000/voice` in Spending mode |
| `session.save_transcript` | Whether to save call transcripts. Mind privacy |
| `hangup_phrases` | End the call if one of these phrases is included |

### 7.3 First Run and QR Pairing

```bash
docker compose up -d --build voice-pipeline whatsapp-bridge
docker compose logs -f whatsapp-bridge
```

Scan the QR code shown in the logs from your phone's WhatsApp → **Linked devices**. The session is stored in `whatsapp-live-ai/go-bridge/data/wa-voip.db`.

### 7.4 Call Flow

1. Incoming call → whitelist check → auto-answer
2. Go bridge sends 16kHz mono PCM over WebSocket
3. Python: VAD → STT → Brillianture Assistant voice API → TTS
4. When the user starts speaking, playback stops according to the barge-in setting

### 7.5 App Voice Calls (AgentChat via APNs)

WhatsApp uses an unofficial library and can be rejected at any time (see
§10, `Client outdated (405)`). The AgentChat iPhone app is the preferred path
for server-initiated voice calls: the server sends an Apple Push Notification,
the app opens voice mode for that session, and the conversation continues over
the existing `POST /voice` NDJSON flow (`voice_api.py`). STT/TTS stay on the
phone; there is no separate call screen.

```text
Trigger (e.g. daily brief)
   → POST /api/voice/call (8790)
   → APNs push (apns_push.py)
   → AgentChat app → voice mode → POST /voice
```

Setup:

1. Create an APNs key (.p8) in the Apple Developer portal and note its Key ID
   and your Team ID. A .p8 file can be downloaded only once — keep it safe.
2. Place it at `storage/apns/AuthKey_<KEYID>.p8` (`storage/` is gitignored
   and bind-mounted into the container).
3. Set these in `.env` and rebuild the agent (`docker compose up -d --build chat-agent`):

```dotenv
APNS_KEY_ID=<KEYID>
APNS_TEAM_ID=<TEAMID>
APNS_KEY_FILE=storage/apns/AuthKey_<KEYID>.p8
APNS_BUNDLE_ID=com.brillianture.agentchat
APNS_ENV=sandbox      # dev-built app; use production for TestFlight / App Store
APNS_PUSH_TYPE=alert  # alert (default) or voip (only with PushKit + CallKit in the app)
```

4. The app registers its device token once via `POST /api/push/register`
   (Bearer token required when `AGENT_API_TOKEN` is set). Tokens are stored in
   `storage/push_tokens.json`; tokens Apple reports as gone (HTTP 410) are
   removed automatically.

Verify:

```bash
curl -s -X POST http://<LAN-IP>:8790/api/voice/call \
  -H "Authorization: Bearer $AGENT_API_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"text": "Good morning, here is your schedule", "lang": "ko"}'
# → {"status": "ok", "pushed": 1, ...} — a banner should arrive on the phone.
# pushed 0 means no device token is registered yet; 503 means APNs is not configured.
```

Polling fallback (works without an Apple Developer membership): every
`POST /api/voice/call` also records a pending call
(`storage/voice_calls_pending.json`, 60-minute TTL, kept per session so one
user's brief cannot overwrite another's) before trying APNs.
The app checks `GET /api/voice/pending` from a background refresh task
(optionally `?session_id=user_assistant_<id>` for its own call) and
shows a local notification when a call is waiting, then clears it with
`POST /api/voice/pending/ack` after opening voice mode. Timing is not
guaranteed — iOS decides when the refresh runs — so this is a catch-up net,
not an alarm.

Daily brief: `announce_daily_update_by_call` in `chat_user_assistant.py`
(called from `process_user_assistant`) reads the compressed brief aloud.
`VOICE_DAILY_CALL_VIA_APP=1` sends it to the app instead of WhatsApp;
the default 0 keeps WhatsApp until the app's push + polling update is
verified. The app session is `user_assistant_<telegram_user_id>`.

Limit: the push wakes the app anywhere, but the voice session itself needs
the phone on the same LAN as the server (home Wi-Fi). It does not work away
from home without a VPN or a public endpoint.

---

## 8. Data Locations and Backup

| Path | Contents |
|------|----------|
| `storage/` | Wiki, projects, books, vector DB, Heartbeat state |
| `storage/common/wiki/` | Shared wiki Markdown |
| `storage/projects/` | Company project work |
| `storage/books/` | Book mode output |
| `sessions/` | Per-session `conversation.jsonl`, `thinking.md`, `tool_calls.jsonl`, `metadata.json` |
| `Business/Execution_Dashboard/` | Static HTML dashboard |
| `MEMORY.md`, `TOPICS.md` | Root memory/topic files |
| `kis_token.json`, `kis_token_real.json` | KIS access tokens |
| `whatsapp-live-ai/go-bridge/data/` | WhatsApp session SQLite |
| `whatsapp-live-ai/python-pipeline/logs/` | Call transcripts/logs |
| `whatsapp-live-ai/python-pipeline/voices/` | Piper voice models |
| Docker volumes | `mysql_data`, `redis_data`, `memgraph_data`, `memgraph_logs`, `qdrant_data`, `chroma_data`, `hf_cache` |

Backup example:

```bash
# Back up important data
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

> `.env`, token files, and the WhatsApp session DB contain sensitive information. Store backup files securely as well.

---

## 9. Security Checklist (required before publishing)

This project actively uses local LLMs and personal accounts. Be sure to check the following before publishing to a public repository.

### 9.1 Files You Must Never Commit

- `.env`
- `client_secret.json`
- `kis_token.json`, `kis_token_real.json`
- `whatsapp-live-ai/go-bridge/data/` (WhatsApp session)
- `whatsapp-live-ai/python-pipeline/logs/` (call transcripts)
- `sessions/`, `storage/`
- Personal memory (`MEMORY.md`, `TOPICS.md`) if it contains personal information
- Backup files (`*.tar.gz`)

Add to `.gitignore`:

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

### 9.2 Change Default Passwords

- Change the example accounts/passwords in `mysql/init.sql`.
- Change `SEARXNG_SECRET` in `docker-compose.yml`.
- Set strong values for `MYSQL_ROOT_PASSWORD` and `REDIS_PASSWORD` in `.env`.
- Replace the example password hash for the `admin` account as well.

### 9.3 Access Control

- Limit `ALLOWED_USERS` to the minimum number of people.
- Do not expose the voice API (`5001`), Streamlit (`8501`), or Agent HTTP API (`8790`) directly to the internet.
- If external exposure is needed, add a reverse proxy + TLS + authentication.
- `safe_bash`, `write_file`, `order_domestic_stock_cash`, etc. are powerful tools. Do not grant permissions to untrusted users.
- Run Docker containers as a non-root user and minimize the scope of host file mounts.

### 9.4 External Services

- KIS live keys have real order permissions. Validate with paper trading first.
- WhatsApp integration uses an unofficial library and carries a risk of account restrictions.
- Issue Google/Notion/Naver/Kakao tokens with minimum privileges.
- Call transcripts and session logs may contain personal information. Decide on retention periods and access permissions.

### 9.5 License

This project is released under the [MIT License](LICENSE). See the `LICENSE` file for the full text.

---

## 10. Troubleshooting

### Ollama Connection Failure

Symptoms: `Connection refused`, `model not found`, `timed out`

Check:

```bash
# On the host
ollama list
curl http://localhost:11434/api/tags

# Inside the Docker container
docker compose exec chat-agent curl http://host.docker.internal:11434/api/tags
```

Fix:

- Confirm that `OLLAMA_HOST` is an address reachable from Docker
- When using Ollama on another Mac, use the LAN IP instead of the `169.254.x.x` link-local address
- Check the `LLM_SERVER_STUDIO_HOST` or `STUDIO_OLLAMA_URL` setting
- Confirm that the model name exactly matches the actual tag (`ollama list`)

### `host.docker.internal` Does Not Resolve

- It is provided by default on Docker Desktop (macOS/Windows).
- On Linux, check the `extra_hosts` setting in `docker-compose.yml`.
- If it still does not work, use the host's LAN IP directly.

### MySQL Connection Failure

Symptoms: `Access denied`, `Unknown database`

Check:

```bash
docker compose logs mysql
docker compose exec mysql mysql -uroot -p
```

Fix:

- Confirm that `MYSQL_ROOT_PASSWORD` is not empty
- Confirm that `MYSQL_DATABASE` is `spending_manager`
- An existing volume may still contain an old password → back up, then `docker compose down -v`
- Confirm that the hardcoded accounts in `mysql/init.sql` do not conflict with the environment variables

### MySQL initialization is not applied

Symptom: You edited init.sql, but tables or accounts do not change, or MySQL access is denied.
Cause: Once the MySQL volume is created, init.sql is not run again. db.py connects as root, not as app_user.
Fix: Run docker compose down -v and start again. This deletes existing data, so back it up first. Check that MYSQL_ROOT_PASSWORD is set in .env and that MYSQL_ROOT_HOST=% is present in the MySQL service in docker-compose.yml.

### MySQL Access denied

Check that MYSQL_ROOT_PASSWORD in .env matches the actual MySQL root password. MYSQL_USER / MYSQL_PASSWORD are only for container initialization, not for the app connection.

### Do not expose the .env API

If AGENT_API_TOKEN is empty, GET/PUT /api/env are refused with 401 (fail-closed). To read or write .env through the API, set a token — and do not expose port 8790 externally.

### Redis Authentication Error

Symptoms: `NOAUTH`, `WRONGPASS`

- Confirm that `REDIS_PASSWORD` is set
- Confirm that `REDIS_URL` is in the form `redis://:<PASSWORD>@redis:6379/0`
- For local runs, use `redis://localhost:6379/0` or a URL that includes authentication

### Google Authentication Error

Symptoms: `invalid_grant`, `client_secret.json not found`

- Confirm that `client_secret.json` is in the project root
- Confirm that `GOOGLE_TOKEN_JSON` is valid JSON
- If the refresh token has expired or been revoked, clear the token and reauthenticate
- In Docker, issuing the token on the host and putting it in `.env` is recommended

### `.env` Changes Are Not Reflected in the Container

- Docker Compose injects environment variables when the container is created. Recreate the container after changing `.env`.

```bash
docker compose up -d --force-recreate chat-agent
```

- Values changed in the Streamlit settings screen are written directly to the bind-mounted `.env`.

### Port Conflicts

| Port | Service |
|------|---------|
| 3306 | MySQL |
| 6379 | Redis (not exposed on the host by default) |
| 7687 | Memgraph |
| 8888 | SearXNG |
| 8501 | Streamlit |
| 8000 | HTML server |
| 5001 | Voice API (host) |
| 3000 | Memgraph Lab |

To change a port in use, modify `ports` in `docker-compose.yml`.

### SearXNG Search Fails

- Confirm that `WEB_SEARCH_HOST` is `http://searxng:8080/search` inside Docker
- Confirm that it is `http://localhost:8888/search` locally
- Confirm that `formats` in `searxng/settings.yml` includes `json`
- Confirm that `server.limiter: false`
- Check `docker compose logs searxng`

### WhatsApp Calls Do Not Respond

- Confirm that the caller's number is in `whitelist` in the correct format (`+82...`)
- Confirm that QR pairing is complete
- `docker compose logs -f whatsapp-bridge voice-pipeline`
- Confirm that `python.ws_url` uses the container name (`ws://voice-pipeline:8765/audio`)
- Confirm that the Python pipeline's `llm.mode` is `spending` and `url` is `http://chat-agent:5000/voice`

### WhatsApp Bridge Fails with `Client outdated (405)`

Symptoms: the bridge logs `Client outdated (405) connect failure (client version: 2.3000.xxxxxxxxxx)`, then `whatsapp disconnected`, and exits with `not connected` after 60 seconds.

Cause: WhatsApp rejects the WhatsApp Web client version baked into the pinned hypermeow library (`whatsapp-live-ai/go-bridge/go.mod`). WhatsApp raises the minimum accepted version every few weeks, so any pinned version eventually goes stale.

Fix: update the libraries and rebuild. Use `@main`, not `@latest` — all hypermeow version tags are retracted.

```bash
cd whatsapp-live-ai/go-bridge
docker run --rm -v "$PWD:/src" -w /src golang:1.26-alpine sh -c "go get github.com/polymorfa/hypermeow@main github.com/purpshell/meowcaller@main && go mod tidy"
cd ../..
docker compose up -d --build whatsapp-bridge
docker compose logs -f whatsapp-bridge
```

No QR re-pairing is needed: the session lives in the `/data` volume and survives the rebuild.

Prevention: since Dec 2026 the bridge fetches the current WhatsApp Web version from `web.whatsapp.com` on every start (`whatsapp.go`: `GetLatestVersion` + `SetWAVersion`, falling back to the bundled version), so a stale pinned version no longer causes a 405. The library itself still needs an occasional bump when WhatsApp changes the protocol.

### Build Is Too Slow or Runs Out of Memory

- Set Docker Desktop memory to 8GB or more
- The first build may take a while because it downloads the `sentence-transformers` model
- On Apple Silicon, check whether ARM64 images are used

### `client_secret.json` Was Included in Git

```bash
git rm --cached client_secret.json
```

Then delete/reissue the OAuth client in the Google Cloud Console. Secrets that have already been exposed are not safe even after removal from Git history.

---

## 11. Development and Testing

### Python Syntax Check

```bash
python -m compileall -q .
```

### WhatsApp Pipeline Tests

```bash
cd whatsapp-live-ai/python-pipeline
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -t . -v
```

### Go Bridge Checks

```bash
cd whatsapp-live-ai/go-bridge
go vet ./...
go build -o bridge .
```

### Key Development Points

- Adding a tool: implement the function in `chat_agent_tools.py` → register it in `TOOL_MAP` in `chat_tool_map.py` → add the tool schema in `shared_env.py` if needed
- Adding an agent: add a profile to `DEFAULT_AGENT_CONFIGS` in `llm_agent_config.py`
- Adding a Telegram command: write a handler in `chat_telegram_handlers.py` → register a `CommandHandler` in `chat_bot_service.py`
- Schema changes: modify `mysql/init.sql`, then initialize with a new volume
- Tool safety: review the categories/validation rules in `tool_validator.py`

---

## 12. License and Contributing

### License

This project is released under the [MIT License](LICENSE). See the `LICENSE` file for the full text.

### Contributing

1. Discuss changes in an issue.
2. Confirm that no personal keys/tokens/phone numbers/account information are included.
3. Keep changes small and update related documentation together.
4. Include tests or reproduction steps in the PR.

### Final Checklist Before Publishing

- [ ] Is `.env` not committed?
- [ ] Have `client_secret.json` and `kis_token*.json` been removed?
- [ ] Are the WhatsApp session DB and call logs excluded?
- [ ] Have the example passwords in `mysql/init.sql` been changed?
- [ ] Has `SEARXNG_SECRET` been changed?
- [ ] Are `ALLOWED_USERS` and the phone number whitelist restricted to actual values?
- [ ] Are the example values in the README not real secrets?
- [ ] Has a `LICENSE` file been added?
- [ ] Have all exposed keys been reissued?

---

## 13. Open Source Dependencies

This project builds on many open-source components. Major ones:

| Component | Role | License | Source |
|-----------|------|---------|--------|
| Ollama | Local LLM runtime | MIT | https://github.com/ollama/ollama |
| MySQL | Relational database | GPL-2.0 | https://www.mysql.com/ |
| Redis | In-memory store / locks | BSD-3-Clause | https://redis.io/ |
| Memgraph | Knowledge graph | BSL 1.1 | https://memgraph.com/ |
| Qdrant | Vector store | Apache-2.0 | https://qdrant.tech/ |
| SearXNG | Meta search engine | AGPL-3.0 | https://github.com/searxng/searxng |
| Streamlit | Web UI | Apache-2.0 | https://streamlit.io/ |
| ComfyUI | Image/video generation | GPL-3.0 | https://github.com/comfyanonymous/ComfyUI |
| whatsmeow | WhatsApp bridge (Go) | MPL-2.0 | https://github.com/tulir/whatsmeow |
| Faster-Whisper | Speech-to-text | MIT | https://github.com/SYSTRAN/faster-whisper |
| Piper | Text-to-speech | MIT | https://github.com/rhasspy/piper |
| Chrome DevTools Protocol | Browser automation | BSD-3-Clause | https://chromedevtools.github.io/devtools-protocol/ |

The full Python dependency list is in `requirements.txt`. Go module dependencies for the WhatsApp bridge are in `whatsapp-live-ai/go-bridge/go.mod`. Each dependency is governed by its own license; review them before redistributing.

---

## 14. Mac App (Brillianture Assistant)

The repository includes a native macOS client, `mac_app/Brillianture Assistant-1.0.0.dmg`. It talks to the Agent HTTP API (port 8790) and lets you control the agent from the Mac desktop.

### Install

1. Open `mac_app/Brillianture Assistant-1.0.0.dmg`.
2. Drag **Brillianture Assistant** into `Applications`.
3. Launch it from `Applications`. If macOS blocks it, allow it in **System Settings → Privacy & Security**.
4. In the app settings, set:
   - Server URL: `http://<host>:8790` (e.g. `http://localhost:8790` or your Mac's LAN IP)
   - Token: the value of `AGENT_API_TOKEN` (if set)

### Requirements

- The Agent HTTP API must be running (`agent_http_api.py`, port 8790). In Docker it is exposed on host port 8790.
- For access from another Mac, set `AGENT_API_HOST=0.0.0.0` and a non-empty `AGENT_API_TOKEN` in `.env`, then restart the container. Never expose the API without a token.
