"""
chrome_background.py
====================
Chrome-requiring requests are handed off to a dedicated background thread.

The thread owns its own asyncio event loop and its own chrome-devtools MCP
session, so long-running browser operations never block the Telegram event
loop and never cross asyncio/anyio cancel scopes.  When a job finishes, the
final answer is delivered to the chat that requested it.
"""

import asyncio
import contextvars
import html
import json
import os
import queue
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Optional

import i18n


STARTED_SENTINEL = "__CHROME_BACKGROUND_STARTED__"
CHROME_DONE_SENTINEL = "__CHROME_TASK_DONE__"

# Hard caps so one stuck browser call cannot block the queue forever.
CHROME_JOB_TIMEOUT = float(os.environ.get("CHROME_JOB_TIMEOUT", "1800"))
CHROME_CONNECT_TIMEOUT = float(os.environ.get("CHROME_CONNECT_TIMEOUT", "120"))

# Persistence: keep resuming the same browser session until the worker reports
# the goal is complete or this many attempts have been made.
CHROME_MAX_ATTEMPTS = int(os.environ.get("CHROME_MAX_ATTEMPTS", "5"))
CHROME_MAX_ITERATIONS = int(os.environ.get("CHROME_MAX_ITERATIONS", "40"))

# Human-in-the-loop: how long a browser job waits for the user to solve a
# captcha / 2FA / login challenge before giving up.
CHROME_HITL_TIMEOUT = float(os.environ.get("CHROME_HITL_TIMEOUT", "600"))
CHROME_CDP_PROBE_TIMEOUT = float(os.environ.get("CHROME_CDP_PROBE_TIMEOUT", "3"))

DEFAULT_CDP_URL = "http://localhost:9222"

# Set by the chat handler so ``start_chrome_task`` can capture the request.
current_request: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar(
    "chrome_current_request", default=None
)

CHROME_BACKGROUND_TOOL = {
    "type": "function",
    "function": {
        "name": "start_chrome_task",
        "description": (
            "Hand a browser/Chrome request to a background worker. Use this whenever "
            "the user asks to open a website, click, type, log in, scrape a dynamic "
            "page, or otherwise operate a real browser. Do NOT call chrome-devtools "
            "tools directly; call this tool with the complete goal instead. The final "
            "result is sent to the user's chat when the background job finishes."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "goal": {
                    "type": "string",
                    "description": (
                        "Complete instruction for the browser task. Include the target "
                        "URL, what to do, and what information to return."
                    ),
                },
                "url": {
                    "type": "string",
                    "description": "Optional starting URL for the browser task.",
                },
            },
            "required": ["goal"],
        },
    },
}

# Read-only tools from the main registry that are safe/useful inside the
# background agent.  Avoid filesystem/shell tools here because the worker
# processes untrusted web content.
_EXTRA_BACKGROUND_TOOLS = (
    "web_search",
    "read_web",
    "get_wiki_detail",
)

# Human-in-the-loop tool exposed only to the browser worker.
HUMAN_INTERVENTION_TOOL = {
    "type": "function",
    "function": {
        "name": "request_human_intervention",
        "description": (
            "Pause the browser task and ask the human to solve something the agent "
            "must not do itself: CAPTCHA, 2FA/OTP, simple authentication (간편인증), "
            "password entry, or an unexpected security warning. The user receives a "
            "Telegram message and the task resumes with their reply. Never guess or "
            "bypass these challenges."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "reason": {
                    "type": "string",
                    "description": "What the human needs to do, and why the agent is paused.",
                },
                "instructions": {
                    "type": "string",
                    "description": "Optional step-by-step instructions or context for the human.",
                },
            },
            "required": ["reason"],
        },
    },
}


CHROME_FINISH_TOOL = {
    "type": "function",
    "function": {
        "name": "finish_chrome_task",
        "description": (
            "Report that the browser goal is FULLY complete. Call this only after "
            "verifying the requested result on the current page. If any part of the "
            "goal is still unfinished, keep using the browser tools instead."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "summary": {
                    "type": "string",
                    "description": (
                        "Final user-facing result: what was done, the information "
                        "found, and the current URL/state that proves completion."
                    ),
                },
            },
            "required": ["summary"],
        },
    },
}


READ_PAGE_TOOL = {
    "type": "function",
    "function": {
        "name": "read_page",
        "description": (
            "Return a compact JSON snapshot of the current page: URL, title, visible "
            "text, and the selectors/text of inputs, buttons, and links. Use this "
            "before guessing selectors or clicking. The result is intentionally "
            "truncated so it is safe for the context window."
        ),
        "parameters": {
            "type": "object",
            "properties": {},
        },
    },
}

