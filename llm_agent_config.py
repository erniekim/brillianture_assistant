"""
llm_agent_config.py
===================
Agent-based LLM Configuration and Dynamic Multi-Server Management.
Enables configuring models, server hosts, and execution profiles per agent via .env without code modifications.
"""

import asyncio
import os
import httpx
import multiprocessing
from typing import Dict, Any, Optional
from dataclasses import dataclass
from dotenv import load_dotenv
from ollama import Client, AsyncClient
import redis.asyncio as aioredis
from async_redis_lock import AsyncRedisLock

load_dotenv()


# =====================================================================
# 1. Server Profiles & Host Resolution
# =====================================================================
DEFAULT_SERVER_HOSTS = {
    "mini": "http://localhost:11434",
    "studio": "http://192.168.0.10:11434",
    "local": "http://localhost:11434",
}

def get_server_host(server_name: str) -> str:
    """
    서버 이름(mini, studio 등 또는 .env에 정의된 임의의 서버명)에 해당하는 Ollama Host URL을 반환합니다.
    우선순위:
    1. LLM_SERVER_<SERVER_NAME>_HOST (예: LLM_SERVER_STUDIO_HOST, LLM_SERVER_GPU1_HOST)
    2. OLLAMA_HOST_<SERVER_NAME> (예: OLLAMA_HOST_MINI, OLLAMA_HOST_STUDIO)
    3. mini인 경우: OLLAMA_HOST
    4. studio인 경우: OLLAMA_HOST_STUDIO
    5. DEFAULT_SERVER_HOSTS 기본값
    6. "http://localhost:11434"
    """
    normalized = server_name.strip().lower()
    env_key_1 = f"LLM_SERVER_{normalized.upper()}_HOST"
    env_key_2 = f"OLLAMA_HOST_{normalized.upper()}"
    
    val = os.getenv(env_key_1) or os.getenv(env_key_2)
    if val:
        return val.strip()

    if normalized == "mini":
        return os.getenv("OLLAMA_HOST") or DEFAULT_SERVER_HOSTS["mini"]
    elif normalized == "studio":
        return os.getenv("OLLAMA_HOST_STUDIO") or DEFAULT_SERVER_HOSTS["studio"]
    elif normalized == "local":
        return os.getenv("OLLAMA_HOST_LOCAL") or DEFAULT_SERVER_HOSTS["local"]

    return DEFAULT_SERVER_HOSTS.get(normalized, os.getenv("OLLAMA_HOST", "http://localhost:11434"))


# =====================================================================
# 2. Agent LLM Configuration Data Structure
# =====================================================================
@dataclass
class AgentLLMConfig:
    name: str
    server_name: str
    model: str
    host: str = ""
    temperature: float = 0.1
    num_ctx: Optional[int] = None
    timeout: float = 600.0

    @property
    def resolved_host(self) -> str:
        """에이전트에 설정된 직접 호스트가 있으면 우선 사용하고, 없으면 서버 프로필의 호스트를 반환합니다."""
        if self.host:
            return self.host
        return get_server_host(self.server_name)


