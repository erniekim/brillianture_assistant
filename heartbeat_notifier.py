"""
heartbeat_notifier.py
=====================
Nimble-assisted triage and per-day deduplication for autonomous heartbeats.
"""

import os
import re
import json
import hashlib
import threading
from datetime import datetime, timedelta
from typing import Optional

import httpx

import shared_env
import i18n

_DEFAULT_STATE_PATH = "storage/heartbeat_notifications.json"
_MAX_SENT_ENTRIES = 50
_io_lock = threading.Lock()

_TARGET_DAY_RE = re.compile(r"^###\s*Target Day:\s*(\d{4}-\d{2}-\d{2})")
_LOG_LINE_RE = re.compile(r"^\s+\d+\.\s+(.*)$")
_NOTIFY_SUMMARY_RE = re.compile(r"\[NOTIFY_SUMMARY:\s*(.*?)\]", re.IGNORECASE | re.DOTALL)


def _env_bool(name: str, default: bool = True) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() not in ("0", "false", "no", "off", "")


def _state_path() -> str:
    path = os.path.expanduser(os.getenv("HEARTBEAT_STATE_PATH", _DEFAULT_STATE_PATH))
    if not os.path.isabs(path):
        path = os.path.join(os.getcwd(), path)
    return path


def _now(now: Optional[datetime] = None) -> datetime:
    return now or datetime.now()


def _fingerprint(text: str) -> str:
    normalized = re.sub(r"\s+", " ", (text or "").strip().lower())
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()


def _truncate(text: str, limit: int) -> str:
    text = text or ""
    return text if len(text) <= limit else text[:limit] + "..."


def _answer_choice(answers: dict, name: str) -> str:
    value = answers.get(name, {}) if isinstance(answers, dict) else {}
    if isinstance(value, dict):
        value = value.get("choice", "")
    return str(value or "").strip()


def _read_state() -> dict:
    path = _state_path()
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as e:
        print(i18n.localize(
            f"⚠️ [Heartbeat] 알림 상태 파일을 읽지 못했습니다: {e}",
            f"⚠️ [Heartbeat] Failed to read notification state: {e}",
        ))
        return {}


def _write_state(data: dict) -> None:
    path = _state_path()
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp_path = path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    except Exception as e:
        print(i18n.localize(
            f"⚠️ [Heartbeat] 알림 상태 파일을 저장하지 못했습니다: {e}",
            f"⚠️ [Heartbeat] Failed to write notification state: {e}",
        ))


def get_daily_notifications(
    now: Optional[datetime] = None,
    user_id: Optional[int | str] = None,
) -> list[dict]:
    today = _now(now).strftime("%Y-%m-%d")
    with _io_lock:
        data = _read_state()
    if data.get("date") != today:
        return []
    sent = data.get("sent") or []
    entries = [item for item in sent if isinstance(item, dict)]
    if user_id is not None:
        entries = [
            item for item in entries
            if str(item.get("user_id")) == str(user_id)
        ]
    return entries[-_MAX_SENT_ENTRIES:]


def record_daily_notification(
    summary: str,
    key: Optional[str] = None,
    source: str = "heartbeat",
    now: Optional[datetime] = None,
    user_id: Optional[int | str] = None,
) -> Optional[dict]:
    current = _now(now)
    today = current.strftime("%Y-%m-%d")
    summary = _truncate(re.sub(r"\s+", " ", summary or "").strip(), 800)
    if not summary:
        return None

    entry_key = key or _fingerprint(summary)
    uid = str(user_id) if user_id is not None else None
    with _io_lock:
        data = _read_state()
        if data.get("date") != today:
            data = {"date": today, "sent": []}
        sent = [item for item in data.get("sent", []) if isinstance(item, dict)]
        if any(
            str(item.get("user_id")) == str(uid) and item.get("key") == entry_key
            for item in sent
        ):
            return None

        entry = {
            "key": entry_key,
            "summary": summary,
            "source": source,
            "user_id": uid,
            "at": current.isoformat(timespec="seconds"),
        }
        sent.append(entry)
        _write_state({"date": today, "sent": sent[-_MAX_SENT_ENTRIES:]})
    return entry