FILL_SELECTOR_TOOL = {
    "type": "function",
    "function": {
        "name": "fill_selector",
        "description": (
            "Fill an input or textarea using a CSS selector from `read_page`. "
            "Dispatches input/change events so React/Vue forms update. This is faster "
            "than `take_snapshot` + `fill`."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "selector": {"type": "string", "description": "CSS selector, e.g. input#query."},
                "value": {"type": "string", "description": "Text to enter."},
            },
            "required": ["selector", "value"],
        },
    },
}

CLICK_SELECTOR_TOOL = {
    "type": "function",
    "function": {
        "name": "click_selector",
        "description": (
            "Click an element using a CSS selector from `read_page`. This is faster "
            "than `take_snapshot` + `click`."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "selector": {"type": "string", "description": "CSS selector, e.g. button.btn_search."},
            },
            "required": ["selector"],
        },
    },
}

_READ_PAGE_FUNCTION = r"""() => {
  const selectorFor = (el) => {
    if (!el || el.nodeType !== 1) return "";
    if (el.id) return `#${CSS.escape(el.id)}`;
    const name = el.getAttribute("name");
    if (name) return `${el.tagName.toLowerCase()}[name="${CSS.escape(name)}"]`;
    const aria = el.getAttribute("aria-label");
    if (aria) return `${el.tagName.toLowerCase()}[aria-label="${CSS.escape(aria)}"]`;
    const parts = [];
    let node = el;
    while (node && node.nodeType === 1 && parts.length < 5) {
      let part = node.tagName.toLowerCase();
      const cls = Array.from(node.classList || []).slice(0, 2);
      if (cls.length) part += "." + cls.map((c) => CSS.escape(c)).join(".");
      parts.unshift(part);
      node = node.parentElement;
    }
    return parts.join(" > ");
  };
  const textOf = (el) => ((el && (el.innerText || el.textContent)) || "").replace(/\s+/g, " ").trim();
  return {
    url: location.href,
    title: document.title,
    text: ((document.body && document.body.innerText) || "").replace(/\s+/g, " ").slice(0, 4000),
    inputs: Array.from(document.querySelectorAll("input:not([type='hidden']), textarea, select")).slice(0, 30).map((el) => ({
      selector: selectorFor(el),
      type: el.type || el.tagName.toLowerCase(),
      name: el.getAttribute("name") || "",
      placeholder: el.getAttribute("placeholder") || "",
      ariaLabel: el.getAttribute("aria-label") || "",
      value: el.type === "password" ? "" : (el.value || ""),
    })),
    buttons: Array.from(document.querySelectorAll("button, [role='button'], input[type='submit'], input[type='button']")).slice(0, 30).map((el) => ({
      selector: selectorFor(el),
      text: textOf(el).slice(0, 80),
      value: el.value || "",
    })),
    links: Array.from(document.querySelectorAll("a[href]")).slice(0, 30).map((el) => ({
      selector: selectorFor(el),
      text: textOf(el).slice(0, 80),
      href: el.href,
    })),
  };
}"""


@dataclass
class _PendingHuman:
    event: threading.Event = field(default_factory=threading.Event)
    response: Optional[str] = None
    created_at: float = field(default_factory=time.time)

_pending_humans: dict = {}
_pending_humans_lock = threading.Lock()


def _chat_key(chat_id: Any) -> str:
    return str(chat_id)


def has_pending_human(chat_id: Any) -> bool:
    """True when a browser job in this chat is waiting for a human reply."""
    if chat_id is None:
        return False
    with _pending_humans_lock:
        return _chat_key(chat_id) in _pending_humans


def submit_human_response(chat_id: Any, text: str) -> bool:
    """Deliver the user's reply to a paused browser job. Returns True if consumed."""
    if chat_id is None:
        return False
    with _pending_humans_lock:
        pending = _pending_humans.get(_chat_key(chat_id))
        if pending is None or pending.event.is_set():
            return False
        pending.response = str(text or "").strip()
        pending.event.set()
        return True


def _clear_pending_human(chat_id: Any) -> None:
    if chat_id is None:
        return
    with _pending_humans_lock:
        _pending_humans.pop(_chat_key(chat_id), None)


def _cdp_url() -> str:
    return (os.environ.get("BROWSER_CDP_URL") or DEFAULT_CDP_URL).strip()


def _cdp_hint(url: str) -> str:
    return i18n.localize(
        f"Chrome CDP에 연결할 수 없습니다 ({url}). 호스트에서 "
        "`python3 launch_agent_chrome.py`를 실행하거나 Chrome을 "
        "`--remote-debugging-port=9222`로 실행한 뒤 다시 시도해 주세요.",
        f"Cannot reach Chrome CDP ({url}). On the host, run "
        "`python3 launch_agent_chrome.py`, or start Chrome with "
        "`--remote-debugging-port=9222`, then try again.",
    )


