"""
chat_user_assistant.py
======================
Smart Assistant and User Log Services
Handles /user_log, /user_assist, and scheduled morning/evening user advice jobs.
"""

import os
import re
import html
import json
import inspect
import asyncio
from datetime import datetime, timedelta as td
from pathlib import Path
from telegram import Update
from telegram.ext import ContextTypes

import shared_env
from shared_env import *
from chat_agent_tools import *
from chat_tool_map import TOOL_MAP
from tool_validator import validated_execute_tool
import i18n
from tts_text import expand_symbols, needs_cleanup, tts_prompt

# User that receives the daily brief by phone first (WhatsApp whitelist owner).
DAILY_CALL_USER_ID = int(os.getenv("VOICE_DAILY_CALL_USER_ID", "0") or 0)
# The bridge handles one announcement call at a time, so serialize outbound calls.
_CALL_LOCK = asyncio.Lock()

_TTS_TAG_RE = re.compile(r"<[^>]+>")
_TTS_NOISE_RE = re.compile(
    r"[#*_`>~|•●▪◦\[\]{}]|[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]"
)

_CALL_SUMMARY_PROMPT_KO = (
    "너는 아침 전화 브리핑을 편집하는 비서다. 아래 일일 브리핑을 전화로 읽기 좋게 압축하라. "
    "규칙: (1) 오늘 반드시 알아야 할 중요 내용 2~3개와 오늘·내일 진행 일정만 남긴다. "
    "(2) 인사말, 일반적인 날씨 설명, 조언·팁, 감사 인사, 마크다운, 이모지, 링크, 출처 표기는 삭제한다. "
    "(3) 일정은 시간 순서대로 핵심만 짧게 말한다. "
    "(4) 전체 4문장 이내, {limit}자 이내로 작성한다. "
    "(5) 제목이나 설명 없이 실제로 읽을 문장만 출력한다."
)
_CALL_SUMMARY_PROMPT_EN = (
    "You are the editor of a morning phone briefing. Compress the daily brief below "
    "so it sounds natural when read aloud on a call. Rules: (1) keep only the 2-3 "
    "must-know items for today plus today's and tomorrow's schedule or progress; "
    "(2) remove greetings, generic weather descriptions, tips, thanks, markdown, emoji, "
    "links and citations; (3) state schedule items briefly in time order; "
    "(4) use at most 4 sentences and {limit} characters; "
    "(5) output only the spoken script, with no title or preamble."
)


def _env_enabled(name: str, default: bool = True) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() not in ("0", "false", "no", "off", "")


def _call_char_limit() -> int:
    raw = os.getenv("VOICE_DAILY_CALL_MAX_CHARS", "").strip()
    try:
        limit = int(raw) if raw else 240
    except ValueError:
        limit = 240
    return max(60, limit)


def _call_summary_prompt(lang: str, limit: int) -> str:
    if (lang or "").lower().startswith("ko"):
        return os.getenv("VOICE_DAILY_CALL_SUMMARY_PROMPT_KO") or (
            _CALL_SUMMARY_PROMPT_KO.format(limit=limit)
        )
    return os.getenv("VOICE_DAILY_CALL_SUMMARY_PROMPT_EN") or (
        _CALL_SUMMARY_PROMPT_EN.format(limit=limit)
    )


def _truncate_spoken(text: str, limit: int) -> str:
    """Cap the spoken script at a sentence boundary so the call stays short."""
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    boundaries = list(re.finditer(r"[.!?。？！](?:\s|$)", cut))
    if boundaries:
        return cut[: boundaries[-1].end()].strip()
    cut = cut.rsplit(" ", 1)[0].rstrip(" ,;:")
    return cut or text[:limit]


def _plain_for_tts(text: str, lang: str = "ko") -> str:
    """Strip HTML/markdown/emoji and speak symbols so the phone reads it naturally."""
    if not text:
        return ""
    text = _TTS_TAG_RE.sub(" ", text)
    text = html.unescape(text)
    text = expand_symbols(text, lang)
    text = _TTS_NOISE_RE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def _record_user_assist_notification(content: str, user_id: int) -> None:
    try:
        from heartbeat_notifier import record_daily_notification

        record_daily_notification(content, source="user_assist", user_id=user_id)
    except Exception as e:
        print(f"⚠️ [UserAssist] Failed to record notification state: {e}")


