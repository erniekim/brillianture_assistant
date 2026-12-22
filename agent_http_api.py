"""
agent_http_api.py
=================
Thin HTTP/JSON control API for the Brillianture chat agent.

This module must run **inside** the agent process so it can directly reuse
the shared queues, filesystem, and Streamlit session state from ``shared_env``
already initialized by ``chat_agent.py``.

How to Run
----------
1) Agent integration (recommended): In ``chat_agent.py``::

       from agent_http_api import start_agent_http_api
       start_agent_http_api()

2) Standalone execution (for debugging)::

       AGENT_BASE_DIR=/path/to/brillianture_assistant python3 agent_http_api.py

Environment Variables
---------------------
AGENT_API_HOST       Bind address (default: 127.0.0.1)
AGENT_API_PORT       Port (default: 8790)
AGENT_API_TOKEN      When set, requires Bearer authentication for all APIs (except /api/health).
                     If unset, /api/env requests are rejected with 401.
AGENT_BASE_DIR       Path to the agent repository (default: directory containing this file)
OPENAI_PROXY_SERVER  Target server name for the /v1 proxy (default: studio = Mac Studio)
OPENAI_PROXY_MODEL   Default model when ``model`` is omitted from the request
OPENAI_PROXY_TIMEOUT Upstream timeout in seconds (default: 600)

OpenAI-Compatible LLM Serving
-----------------------------
This server proxies Mac Studio Ollama directly using the OpenAI specification.
Other applications can use the Mac Studio LLM directly by configuring the OpenAI SDK as follows::

    from openai import OpenAI
    client = OpenAI(base_url="http://<this-server-IP>:8790/v1", api_key=AGENT_API_TOKEN)
    client.chat.completions.create(model="qwen3.5:27b", messages=[...])

Supported endpoints: ``GET /v1/models``, ``GET /v1/models/{id}``,
``POST /v1/chat/completions``, ``POST /v1/completions``, ``POST /v1/embeddings``.
When ``stream=true``, responses stream directly via SSE.

Security
--------
Loopback-only by default. To allow apps on other Macs over the LAN to connect,
you must configure both ``AGENT_API_HOST=0.0.0.0`` and ``AGENT_API_TOKEN``.
Do not expose this server externally without a token, as it can read and write ``.env`` values.
If no token is set, ``GET /api/env`` and ``PUT /api/env/{key}`` are rejected with 401 (fail-closed).
Other endpoints continue to work without a token.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

API_VERSION = "1.0.0"
API_THREAD_NAME = "agent-api-chat"
DEFAULT_PORT = 8790
DEFAULT_OPENAI_SERVER = "studio"
MAX_BODY_BYTES = 8 * 1024 * 1024
MAX_HISTORY_ITEMS = 20
MAX_JOBS = 200

BASE_DIR = os.getenv("AGENT_BASE_DIR") or os.path.dirname(os.path.abspath(__file__))
PROJECTS_DIR = os.path.join(BASE_DIR, "storage", "projects")
ENV_PATH = os.path.join(BASE_DIR, ".env")


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------
def _now() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _safe_importSharedEnv():
    import shared_env  # noqa: F401
    return shared_env


def _extract_chat_message(item):
    """web_ui._extract_chat_message 과 같은 규격으로 메시지를 정규화한다."""
    role, message = "", ""
    if isinstance(item, dict):
        role = str(item.get("role", "")).lower()
        message = item.get("content", "")
        if role in ("tool", "function"):
            return "", ""
    elif isinstance(item, (tuple, list)) and len(item) >= 2:
        role = str(item[0]).lower()
        message = item[1]
    elif isinstance(item, str):
        role = "assistant"
        message = item
    elif hasattr(item, "role") or hasattr(item, "content"):
        role = str(getattr(item, "role", "") or "").lower()
        message = getattr(item, "content", "") or ""
        if role in ("tool", "function"):
            return "", ""
    return role, message


def _history_to_json(history) -> list:
    out = []
    for item in history or []:
        role, content = _extract_chat_message(item)
        if role in ("user", "assistant") and content and str(content).strip():
            out.append({"role": role, "content": str(content)})
    return out[-MAX_HISTORY_ITEMS:]


def _jsonable_history(history) -> list:
    """run_managed_agent 가 반환한 임의의 history 객체를 JSON 안전 형태로 변환."""
    return _history_to_json(history)


def _format_env_value(value: str) -> str:
    """web_ui._format_env_value 와 동일: 필요 시 .env 값에 큰따옴표 적용."""
    if value == "" or re.search(r'[\s#"\'\\]', value):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def update_env_var(key: str, value: str) -> None:
    """web_ui.update_env_var 와 동일하게 .env 파일을 in-place 로 갱신한다."""
    try:
        with open(ENV_PATH, "r", encoding="utf-8") as f:
            lines = f.readlines()

        pattern = re.compile(rf"^\s*{re.escape(key)}\s*=")
        formatted = f"{key}={_format_env_value(value)}\n"

        replaced = False
        new_lines = []
        for line in lines:
            if pattern.match(line):
                if not replaced:
                    new_lines.append(formatted)
                    replaced = True
            else:
                new_lines.append(line)

        if not replaced:
            if new_lines and not new_lines[-1].endswith("\n"):
                new_lines[-1] += "\n"
            new_lines.append(formatted)

        with open(ENV_PATH, "w", encoding="utf-8") as f:
            f.writelines(new_lines)
    except Exception as e:
        print(f"⚠️ [AgentAPI] .env '{key}' 저장 실패: {e}")

    os.environ[key] = value


def _strip_goal_header(text: str) -> str:
    return re.sub(r"^#+\s*Project Goal\s*", "", text or "", flags=re.IGNORECASE).strip()


def _read_text(path: str, default: str = "") -> str:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return default


def _load_tasks(project_dir: str) -> list:
    """칸반/태스크 JSON 로드. KANBAN_BOARD.json 을 우선, 01_TASKS.json 은 fallback."""
    for name in ("KANBAN_BOARD.json", "01_TASKS.json"):
        path = os.path.join(project_dir, name)
        if not os.path.exists(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                tasks = data.get("tasks", [])
            elif isinstance(data, list):
                tasks = data
            else:
                tasks = []
            return tasks if isinstance(tasks, list) else []
        except Exception:
            return []
    return []


def _project_summary(project_id: str, business_active: bool) -> dict:
    path = os.path.join(PROJECTS_DIR, project_id)
    goal = _strip_goal_header(_read_text(os.path.join(path, "00_GOAL.md")))
    tasks = _load_tasks(path)

    total = len(tasks)
    done = sum(1 for t in tasks if str(t.get("status", "")).upper() == "DONE")
    in_progress = sum(1 for t in tasks if str(t.get("status", "")).upper() == "IN_PROGRESS")
    todo = total - done - in_progress
    progress = int((done / total) * 100) if total else 0

    artifacts = []
    try:
        for fname in sorted(os.listdir(path)):
            if fname.endswith(".md") and fname not in ("00_GOAL.md", "final_report.md"):
                fpath = os.path.join(path, fname)
                artifacts.append({
                    "name": fname,
                    "size": os.path.getsize(fpath),
                    "updated_at": datetime.fromtimestamp(os.path.getmtime(fpath)).strftime("%Y-%m-%dT%H:%M:%S"),
                })
    except OSError:
        pass

    created = datetime.fromtimestamp(os.path.getctime(path)).strftime("%Y-%m-%dT%H:%M:%S")
    updated = datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%dT%H:%M:%S")

    return {
        "id": project_id,
        "name": project_id,
        "goal": goal,
        "created_at": created,
        "updated_at": updated,
        "business_active": bool(business_active),
        "tasks_total": total,
        "tasks_done": done,
        "tasks_in_progress": in_progress,
        "tasks_todo": todo,
        "progress_pct": progress,
        "has_final_report": os.path.exists(os.path.join(path, "final_report.md")),
        "artifacts": [a["name"] for a in artifacts],
    }


def _list_projects() -> list:
    if not os.path.isdir(PROJECTS_DIR):
        return []
    ids = sorted(
        [f for f in os.listdir(PROJECTS_DIR) if f.startswith("proj_") and os.path.isdir(os.path.join(PROJECTS_DIR, f))],
        reverse=True,
    )
    shared_env = _safe_importSharedEnv()
    business_active = bool(getattr(shared_env.shared_business_mode, "value", False))
    return [_project_summary(pid, business_active) for pid in ids]


# ---------------------------------------------------------------------------
# Redis lock thread-localization
# ---------------------------------------------------------------------------
def _install_thread_aware_locks() -> bool:
    """API 스레드에서만 专用 Redis 락을 쓰도록 치환한다.

    ``get_llm_locks()`` 가 만드는 ``redis.asyncio`` 클라이언트는 처음 사용된
    이벤트 루프에 바인딩된다. Streamlit 루프와 API 잡 루프가 같은 클라이언트를
    공유하면 "attached to a different loop" 오류가 나므로, API 스레드에는
    별도 클라이언트/락을 주입한다.
    """
    try:
        import aioredis  # redis.asyncio
        import llm_agent_config

        original = llm_agent_config.get_llm_locks
        holder: dict = {}

        def _get_locks():
            if threading.current_thread().name == API_THREAD_NAME:
                if "locks" not in holder:
                    is_in_container = os.path.dirname(os.path.abspath(llm_agent_config.__file__)) == "/app"
                    if is_in_container:
                        redis_url = os.environ["REDIS_URL"]
                    else:
                        redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
                    holder["locks"] = llm_agent_config.DynamicLLMLocks(
                        aioredis.from_url(redis_url, decode_responses=True),
                        timeout=300,
                    )
                return holder["locks"]
            return original()

        patched = 0
        for mod in list(sys.modules.values()):
            if mod is None:
                continue
            try:
                if getattr(mod, "get_llm_locks", None) is not None:
                    mod.get_llm_locks = _get_locks
                    patched += 1
            except Exception:
                continue
        print(f"🔒 [AgentAPI] thread-aware LLM locks 설치 완료 ({patched} modules)")
        return True
    except Exception as e:
        print(f"⚠️ [AgentAPI] thread-aware LLM locks 설치 실패: {e}")
        return False


# ---------------------------------------------------------------------------
# API server
# ---------------------------------------------------------------------------
class AgentAPIServer:
    def __init__(self, host: str = "127.0.0.1", port: int = DEFAULT_PORT, token: str = ""):
        self.host = host
        self.port = int(port)
        self.token = token or ""
        self.httpd = None
        self._loop = None
        self._loop_thread = None
        self._jobs: dict[str, dict] = {}
        self._jobs_lock = threading.Lock()
        self._started = False

    # -- Lifecycle ----------------------------------------------------------
    def start(self) -> None:
        if self._started:
            return
        self._install_locks()
        self._loop_thread = threading.Thread(target=self._run_loop, name=API_THREAD_NAME, daemon=True)
        self._loop_thread.start()

        self.httpd = ThreadingHTTPServer((self.host, self.port), AgentAPIHandler)
        self.httpd.daemon_threads = True
        self.httpd.api = self  # type: ignore[attr-defined]
        server_thread = threading.Thread(target=self.httpd.serve_forever, name="agent-api-http", daemon=True)
        server_thread.start()
        self._started = True

        bind_warn = ""
        if self.host in ("0.0.0.0", "::", ""):
            bind_warn = " (LAN 노출 모드)" + ("" if self.token else " — ⚠️ 토큰이 설정되지 않았습니다!")
        print(f"🌐 [AgentAPI] http://{self.host}:{self.port} 에서 제어 API 시작{bind_warn}", flush=True)

    def stop(self) -> None:
        try:
            if self.httpd:
                self.httpd.shutdown()
                self.httpd.server_close()
        except Exception:
            pass
        try:
            if self._loop:
                self._loop.call_soon_threadsafe(self._loop.stop)
        except Exception:
            pass
        self._started = False

    def _install_locks(self) -> None:
        _install_thread_aware_locks()

    def _run_loop(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    # -- Chat jobs -----------------------------------------------------------
    def submit_chat(self, payload: dict) -> str:
        job_id = uuid.uuid4().hex
        job = {
            "job_id": job_id,
            "status": "queued",
            "message": str(payload.get("message", "") or ""),
            "history": _history_to_json(payload.get("history") or []),
            "session_id": payload.get("session_id"),
            "server_name": payload.get("server_name"),
            "model": payload.get("model"),
            "progress": [],
            "reply": "",
            "reply_history": [],
            "error": None,
            "created_at": _now(),
            "updated_at": _now(),
        }
        with self._jobs_lock:
            self._jobs[job_id] = job
            self._prune_jobs()

        asyncio.run_coroutine_threadsafe(self._chat_coro(job), self._loop)
        return job_id

    def get_job(self, job_id: str):
        with self._jobs_lock:
            return self._jobs.get(job_id)

    def cancel_job(self, job_id: str) -> bool:
        # Running jobs cannot be force-cancelled; only queued jobs are cancelled.
        job = self.get_job(job_id)
        if not job:
            return False
        if job.get("status") in ("queued", "running"):
            job["status"] = "cancelled"
            job["error"] = "cancelled by user"
            job["updated_at"] = _now()
            return True
        return False

    def _prune_jobs(self) -> None:
        if len(self._jobs) <= MAX_JOBS:
            return
        finished = [k for k, v in self._jobs.items() if v.get("status") in ("done", "error", "cancelled")]
        for key in finished[: max(0, len(self._jobs) - MAX_JOBS)]:
            self._jobs.pop(key, None)

    async def _chat_coro(self, job: dict) -> None:
        job["status"] = "running"
        job["updated_at"] = _now()

        class _StatusProxy:
            async def edit_text(self, text, parse_mode=None):
                clean = str(text or "").replace("<b>", "").replace("</b>", "").strip()
                if clean:
                    job["progress"].append({"ts": _now(), "text": clean})
                    job["updated_at"] = _now()

        try:
            shared_env = _safe_importSharedEnv()
            from llm_agent_config import get_agent_config
            from chat_agent_runners import run_managed_agent

            cfg = get_agent_config("chat")
            server_name = job.get("server_name") or cfg.server_name
            model = job.get("model") or cfg.model

            locks = shared_env.get_llm_locks()
            async with locks[server_name]:
                reply, history = await run_managed_agent(
                    user_input=job["message"],
                    history=list(job.get("history") or []),
                    status_msg=_StatusProxy(),
                    model=model,
                    user_id="mac_app",
                    image_bytes=None,
                    session_id=job.get("session_id"),
                )

            job["reply"] = reply or ""
            job["reply_history"] = _jsonable_history(history)
            job["status"] = "done"
        except Exception as e:
            job["status"] = "error"
            job["error"] = f"{type(e).__name__}: {e}"
        finally:
            job["updated_at"] = _now()

    # -- Config / environment --------------------------------------------------------
    def get_config(self) -> dict:
        import i18n
        from llm_agent_config import DEFAULT_AGENT_CONFIGS, get_agent_config, get_server_host

        agents = []
        for name in DEFAULT_AGENT_CONFIGS.keys():
            cfg = get_agent_config(name)
            agents.append({
                "name": name,
                "server_name": cfg.server_name,
                "model": cfg.model,
                "host": cfg.host,
                "resolved_host": cfg.resolved_host,
                "temperature": cfg.temperature,
                "num_ctx": cfg.num_ctx,
            })

        server_names = sorted(
            set(
                [get_server_host(k) for k in DEFAULT_AGENT_CONFIGS if get_server_host(k) in ("mini", "studio", "local")]
                + ["mini", "studio", "local"]
            )
        )
        chat_cfg = get_agent_config("chat")
        return {
            "language": i18n.get_language(),
            "agent": {"name": "chat", "server_name": chat_cfg.server_name, "model": chat_cfg.model},
            "agents": agents,
            "server_names": server_names,
            "features": FEATURES,
        }

    def set_language(self, language: str) -> dict:
        import i18n

        lang = i18n.normalize_language(language)
        i18n.set_language(lang)
        update_env_var("LANGUAGE", lang)
        try:
            from dotenv import load_dotenv
            load_dotenv(ENV_PATH, override=True)
        except Exception:
            pass
        return {"language": lang}

    def get_env(self) -> list:
        import dotenv

        values = dotenv.dotenv_values(ENV_PATH)
        return [{"key": k, "value": values.get(k, "") or ""} for k in values if k]

    def set_env(self, key: str, value: str) -> dict:
        if not key or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
            raise ValueError("invalid env key")
        update_env_var(key, value)
        return {"key": key, "value": value}

    def set_agent_config(self, name: str, payload: dict) -> dict:
        from llm_agent_config import DEFAULT_AGENT_CONFIGS, get_agent_config

        norm = str(name or "").strip().lower()
        if norm not in DEFAULT_AGENT_CONFIGS:
            raise ValueError(f"unknown agent: {name}")

        server_name = str(payload.get("server_name", "") or "").strip()
        model = str(payload.get("model", "") or "").strip()
        num_ctx = payload.get("num_ctx")

        if server_name:
            update_env_var(f"AGENT_{norm.upper()}_SERVER", server_name)
            os.environ[f"AGENT_{norm.upper()}_SERVER"] = server_name
        if model:
            update_env_var(f"AGENT_{norm.upper()}_MODEL", model)
            os.environ[f"AGENT_{norm.upper()}_MODEL"] = model

        key_ctx = f"AGENT_{norm.upper()}_NUM_CTX"
        if num_ctx is not None and str(num_ctx).strip():
            update_env_var(key_ctx, str(num_ctx).strip())
            os.environ[key_ctx] = str(num_ctx).strip()
        else:
            if key_ctx in os.environ:
                del os.environ[key_ctx]
            # remove the remaining key from .env
            try:
                with open(ENV_PATH, "r", encoding="utf-8") as f:
                    lines = f.readlines()
                lines = [ln for ln in lines if not re.match(rf"^\s*{re.escape(key_ctx)}\s*=", ln)]
                with open(ENV_PATH, "w", encoding="utf-8") as f:
                    f.writelines(lines)
            except Exception:
                pass

        try:
            from dotenv import load_dotenv
            load_dotenv(ENV_PATH, override=True)
        except Exception:
            pass
        cfg = get_agent_config(norm)
        return {
            "name": norm,
            "server_name": cfg.server_name,
            "model": cfg.model,
            "host": cfg.host,
            "resolved_host": cfg.resolved_host,
            "temperature": cfg.temperature,
            "num_ctx": cfg.num_ctx,
        }

    # -- Projects ---------------------------------------------------------
    def list_projects(self) -> list:
        return _list_projects()

    def get_project(self, project_id: str) -> dict:
        path = os.path.join(PROJECTS_DIR, project_id)
        if not os.path.isdir(path):
            raise LookupError("project not found")
        summary = _project_summary(project_id, self._business_active())
        summary["tasks"] = _load_tasks(path)
        summary["final_report"] = (
            _read_text(os.path.join(path, "final_report.md")) or None
            if os.path.exists(os.path.join(path, "final_report.md"))
            else None
        )
        summary["artifact_files"] = []
        for art in summary.get("artifacts", []):
            fpath = os.path.join(path, art)
            summary["artifact_files"].append({
                "name": art,
                "content": _read_text(fpath),
            })
        return summary

    def create_project(self, goal: str) -> dict:
        goal = str(goal or "").strip()
        if not goal:
            raise ValueError("goal is required")
        shared_env = _safe_importSharedEnv()
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        project_id = f"proj_{timestamp}"
        path = os.path.join(PROJECTS_DIR, project_id)
        os.makedirs(path, exist_ok=True)
        with open(os.path.join(path, "00_GOAL.md"), "w", encoding="utf-8") as f:
            f.write(f"# Project Goal\n\n{goal}\n")
        shared_env.shared_business_mode.value = True
        shared_env.input_queue.put({
            "input": goal,
            "project_dir": path,
            "is_new": True,
        })
        return _project_summary(project_id, True)

    def start_project(self, project_id: str) -> dict:
        path = os.path.join(PROJECTS_DIR, project_id)
        if not os.path.isdir(path):
            raise LookupError("project not found")
        goal = _strip_goal_header(_read_text(os.path.join(path, "00_GOAL.md")))
        if not goal:
            raise ValueError("goal not found")
        shared_env = _safe_importSharedEnv()
        shared_env.shared_business_mode.value = True
        shared_env.input_queue.put({"input": goal, "project_dir": path})
        return {"ok": True, "business_mode": True, "project_id": project_id}

    def stop_project(self, project_id: str) -> dict:
        shared_env = _safe_importSharedEnv()
        shared_env.shared_business_mode.value = False
        return {"ok": True, "business_mode": False, "project_id": project_id}

    def _business_active(self) -> bool:
        try:
            shared_env = _safe_importSharedEnv()
            return bool(shared_env.shared_business_mode.value)
        except Exception:
            return False

    # -- Company agents -------------------------------------------------
    def list_agents(self) -> list:
        import company_agents
        return company_agents.load_agents()

    def add_agent(self, payload: dict) -> dict:
        import company_agents
        agents = company_agents.load_agents()
        existing = {a["key"] for a in agents}
        norm_key = company_agents.normalize_key(payload.get("key"))
        if not norm_key:
            raise ValueError("key is required")
        if norm_key in existing:
            raise ValueError(f"agent already exists: {norm_key}")

        base_name = str(payload.get("name", "") or "").strip() or norm_key.upper()
        base_dept = str(payload.get("dept", "") or "").strip()
        base_role = str(payload.get("role_desc", "") or "").strip()
        agents.append({
            "key": norm_key,
            "name": base_name,
            "name_en": str(payload.get("name_en", "") or "").strip() or base_name,
            "avatar": str(payload.get("avatar", "") or "").strip() or "🤖",
            "dept": base_dept,
            "dept_en": str(payload.get("dept_en", "") or "").strip() or base_dept,
            "role_desc": base_role,
            "role_desc_en": str(payload.get("role_desc_en", "") or "").strip() or base_role,
            "is_ceo": False,
            "enabled": bool(payload.get("enabled", True)),
            "capabilities": company_agents.normalize_capabilities(payload.get("capabilities", "")),
            "prompt": str(payload.get("prompt", "") or "").strip() or f"You are a professional {norm_key.upper()}.",
        })
        company_agents.save_agents(agents)
        return company_agents.normalize_agent(agents[-1])

    def update_agent(self, key: str, payload: dict) -> dict:
        import company_agents
        agents = company_agents.load_agents()
        idx = next((i for i, a in enumerate(agents) if a["key"] == key), None)
        if idx is None:
            raise LookupError("agent not found")
        agent = agents[idx]
        base_name = str(payload.get("name", "") or "").strip() or key.upper()
        base_dept = str(payload.get("dept", "") or "").strip()
        base_role = str(payload.get("role_desc", "") or "").strip()
        agent["name"] = base_name
        agent["name_en"] = str(payload.get("name_en", "") or "").strip() or base_name
        agent["avatar"] = str(payload.get("avatar", "") or "").strip() or "🤖"
        agent["dept"] = base_dept
        agent["dept_en"] = str(payload.get("dept_en", "") or "").strip() or base_dept
        agent["role_desc"] = base_role
        agent["role_desc_en"] = str(payload.get("role_desc_en", "") or "").strip() or base_role
        agent["enabled"] = bool(payload.get("enabled", agent.get("enabled", True)))
        if "capabilities" in payload:
            agent["capabilities"] = company_agents.normalize_capabilities(payload.get("capabilities"))
        agent["prompt"] = str(payload.get("prompt", "") or "").strip() or f"You are a professional {key.upper()}."
        company_agents.save_agents(agents)
        return company_agents.normalize_agent(agent)

    def delete_agent(self, key: str) -> dict:
        import company_agents
        agents = company_agents.load_agents()
        target = next((a for a in agents if a["key"] == key), None)
        if target is None:
            raise LookupError("agent not found")
        if target.get("is_ceo"):
            raise ValueError("CEO agent cannot be deleted")
        remaining = [a for a in agents if a["key"] != key]
        company_agents.save_agents(remaining)
        return {"ok": True}

    # -- Sessions -------------------------------------------------------------<|end|><|start|>startup to=bash<|channel|>analysis <|constrain|>xml<|message|><rfl:parameter name="command">
    def list_sessions(self) -> list:
        shared_env = _safe_importSharedEnv()
        return shared_env.SessionManager.list_sessions()

    def get_session(self, session_id: str) -> dict:
        shared_env = _safe_importSharedEnv()
        data = shared_env.SessionManager.load_session(session_id)
        if data is None:
            raise LookupError("session not found")
        return data

    # -- App push -------------------------------------------------------------
    def register_push_token(self, payload: dict) -> dict:
        import apns_push

        config = apns_push.get_config()
        return apns_push.register_token(
            config["token_store"],
            payload.get("device_token", ""),
            platform=str(payload.get("platform", "ios") or "ios"),
            bundle_id=str(payload.get("bundle_id", "") or ""),
        )

    def place_app_voice_call(self, payload: dict) -> dict:
        import apns_push
        import voice_call_pending

        text = str(payload.get("text", "") or "").strip()
        if not text:
            raise ValueError("text is required")
        session_id = str(payload.get("session_id", "") or "").strip() or str(uuid.uuid4())
        lang = str(payload.get("lang", "ko") or "ko").strip() or "ko"
        # Always record a pending call first: the app polls for it in the
        # background (polling fallback), and APNs is the fast path on top.
        voice_call_pending.record_call(
            voice_call_pending.default_store_path(), session_id, text, lang=lang
        )
        config = apns_push.get_config()
        result = apns_push.send_voice_call(config, session_id, text, lang=lang)
        out = {
            "status": "ok",
            "session_id": session_id,
            "pending": True,
            "pushed": result.get("pushed", 0),
            "failed": result.get("failed", 0),
            "removed": result.get("removed", []),
        }
        # APNs is best-effort: the pending record above is the delivery
        # guarantee (polling), so an APNs failure is a warning, not a 503.
        if result.get("status") == "error":
            out["warning"] = result.get("error", "apns failed")
        elif result.get("warning"):
            out["warning"] = result["warning"]
        return out

    def get_pending_voice_call(self, session_id: str | None = None) -> dict:
        import voice_call_pending

        pending = voice_call_pending.get_pending(
            voice_call_pending.default_store_path(), session_id=session_id
        )
        return {"pending": pending}

    def ack_pending_voice_call(self, payload: dict) -> dict:
        import voice_call_pending

        session_id = str(payload.get("session_id", "") or "").strip()
        if not session_id:
            raise ValueError("session_id is required")
        acked = voice_call_pending.ack_call(
            voice_call_pending.default_store_path(), session_id
        )
        return {"status": "ok", "acked": acked}

    # -- Health -------------------------------------------------------------
    def health(self) -> dict:
        try:
            import i18n
            from llm_agent_config import get_agent_config
            chat_cfg = get_agent_config("chat")
            agent = {"server_name": chat_cfg.server_name, "model": chat_cfg.model}
            language = i18n.get_language()
        except Exception:
            agent = {"server_name": "", "model": ""}
            language = "kor"
        return {
            "status": "ok",
            "version": API_VERSION,
            "agent": agent,
            "language": language,
            "business_mode": self._business_active(),
            "timestamp": _now(),
            "features": [f["id"] for f in FEATURES],
        }

    # -- OpenAI-compatible LLM proxy -------------------------------------------
    def openai_base_url(self) -> str:
        """프록시 대상 Ollama 서버 URL (기본: studio = 맥 스튜디오)."""
        from llm_agent_config import get_server_host
        server = os.getenv("OPENAI_PROXY_SERVER", DEFAULT_OPENAI_SERVER).strip() or DEFAULT_OPENAI_SERVER
        return get_server_host(server).rstrip("/")

    def openai_default_model(self) -> str:
        """요청에 model 이 없을 때 사용할 기본 모델."""
        explicit = os.getenv("OPENAI_PROXY_MODEL", "").strip()
        if explicit:
            return explicit
        try:
            from llm_agent_config import get_agent_config
            server = os.getenv("OPENAI_PROXY_SERVER", DEFAULT_OPENAI_SERVER).strip() or DEFAULT_OPENAI_SERVER
            return get_agent_config(server).model
        except Exception:
            return ""

    def openai_timeout(self) -> float:
        try:
            return float(os.getenv("OPENAI_PROXY_TIMEOUT", "600"))
        except ValueError:
            return 600.0

    def openai_models(self) -> dict:
        """대상 Ollama 서버의 모델 목록을 OpenAI /v1/models 형식으로 반환."""
        url = f"{self.openai_base_url()}/api/tags"
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        models = []
        for item in data.get("models", []) or []:
            name = item.get("name") or item.get("model")
            if not name:
                continue
            models.append({
                "id": name,
                "object": "model",
                "created": 0,
                "owned_by": "ollama",
            })
        return {"object": "list", "data": models}

    def openai_model(self, model_id: str) -> dict:
        for model in self.openai_models().get("data", []):
            if model["id"] == model_id:
                return model
        raise LookupError("model not found")


FEATURES = [
    {"id": "chat", "label": "챗", "endpoints": ["POST /api/chat", "GET /api/jobs/{id}"]},
    {"id": "openai", "label": "OpenAI 호환 LLM", "endpoints": ["GET /v1/models", "POST /v1/chat/completions"]},
    {"id": "projects", "label": "프로젝트", "endpoints": ["GET /api/projects", "POST /api/projects", "POST /api/projects/{id}/start", "POST /api/projects/{id}/stop"]},
    {"id": "agents", "label": "컴퍼니 에이전트", "endpoints": ["GET /api/company-agents", "POST /api/company-agents", "PUT /api/company-agents/{key}", "DELETE /api/company-agents/{key}"]},
    {"id": "sessions", "label": "세션", "endpoints": ["GET /api/sessions", "GET /api/sessions/{id}"]},
    {"id": "voice-call", "label": "앱 음성 호출", "endpoints": ["POST /api/push/register", "POST /api/voice/call", "GET /api/voice/pending", "POST /api/voice/pending/ack"]},
    {"id": "settings", "label": "설정", "endpoints": ["GET /api/config", "POST /api/language", "GET /api/env", "PUT /api/env/{key}"]},
]


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------
class AgentAPIHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "BrilliantureAgentAPI/" + API_VERSION

    # -- Logging --------------------------------------------------------------
    def log_message(self, fmt, *args):
        if os.getenv("AGENT_API_ACCESS_LOG", "0") == "1":
            print(f"🌐 [AgentAPI] {self.address_string()} {fmt % args}", flush=True)

    # -- Response helpers ---------------------------------------------------------
    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")

    def _send_json(self, payload, status: int = 200):
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_error_json(self, status: int, message: str):
        self._send_json({"error": message}, status=status)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        if length > MAX_BODY_BYTES:
            raise ValueError("request body too large")
        raw = self.rfile.read(length)
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))

    # -- Authentication --------------------------------------------------------------
    def _authorized(self) -> bool:
        api = getattr(self.server, "api", None)
        token = getattr(api, "token", "") if api else ""
        path = urlparse(self.path).path
        if path in ("/api/health", "/health", "/healthz"):
            return True
        if not token:
            # Fail-closed for .env access: without a configured token,
            # GET/PUT /api/env must never execute (they read/write secrets).
            # Other endpoints keep their previous behaviour (open when no
            # token is set) so a token-less local setup keeps working.
            if path == "/api/env" or path.startswith("/api/env/"):
                print("⛔ [AgentAPI] /api/env denied: AGENT_API_TOKEN is not configured", flush=True)
                return False
            return True
        auth = self.headers.get("Authorization", "")
        return auth.strip() == f"Bearer {token}"

    # -- HTTP methods -------------------------------------------------------
    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def _dispatch(self, method: str):
        if not self._authorized():
            self._send_error_json(401, "unauthorized")
            return

        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query)
        api = self.server.api

        if path == "/v1" or path.startswith("/v1/"):
            return self._handle_openai(method, path)

        try:
            if method == "GET" and path in ("/api/health", "/health", "/healthz"):
                return self._send_json(api.health())
            if method == "GET" and path == "/api/capabilities":
                return self._send_json({"version": API_VERSION, "features": FEATURES, "config": api.get_config()})
            if method == "GET" and path == "/api/config":
                return self._send_json(api.get_config())
            if method == "POST" and path == "/api/language":
                payload = self._read_json()
                return self._send_json(api.set_language(payload.get("language", "")))
            if method == "GET" and path == "/api/env":
                return self._send_json({"keys": api.get_env()})
            if method == "PUT" and path.startswith("/api/env/"):
                key = unquote(path[len("/api/env/"):])
                payload = self._read_json()
                try:
                    return self._send_json(api.set_env(key, payload.get("value", "")))
                except ValueError as e:
                    return self._send_error_json(400, str(e))
            if method == "PUT" and path.startswith("/api/config/agents/"):
                name = unquote(path[len("/api/config/agents/"):])
                payload = self._read_json()
                try:
                    return self._send_json(api.set_agent_config(name, payload))
                except ValueError as e:
                    return self._send_error_json(400, str(e))
            if method == "POST" and path == "/api/chat":
                payload = self._read_json()
                message = str(payload.get("message", "") or "").strip()
                if not message:
                    return self._send_error_json(400, "message is required")
                job_id = api.submit_chat(payload)
                return self._send_json({"job_id": job_id, "status": "queued"}, status=202)
            if method == "POST" and path == "/api/push/register":
                payload = self._read_json()
                try:
                    return self._send_json(api.register_push_token(payload))
                except ValueError as e:
                    return self._send_error_json(400, str(e))
            if method == "POST" and path == "/api/voice/call":
                payload = self._read_json()
                try:
                    return self._send_json(api.place_app_voice_call(payload))
                except ValueError as e:
                    return self._send_error_json(400, str(e))
                except RuntimeError as e:
                    return self._send_error_json(503, str(e))
            if method == "GET" and path == "/api/voice/pending":
                session_id = (query.get("session_id") or [None])[0]
                return self._send_json(api.get_pending_voice_call(session_id))
            if method == "POST" and path == "/api/voice/pending/ack":
                payload = self._read_json()
                try:
                    return self._send_json(api.ack_pending_voice_call(payload))
                except ValueError as e:
                    return self._send_error_json(400, str(e))
            if method == "GET" and path.startswith("/api/jobs/"):
                job_id = unquote(path[len("/api/jobs/"):])
                job = api.get_job(job_id)
                if not job:
                    return self._send_error_json(404, "job not found")
                return self._send_json(job)
            if method == "DELETE" and path.startswith("/api/jobs/"):
                job_id = unquote(path[len("/api/jobs/"):])
                if api.cancel_job(job_id):
                    return self._send_json({"ok": True, "status": "cancelled"})
                return self._send_error_json(404, "job not found or already finished")
            if method == "GET" and path == "/api/projects":
                return self._send_json({"projects": api.list_projects(), "business_mode": api._business_active()})
            if method == "POST" and path == "/api/projects":
                payload = self._read_json()
                try:
                    return self._send_json(api.create_project(payload.get("goal", "")), status=201)
                except ValueError as e:
                    return self._send_error_json(400, str(e))
            if method == "GET" and path.startswith("/api/projects/"):
                project_id = unquote(path[len("/api/projects/"):])
                try:
                    return self._send_json(api.get_project(project_id))
                except LookupError as e:
                    return self._send_error_json(404, str(e))
            if method == "POST" and path.startswith("/api/projects/") and path.endswith("/start"):
                project_id = unquote(path[len("/api/projects/"):-len("/start")])
                try:
                    return self._send_json(api.start_project(project_id))
                except (LookupError, ValueError) as e:
                    return self._send_error_json(404 if isinstance(e, LookupError) else 400, str(e))
            if method == "POST" and path.startswith("/api/projects/") and path.endswith("/stop"):
                project_id = unquote(path[len("/api/projects/"):-len("/stop")])
                return self._send_json(api.stop_project(project_id))
            if method == "GET" and path == "/api/company-agents":
                return self._send_json({"agents": api.list_agents()})
            if method == "POST" and path == "/api/company-agents":
                payload = self._read_json()
                try:
                    return self._send_json(api.add_agent(payload), status=201)
                except ValueError as e:
                    return self._send_error_json(400, str(e))
            if method == "PUT" and path.startswith("/api/company-agents/"):
                key = unquote(path[len("/api/company-agents/"):])
                payload = self._read_json()
                try:
                    return self._send_json(api.update_agent(key, payload))
                except LookupError as e:
                    return self._send_error_json(404, str(e))
                except ValueError as e:
                    return self._send_error_json(400, str(e))
            if method == "DELETE" and path.startswith("/api/company-agents/"):
                key = unquote(path[len("/api/company-agents/"):])
                try:
                    return self._send_json(api.delete_agent(key))
                except LookupError as e:
                    return self._send_error_json(404, str(e))
                except ValueError as e:
                    return self._send_error_json(400, str(e))
            if method == "GET" and path == "/api/sessions":
                sessions = api.list_sessions()
                return self._send_json({"sessions": sessions, "categories": _categorize(sessions)})
            if method == "GET" and path.startswith("/api/sessions/"):
                session_id = unquote(path[len("/api/sessions/"):])
                try:
                    return self._send_json({"session": api.get_session(session_id)})
                except LookupError as e:
                    return self._send_error_json(404, str(e))

            return self._send_error_json(404, f"not found: {method} {path}")
        except (ValueError, json.JSONDecodeError) as e:
            return self._send_error_json(400, f"bad request: {e}")
        except LookupError as e:
            return self._send_error_json(404, str(e))
        except Exception as e:
            print(f"❌ [AgentAPI] {method} {path} 처리 오류: {type(e).__name__}: {e}", flush=True)
            return self._send_error_json(500, f"{type(e).__name__}: {e}")

    # -- OpenAI-compatible endpoints --------------------------------------------
    def _handle_openai(self, method: str, path: str):
        api = self.server.api
        try:
            if method == "GET" and path == "/v1/models":
                return self._send_json(api.openai_models())
            if method == "GET" and path.startswith("/v1/models/"):
                model_id = unquote(path[len("/v1/models/"):])
                try:
                    return self._send_json(api.openai_model(model_id))
                except LookupError as e:
                    return self._send_error_json(404, str(e))
            if method == "POST" and path in ("/v1/chat/completions", "/v1/completions", "/v1/embeddings"):
                payload = self._read_json()
                if not isinstance(payload, dict):
                    return self._send_error_json(400, "JSON object required")
                if not str(payload.get("model", "") or "").strip():
                    default_model = api.openai_default_model()
                    if default_model:
                        payload["model"] = default_model
                return self._proxy_openai(path, payload)
            return self._send_error_json(404, f"not found: {method} {path}")
        except (ValueError, json.JSONDecodeError) as e:
            return self._send_error_json(400, f"bad request: {e}")
        except Exception as e:
            print(f"❌ [AgentAPI] {method} {path} 처리 오류: {type(e).__name__}: {e}", flush=True)
            return self._send_error_json(500, f"{type(e).__name__}: {e}")

    def _proxy_openai(self, path: str, payload: dict):
        api = self.server.api
        url = api.openai_base_url() + path
        stream = bool(payload.get("stream"))
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "text/event-stream" if stream else "application/json")

        try:
            resp = urllib.request.urlopen(req, timeout=api.openai_timeout())
        except urllib.error.HTTPError as e:
            data = e.read()
            self.send_response(e.code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self._cors()
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        except Exception as e:
            return self._send_error_json(502, f"upstream unreachable: {e}")

        try:
            if stream:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self._cors()
                self.end_headers()
                self.close_connection = True
                for raw_line in resp:
                    if not raw_line:
                        continue
                    self.wfile.write(raw_line)
                    self.wfile.flush()
            else:
                data = resp.read()
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self._cors()
                self.end_headers()
                self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            try:
                resp.close()
            except Exception:
                pass


def _categorize(sessions: list) -> dict:
    out: dict[str, list] = {}
    for s in sessions:
        sid = str(s.get("session_id", ""))
        parts = sid.split("_")
        category = parts[0] if len(parts) > 1 else "Uncategorized"
        out.setdefault(category, []).append(s)
    return out


# ---------------------------------------------------------------------------
# Startup functions
# ---------------------------------------------------------------------------
_server_instance: AgentAPIServer | None = None
_server_lock = threading.Lock()


def start_agent_http_api(host: str | None = None, port: int | None = None, token: str | None = None) -> AgentAPIServer:
    """에이전트 제어 API 서버를 시작한다 (멀티콜 호출 안전)."""
    global _server_instance
    with _server_lock:
        if _server_instance is not None and _server_instance._started:
            return _server_instance

        host = host or os.getenv("AGENT_API_HOST", "127.0.0.1")
        port = int(port or os.getenv("AGENT_API_PORT", str(DEFAULT_PORT)))
        token = token if token is not None else os.getenv("AGENT_API_TOKEN", "")

        server = AgentAPIServer(host=host, port=port, token=token)
        server.start()
        _server_instance = server
        return server


if __name__ == "__main__":
    logging_host = os.getenv("AGENT_API_HOST", "127.0.0.1")
    logging_port = int(os.getenv("AGENT_API_PORT", str(DEFAULT_PORT)))
    print(f"🧪 [AgentAPI] 독립 실행 모드 (http://{logging_host}:{logging_port})", flush=True)
    print("   참고: 프로젝트 실행/재개 등 큐 연동은 에이전트 프로세스에서 실행할 때만 완전히 동작합니다.", flush=True)
    srv = start_agent_http_api()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        srv.stop()