def extract_user_log_candidates(
    logs_text: str,
    now: Optional[datetime] = None,
) -> list[dict]:
    current = _now(now)
    today = current.strftime("%Y-%m-%d")
    tomorrow = (current + timedelta(days=1)).strftime("%Y-%m-%d")
    allowed_dates = {today, tomorrow}

    candidates = []
    target_date = None
    for raw_line in (logs_text or "").splitlines():
        day_match = _TARGET_DAY_RE.match(raw_line.strip())
        if day_match:
            target_date = day_match.group(1)
            continue

        content_match = _LOG_LINE_RE.match(raw_line)
        if not content_match or target_date not in allowed_dates:
            continue

        content = (content_match.group(1) or "").strip()
        if not content:
            continue

        candidates.append({
            "key": f"log:{target_date}:{_fingerprint(content)[:16]}",
            "target_date": target_date,
            "content": _truncate(content, 1200),
        })
    return candidates


async def _ask_nimble(state: dict, questions: dict, timeout: Optional[float] = None) -> Optional[dict]:
    if not _env_bool("HEARTBEAT_NIMBLE_ENABLED", True):
        return None

    host = os.getenv("HEARTBEAT_NIMBLE_HOST", "").strip()
    if not host:
        host = shared_env.get_server_host(os.getenv("HEARTBEAT_NIMBLE_SERVER", "studio"))
    url = host.rstrip("/") + "/v1/systemone"
    model = os.getenv("HEARTBEAT_NIMBLE_MODEL", "nimble")
    if timeout is None:
        try:
            timeout = float(os.getenv("HEARTBEAT_NIMBLE_TIMEOUT", "5"))
        except ValueError:
            timeout = 5.0

    payload = {"model": model, "state": state, "questions": questions}
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(url, json=payload)
            try:
                response.raise_for_status()
            except httpx.HTTPStatusError:
                print(i18n.localize(
                    f"⚠️ [Heartbeat Nimble] HTTP {response.status_code}: {response.text[:1000]}",
                    f"⚠️ [Heartbeat Nimble] HTTP {response.status_code}: {response.text[:1000]}",
                ))
                raise
            data = response.json()
        print(f"🧭 [Heartbeat Nimble] {response.status_code} | {str(data)[:300]}")
        return data
    except Exception as e:
        print(i18n.localize(
            f"⚠️ [Heartbeat Nimble] 라우터 호출 실패: {e}",
            f"⚠️ [Heartbeat Nimble] Router call failed: {e}",
        ))
        return None


async def triage_heartbeat(
    mission_text: str,
    logs_text: str,
    holiday_info: str,
    now: Optional[datetime] = None,
    user_id: Optional[int | str] = None,
) -> dict:
    current = _now(now)
    all_candidates = extract_user_log_candidates(logs_text, current)
    sent = get_daily_notifications(current, user_id=user_id)
    sent_keys = {item.get("key") for item in sent if item.get("key")}
    candidates = [item for item in all_candidates if item["key"] not in sent_keys]

    focus_criteria = {}
    focus_option_to_key = {}
    for index, item in enumerate(candidates[:8], 1):
        option = f"LOG_{index}"
        focus_criteria[option] = (
            f"target_date={item['target_date']}; "
            f"content={_truncate(item['content'], 220)}"
        )
        focus_option_to_key[option] = item["key"]
    if focus_criteria:
        focus_criteria["NONE"] = "No user log entry needs timely notification right now"

    morning_brief_delivered = any(
        item.get("source") == "user_assist" for item in sent
    ) or current.hour >= 8

    state = {
        "current_time": current.strftime("%Y-%m-%d (%A) %H:%M:%S"),
        "day_type": holiday_info,
        "mission": _truncate(mission_text, 3500),
        "user_logs": "\n".join(
            f"- ({item['target_date']}) {_truncate(item['content'], 500)}"
            for item in candidates[:8]
        ) or "(none)",
        "already_notified_today": "\n".join(
            f"- {_truncate(item.get('summary', ''), 300)}"
            for item in sent[-8:] if item.get("summary")
        ) or "(none)",
        "morning_brief_already_delivered": morning_brief_delivered,
    }

    questions = {
        "should_act": {
            "type": "choice",
            "instructions": (
                "Decide whether the autonomous heartbeat must proactively deliver information "
                "to the user right now. Compare the mission timing, user logs, current time, "
                "and today's already-delivered notifications. A generic morning briefing "
                "(weather, holidays, general daily recap) is handled elsewhere and must not "
                "trigger this heartbeat."
            ),
            "criteria": {
                "YES": (
                    "A mission item is due now, or a user log for today/tomorrow needs timely "
                    "action or preparation, or genuinely new urgent information must be "
                    "delivered now."
                ),
                "NO": (
                    "Nothing is due now, the only content would repeat the morning briefing or "
                    "general schedule, or the same information has already been delivered today."
                ),
            },
        },
        "action_type": {
            "type": "choice",
            "instructions": "Classify the single most important reason for this heartbeat action.",
            "criteria": {
                "MISSION_DUE": "A time-specific task or report defined in the mission is due now.",
                "USER_LOG_DUE": "A user log entry for today/tomorrow requires timely attention now.",
                "NEW_INFO": "New external or urgent information must be checked and delivered now.",
                "NONE": "No action is needed now.",
            },
        },
    }

    if focus_criteria:
        questions["focus_log_key"] = {
            "type": "choice",
            "instructions": "Select the user log entry that needs attention now, if any.",
            "criteria": focus_criteria,
        }

    data = await _ask_nimble(state, questions)
    if data is None:
        return {
            "should_act": True,
            "action_type": "FALLBACK",
            "focus_key": None,
            "candidates": candidates,
            "all_candidates": all_candidates,
            "sent": sent,
            "morning_brief_already_delivered": morning_brief_delivered,
        }

    answers = data.get("answers", {}) if isinstance(data, dict) else {}
    should_act = _answer_choice(answers, "should_act").upper() == "YES"
    action_type = _answer_choice(answers, "action_type").upper()
    focus_key = focus_option_to_key.get(_answer_choice(answers, "focus_log_key"))
    if action_type == "":
        action_type = "FALLBACK" if should_act else "NONE"
    elif action_type == "NONE":
        should_act = False

    valid_keys = {item["key"] for item in candidates}
    if focus_key not in valid_keys:
        focus_key = None

    return {
        "should_act": should_act,
        "action_type": action_type or "NONE",
        "focus_key": focus_key,
        "candidates": candidates,
        "all_candidates": all_candidates,
        "sent": sent,
        "morning_brief_already_delivered": morning_brief_delivered,
    }