async def _clean_for_tts_llm(text: str, lang: str) -> str:
    """Spell out foreign scripts the ko/en voice cannot pronounce."""
    try:
        from llm_agent_config import get_agent_config, get_async_ollama_client

        model = os.getenv("VOICE_TTS_CLEAN_MODEL") or os.getenv("MODEL")
        if not model:
            model = get_agent_config("chat").model
        client = get_async_ollama_client(
            server_name=os.getenv("VOICE_FAST_SERVER", "studio"),
            timeout=30.0,
        )
        response = await client.chat(
            model=model,
            messages=[
                {"role": "system", "content": tts_prompt(lang)},
                {"role": "user", "content": text},
            ],
            options={"temperature": 0.1},
        )
        cleaned = ((response.get("message") or {}).get("content") or "").strip()
        if cleaned:
            if needs_cleanup(cleaned, lang):
                print(
                    "⚠️ [DailyCall] tts cleanup left unsupported characters; "
                    "the voice may mispronounce them"
                )
            print(f"🔤 [DailyCall] tts cleanup: {len(text)} -> {len(cleaned)} chars")
            return cleaned
    except Exception as exc:
        print(f"⚠️ [DailyCall] tts cleanup failed: {exc}; using plain text")
    return text


async def _summarize_for_call(text: str, lang: str, limit: int) -> str:
    """Compress the daily brief into a short, speakable script for the call."""
    try:
        from llm_agent_config import get_agent_config, get_async_ollama_client

        model = (
            os.getenv("VOICE_DAILY_CALL_SUMMARY_MODEL")
            or os.getenv("VOICE_TTS_CLEAN_MODEL")
            or os.getenv("MODEL")
        )
        if not model:
            model = get_agent_config("chat").model
        client = get_async_ollama_client(
            server_name=os.getenv("VOICE_FAST_SERVER", "studio"),
            timeout=30.0,
        )
        response = await client.chat(
            model=model,
            messages=[
                {"role": "system", "content": _call_summary_prompt(lang, limit)},
                {"role": "user", "content": text},
            ],
            options={"temperature": 0.2},
        )
        summary = ((response.get("message") or {}).get("content") or "").strip()
        if summary:
            print(f"📞 [DailyCall] summary: {len(text)} -> {len(summary)} chars")
            return summary
    except Exception as exc:
        print(f"⚠️ [DailyCall] summary failed: {exc}; using the brief as-is")
    return text


def _bridge_candidates() -> list[str]:
    """Bridge URLs to try: configured value(s), then localhost for host-mode runs."""
    raw = os.getenv("VOICE_BRIDGE_URL", "http://whatsapp-bridge:8770")
    urls = [u.strip().rstrip("/") for u in raw.split(",") if u.strip()]
    if not urls:
        urls = ["http://whatsapp-bridge:8770"]
    if not any("localhost" in u or "127.0.0.1" in u for u in urls):
        urls.append("http://localhost:8770")
    return urls


def _call_targets_path() -> Path:
    configured = os.getenv("VOICE_CALL_TARGETS_FILE", "").strip()
    if configured:
        return Path(configured)
    return Path(os.getenv("PROJECT_DIR", ".")) / "storage" / "voice_call_targets.json"


def _normalize_phone(value) -> str:
    """Keep a leading '+' and digits; reject values without enough digits."""
    text = re.sub(r"[^\d+]", "", str(value or "").strip())
    if not text or text.count("+") > 1 or ("+" in text and not text.startswith("+")):
        return ""
    digits = text[1:] if text.startswith("+") else text
    return text if len(digits) >= 6 else ""


def _load_call_targets() -> dict[str, str]:
    """Load user_id -> phone mappings from the JSON file and env override.

    JSON may be either ``{"<user_id>": "<phone>"}`` or a list of objects with
    ``user_id``/``phone`` keys. ``VOICE_CALL_TARGETS`` wins over the file.
    """
    targets: dict[str, str] = {}
    path = _call_targets_path()
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            entries = data.items()
        elif isinstance(data, list):
            entries = (
                (
                    item.get("user_id") or item.get("telegram_user_id") or item.get("id"),
                    item.get("phone") or item.get("phone_number") or item.get("target"),
                )
                for item in data
                if isinstance(item, dict)
            )
        else:
            entries = ()
        for raw_id, raw_phone in entries:
            user_id = str(raw_id or "").strip()
            phone = _normalize_phone(raw_phone)
            if user_id.isdigit() and phone:
                targets[user_id] = phone
    except FileNotFoundError:
        pass
    except Exception as exc:
        print(f"⚠️ [DailyCall] failed to read {path}: {exc}")

    raw = os.getenv("VOICE_CALL_TARGETS", "").strip()
    for entry in raw.split(","):
        if not entry.strip():
            continue
        for sep in (":", "="):
            if sep in entry:
                raw_id, raw_phone = entry.split(sep, 1)
                break
        else:
            continue
        user_id = raw_id.strip()
        phone = _normalize_phone(raw_phone)
        if user_id.isdigit() and phone:
            targets[user_id] = phone
    return targets


