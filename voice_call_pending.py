"""
voice_call_pending.py
=======================
Pending-call store for AgentChat voice calls (polling fallback).

APNs is the fast path for server-initiated calls, but it needs a paid Apple
Developer Program membership. Until then (and as a safety net afterwards),
the app polls for a pending call in the background (BGAppRefreshTask) and
shows a local notification when one is waiting.

Flow:
1. ``POST /api/voice/call`` records a pending call here (TTL 60 minutes)
   and then tries APNs when configured.
2. The app polls ``GET /api/voice/pending`` from a background refresh task.
   It may pass ``?session_id=...`` to fetch only its own call.
3. When the app opens voice mode for the pending call it acks it via
   ``POST /api/voice/pending/ack`` so the notification is not shown twice.

Records are keyed by session_id: the morning brief runs for every allowed
user, and one user's call must not overwrite another's (seen 2026-12-12,
when two briefs landed minutes apart and only the second survived). A new
call for the same session supersedes that session's previous record.
Records are fail-soft: a missing or corrupt file behaves like "no pending
call". The old single-record file format is still read.

Honest limits (iOS decides, not us): a background refresh is a hint, not
an appointment — it may run late, or not at all on a given day, and it never
runs when the app was force-quit, in Low Power Mode, or on low battery.
The 60-minute TTL gives the refresh a window to catch the call.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_TTL_SEC = 3600


def default_store_path() -> str:
    return str(Path(__file__).resolve().parent / "storage" / "voice_calls_pending.json")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_calls(store_path: str) -> dict:
    """Load {session_id: record}; accepts the old single-record format."""
    try:
        data = json.loads(Path(store_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    calls = data.get("calls")
    if isinstance(calls, dict):
        return {
            sid: rec
            for sid, rec in calls.items()
            if isinstance(rec, dict) and rec.get("session_id") == sid
        }
    if data.get("session_id"):
        return {data["session_id"]: data}
    return {}


def _save_calls(store_path: str, calls: dict) -> None:
    path = Path(store_path)
    if not calls:
        try:
            path.unlink()
        except OSError:
            pass
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps({"calls": calls}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(tmp, path)


def _is_expired(record: dict, now: float) -> bool:
    try:
        return now >= float(record.get("expires_at", 0))
    except (TypeError, ValueError):
        return True


def _prune(calls: dict, now: float) -> dict:
    return {sid: rec for sid, rec in calls.items() if not _is_expired(rec, now)}


def record_call(store_path: str, session_id: str, text: str, lang: str = "ko",
                ttl_sec: int = DEFAULT_TTL_SEC, now: float | None = None) -> dict:
    """Record a pending call, superseding the same session's previous one."""
    now = time.time() if now is None else now
    record = {
        "session_id": session_id,
        "text": (text or "").strip(),
        "lang": (lang or "ko").strip() or "ko",
        "created_at": _now_iso(),
        # Ordering key for "most recent" (the app ignores unknown fields).
        "recorded_at": now,
        # Integer epoch seconds: the app decodes this as Int, and a JSON
        # float (time.time() + ttl) fails decoding there (seen 2026-12-12).
        "expires_at": int(now + ttl_sec),
    }
    calls = _prune(_load_calls(store_path), now)
    calls[session_id] = record
    _save_calls(store_path, calls)
    return record


def get_pending(store_path: str, session_id: str | None = None,
                now: float | None = None) -> dict | None:
    """Return a pending call, or None when there is none or it expired.

    With ``session_id``, only that session's call is returned. Without it,
    the most recently recorded unexpired call wins (single-phone default).
    """
    now = time.time() if now is None else now
    calls = _load_calls(store_path)
    live = _prune(calls, now)
    if len(live) != len(calls):
        _save_calls(store_path, live)
    if session_id:
        return live.get(session_id)
    if not live:
        return None
    return max(
        live.values(),
        key=lambda rec: float(rec.get("recorded_at", rec.get("expires_at", 0))),
    )


def ack_call(store_path: str, session_id: str, now: float | None = None) -> bool:
    """Clear the pending call for a session. Returns True if cleared."""
    now = time.time() if now is None else now
    calls = _prune(_load_calls(store_path), now)
    if session_id not in calls:
        _save_calls(store_path, calls)
        return False
    del calls[session_id]
    _save_calls(store_path, calls)
    return True