def _probe_url(url: str) -> str:
    """Use the resolved IP so Chrome accepts the Host header (DNS-rebinding guard)."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "http" or not parsed.hostname:
        return url
    try:
        infos = socket.getaddrinfo(
            parsed.hostname,
            parsed.port or 80,
            family=socket.AF_INET,
            type=socket.SOCK_STREAM,
        )
    except OSError:
        return url
    if not infos:
        return url
    ip = str(infos[0][4][0])
    if ip == parsed.hostname:
        return url
    netloc = f"{ip}:{parsed.port}" if parsed.port else ip
    return urllib.parse.urlunparse(parsed._replace(netloc=netloc))


def check_cdp_available() -> tuple[bool, str]:
    """Lightweight probe of the host browser before reusing an MCP session."""
    url = _cdp_url()
    if url.lower() in {"", "none", "off"}:
        return False, _cdp_hint(url)
    if url.startswith(("ws://", "wss://")):
        return True, ""

    version_url = _probe_url(url).rstrip("/")
    if not version_url.endswith("/json/version"):
        version_url = f"{version_url}/json/version"
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(version_url, timeout=CHROME_CDP_PROBE_TIMEOUT) as response:
            payload = json.load(response)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return False, f"{_cdp_hint(url)} ({exc})"

    if not str((payload or {}).get("webSocketDebuggerUrl") or "").strip():
        return False, _cdp_hint(url)
    return True, ""



@dataclass
class ChromeJob:
    goal: str
    user_input: str
    history: list
    model: str
    user_id: Any
    chat_id: Any
    bot: Any
    main_loop: asyncio.AbstractEventLoop
    user_data: Optional[dict] = None
    source: str = "telegram"


class _TelegramStatusProxy:
    """Forwards agent progress edits to a Telegram message on the main loop."""

    def __init__(self, runner: "ChromeBackgroundRunner", job: ChromeJob):
        self.runner = runner
        self.job = job
        self.message_id: Optional[int] = None
        self._last_text: Optional[str] = None
        self._lock = asyncio.Lock()

    async def _ensure_message(self) -> None:
        if self.message_id is not None:
            return
        async with self._lock:
            if self.message_id is not None:
                return
            msg = await self.runner.call_on_main(
                lambda: self.job.bot.send_message(
                    chat_id=self.job.chat_id,
                    text=i18n.localize(
                        "🌐 Chrome 백그라운드 작업을 시작합니다...",
                        "🌐 Starting the Chrome background task...",
                    ),
                ),
                self.job.main_loop,
            )
            self.message_id = getattr(msg, "message_id", None)

    async def edit_text(self, text: str, parse_mode: Optional[str] = None) -> None:
        if not text:
            return
        payload = text[:4000]
        if payload == self._last_text:
            return
        try:
            await self._ensure_message()
            if self.message_id is None:
                return
            await self.runner.call_on_main(
                lambda: self.job.bot.edit_message_text(
                    chat_id=self.job.chat_id,
                    message_id=self.message_id,
                    text=payload,
                    parse_mode=parse_mode,
                ),
                self.job.main_loop,
            )
            self._last_text = payload
        except Exception as exc:
            print(f"⚠️ Chrome status update failed: {exc}")

    async def delete(self) -> None:
        if self.message_id is None:
            return
        try:
            await self.runner.call_on_main(
                lambda: self.job.bot.delete_message(
                    chat_id=self.job.chat_id,
                    message_id=self.message_id,
                ),
                self.job.main_loop,
            )
        except Exception:
            pass
        finally:
            self.message_id = None
            self._last_text = None


class ChromeBackgroundRunner:
    """Single worker thread that serializes Chrome jobs."""

    def __init__(self, config_path: str = "mcp_config.json"):
        self._config_path = config_path
        self._queue: "queue.Queue[Optional[ChromeJob]]" = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    def submit(self, job: ChromeJob) -> bool:
        self._ensure_thread()
        self._queue.put(job)
        return True

    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._thread = threading.Thread(
                target=self._thread_main,
                name="chrome-background",
                daemon=True,
            )
            self._thread.start()

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._run_worker())
        except Exception as exc:
            print(f"❌ Chrome background thread stopped: {exc}")
        finally:
            try:
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass
            try:
                loop.run_until_complete(loop.shutdown_default_executor())
            except Exception:
                pass
            loop.close()

    async def _run_worker(self) -> None:
        from chat_mcp_manager import MCPRuntimeManager

        manager = None
        chrome_tool_map: dict = {}
        chrome_tools: list = []

        async def reset_manager() -> None:
            nonlocal manager, chrome_tool_map, chrome_tools
            chrome_tools = []
            chrome_tool_map = {}
            if manager is not None:
                try:
                    await asyncio.wait_for(manager.shutdown(), timeout=10)
                except Exception:
                    pass
            manager = None

        async def ensure_connected() -> tuple[bool, str]:
            nonlocal manager, chrome_tool_map, chrome_tools

            def probe() -> tuple[bool, str]:
                return check_cdp_available()

            alive, reason = await asyncio.to_thread(probe)
            if not alive:
                await reset_manager()
                return False, reason

            if chrome_tools and await self._mcp_session_alive(manager):
                return True, ""

            if manager is not None:
                await reset_manager()

            manager = MCPRuntimeManager(self._config_path)
            await manager.load_and_connect(
                server_filter={"chrome-devtools"},
                include_background=True,
            )
            chrome_tool_map = {}
            manager.register_tool_map(chrome_tool_map)
            chrome_tools = list(manager.dynamic_tools)
            if chrome_tools:
                print(
                    i18n.localize(
                        f"🌐 Chrome background worker ready ({len(chrome_tools)} tools)",
                        f"🌐 Chrome background worker ready ({len(chrome_tools)} tools)",
                    )
                )
                return True, ""

            if not getattr(manager, "sessions", None):
                return False, i18n.localize(
                    "Chrome DevTools MCP 프로세스를 시작하지 못했습니다. 컨테이너 로그를 확인해 주세요.",
                    "The Chrome DevTools MCP process could not be started. Check the container logs.",
                )

            return False, i18n.localize(
                "Chrome DevTools MCP는 연결됐지만 사용할 수 있는 도구가 없습니다.",
                "The Chrome DevTools MCP connected but exposed no usable tools.",
            )

        try:
            while True:
                job = await asyncio.to_thread(self._queue.get)
                if job is None:
                    break
                try:
                    try:
                        connected, reason = await asyncio.wait_for(
                            ensure_connected(), timeout=CHROME_CONNECT_TIMEOUT
                        )
                    except asyncio.TimeoutError:
                        connected = False
                        reason = i18n.localize(
                            "Chrome DevTools MCP 연결 시간이 초과되었습니다.",
                            "Connecting to the Chrome DevTools MCP timed out.",
                        )
                        print("⚠️ Chrome MCP connection timed out.")
                        await reset_manager()
                    if not connected:
                        await self._notify(
                            job,
                            i18n.localize(
                                f"❌ Chrome에 연결하지 못했습니다.\n{reason}",
                                f"❌ Could not connect to Chrome.\n{reason}",
                            ),
                        )
                        continue
                    try:
                        await asyncio.wait_for(
                            self._handle_job(job, chrome_tools, chrome_tool_map),
                            timeout=CHROME_JOB_TIMEOUT,
                        )
                    except asyncio.TimeoutError:
                        print("⚠️ Chrome job timed out; resetting MCP session.")
                        await self._notify(
                            job,
                            i18n.localize(
                                "⏱️ Chrome 작업이 제한 시간을 초과했습니다. 브라우저 상태를 "
                                "초기화했으니 다시 요청해 주세요.",
                                "⏱️ The Chrome task timed out. The browser session was reset; "
                                "please try again.",
                            ),
                        )
                        await reset_manager()
                        continue
                except Exception as exc:
                    print(f"❌ Chrome job failed: {exc}")
                    await self._notify(
                        job,
                        i18n.localize(
                            f"❌ Chrome 작업 중 오류가 발생했습니다: {exc}",
                            f"❌ An error occurred during the Chrome task: {exc}",
                        ),
                    )
                    await reset_manager()
        finally:
            await reset_manager()

    @staticmethod
    async def _mcp_session_alive(manager) -> bool:
        """Verify the cached MCP session still answers before reusing its tools."""
        if manager is None or not getattr(manager, "sessions", None):
            return False
        session = next(iter(manager.sessions.values()))
        try:
            if hasattr(session, "list_tools"):
                await asyncio.wait_for(session.list_tools(), timeout=5)
            elif hasattr(session, "listTools"):
                await asyncio.wait_for(session.listTools(), timeout=5)
            else:
                return False
            return True
        except Exception:
            return False

    async def _handle_job(
        self,
        job: ChromeJob,
        chrome_tools: list,
        chrome_tool_map: dict,
    ) -> None:
        from chat_agent_runners import run_chat_agent

        tools, tool_map = self._build_tools(job, chrome_tools, chrome_tool_map)
        status_proxy = _TelegramStatusProxy(self, job)
        history = list(job.history or [])[-10:]
        session_id = f"chrome_{job.user_id}_{time.time_ns()}"
        browser_model = (os.environ.get("AGENT_BROWSER_MODEL") or job.model or "").strip()
        max_attempts = max(1, CHROME_MAX_ATTEMPTS)
        answer = ""
        completed = False

        def _continuation_goal(attempt: int, last_result: str) -> str:
            return (
                f"[CONTINUE BROWSER TASK - attempt {attempt}/{max_attempts}]\n"
                "The goal is NOT complete yet. Continue from the CURRENT browser state; "
                "do not restart from scratch unless the page is in the wrong place.\n\n"
                f"Original goal:\n{job.goal}\n\n"
                f"Previous result / blocker:\n{last_result or '(no answer)'}\n\n"
                "The previous result was NOT accepted because the worker did not call "
                "finish_chrome_task. If that result already answers the goal and is "
                "verified on the current page, do NOT redo the research or repeat the "
                "answer as plain text: call finish_chrome_task now with that result and "
                "the current URL. Otherwise continue from the current browser state.\n\n"
                "Rules:\n"
                "1. Inspect the current page and work out what still remains.\n"
                "2. Use the browser tools to finish it. Never repeat an identical failed "
                "action; change strategy or re-inspect the page instead.\n"
                "3. Verify that the requested information/action is actually visible "
                "before declaring success.\n"
                "4. When (and only when) the goal is fully achieved, call "
                "finish_chrome_task with the final result.\n"
                "5. If blocked by CAPTCHA/2FA/login, call request_human_intervention."
            )

        try:
            for attempt in range(1, max_attempts + 1):
                attempt_input = (
                    job.goal if attempt == 1 else _continuation_goal(attempt, answer)
                )
                try:
                    answer, history = await run_chat_agent(
                        user_input=attempt_input,
                        history=history,
                        status_msg=status_proxy,
                        model=browser_model,
                        user_id=job.user_id,
                        session_id=session_id,
                        tools_override=tools,
                        tool_map_override=tool_map,
                        max_iterations_override=CHROME_MAX_ITERATIONS,
                        include_memory_context=False,
                        write_memory=False,
                        chrome_worker=True,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    print(
                        f"⚠️ Chrome attempt {attempt}/{max_attempts} failed: {exc}"
                    )
                    answer = i18n.localize(
                        f"이전 시도에서 오류가 발생했습니다: {exc}",
                        f"The previous attempt failed: {exc}",
                    )

                answer = (answer or "").strip()
                if answer.startswith(CHROME_DONE_SENTINEL):
                    summary = (
                        answer.split("\n", 1)[1].strip()
                        if "\n" in answer
                        else ""
                    )
                    if summary:
                        answer = summary
                        completed = True
                        break
                    answer = i18n.localize(
                        "브라우저 작업이 완료되었다고 보고되었지만 결과 요약이 비어 있습니다.",
                        "The browser task was marked complete but the summary was empty.",
                    )

                if attempt < max_attempts:
                    print(
                        f"🔁 Chrome goal not complete; continuing "
                        f"({attempt}/{max_attempts})"
                    )
                    try:
                        await status_proxy.edit_text(
                            i18n.localize(
                                f"🔁 목표가 아직 완료되지 않아 이어서 다시 시도합니다... "
                                f"({attempt}/{max_attempts})",
                                f"🔁 Goal not complete yet; continuing... "
                                f"({attempt}/{max_attempts})",
                            )
                        )
                    except Exception:
                        pass
                    await asyncio.sleep(min(2.0 * attempt, 8.0))

            if not completed:
                note = i18n.localize(
                    "⚠️ 목표가 완전히 달성되지 않은 상태에서 시도 횟수를 모두 사용했습니다. "
                    "위 결과를 확인해 주세요.",
                    "⚠️ All attempts were used before the goal could be confirmed "
                    "complete. Please check the result above.",
                )
                answer = f"{answer}\n\n{note}" if answer else note
        finally:
            _clear_pending_human(job.chat_id)
            await status_proxy.delete()

        answer = (answer or "").strip()
        if not answer:
            answer = i18n.localize(
                "Chrome 작업이 완료되었지만 반환된 내용이 없습니다.",
                "The Chrome task finished but returned no content.",
            )

        try:
            await self._notify(
                job,
                answer,
                title=(
                    i18n.localize(
                        "🌐 <b>Chrome 작업 완료</b>\n\n",
                        "🌐 <b>Chrome task complete</b>\n\n",
                    )
                    if completed
                    else i18n.localize(
                        "🌐 <b>Chrome 작업 결과 (미완료)</b>\n\n",
                        "🌐 <b>Chrome task result (incomplete)</b>\n\n",
                    )
                ),
            )
        except Exception as exc:
            print(f"⚠️ Chrome final notification failed: {exc}")

        def _on_complete():
            if job.user_data is not None:
                try:
                    hist = job.user_data.setdefault("history", [])
                    hist.append({"role": "assistant", "content": answer})
                except Exception:
                    pass

            try:
                from shared_env import ChatMemory

                async def _write_memory():
                    try:
                        await ChatMemory.write_log(
                            job.user_input,
                            answer,
                            ["start_chrome_task"],
                            job.user_id,
                        )
                    except Exception as exc:
                        print(f"⚠️ Chrome memory write failed: {exc}")

                asyncio.create_task(_write_memory())
            except Exception:
                pass

        try:
            job.main_loop.call_soon_threadsafe(_on_complete)
        except Exception:
            pass

    async def _request_human_intervention(
        self,
        job: ChromeJob,
        reason: str,
        instructions: str = "",
    ) -> str:
        """Pause the job until the user replies in Telegram (or the timeout expires)."""
        if not job.chat_id or not job.bot:
            return "Error: human intervention is unavailable without an active chat."

        key = _chat_key(job.chat_id)
        pending = _PendingHuman()
        with _pending_humans_lock:
            if key in _pending_humans:
                return (
                    "A human intervention request is already pending for this chat. "
                    "Wait for the user's reply instead of asking again."
                )
            _pending_humans[key] = pending

        safe_reason = html.escape(str(reason or ""))
        safe_instructions = html.escape(str(instructions or ""))
        text = i18n.localize(
            "🙋 <b>사람의 확인이 필요합니다</b>\n\n"
            f"{safe_reason}\n\n"
            + (f"{safe_instructions}\n\n" if safe_instructions else "")
            + "브라우저에서 직접 처리한 뒤 <b>이 채팅에 답장</b>을 보내 주세요. "
            f"(제한 시간 {int(CHROME_HITL_TIMEOUT)}초)",
            "🙋 <b>Human intervention required</b>\n\n"
            f"{safe_reason}\n\n"
            + (f"{safe_instructions}\n\n" if safe_instructions else "")
            + "Handle it in the browser, then <b>reply to this chat</b>. "
            f"(timeout {int(CHROME_HITL_TIMEOUT)}s)",
        )

        try:
            await self.call_on_main(
                lambda: job.bot.send_message(
                    chat_id=job.chat_id,
                    text=text,
                    parse_mode="HTML",
                ),
                job.main_loop,
            )
        except Exception as exc:
            print(f"⚠️ HITL HTML notification failed ({exc}); retrying as plain text.")
            try:
                await self.call_on_main(
                    lambda: job.bot.send_message(
                        chat_id=job.chat_id,
                        text=f"{reason}\n\n{instructions}",
                    ),
                    job.main_loop,
                )
            except Exception as exc2:
                _clear_pending_human(job.chat_id)
                return f"Error: could not notify the user about human intervention: {exc2}"

        completed = await asyncio.to_thread(pending.event.wait, CHROME_HITL_TIMEOUT)
        _clear_pending_human(job.chat_id)

        if not completed:
            return (
                "No human response arrived before the timeout. Stop the task and "
                "report to the user that manual intervention is still required."
            )

        reply = (pending.response or "").strip()
        return (
            f"Human response: {reply}\n"
            "Continue the task from the current browser state. Do not repeat the "
            "challenge that the human just handled."
            if reply
            else "The human replied without text. Re-inspect the page and continue."
        )

    def _build_tools(
        self,
        job: ChromeJob,
        chrome_tools: list,
        chrome_tool_map: dict,
    ):
        import shared_env
        from chat_tool_map import TOOL_MAP as MAIN_TOOL_MAP

        image_tool_names = {
            "screenshot",
            "take_screenshot",
            "screencast_start",
            "screencast_stop",
        }
        tools = [
            tool
            for tool in chrome_tools
            if ((tool.get("function") or {}).get("name") or "") not in image_tool_names
        ]
        tool_map = dict(chrome_tool_map)

        schemas = {
            (tool.get("function") or {}).get("name"): tool
            for tool in getattr(shared_env, "TOOLS", [])
            if (tool.get("function") or {}).get("name")
        }

        for name in _EXTRA_BACKGROUND_TOOLS:
            schema = schemas.get(name)
            func = MAIN_TOOL_MAP.get(name)
            if schema and func and name not in tool_map:
                tools.append(schema)
                tool_map[name] = func

        async def _eval_js(function_source: str) -> str:
            if "evaluate_script" in tool_map:
                return await tool_map["evaluate_script"](
                    function=function_source,
                    format="function",
                    waitForStableDom=False,
                )
            if "evaluate" in tool_map:
                return await tool_map["evaluate"](script=f"({function_source})()")
            raise RuntimeError("no evaluate tool is available on this page")

        async def read_page() -> str:
            try:
                return await _eval_js(_READ_PAGE_FUNCTION)
            except Exception as exc:
                return f"Error reading page: {exc}"

        if "read_page" not in tool_map:
            tools.append(READ_PAGE_TOOL)
            tool_map["read_page"] = read_page

        async def fill_selector(selector: str, value: str) -> str:
            selector_js = json.dumps(selector)
            value_js = json.dumps(value)
            function_source = (
                "() => {\n"
                f"const el = document.querySelector({selector_js});\n"
                "if (!el) return {ok:false, error:'selector not found'};\n"
                "el.scrollIntoView({block:'center'});\n"
                "el.focus();\n"
                "const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;\n"
                "const desc = Object.getOwnPropertyDescriptor(proto, 'value');\n"
                "if (desc && desc.set) desc.set.call(el, " + value_js + "); else el.value = " + value_js + ";\n"
                "el.dispatchEvent(new Event('input', {bubbles:true}));\n"
                "el.dispatchEvent(new Event('change', {bubbles:true}));\n"
                "return {ok:true, value: el.value};\n"
                "}"
            )
            try:
                result = await _eval_js(function_source)
                if '"ok":false' in result.replace(" ", ""):
                    return f"Error filling selector: {result}"
                return result
            except Exception as exc:
                return f"Error filling selector: {exc}"

        async def click_selector(selector: str) -> str:
            selector_js = json.dumps(selector)
            function_source = (
                "() => {\n"
                f"const el = document.querySelector({selector_js});\n"
                "if (!el) return {ok:false, error:'selector not found'};\n"
                "el.scrollIntoView({block:'center'});\n"
                "el.click();\n"
                "return {ok:true, tag: el.tagName, text: (el.innerText || el.value || '').slice(0, 80)};\n"
                "}"
            )
            try:
                result = await _eval_js(function_source)
                if '"ok":false' in result.replace(" ", ""):
                    return f"Error clicking selector: {result}"
                return result
            except Exception as exc:
                return f"Error clicking selector: {exc}"

        if "fill_selector" not in tool_map:
            tools.append(FILL_SELECTOR_TOOL)
            tool_map["fill_selector"] = fill_selector
        if "click_selector" not in tool_map:
            tools.append(CLICK_SELECTOR_TOOL)
            tool_map["click_selector"] = click_selector

        original_wait_for = tool_map.get("wait_for")
        if original_wait_for:
            async def wait_for_text(text, timeout: int = 5000, visible: bool = False) -> str:
                texts = text if isinstance(text, list) else [text]
                texts = [str(item) for item in texts if str(item).strip()]
                if not texts:
                    return "Error: no text to wait for."
                timeout_ms = max(500, min(int(timeout or 5000), 30000))
                texts_js = json.dumps(texts, ensure_ascii=False)
                prop_js = "'innerText'" if visible else "'textContent'"
                function_source = (
                    "async () => {\n"
                    f"const texts = {texts_js};\n"
                    f"const deadline = Date.now() + {timeout_ms};\n"
                    "while (Date.now() < deadline) {\n"
                    "  const body = document.body;\n"
                    f"  const prop = {prop_js};\n"
                    "  const hay = body ? (body[prop] || '') : '';\n"
                    "  const found = texts.find((item) => hay.includes(item));\n"
                    "  if (found) return {ok:true, found};\n"
                    "  await new Promise((resolve) => setTimeout(resolve, 250));\n"
                    "}\n"
                    "return {ok:false, texts};\n"
                    "}"
                )
                try:
                    result = await _eval_js(function_source)
                    if '"ok":false' in result.replace(" ", ""):
                        return f"Error: text not found within {timeout_ms}ms: {result}"
                    return result
                except Exception as exc:
                    return f"Error waiting for text: {exc}"
            tool_map["wait_for"] = wait_for_text

        original_fill = tool_map.get("fill")
        if original_fill:
            async def fill_uid(uid: str, value: str) -> str:
                if not str(uid).replace("_", "").isdigit():
                    return (
                        "Error: `fill` requires a uid like '1_24' from `take_snapshot`. "
                        "For CSS selectors from `read_page`, use `fill_selector`."
                    )
                return await original_fill(uid=uid, value=value)
            tool_map["fill"] = fill_uid

        original_click = tool_map.get("click")
        if original_click:
            async def click_uid(uid: str) -> str:
                if not str(uid).replace("_", "").isdigit():
                    return (
                        "Error: `click` requires a uid like '1_24' from `take_snapshot`. "
                        "For CSS selectors from `read_page`, use `click_selector`."
                    )
                return await original_click(uid=uid)
            tool_map["click"] = click_uid

        async def request_human_intervention(reason: str, instructions: str = "") -> str:
            return await self._request_human_intervention(job, reason, instructions)

        if "request_human_intervention" not in tool_map:
            tools.append(HUMAN_INTERVENTION_TOOL)
            tool_map["request_human_intervention"] = request_human_intervention

        async def finish_chrome_task(summary: str = "") -> str:
            return f"{CHROME_DONE_SENTINEL}\n{str(summary or '').strip()}"

        if "finish_chrome_task" not in tool_map:
            tools.append(CHROME_FINISH_TOOL)
            tool_map["finish_chrome_task"] = finish_chrome_task

        return tools, tool_map

    async def _notify(self, job: ChromeJob, text: str, title: str = "") -> None:
        if not job.chat_id or not job.bot:
            return
        try:
            from shared_env import format_to_telegram_html

            def _format(chunk: str) -> str:
                return format_to_telegram_html(chunk, max_len=100000)
        except Exception:
            import html as _html

            def _format(chunk: str) -> str:
                return _html.escape(chunk)

        plain_title = title.replace("<b>", "").replace("</b>", "")
        raw_chunks = [text[i : i + 3000] for i in range(0, len(text), 3000)] or [""]
        for idx, raw in enumerate(raw_chunks):
            body = _format(raw)
            if idx == 0 and title:
                body = f"{title}{body}"
            try:
                await self.call_on_main(
                    lambda body=body: job.bot.send_message(
                        chat_id=job.chat_id,
                        text=body,
                        parse_mode="HTML",
                    ),
                    job.main_loop,
                )
            except Exception as exc:
                print(f"⚠️ Chrome notification HTML send failed: {exc}")
                plain = f"{plain_title}{raw}" if idx == 0 else raw
                try:
                    await self.call_on_main(
                        lambda plain=plain: job.bot.send_message(
                            chat_id=job.chat_id,
                            text=plain,
                        ),
                        job.main_loop,
                    )
                except Exception as exc2:
                    print(f"⚠️ Chrome notification failed: {exc2}")
                    return

    async def call_on_main(self, coro_factory, loop: asyncio.AbstractEventLoop):
        """Run a coroutine factory on the bot's main event loop from this thread."""
        future = asyncio.run_coroutine_threadsafe(coro_factory(), loop)
        return await asyncio.wrap_future(future)

    def shutdown(self, timeout: float = 10.0) -> None:
        with self._lock:
            thread = self._thread
            if not thread or not thread.is_alive():
                return
        self._queue.put(None)
        thread.join(timeout=timeout)