def _call_target_for(user_id: int) -> str:
    """Resolve the phone number for a user, preserving legacy single-target use."""
    target = _load_call_targets().get(str(user_id), "")
    if target:
        return target
    if user_id == DAILY_CALL_USER_ID:
        return _normalize_phone(os.getenv("VOICE_CALL_TARGET", ""))
    return ""


async def announce_daily_update_by_call(user_id: int, text: str) -> bool:
    """Best-effort: read a compressed brief aloud, then the caller sends Telegram.

    Delivery path is chosen by ``VOICE_DAILY_CALL_VIA_APP`` (default 0):
    - 0: WhatsApp bridge ``POST /call`` to the user's mapped number. The target
      number comes from ``VOICE_CALL_TARGETS`` / the JSON mapping file; only
      ``VOICE_DAILY_CALL_USER_ID`` falls back to the legacy ``VOICE_CALL_TARGET``.
      Returns True only when the whole announcement was delivered.
    - 1: AgentChat app call via ``POST /api/voice/call`` (records a pending call
      for the app's background polling + tries APNs). No phone number is needed;
      the session is ``user_assistant_<user_id>`` so the app opens that chat.
      Returns True when the call was recorded.

    The spoken script keeps only the key items and today/tomorrow schedule so
    the call stays short. Any failure returns False so the caller can continue
    with Telegram only.
    """
    enabled = os.getenv("VOICE_DAILY_CALL_ENABLED", "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
        "",
    )
    if not enabled:
        return False

    lang = "ko" if i18n.is_korean() else "en"
    plain = _plain_for_tts(text, lang)
    if not plain:
        return False

    limit = _call_char_limit()
    if _env_enabled("VOICE_DAILY_CALL_SUMMARY", True):
        plain = await _summarize_for_call(plain, lang, limit)

    if needs_cleanup(plain, lang):
        plain = await _clean_for_tts_llm(plain, lang)

    plain = _truncate_spoken(plain, limit)
    if not plain:
        return False

    if _env_enabled("VOICE_DAILY_CALL_VIA_APP", False):
        return await _announce_via_app(user_id, plain, lang)
    return await _announce_via_whatsapp(user_id, plain, lang)


def _app_api_candidates() -> list[str]:
    """App voice-call API URLs: configured value, then localhost, then the service name."""
    raw = os.getenv("VOICE_APP_API_URL", "http://localhost:8790")
    urls = [u.strip().rstrip("/") for u in raw.split(",") if u.strip()]
    if not urls:
        urls = ["http://localhost:8790"]
    if not any("chat-agent" in u for u in urls):
        urls.append("http://chat-agent:8790")
    return urls