async def should_send_notification(
    message: str,
    now: Optional[datetime] = None,
    user_id: Optional[int | str] = None,
) -> bool:
    message = (message or "").strip()
    if not message:
        return False

    sent = get_daily_notifications(now, user_id=user_id)
    if not sent:
        return True

    message_fp = _fingerprint(message)
    for item in sent:
        if item.get("key") == message_fp:
            print(i18n.localize(
                "🧭 [Heartbeat] 동일한 알림이 이미 전송되어 건너뜁니다.",
                "🧭 [Heartbeat] Skipping an identical notification already sent today.",
            ))
            return False
        summary = item.get("summary", "")
        if summary and _fingerprint(summary) == message_fp:
            return False

    state = {
        "current_time": _now(now).strftime("%Y-%m-%d (%A) %H:%M:%S"),
        "candidate_message": _truncate(message, 3500),
        "already_notified_today": "\n".join(
            f"- {_truncate(item.get('summary', ''), 300)}"
            for item in sent[-8:] if item.get("summary")
        ) or "(none)",
    }
    questions = {
        "should_send": {
            "type": "choice",
            "instructions": (
                "Decide whether this candidate message contains new or necessary information "
                "that has not already been delivered today. Avoid information overload; if it "
                "largely repeats an already-notified item, do not send it."
            ),
            "criteria": {
                "YES": (
                    "The candidate adds genuinely new, actionable, or urgent information not "
                    "covered by the already notified items."
                ),
                "NO": (
                    "The candidate repeats, summarizes, or overlaps substantially with "
                    "information already delivered today, or is a generic non-actionable recap."
                ),
            },
        }
    }

    data = await _ask_nimble(state, questions)
    if data is None:
        return True

    answers = data.get("answers", {}) if isinstance(data, dict) else {}
    choice = _answer_choice(answers, "should_send").upper()
    if choice == "NO":
        print(i18n.localize(
            "🧭 [Heartbeat] 당일 중복 정보로 판단되어 전송을 건너뜁니다.",
            "🧭 [Heartbeat] Skipping because nimble judged it as already notified today.",
        ))
        return False
    return True


def split_notification_metadata(text: str) -> tuple[str, str]:
    text = text or ""
    match = _NOTIFY_SUMMARY_RE.search(text)
    summary = re.sub(r"\s+", " ", match.group(1)).strip() if match else ""
    cleaned = _NOTIFY_SUMMARY_RE.sub("", text).strip()
    return cleaned, summary


def record_notification(
    message: str,
    focus_key: Optional[str] = None,
    source: str = "heartbeat",
    now: Optional[datetime] = None,
    summary: Optional[str] = None,
    user_id: Optional[int | str] = None,
) -> Optional[dict]:
    summary = summary or _truncate(re.sub(r"\s+", " ", message or "").strip(), 800)
    key = focus_key or f"heartbeat:{_fingerprint(message)[:16]}"
    return record_daily_notification(
        summary, key=key, source=source, now=now, user_id=user_id
    )
