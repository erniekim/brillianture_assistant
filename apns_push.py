"""
apns_push.py
============
Apple Push Notification service (APNs) sender for AgentChat voice calls.

WhatsApp is an unofficial client: WhatsApp can reject its client version at
any time (see the 405 outage in December 2026). AgentChat is Kim's own iPhone
app, so server-initiated voice calls go through Apple Push Notifications
instead: the server sends a push, the app opens voice mode for that session,
and the conversation continues over the existing ``POST /voice`` NDJSON flow
(``voice_api.py``). STT/TTS stay on the phone.

How it fits together
--------------------
1. The app registers its APNs device token once:
   ``POST /api/push/register`` (``agent_http_api.py``) with
   ``{"device_token": "<64 hex chars>", "platform": "ios"}``.
   Tokens are stored in ``storage/push_tokens.json`` (never committed).
2. A caller (e.g. the daily brief) triggers a call:
   ``POST /api/voice/call`` with ``{"text": "<opening line>",
   "session_id": "<optional>", "lang": "ko"}``.
3. This module sends one APNs push per registered token. The payload carries
   ``type: "voice-call"``, the ``session_id`` and the opening ``text``. The app
   opens voice mode for that session and reads the text aloud, then the
   turn-based ``POST /voice`` conversation takes over.

Push types
----------
* ``alert`` (default): a normal banner push. The user taps it and the app
  opens voice mode. No CallKit, no separate call screen — voice stays inside
  the chat screen, per the AgentChat spec.
* ``voip``: a PushKit VoIP push (topic ``<bundle id>.voip``). The app would
  present a native incoming-call screen via CallKit. Only use this if the
  app implements PushKit + CallKit; otherwise keep ``alert``.

Environment
-----------
APNS_KEY_ID       Apple .p8 key id (from the Apple Developer portal)
APNS_TEAM_ID      Apple Developer Team ID
APNS_KEY_FILE     path to the .p8 private key file. Relative paths resolve
                  against this file's directory (the repo root). The file
                  itself is never committed; keep it under storage/apns/.
APNS_BUNDLE_ID    app bundle id (default com.brillianture.agentchat)
APNS_ENV          "sandbox" (dev-built app, default) or "production"
                  (TestFlight / App Store build)
APNS_PUSH_TYPE    "alert" (default) or "voip"
APNS_TOKEN_STORE  token store path (default storage/push_tokens.json)

Failure behaviour
-----------------
Everything here is fail-soft: a missing key, a bad token or an Apple error
never raises to the caller. ``send_voice_call`` returns counts
(``pushed`` / ``failed``), and tokens Apple reports as gone (HTTP 410) are
removed from the store so they stop being retried.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

APNS_PRODUCTION_HOST = "api.push.apple.com"
APNS_SANDBOX_HOST = "api.sandbox.push.apple.com"

DEFAULT_BUNDLE_ID = "com.brillianture.agentchat"

# APNs accepts a JWT for at most 60 minutes; refresh after 50.
_JWT_MAX_AGE_SEC = 50 * 60

_TOKEN_RE = re.compile(r"^[0-9a-fA-F]{64}$")

_JWT_CACHE = {"token": "", "issued_at": 0}


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
def get_config() -> dict:
    """Read APNs configuration from the environment."""
    key_file = (os.getenv("APNS_KEY_FILE", "") or "").strip()
    if key_file and not os.path.isabs(key_file):
        key_file = str(Path(__file__).resolve().parent / key_file)
    env = (os.getenv("APNS_ENV", "sandbox") or "sandbox").strip().lower()
    if env not in ("sandbox", "production"):
        env = "sandbox"
    push_type = (os.getenv("APNS_PUSH_TYPE", "alert") or "alert").strip().lower()
    if push_type not in ("alert", "voip"):
        push_type = "alert"
    store = (os.getenv("APNS_TOKEN_STORE", "") or "").strip()
    if not store:
        store = str(Path(__file__).resolve().parent / "storage" / "push_tokens.json")
    return {
        "key_id": (os.getenv("APNS_KEY_ID", "") or "").strip(),
        "team_id": (os.getenv("APNS_TEAM_ID", "") or "").strip(),
        "key_file": key_file,
        "bundle_id": (os.getenv("APNS_BUNDLE_ID", "") or DEFAULT_BUNDLE_ID).strip() or DEFAULT_BUNDLE_ID,
        "env": env,
        "host": APNS_PRODUCTION_HOST if env == "production" else APNS_SANDBOX_HOST,
        "push_type": push_type,
        "token_store": store,
    }


def _load_key(config: dict) -> bytes | None:
    """Read the .p8 private key file. Returns None when not configured."""
    key_file = config.get("key_file") or ""
    if not key_file:
        return None
    try:
        return Path(key_file).read_bytes()
    except OSError:
        return None


def _build_jwt(config: dict, key_bytes: bytes, now: float | None = None,
               encode=None) -> str:
    """Build (and cache) the ES256 provider JWT for APNs.

    ``encode`` is injectable so tests can run without real crypto; the
    default is ``jwt.encode`` from PyJWT.
    """
    now = time.time() if now is None else now
    cached = _JWT_CACHE.get("token") or ""
    issued_at = _JWT_CACHE.get("issued_at") or 0
    if cached and (now - issued_at) < _JWT_MAX_AGE_SEC:
        return cached
    if encode is None:
        import jwt
        encode = jwt.encode
    token = encode(
        {"iss": config["team_id"], "iat": int(now)},
        key_bytes,
        algorithm="ES256",
        headers={"kid": config["key_id"]},
    )
    if isinstance(token, bytes):
        token = token.decode("utf-8")
    _JWT_CACHE["token"] = token
    _JWT_CACHE["issued_at"] = now
    return token


# ---------------------------------------------------------------------------
# Payload
# ---------------------------------------------------------------------------
def build_voice_call_payload(session_id: str, text: str, lang: str = "ko",
                             title: str = "Brillianture Assistant",
                             push_type: str = "alert") -> dict:
    """Build the APNs payload for a server-initiated voice call."""
    text = (text or "").strip()
    if push_type == "voip":
        # PushKit wakes the app silently; the app presents CallKit itself.
        return {
            "aps": {},
            "type": "voice-call",
            "session_id": session_id,
            "text": text,
            "lang": lang or "ko",
        }
    return {
        "aps": {
            "alert": {"title": title, "body": text},
            "sound": "default",
            "category": "VOICE_CALL",
        },
        "type": "voice-call",
        "session_id": session_id,
        "text": text,
        "lang": lang or "ko",
    }


def _topic_for(config: dict, push_type: str) -> str:
    bundle_id = config["bundle_id"]
    if push_type == "voip":
        return f"{bundle_id}.voip"
    return bundle_id


# ---------------------------------------------------------------------------
# Device token store (storage/push_tokens.json)
# ---------------------------------------------------------------------------
def load_tokens(store_path: str) -> list:
    """Load registered device tokens. Returns [] when the file is missing."""
    try:
        raw = Path(store_path).read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError):
        return []
    tokens = data.get("tokens") if isinstance(data, dict) else None
    if not isinstance(tokens, list):
        return []
    out = []
    for item in tokens:
        if isinstance(item, dict) and _TOKEN_RE.match(str(item.get("device_token", ""))):
            out.append(item)
    return out


def _save_tokens(store_path: str, tokens: list) -> None:
    path = Path(store_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps({"tokens": tokens}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    os.replace(tmp, path)


def register_token(store_path: str, device_token: str, platform: str = "ios",
                   bundle_id: str | None = None) -> dict:
    """Register (or refresh) a device token. Raises ValueError on bad input."""
    token = (device_token or "").strip()
    if not _TOKEN_RE.match(token):
        raise ValueError("invalid device_token: expected 64 hex characters")
    tokens = load_tokens(store_path)
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    for item in tokens:
        if item.get("device_token", "").lower() == token.lower():
            item["platform"] = platform or "ios"
            if bundle_id:
                item["bundle_id"] = bundle_id
            item["updated_at"] = now
            _save_tokens(store_path, tokens)
            return {"status": "ok", "tokens": len(tokens)}
    tokens.append({
        "device_token": token.lower(),
        "platform": platform or "ios",
        "bundle_id": bundle_id or "",
        "updated_at": now,
    })
    _save_tokens(store_path, tokens)
    return {"status": "ok", "tokens": len(tokens)}


def remove_token(store_path: str, device_token: str) -> bool:
    """Remove a device token. Returns True when something was removed."""
    token = (device_token or "").strip().lower()
    tokens = load_tokens(store_path)
    kept = [t for t in tokens if t.get("device_token", "").lower() != token]
    if len(kept) == len(tokens):
        return False
    _save_tokens(store_path, kept)
    return True


# ---------------------------------------------------------------------------
# Sending (fail-soft: never raises)
# ---------------------------------------------------------------------------
def send_push(config: dict, device_token: str, payload: dict,
              push_type: str = "alert", client=None, jwt_token: str | None = None) -> dict:
    """Send one APNs push. Returns {"status": "ok" | "error" | "gone"}."""
    if not _TOKEN_RE.match((device_token or "").strip()):
        return {"status": "error", "error": "invalid device_token"}
    key_bytes = _load_key(config)
    if key_bytes is None:
        return {"status": "error", "error": "apns not configured: APNS_KEY_FILE missing or unreadable"}
    if not config.get("key_id") or not config.get("team_id"):
        return {"status": "error", "error": "apns not configured: APNS_KEY_ID / APNS_TEAM_ID missing"}
    try:
        token = jwt_token if jwt_token is not None else _build_jwt(config, key_bytes)
    except Exception as exc:  # noqa: BLE001 - fail-soft by design
        return {"status": "error", "error": f"jwt build failed: {exc}"}
    url = f"https://{config['host']}/3/device/{device_token.strip()}"
    headers = {
        "authorization": f"bearer {token}",
        "apns-topic": _topic_for(config, push_type),
        "apns-push-type": push_type,
        "apns-priority": "10",
    }
    own_client = client is None
    try:
        if client is None:
            import httpx
            try:
                client = httpx.Client(http2=True, timeout=10.0)
            except Exception as exc:  # noqa: BLE001 - missing http2 support
                return {"status": "error", "error": f"httpx http2 client failed: {exc}"}
        resp = client.post(url, json=payload, headers=headers)
    except Exception as exc:  # noqa: BLE001 - network failure is a soft error
        return {"status": "error", "error": f"apns request failed: {exc}"}
    finally:
        if own_client and client is not None:
            try:
                client.close()
            except Exception:  # noqa: BLE001, S110 - best effort
                pass
    status = getattr(resp, "status_code", 0)
    if status == 200:
        return {"status": "ok"}
    if status == 410:
        return {"status": "gone", "error": "device token no longer valid (410)"}
    reason = ""
    try:
        reason = (resp.text or "").strip()[:200]
    except Exception:  # noqa: BLE001, S110 - best effort
        pass
    return {"status": "error", "error": f"apns rejected ({status}): {reason}"}


def send_voice_call(config: dict, session_id: str, text: str, lang: str = "ko",
                    push_type: str | None = None, client=None, jwt_token: str | None = None) -> dict:
    """Send a voice-call push to every registered token.

    Returns {"status": "ok", "pushed": n, "failed": m, "removed": [...]}.
    When APNs is not configured at all, returns {"status": "error", ...}
    instead of raising, so the caller can report it.
    """
    push_type = (push_type or config.get("push_type") or "alert").lower()
    if push_type not in ("alert", "voip"):
        push_type = "alert"
    tokens = load_tokens(config["token_store"])
    if not tokens:
        return {"status": "ok", "pushed": 0, "failed": 0,
                "warning": "no devices registered", "removed": []}
    if _load_key(config) is None or not config.get("key_id") or not config.get("team_id"):
        return {"status": "error", "error": "apns not configured", "pushed": 0, "failed": len(tokens), "removed": []}
    payload = build_voice_call_payload(session_id, text, lang=lang, push_type=push_type)
    pushed = 0
    failed = 0
    removed = []
    for item in tokens:
        token = item.get("device_token", "")
        result = send_push(config, token, payload, push_type=push_type,
                           client=client, jwt_token=jwt_token)
        if result.get("status") == "ok":
            pushed += 1
        elif result.get("status") == "gone":
            failed += 1
            if remove_token(config["token_store"], token):
                removed.append(token)
        else:
            failed += 1
    return {"status": "ok", "pushed": pushed, "failed": failed, "removed": removed}