async def _announce_via_app(user_id: int, text: str, lang: str) -> bool:
    """Place an AgentChat app voice call for the daily brief.

    Fire-and-forget: ``POST /api/voice/call`` returns as soon as the pending
    call is recorded, so this never blocks the Telegram brief that follows.
    """
    session_id = f"user_assistant_{user_id}"
    payload = {"text": text, "lang": lang, "session_id": session_id}
    headers: dict[str, str] = {}
    token = os.getenv("AGENT_API_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        import httpx
    except Exception as exc:
        print(f"⚠️ [DailyCall] app call failed for user {user_id}: {exc}; sending Telegram only")
        return False

    res = None
    data: dict = {}
    for base in _app_api_candidates():
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                res = await client.post(base + "/api/voice/call", json=payload, headers=headers)
            ctype = res.headers.get("content-type", "")
            data = res.json() if ctype.startswith("application/json") else {}
            break
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            res = None
            data = {}
            print(f"⚠️ [DailyCall] app API unreachable at {base}: {exc}; trying next")
        except Exception as exc:
            print(f"⚠️ [DailyCall] app call failed for user {user_id}: {exc}; sending Telegram only")
            return False

    if res is None:
        print(f"⚠️ [DailyCall] app call failed for user {user_id}; sending Telegram only")
        return False

    ok = res.status_code == 200 and data.get("status") == "ok"
    if ok:
        print(
            f"📞 [DailyCall] app call placed for user {user_id} "
            f"(session {session_id}, pushed={data.get('pushed', 0)})"
        )
    else:
        print(
            f"⚠️ [DailyCall] app call skipped for user {user_id}: "
            f"{data.get('status', res.status_code)} {data.get('error', '')}"
        )
    return ok


async def _announce_via_whatsapp(user_id: int, text: str, lang: str) -> bool:
    """Call the user's mapped number through the WhatsApp bridge."""
    target = _call_target_for(user_id)
    if not target:
        return False

    payload = {
        "text": text,
        "lang": lang,
        "target": target,
    }
    # Match the bridge's estimate (3 chars/sec) plus a wider margin so the
    # client never gives up before the server's own deadline.
    estimated = float(max(240, (len(plain) + 2) // 3 + 300))
    raw_timeout = os.getenv("VOICE_CALL_TIMEOUT_SEC", "").strip()
    if raw_timeout:
        timeout = float(raw_timeout)
        if timeout <= 0:
            timeout = None
        elif timeout < estimated:
            # A stale short timeout (e.g. 15s from an old test) cancels the HTTP
            # request mid-announcement, which also hangs up the call.
            print(
                f"⚠️ [DailyCall] VOICE_CALL_TIMEOUT_SEC={timeout:.0f}s is shorter than "
                f"the estimated {estimated:.0f}s for {len(plain)} chars; using the estimate"
            )
            timeout = estimated
    else:
        timeout = estimated
    timeout_label = f"{timeout:.0f}s" if timeout else "none"
    print(
        f"📞 [DailyCall] announcing {len(plain)} chars (timeout={timeout_label}) \n {(payload)}"
    )
    try:
        import httpx
    except Exception as exc:
        print(f"⚠️ [DailyCall] call failed for user {user_id}: {exc}; sending Telegram only")
        return False

    res = None
    data = {}
    last_exc = None
    async with _CALL_LOCK:
        for base in _bridge_candidates():
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    res = await client.post(base + "/call", json=payload)
                ctype = res.headers.get("content-type", "")
                data = res.json() if ctype.startswith("application/json") else {}
                break
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                # DNS/service-name miss is normal when the agent runs on the host
                # while the bridge lives in Docker; try the published localhost port.
                last_exc = exc
                print(f"⚠️ [DailyCall] bridge unreachable at {base}: {exc}; trying next")
            except Exception as exc:
                last_exc = exc
                break

    if res is None:
        print(f"⚠️ [DailyCall] call failed for user {user_id}: {last_exc}; sending Telegram only")
        return False

    ok = res.status_code == 200 and data.get("status") == "ok"
    if ok:
        print(f"📞 [DailyCall] announcement completed for user {user_id}")
    else:
        print(
            f"⚠️ [DailyCall] voice skipped for user {user_id}: "
            f"{data.get('status', res.status_code)} {data.get('error', '')}"
        )
    return ok


async def extract_target_date_llm(text: str, base_date_str: str) -> str:
    """
    Infer the execution/target date (YYYY-MM-DD) from user input context using an LLM.
    """
    prompt = f"""You are an assistant that extracts the target date of an event/task from user input text.

Today is: {base_date_str}

User Input: "{text}"

Task:
Determine the exact target date (YYYY-MM-DD) associated with the task/event in the user input.
- If relative days like "tomorrow", "next Monday", "this Friday", "in 3 days" are mentioned, calculate the exact date based on Today ({base_date_str}).
- If a specific date (e.g., "9/15", "Oct 3rd") is mentioned, convert it to YYYY-MM-DD.
- If no date context is found, return Today's date ({base_date_str}).

Respond ONLY with a JSON object in this format:
{{"target_date": "YYYY-MM-DD"}}
"""
    try:
        # Use a lightweight model or the configured agent
        cfg = get_agent_config("user_assist")
        target_model = cfg.model

        response = await chat_with_fresh_client(
            messages=[{"role": "user", "content": prompt}],
            model=target_model,
            agent_name="user_assist",
        )
        content = response["message"].get("content", "").strip()

        # Parse JSON
        json_match = re.search(r'\{.*\}', content, re.DOTALL)
        if json_match:
            data = json.loads(json_match.group(0))
            extracted_date = data.get("target_date", "").strip()
            # Validate YYYY-MM-DD
            if re.match(r'^\d{4}-\d{2}-\d{2}$', extracted_date):
                return extracted_date

    except Exception as e:
        print(f"⚠️ [LLM Date Extract Failed] {e} -> Fallback to base date")

    # On failure, fall back to the base date
    return base_date_str

async def handle_user_log(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler that saves a user's daily/work log to the graph DB (/user_log)"""
    user_id = update.effective_user.id
    msg = update.message
    if user_id not in ALLOWED_USERS:
        await msg.reply_text("Access denied.")
        return
    log_content = " ".join(context.args).strip()
    if not log_content:
        await msg.reply_text(
            i18n.localize(
                "**Usage:** /user_log [content]\n\nExample: /user_log 다음주 화요일까지 리포트 작성하기",
                "**Usage:** /user_log [content]\n\nExample: /user_log Write the report by next Tuesday",
            ),
            parse_mode="Markdown"
        )
        return

    today = datetime.now().strftime("%Y-%m-%d")

    try:
        target_date = await save_user_log_from_text(log_content, user_id)
        preview = (log_content[:100] + "...") if len(log_content) > 100 else log_content
        formatted_preview = format_to_telegram_html(preview)

        date_info = f"Record Date: {today}"
        if target_date != today:
            date_info += f"\n<b>Target Date: {target_date}</b>"

        await msg.reply_text(
            f"<b>Record saved.</b>\n\n"
            f"{date_info}\n"
            f"Content:\n{formatted_preview}\n\n"
            f"Use /user_assist for assistant advice.",
            parse_mode="HTML"
        )
    except Exception as e:
        error_str = f"Error saving record: {str(e)}"
        print(error_str)
        await msg.reply_text(error_str)

async def save_user_log_from_text(user_input: str, user_id):
    """
    Lightweight user log save function (callable directly without an Update object)
    """
    today = datetime.now().strftime("%Y-%m-%d")
    target_date = await extract_target_date_llm(user_input, today)
    try:
        await wiki_graph.add_user_log(str(user_id), user_input, date=today, target_date=target_date)
        print(f"✅ User log saved for user {user_id}: {user_input[:30]}...")
        return target_date
    except Exception as e:
        print(f"❌ Failed to save user log: {e}")
        return today  # On failure, fall back to the record date

async def handle_user_assist(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Smart assistant handler based on Telegram message requests (/user_assist)"""
    user_id = update.effective_user.id
    msg = update.message

    if user_id not in ALLOWED_USERS:
        await msg.reply_text("Access denied.")
        return

    status_msg = await msg.reply_text(
        "<b>Analyzing your records...</b>\nReviewing past schedule and preparing smart advice.",
        parse_mode="HTML"
    )
    
    await process_user_assistant(user_id, context, status_msg=status_msg, announce=True)


async def run_scheduled_user_assist(context: ContextTypes.DEFAULT_TYPE):
    """Run for all ALLOWED_USERS when a separate scheduler or trigger fires"""
    print("Starting scheduled user assist task for ALLOWED_USERS...")
    tasks = [
        process_user_assistant(user_id=user_id, context=context, announce=True)
        for user_id in ALLOWED_USERS
    ]
    await asyncio.gather(*tasks, return_exceptions=True)
    print("Completed scheduled user assist task.")


async def process_user_assistant(
    user_id: int, 
    context: ContextTypes.DEFAULT_TYPE, 
    status_msg=None,
    announce: bool = False,
) -> None:
    """
    Asynchronous assistant analysis and Telegram message delivery logic for a single user.
    - Provides weather, holidays, today/tomorrow schedule, and assistant briefings regardless of logs_text presence.
    """
    bot = context.bot
    locks = get_llm_locks()
    session_id = f"user_assistant_{user_id}" if user_id else "default"

    try:
        # Query user logs by target_date from the DB
        logs_text = await wiki_graph.get_user_logs(str(user_id), limit=50)

        now = datetime.now()
        tomorrow = now + td(days=1)
        
        today_str = now.strftime("%Y-%m-%d (%A)")
        tomorrow_str = tomorrow.strftime("%Y-%m-%d (%A)")
        
        holiday_info = ""
        try:
            kr_holidays = holidays.KR(years=now.year)
            if kr_holidays and isinstance(kr_holidays, dict):
                if now.date() in kr_holidays:
                    holiday_info += f"Today ({now.strftime('%Y-%m-%d')}) is a holiday: {kr_holidays[now.date()]}\n"
                if tomorrow.date() in kr_holidays:
                    holiday_info += f"Tomorrow ({tomorrow.strftime('%Y-%m-%d')}) is a holiday: {kr_holidays[tomorrow.date()]}"
        except Exception as ex:
            print(f"Holiday check failed: {ex}")

        # Branch prompt wording based on whether records exist
        user_records_section = (
            f"## User's Saved Records:\n{logs_text}" 
            if logs_text 
            else "## User's Saved Records:\n(No specific records saved for today/tomorrow.)"
        )

        assistant_prompt = f"""You are a smart, warm, and highly proactive personal executive assistant.

## Current Context:
- **Today**: {today_str}
- **Tomorrow**: {tomorrow_str}
{f'- Holiday Info:\n{holiday_info}' if holiday_info else ''}

## Primary Task:
Provide a daily brief and actionable guidance **STRICTLY FOCUSED ON TODAY AND TOMORROW**. 
Even if user records are sparse or empty, act as a professional personal secretary by checking today's weather/environment, providing daily life tips, and highlighting key actions for today/tomorrow.

## Guidelines & Rules:
1. **WEATHER & ENVIRONMENT FIRST**:
   - Check and incorporate today's weather and ambient conditions if relevant tools are available.
   - Mention practical advice like clothing recommendations, umbrella reminders, or air quality tips.
2. **STRICT TIME SCOPE (TODAY & TOMORROW ONLY)**:
   - Focus solely on plans, tasks, and ideas that need action **Today** or **Tomorrow**.
   - **DO NOT include overdue task lists**, past completed records, or general historical summaries.
   - Ignore far-future tasks (e.g., next week/month).
3. **TONE & FORMAT**:
   - Polite, clear, professional, and encouraging tone in **{i18n.output_language_name()}**.
   - Use standard Telegram HTML formatting where suitable.

## Response Format (in {i18n.output_language_name()}):

### ☀️ TODAY'S BRIEFING
- **Weather & Environment:** (Use weather tools if needed to check weather) Today's weather forecast, temperature, and practical advice (e.g., umbrella, clothes).
- **Schedule & Special Notes:** Holiday/Weekend notice or key timing alerts for today & tomorrow.

### 📅 TODAY & TOMORROW TODO
- **Key Focus / Plans:** Actionable tasks derived from user records scheduled for today or tomorrow. (If no records exist, provide 1-2 standard high-value productivity suggestions for today).

### 💡 Executive Assistant Suggestions
- Actionable advice, mental/health care tips, or preparation steps tailored specifically for today and tomorrow.

{user_records_section}
"""
        if status_msg:
            try:
                await status_msg.edit_text(
                    "<b>Analyzing today's context...</b>\nChecking schedule, weather, and assistant insights.",
                    parse_mode="HTML"
                )
            except Exception:
                pass

        assist_cfg = get_agent_config("user_assist")
        target_model = assist_cfg.model

        history = [{"role": "user", "content": assistant_prompt}]
        used_tools_in_session = []

        while True:
            async with get_agent_lock("user_assist"):
                response = await chat_with_fresh_client(
                    history,
                    target_model,
                    agent_name="user_assist",
                    tools=WEB_TOOLS + ETC_TOOLS + WIKI_TOOLS + WEATHER_TOOLS + TOOLS_ANALYSIS_STOCKS,
                    session_id=session_id,
                )

            msg = response["message"]
            content = msg.get('content', '')

            # Fallback handling for parsing tool-call JSON
            if not msg.get("tool_calls") and content:
                json_match = re.search(r'```json\s*(.*?)\s*```', content, re.DOTALL)
                extracted_json = None
                if json_match:
                    try:
                        extracted_json = json.loads(json_match.group(1).strip())
                    except Exception as e:
                        print(i18n.localize(f"⚠️ [Error] JSON 코드 블록 파싱 실패: {e}", f"⚠️ [Error] Failed to parse JSON code block: {e}"))
                else:
                    try:
                        json_match = re.search(r'(\{.*\})', content, re.DOTALL)
                        if json_match:
                            extracted_json = json.loads(json_match.group(1).strip())
                    except Exception:
                        pass

                if extracted_json and isinstance(extracted_json, dict):
                    tool_name = extracted_json.get("tool_name") or extracted_json.get("name")
                    params = extracted_json.get("params") or extracted_json.get("arguments") or extracted_json
                    if isinstance(tool_name, str) and tool_name.strip():
                        if isinstance(params, dict):
                            params = {k: v for k, v in params.items() if k not in ["tool_name", "name", "params", "arguments"]}
                        msg["tool_calls"] = [{
                            "type": "function",
                            "function": {
                                "name": tool_name.strip(),
                                "arguments": params
                            }
                        }]
                        print(i18n.localize(f"⚠️ [Fix] 본문의 '{tool_name}' 도구를 감지하여 변환했습니다: {params}", f"⚠️ [Fix] Detected and converted the '{tool_name}' tool call from the body text: {params}"))

            # No further tool calls (send final answer)
            if not msg.get("tool_calls"):
                # Phone-first delivery: read the brief aloud, then always send
                # Telegram (voice failures/interruptions never block it).
                if announce:
                    await announce_daily_update_by_call(user_id, content)
                formatted_answer = format_to_telegram_html(content, max_len=3000)

                if len(formatted_answer) <= 3000:
                    if status_msg:
                        try:
                            await status_msg.edit_text(
                                f"<b>Smart Assistant Response</b>\n\n{formatted_answer}",
                                parse_mode="HTML"
                            )
                        except Exception:
                            await bot.send_message(
                                chat_id=user_id,
                                text=f"<b>Smart Assistant Response</b>\n\n{formatted_answer}",
                                parse_mode="HTML"
                            )
                    else:
                        await bot.send_message(
                            chat_id=user_id,
                            text=f"<b>Smart Assistant Response</b>\n\n{formatted_answer}",
                            parse_mode="HTML"
                        )
                    _record_user_assist_notification(content, user_id)
                    return
                else:
                    chunk_size = 3000
                    raw_chunks = [content[i:i+chunk_size] for i in range(0, len(content), chunk_size)]
                    
                    for idx, raw_chunk in enumerate(raw_chunks):
                        formatted_chunk = format_to_telegram_html(raw_chunk)
                        if idx == 0 and status_msg:
                            try:
                                await status_msg.edit_text(
                                    f"<b>Smart Assistant Response (1/{len(raw_chunks)})</b>\n\n{formatted_chunk}",
                                    parse_mode="HTML"
                                )
                            except Exception:
                                await bot.send_message(
                                    chat_id=user_id,
                                    text=f"<b>Smart Assistant Response (1/{len(raw_chunks)})</b>\n\n{formatted_chunk}",
                                    parse_mode="HTML"
                                )
                        else:
                            await bot.send_message(
                                chat_id=user_id,
                                text=f"<b>(Continued {idx+1}/{len(raw_chunks)})</b>\n\n{formatted_chunk}",
                                parse_mode="HTML"
                            )
                    _record_user_assist_notification(content, user_id)
                    return
            
            # Tool execution
            history.append(msg)
            tool_calls = msg.get("tool_calls") if isinstance(msg, dict) else getattr(msg, "tool_calls", None)
            for tool in tool_calls:
                if hasattr(tool, "function"):
                    t_name = tool.function.name
                    t_args = tool.function.arguments
                else:
                    t_name = tool["function"]["name"]
                    t_args = tool["function"]["arguments"]

                used_tools_in_session.append(t_name)
                print(f"🔧 [Action] {t_name}({t_args})")

                if t_name in TOOL_MAP:
                    result = await validated_execute_tool(t_name, t_args, TOOL_MAP)
                    print(f"📤 [Observation] {str(result)}...")
                else: 
                    result = "Error: Tool not found."
                
                history.append({
                    "role": "tool",
                    "name": t_name,
                    "content": str(result)
                })

    except Exception as e:
        error_str = f"Error generating assistant response: {str(e)}"
        print(error_str)
        safe_error = html.escape(error_str)
        try:
            if status_msg:
                await status_msg.edit_text(safe_error, parse_mode="HTML")
            else:
                await bot.send_message(chat_id=user_id, text=safe_error, parse_mode="HTML")
        except Exception:
            try:
                await bot.send_message(chat_id=user_id, text=safe_error, parse_mode="HTML")
            except Exception:
                pass