# =====================================================================
# 3. Agent Configuration Registry & Factory
# =====================================================================
DEFAULT_AGENT_CONFIGS = {
    "chat": {
        "server_name": "mini",
        "model_env_keys": ["AGENT_CHAT_MODEL", "MODEL"],
        "default_model": "qwen3.5:4b-mlx",
    },
    "planner": {
        "server_name": "mini",
        "model_env_keys": ["AGENT_PLANNER_MODEL", "PLANNER_MODEL"],
        "default_model": "qwen2.5:1.5b",
    },
    "studio": {
        "server_name": "studio",
        "model_env_keys": ["AGENT_STUDIO_MODEL", "MODEL_STUDIO"],
        "default_model": "gemma4:31b-mlx",
    },
    "browser": {
        "server_name": "studio",
        "model_env_keys": ["AGENT_BROWSER_MODEL"],
        "default_model": "gemma4:e4b-mlx",
    },
    "coder": {
        "server_name": "studio",
        "model_env_keys": ["AGENT_CODER_MODEL", "AGENT_STUDIO_MODEL", "MODEL_STUDIO"],
        "default_model": "gemma4:31b-mlx",
    },
    "heartbeat": {
        "server_name": "studio",
        "model_env_keys": ["AGENT_HEARTBEAT_MODEL", "MODEL_HEARTBEAT"],
        "default_model": "qwen3.6:35b-mlx",
    },
    "stock": {
        "server_name": "studio",
        "model_env_keys": ["AGENT_STOCK_MODEL", "MODEL_STOCK_HEARTBEAT"],
        "default_model": "gemma4:31b-mlx",
    },
    "stock_heartbeat": {
        "server_name": "studio",
        "model_env_keys": ["AGENT_STOCK_MODEL", "MODEL_STOCK_HEARTBEAT"],
        "default_model": "gemma4:31b-mlx",
    },
    "user_assist": {
        "server_name": "studio",
        "model_env_keys": ["AGENT_USER_ASSIST_MODEL", "MODEL_HEARTBEAT", "MODEL"],
        "default_model": "qwen3.6:35b-mlx",
    },
    "company": {
        "server_name": "studio",
        "model_env_keys": ["AGENT_COMPANY_MODEL", "MODEL_STUDIO"],
        "default_model": "gemma4:31b-mlx",
    },
    "loops": {
        "server_name": "studio",
        "model_env_keys": ["AGENT_LOOPS_MODEL", "MODEL_STUDIO", "MODEL_HEARTBEAT"],
        "default_model": "gemma4:31b-mlx",
    },
    "book": {
        "server_name": "studio",
        "model_env_keys": ["AGENT_BOOK_MODEL", "MODEL_STUDIO"],
        "default_model": "gemma4:31b-mlx",
    },
    "wiki": {
        "server_name": "studio",
        "model_env_keys": ["AGENT_WIKI_MODEL", "MODEL_STUDIO"],
        "default_model": "gemma4:31b-mlx",
    },
    "video": {
        "server_name": "studio",
        "model_env_keys": ["AGENT_VIDEO_MODEL", "MODEL_HEARTBEAT"],
        "default_model": "gemma4:31b-mlx",
    },
    "schedule": {
        "server_name": "mini",
        "model_env_keys": ["AGENT_SCHEDULE_MODEL", "MODEL"],
        "default_model": "qwen3.5:4b-mlx",
    },
    "review": {
        "server_name": "mini",
        "model_env_keys": ["AGENT_REVIEW_MODEL", "MODEL"],
        "default_model": "qwen3.5:4b-mlx",
    },
    "daily": {
        "server_name": "mini",
        "model_env_keys": ["AGENT_DAILY_MODEL", "MODEL"],
        "default_model": "qwen3.5:4b-mlx",
    },
}

def get_agent_config(agent_name: str) -> AgentLLMConfig:
    """
    에이전트 이름에 따른 LLM 설정(서버, 모델, 호스트, 파라미터)을 로드합니다.
    .env 파일의 설정을 최우선으로 반영합니다:
      - AGENT_<NAME>_SERVER: 에이전트가 사용할 서버명 (예: mini, studio, gpu 등)
      - AGENT_<NAME>_MODEL: 에이전트가 사용할 모델명
      - AGENT_<NAME>_HOST: 에이전트의 호스트 URL 직접 오버라이드
      - AGENT_<NAME>_TEMPERATURE: 온도 (기본 0.1)
      - AGENT_<NAME>_NUM_CTX: 컨텍스트 윈도우 크기 (선택)
    """
    normalized = agent_name.strip().lower()
    prefix = f"AGENT_{normalized.upper()}"
    
    preset = DEFAULT_AGENT_CONFIGS.get(normalized, {
        "server_name": "mini",
        "model_env_keys": [f"{prefix}_MODEL", "MODEL"],
        "default_model": "qwen3.5:4b"
    })

    server_name = os.getenv(f"{prefix}_SERVER", preset.get("server_name", "mini"))

    model = None
    for key in [f"{prefix}_MODEL"] + preset.get("model_env_keys", []):
        val = os.getenv(key)
        if val:
            model = val.strip()
            break
    if not model:
        model = preset.get("default_model", "qwen3.5:4b")

    host = os.getenv(f"{prefix}_HOST", "").strip()

    temp_str = os.getenv(f"{prefix}_TEMPERATURE")
    temperature = float(temp_str) if temp_str else 0.1

    ctx_str = os.getenv(f"{prefix}_NUM_CTX")
    num_ctx = int(ctx_str) if ctx_str else None

    return AgentLLMConfig(
        name=normalized,
        server_name=server_name,
        model=model,
        host=host,
        temperature=temperature,
        num_ctx=num_ctx
    )