chrome_runner = ChromeBackgroundRunner()


def start_chrome_task(goal: str = "", url: str = "") -> str:
    """LLM tool: enqueue the current request as a Chrome background job."""
    ctx = current_request.get()
    if not ctx:
        return "Error: Chrome background tasks are only available during a user request."

    if ctx.get("submitted"):
        return (
            f"{STARTED_SENTINEL}\n"
            + i18n.localize(
                "✅ 이미 Chrome 작업이 백그라운드에서 진행 중입니다. 완료되면 이 채팅으로 결과를 보내드립니다.",
                "✅ A Chrome task is already running in the background. The result will be sent to this chat when it finishes.",
            )
        )

    chat_id = ctx.get("chat_id")
    bot = ctx.get("bot")
    main_loop = ctx.get("main_loop")
    if not chat_id or not bot or not main_loop:
        return i18n.localize(
            "Chrome 백그라운드 작업은 텔레그램 채팅에서만 지원됩니다.",
            "Chrome background tasks are only supported in Telegram chats.",
        )

    original_input = str(ctx.get("user_input") or "").strip()
    browser_goal = str(goal or "").strip()
    start_url = str(url or "").strip()

    if original_input:
        final_goal = original_input
        if browser_goal and browser_goal not in original_input:
            final_goal = f"{final_goal}\n\n[Browser task instruction]\n{browser_goal}"
    else:
        final_goal = browser_goal

    if start_url and start_url not in final_goal:
        final_goal = f"{final_goal}\nStart URL: {start_url}".strip()

    job = ChromeJob(
        goal=final_goal,
        user_input=ctx.get("user_input") or final_goal,
        history=list(ctx.get("history") or []),
        model=ctx.get("model") or "",
        user_id=ctx.get("user_id"),
        chat_id=chat_id,
        bot=bot,
        main_loop=main_loop,
        user_data=ctx.get("user_data"),
        source=ctx.get("source", "telegram"),
    )

    ctx["submitted"] = True
    try:
        chrome_runner.submit(job)
    except Exception as exc:
        ctx["submitted"] = False
        return f"Error: failed to start Chrome background job: {exc}"

    return (
        f"{STARTED_SENTINEL}\n"
        + i18n.localize(
            "✅ Chrome 작업을 백그라운드에서 시작했습니다. 완료되면 이 채팅으로 결과를 보내드립니다.",
            "✅ The Chrome task has started in the background. The result will be sent to this chat when it finishes.",
        )
    )