# =====================================================================
# 4. Dynamic Process Locks Manager
# =====================================================================
## Redis Lock
class DynamicLLMLocks:
    """
    임의의 서버명에 접근해도 자동으로 Redis 기반 락을 생성해주는 동적 딕셔너리입니다.
    .env에 새로운 서버명을 추가해도 코드 수정 없이 락이 자동으로 적용됩니다.
    """
    def __init__(self, redis_client: aioredis.Redis, timeout: float = 300):
        self._redis = redis_client
        self._timeout = timeout
        self._locks: dict[str, AsyncRedisLock] = {}
        for srv in ["mini", "studio", "local"]:
            self._locks[srv] = AsyncRedisLock(self._redis, srv, self._timeout)

    def __getitem__(self, key) -> AsyncRedisLock:
        normalized = str(key).strip().lower()
        if normalized not in self._locks:
            self._locks[normalized] = AsyncRedisLock(self._redis, normalized, self._timeout)
        return self._locks[normalized]

    def __contains__(self, key):
        return True

    def get(self, key, default=None):
        if key is None:
            return default
        return self[key]

    def keys(self):
        return self._locks.keys()


_global_redis = None
_global_llm_locks = None

def get_llm_locks() -> DynamicLLMLocks:
    """
    프로세스 간(그리고 컨테이너 간) 공유 락(DynamicLLMLocks)을 최초 1회 생성하여 반환합니다.
    """
    global _global_redis, _global_llm_locks
    is_in_container = os.path.dirname(os.path.abspath(__file__)) == "/app"

    if is_in_container:
        redis_url = os.environ["REDIS_URL"]
    else:
        redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    if _global_llm_locks is None:
        _global_redis = aioredis.from_url(
            redis_url,
            decode_responses=True,
        )
        _global_llm_locks = DynamicLLMLocks(_global_redis, timeout=300)
    return _global_llm_locks

def get_agent_lock(agent_name: str) -> AsyncRedisLock:
    """에이전트 이름에 지정된 서버의 락을 반환합니다."""
    cfg = get_agent_config(agent_name)
    locks = get_llm_locks()
    return locks[cfg.server_name]


# =====================================================================
# 5. Client Factory
# =====================================================================
# Reuse clients so repeated turns share one connection pool instead of leaking
# sockets/FDs. Keys include the resolved host, the timeout, and the running
# event loop (async clients are bound to the loop that first uses them).
_sync_client_cache: dict[str, Client] = {}
_async_client_cache: dict[tuple[object, str, float], AsyncClient] = {}


def _resolve_target_host(
    server_name: str | None, host: str | None, agent_name: str | None
) -> str:
    if agent_name:
        return get_agent_config(agent_name).resolved_host
    if host:
        return host
    if server_name:
        return get_server_host(server_name)
    return get_server_host("mini")


def get_ollama_client(server_name: str = None, host: str = None, agent_name: str = None) -> Client:
    target_host = _resolve_target_host(server_name, host, agent_name)
    client = _sync_client_cache.get(target_host)
    if client is None:
        client = Client(host=target_host)
        _sync_client_cache[target_host] = client
    return client


def get_async_ollama_client(server_name: str = None, host: str = None, agent_name: str = None, timeout: float = 600.0) -> AsyncClient:
    target_host = _resolve_target_host(server_name, host, agent_name)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    key = (loop, target_host, float(timeout))
    client = _async_client_cache.get(key)
    if client is None:
        client = AsyncClient(
            host=target_host,
            timeout=httpx.Timeout(timeout, connect=30.0),
        )
        _async_client_cache[key] = client
    return client


def close_ollama_clients() -> None:
    """Close cached sync clients (best-effort; call on shutdown)."""
    clients = list(_sync_client_cache.values())
    _sync_client_cache.clear()
    for client in clients:
        inner = getattr(client, "_client", None)
        if inner is not None:
            try:
                inner.close()
            except Exception:
                pass


async def close_ollama_async_clients() -> None:
    """Close cached async clients from an async context."""
    clients = list(_async_client_cache.values())
    _async_client_cache.clear()
    for client in clients:
        inner = getattr(client, "_client", None)
        if inner is not None:
            try:
                await inner.aclose()
            except Exception:
                pass
