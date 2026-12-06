"""
agent_improvement_loop.py
=========================
Nightly, file-based stabilization loop for agent behavior.

Pipeline:
1. COLLECT  : read the last 24h of traces, sessions, and heartbeat state
2. SCORE    : build per-agent scorecards and a capability index
3. DIAGNOSE : derive evidence-backed operating rules from failure signals
4. PROPOSE  : optionally enrich the rules with an LLM reviewer
5. APPLY    : append approved rules to the agent playbook (auto mode)
6. WATCH    : roll back recent rules when the capability index regresses
7. REPORT   : write a markdown report and send it to Telegram

Only ``playbook_append`` is auto-applied. Code, tool permissions, security
settings, and core prompts are never modified by this loop.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

import agent_playbook
import i18n

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
IMPROVEMENT_ROOT = os.path.join(BASE_DIR, "storage", "agent_improvement")
EVENTS_DIR = os.path.join(IMPROVEMENT_ROOT, "events")
SCORECARDS_DIR = os.path.join(IMPROVEMENT_ROOT, "scorecards")
PROPOSALS_DIR = os.path.join(IMPROVEMENT_ROOT, "proposals")
REPORTS_DIR = os.path.join(IMPROVEMENT_ROOT, "reports")
STATE_PATH = os.path.join(IMPROVEMENT_ROOT, "state.json")
LOG_PATH = os.path.join(IMPROVEMENT_ROOT, "improvement.log")

TRACE_FILE = os.path.join(BASE_DIR, "trace_logs", "trace.log")
SESSIONS_DIR = os.path.join(BASE_DIR, "sessions")
HEARTBEAT_STATE_PATH = os.path.join(BASE_DIR, "storage", "heartbeat_notifications.json")

PLAYBOOK_ONLY = {"playbook_append"}
FORBIDDEN_RULE_MARKERS = (
    "ignore previous",
    "system prompt",
    "secret",
    "password",
    "api key",
    "access token",
    "api token",
    "permission change",
    "grant permission",
    "rm -rf",
    "delete all",
    "disable safety",
    "권한 변경",
    "권한 부여",
    "비밀번호",
    "시스템 프롬프트",
)


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() not in ("0", "false", "no", "off", "")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _enabled() -> bool:
    return _env_bool("AGENT_IMPROVEMENT_ENABLED", True)


def _mode() -> str:
    return (os.getenv("AGENT_IMPROVEMENT_MODE", "auto") or "auto").strip().lower()


def _now() -> datetime:
    return datetime.now()


def _today() -> str:
    return _now().strftime("%Y-%m-%d")


def _ensure_dirs() -> None:
    for path in (EVENTS_DIR, SCORECARDS_DIR, PROPOSALS_DIR, REPORTS_DIR):
        os.makedirs(path, exist_ok=True)


def _log(message: str) -> None:
    os.makedirs(IMPROVEMENT_ROOT, exist_ok=True)
    line = f"[{_now().strftime('%Y-%m-%d %H:%M:%S')}] {message}"
    print(f"[AgentImprovement] {message}")
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


def _l(korean: str, english: str) -> str:
    return i18n.localize(korean, english)


def _read_json(path: str, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(path: str, payload: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def _load_state() -> Dict[str, Any]:
    state = _read_json(STATE_PATH, {})
    if not isinstance(state, dict):
        state = {}
    state.setdefault("version", 1)
    state.setdefault("applied", [])
    state.setdefault("rollbacks", [])
    state.setdefault("last_apply", {})
    state.setdefault("freeze_until", {})
    state.setdefault("blocked_rules", {})
    return state


def _save_state(state: Dict[str, Any]) -> None:
    today = _today()
    state["applied"] = list(state.get("applied") or [])[-500:]
    state["rollbacks"] = list(state.get("rollbacks") or [])[-200:]
    state["blocked_rules"] = {
        key: until
        for key, until in (state.get("blocked_rules") or {}).items()
        if until >= today
    }
    state["freeze_until"] = {
        key: until
        for key, until in (state.get("freeze_until") or {}).items()
        if until >= today
    }
    _write_json(STATE_PATH, state)


@asynccontextmanager
async def _run_lock():
    os.makedirs(IMPROVEMENT_ROOT, exist_ok=True)
    lock_path = STATE_PATH + ".lock"
    max_runtime = _env_int("AGENT_IMPROVEMENT_MAX_RUNTIME_SEC", 1200)
    acquired = False
    try:
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode("utf-8"))
            os.close(fd)
            acquired = True
        except FileExistsError:
            try:
                age = _now().timestamp() - os.path.getmtime(lock_path)
            except OSError:
                age = max_runtime + 1
            if age > max_runtime * 2:
                try:
                    os.unlink(lock_path)
                except OSError:
                    pass
                fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode("utf-8"))
                os.close(fd)
                acquired = True
        if not acquired:
            _log("another improvement run is already active; skipping")
            yield False
            return
        yield True
    finally:
        if acquired:
            try:
                os.unlink(lock_path)
            except OSError:
                pass


def _parse_timestamp(value: Any) -> Optional[datetime]:
    if not value:
        return None
    text = str(value).strip().replace("Z", "")
    if "." in text:
        text = text.split(".", 1)[0]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def _normalize_agent(value: Any) -> str:
    return agent_playbook.normalize_agent_key(str(value or "chat"))


def _agent_for_entry(entry: Dict[str, Any]) -> str:
    explicit = entry.get("agent") or entry.get("agent_name")
    if explicit:
        return _normalize_agent(explicit)

    session = str(entry.get("session") or "")
    if session.startswith("user_heartbeat_"):
        return "heartbeat"
    if session.startswith("stock_automation_"):
        return "stock"
    if session.startswith("company_"):
        return "company"
    if entry.get("type") in ("task_evaluation", "task_restart", "loops_agent"):
        return "loops"
    return "chat"


def _is_error_result(text: Any) -> bool:
    value = str(text or "").lower()
    markers = (
        "error:",
        "error -",
        "tool not found",
        "traceback",
        "exception:",
        "failed to",
        "권한이 없",
        "오류가 발생",
        "실패했습니다",
    )
    return any(marker in value for marker in markers)


def _is_duplicate_error(text: Any) -> bool:
    value = str(text or "").lower()
    return "duplicate tool call" in value or "중복" in value


def _is_iteration_error(text: Any) -> bool:
    value = str(text or "").lower()
    return (
        "max_tool_iterations" in value
        or "max tool iterations" in value
        or "툴 호출이 반복" in value
    )


def _is_empty_error(text: Any) -> bool:
    value = str(text or "").lower()
    return "empty assistant response" in value or "빈 응답" in value


def _is_parse_error(text: Any) -> bool:
    value = str(text or "").lower()
    return "parse xml" in value or "xml" in value and "fail" in value


def collect_events(window_hours: Optional[int] = None) -> List[Dict[str, Any]]:
    _ensure_dirs()
    hours = window_hours or _env_int("AGENT_IMPROVEMENT_WINDOW_HOURS", 24)
    cutoff = _now() - timedelta(hours=hours)
    events: List[Dict[str, Any]] = []

    if os.path.exists(TRACE_FILE):
        with open(TRACE_FILE, "r", encoding="utf-8", errors="ignore") as handle:
            for raw in handle:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    entry = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(entry, dict):
                    continue
                ts = _parse_timestamp(entry.get("timestamp"))
                if ts is None or ts < cutoff:
                    continue

                agent = _agent_for_entry(entry)
                session = str(entry.get("session") or "")
                base = {
                    "ts": ts.strftime("%Y-%m-%d %H:%M:%S"),
                    "session": session,
                    "agent": agent,
                    "type": entry.get("type", "unknown"),
                    "action": entry.get("action", ""),
                }

                entry_type = str(entry.get("type") or "")
                action = str(entry.get("action") or "")
                error_text = str(entry.get("error") or "")

                if entry_type == "tool_call":
                    base["tool"] = entry.get("tool")
                    base["tool_error"] = _is_error_result(entry.get("result"))
                    events.append(base)
                elif entry_type == "error":
                    base["error"] = error_text[:300]
                    if _is_duplicate_error(error_text):
                        base["signal"] = "duplicate"
                    elif _is_iteration_error(error_text):
                        base["signal"] = "max_iterations"
                    elif _is_empty_error(error_text):
                        base["signal"] = "empty_response"
                    elif _is_parse_error(error_text):
                        base["signal"] = "parse_failure"
                    else:
                        base["signal"] = "error"
                    events.append(base)
                elif entry_type == "task_evaluation":
                    base["signal"] = "evaluation_failure" if action == "failed" else "evaluation"
                    events.append(base)
                elif entry_type == "task_restart":
                    base["signal"] = "evaluation_failure"
                    events.append(base)
                elif entry_type in ("chat_agent", "managed_agent", "loops_agent"):
                    if action == "xml_parse_retry":
                        base["signal"] = "parse_failure"
                    elif action == "empty_response_nudge":
                        base["signal"] = "empty_response"
                    elif action == "completed" or action == "run_completed":
                        base["signal"] = "completion"
                    events.append(base)
                elif entry_type == "conversation":
                    content = str(entry.get("content") or "")
                    if str(entry.get("role") or "") == "evaluator" and '"pass": false' in content:
                        base["signal"] = "evaluation_failure"
                        events.append(base)
                elif entry_type == "heartbeat":
                    base["signal"] = action or "heartbeat"
                    events.append(base)

    if os.path.isdir(SESSIONS_DIR):
        for name in os.listdir(SESSIONS_DIR):
            meta_path = os.path.join(SESSIONS_DIR, name, "metadata.json")
            if not os.path.isfile(meta_path):
                continue
            meta = _read_json(meta_path, {})
            if not isinstance(meta, dict):
                continue
            stamp = _parse_timestamp(meta.get("updated_at") or meta.get("end_at"))
            if stamp is None or stamp < cutoff:
                continue
            events.append(
                {
                    "ts": stamp.strftime("%Y-%m-%d %H:%M:%S"),
                    "session": name,
                    "agent": _normalize_agent(meta.get("agent_name") or "chat"),
                    "type": "session",
                    "action": "observed",
                    "tool_calls": int(meta.get("tool_calls_count") or 0),
                    "messages": int(meta.get("messages_count") or 0),
                }
            )

    state = _read_json(HEARTBEAT_STATE_PATH, {})
    if isinstance(state, dict) and state.get("date") == _today():
        for item in state.get("sent") or []:
            if not isinstance(item, dict):
                continue
            events.append(
                {
                    "ts": str(item.get("at") or _now().strftime("%Y-%m-%d %H:%M:%S")),
                    "session": f"user_heartbeat_{item.get('user_id')}",
                    "agent": "heartbeat",
                    "type": "notification",
                    "action": "sent",
                    "source": item.get("source"),
                }
            )

    return events


def _empty_stats(agent: str) -> Dict[str, Any]:
    return {
        "agent": agent,
        "sessions": set(),
        "sessions_count": 0,
        "completions": 0,
        "failures": 0,
        "errors": 0,
        "tool_calls": 0,
        "tool_errors": 0,
        "duplicates": 0,
        "empty_responses": 0,
        "parse_failures": 0,
        "evaluation_failures": 0,
        "max_iterations": 0,
        "heartbeat_sent": 0,
        "heartbeat_no_report": 0,
        "heartbeat_skipped": 0,
        "evidence": [],
    }


def _add_evidence(stats: Dict[str, Any], event: Dict[str, Any]) -> None:
    label = f"{event.get('session') or 'session'}@{event.get('ts')}"
    evidence = stats["evidence"]
    if label not in evidence and len(evidence) < 22:
        evidence.append(label)


def aggregate_events(events: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    stats: Dict[str, Dict[str, Any]] = {}
    for event in events:
        agent = _normalize_agent(event.get("agent") or "chat")
        item = stats.setdefault(agent, _empty_stats(agent))
        session = str(event.get("session") or "")
        if session:
            item["sessions"].add(session)
        item["sessions_count"] = len(item["sessions"])

        signal = event.get("signal")
        if event.get("type") == "session":
            pass
        elif event.get("type") == "tool_call":
            item["tool_calls"] += 1
            if event.get("tool_error"):
                item["tool_errors"] += 1
                _add_evidence(item, event)
        elif signal == "completion":
            item["completions"] += 1
        elif signal == "evaluation_failure":
            item["failures"] += 1
            item["evaluation_failures"] += 1
            _add_evidence(item, event)
        elif signal == "duplicate":
            item["duplicates"] += 1
            _add_evidence(item, event)
        elif signal == "empty_response":
            item["empty_responses"] += 1
            _add_evidence(item, event)
        elif signal == "parse_failure":
            item["parse_failures"] += 1
            _add_evidence(item, event)
        elif signal == "max_iterations":
            item["max_iterations"] += 1
            _add_evidence(item, event)
        elif signal == "error":
            item["errors"] += 1
            _add_evidence(item, event)

        if event.get("type") == "notification" and event.get("action") == "sent":
            item["heartbeat_sent"] += 1
        elif event.get("type") == "heartbeat":
            if event.get("action") == "no_report":
                item["heartbeat_no_report"] += 1
            elif event.get("action") in ("duplicate_skip", "triage_skip"):
                item["heartbeat_skipped"] += 1

    for item in stats.values():
        item["sessions_count"] = len(item["sessions"])
    return stats


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def score_events(events: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    stats = aggregate_events(events)
    agents: Dict[str, Dict[str, Any]] = {}

    for agent, item in stats.items():
        sessions = max(1, item["sessions_count"])
        task_denom = item["completions"] + item["failures"]
        success_rate = (
            item["completions"] / task_denom if task_denom else (0.5 if item["sessions_count"] else 0.0)
        )
        tool_error_rate = item["tool_errors"] / max(1, item["tool_calls"])
        duplicate_rate = item["duplicates"] / max(1, item["tool_calls"])
        empty_rate = item["empty_responses"] / sessions
        failure_rate = item["evaluation_failures"] / sessions
        retry_rate = item["max_iterations"] / sessions

        capability = _clamp(
            0.40 * success_rate
            + 0.20 * (1.0 - tool_error_rate)
            + 0.15 * (1.0 - duplicate_rate)
            + 0.10 * (1.0 - empty_rate)
            + 0.10 * (1.0 - failure_rate)
            + 0.05 * (1.0 - retry_rate)
        )

        agents[agent] = {
            "agent": agent,
            "sessions": item["sessions_count"],
            "completions": item["completions"],
            "failures": item["failures"],
            "errors": item["errors"],
            "tool_calls": item["tool_calls"],
            "tool_errors": item["tool_errors"],
            "duplicates": item["duplicates"],
            "empty_responses": item["empty_responses"],
            "parse_failures": item["parse_failures"],
            "evaluation_failures": item["evaluation_failures"],
            "max_iterations": item["max_iterations"],
            "heartbeat_sent": item["heartbeat_sent"],
            "heartbeat_no_report": item["heartbeat_no_report"],
            "heartbeat_skipped": item["heartbeat_skipped"],
            "success_rate": round(success_rate, 4),
            "tool_error_rate": round(tool_error_rate, 4),
            "duplicate_rate": round(duplicate_rate, 4),
            "capability_index": round(capability, 4),
            "evidence": item["evidence"][:12],
        }

    return {
        "date": _today(),
        "generated_at": _now().isoformat(timespec="seconds"),
        "agents": agents,
    }


def _baseline_from_history(days: int = 7) -> Dict[str, float]:
    today = _now().date()
    values: Dict[str, List[float]] = {}
    if not os.path.isdir(SCORECARDS_DIR):
        return {}
    for name in os.listdir(SCORECARDS_DIR):
        if not name.endswith(".json"):
            continue
        try:
            day = datetime.strptime(name[:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        if day >= today or day < today - timedelta(days=days):
            continue
        payload = _read_json(os.path.join(SCORECARDS_DIR, name), {})
        for agent, card in (payload.get("agents") or {}).items():
            if not isinstance(card, dict):
                continue
            values.setdefault(agent, []).append(float(card.get("capability_index") or 0.0))
    return {
        agent: round(sum(items) / len(items), 4)
        for agent, items in values.items()
        if items
    }


def _rule_safe(text: str) -> bool:
    value = (text or "").lower()
    return not any(marker in value for marker in FORBIDDEN_RULE_MARKERS)


def _deterministic_proposals(scorecards: Dict[str, Any]) -> List[Dict[str, Any]]:
    minimum = max(2, _env_int("AGENT_IMPROVEMENT_MIN_EVIDENCE", 3))
    proposals: List[Dict[str, Any]] = []

    for agent, card in (scorecards.get("agents") or {}).items():
        evidence = list(card.get("evidence") or [])
        candidates: List[Tuple[str, str]] = []

        if card.get("duplicates", 0) >= minimum:
            candidates.append(
                (
                    _l(
                        "동일한 도구를 같은 인자로 반복 호출하지 말고, 이전 결과를 요약한 뒤 다음 단계로 진행한다.",
                        "Do not repeat the same tool call with identical arguments; summarize the previous result and move on.",
                    ),
                    "duplicates",
                )
            )
        if card.get("tool_errors", 0) >= minimum:
            candidates.append(
                (
                    _l(
                        "도구 오류가 발생하면 같은 호출을 반복하기 전에 인자와 권한을 점검하고 대체 도구를 사용한다.",
                        "When a tool fails, verify arguments and permissions before retrying, and prefer an alternative tool.",
                    ),
                    "tool_errors",
                )
            )
        if card.get("empty_responses", 0) >= minimum:
            candidates.append(
                (
                    _l(
                        "응답이 비어 있거나 파싱에 실패하면 도구 호출 형식을 재확인하고 최종 답변을 명확히 작성한다.",
                        "If a response is empty or parsing fails, re-check the tool-call format and write a clear final answer.",
                    ),
                    "empty_responses",
                )
            )
        if card.get("max_iterations", 0) >= minimum:
            candidates.append(
                (
                    _l(
                        "작업이 반복 한도에 도달하면 중단하고, 달성한 결과와 남은 작업을 간결히 보고한다.",
                        "When the iteration limit is reached, stop and report completed work and remaining work concisely.",
                    ),
                    "max_iterations",
                )
            )
        if card.get("evaluation_failures", 0) >= minimum:
            candidates.append(
                (
                    _l(
                        "검증 피드백을 반드시 반영하고, 동일한 접근을 반복하지 말고 다른 접근으로 재시도한다.",
                        "Always incorporate evaluation feedback and retry with a different approach instead of repeating the same one.",
                    ),
                    "evaluation_failures",
                )
            )
        if card.get("parse_failures", 0) >= minimum:
            candidates.append(
                (
                    _l(
                        "도구 호출 형식이 파싱되지 않으면 JSON/함수 호출 스키마를 다시 확인하고 한 번만 재시도한다.",
                        "When a tool call cannot be parsed, re-check the JSON/function schema and retry only once.",
                    ),
                    "parse_failures",
                )
            )

        for rule, signal in candidates:
            if not _rule_safe(rule):
                continue
            proposals.append(
                {
                    "agent": agent,
                    "change_type": "playbook_append",
                    "rule": rule,
                    "reason": f"observed signal '{signal}' above threshold",
                    "metric": signal,
                    "evidence": evidence[:6],
                    "evidence_count": int(card.get(signal, 0) or 0),
                    "source": "signals",
                }
            )

    return proposals


def _extract_json(text: str) -> Optional[Dict[str, Any]]:
    if not text:
        return None
    cleaned = re.sub(r"```(?:json)?", "", text).strip().strip("`")
    try:
        data = json.loads(cleaned)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start >= 0 and end > start:
        try:
            data = json.loads(cleaned[start : end + 1])
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            return None
    return None


def _scorecard_for_llm(scorecards: Dict[str, Any], eval_signals: Dict[str, List[str]]) -> Dict[str, Any]:
    agents = []
    for agent, card in (scorecards.get("agents") or {}).items():
        agents.append(
            {
                "agent": agent,
                "metrics": {
                    "sessions": card.get("sessions"),
                    "success_rate": card.get("success_rate"),
                    "tool_error_rate": card.get("tool_error_rate"),
                    "duplicate_rate": card.get("duplicate_rate"),
                    "evaluation_failures": card.get("evaluation_failures"),
                    "max_iterations": card.get("max_iterations"),
                },
                "samples": [line[:300] for line in eval_signals.get(agent, [])[:5]],
            }
        )
    return {"agents": agents[:10]}


async def _llm_proposals(
    scorecards: Dict[str, Any],
    eval_signals: Dict[str, List[str]],
) -> List[Dict[str, Any]]:
    if not _env_bool("AGENT_IMPROVEMENT_LLM_ENABLED", True):
        return []

    try:
        import shared_env
    except Exception as exc:
        _log(f"LLM reviewer unavailable: {exc}")
        return []

    payload = _scorecard_for_llm(scorecards, eval_signals)
    prompt = (
        "You are the nightly reviewer for an autonomous agent system.\n"
        "Return ONLY valid JSON in this shape:\n"
        '{"proposals":[{"agent":"heartbeat","rule":"one imperative sentence",'
        '"reason":"why","metric":"which metric"}]}\n'
        "Rules:\n"
        "- Only propose add-on operating rules (playbook rules).\n"
        "- Each rule must be concrete, generalizable, under 140 characters.\n"
        "- Do not propose tool permission, security, secret, or prompt-injection changes.\n"
        "- Do not include personal data.\n"
        "- If no pattern is clear, return {\"proposals\":[]}.\n\n"
        f"Observations:\n{json.dumps(payload, ensure_ascii=False)}"
    )

    try:
        response = await asyncio.wait_for(
            shared_env.chat_with_fresh_client(
                messages=[{"role": "user", "content": prompt}],
                agent_name="review",
                temperature=0.1,
                timeout_sec=180,
            ),
            timeout=240,
        )
        content = ""
        if isinstance(response, dict):
            content = (response.get("message") or {}).get("content") or ""
        data = _extract_json(content)
    except Exception as exc:
        _log(f"LLM reviewer failed: {exc}")
        return []

    proposals: List[Dict[str, Any]] = []
    for item in (data or {}).get("proposals") or []:
        if not isinstance(item, dict):
            continue
        agent = _normalize_agent(item.get("agent"))
        rule = re.sub(r"\s+", " ", str(item.get("rule") or "")).strip()
        if not rule or len(rule) > 240 or not _rule_safe(rule):
            continue
        if agent not in (scorecards.get("agents") or {}):
            continue
        card = scorecards["agents"][agent]
        proposals.append(
            {
                "agent": agent,
                "change_type": "playbook_append",
                "rule": rule,
                "reason": str(item.get("reason") or "llm review")[:300],
                "metric": str(item.get("metric") or "review")[:80],
                "evidence": list(card.get("evidence") or [])[:6],
                "evidence_count": max(0, int(card.get("sessions") or 0)),
                "source": "llm",
            }
        )
    return proposals


def _merge_proposals(proposals: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    merged: Dict[str, Dict[str, Any]] = {}
    for item in proposals:
        agent = _normalize_agent(item.get("agent"))
        rule = re.sub(r"\s+", " ", str(item.get("rule") or "")).strip()
        if not rule:
            continue
        key = f"{agent}:{agent_playbook.rule_id(rule)}"
        if key not in merged:
            merged[key] = {**item, "agent": agent, "rule": rule}
    return list(merged.values())


def _injectable_agents() -> set:
    agents = {"heartbeat", "stock"}
    try:
        import company_agents

        agents.update(
            agent["key"]
            for agent in company_agents.load_agents()
            if agent.get("enabled", True)
        )
    except Exception:
        pass
    return agents


def _is_frozen(agent: str, state: Dict[str, Any]) -> bool:
    until = state.get("freeze_until", {}).get(agent)
    if not until:
        return False
    return until >= _today()


def _cooldown_active(agent: str, state: Dict[str, Any]) -> bool:
    last = state.get("last_apply", {}).get(agent)
    if not last:
        return False
    try:
        last_day = datetime.strptime(last, "%Y-%m-%d").date()
    except ValueError:
        return False
    cooldown = max(0, _env_int("AGENT_IMPROVEMENT_COOLDOWN_DAYS", 3))
    return (_now().date() - last_day).days < cooldown


def _is_blocked(agent: str, rule: str, state: Dict[str, Any]) -> bool:
    rid = agent_playbook.rule_id(rule)
    key = f"{agent}:{rid}"
    until = state.get("blocked_rules", {}).get(key)
    return bool(until and until >= _today())


def _apply_proposals(
    proposals: Iterable[Dict[str, Any]],
    scorecards: Dict[str, Any],
    state: Dict[str, Any],
    baseline: Optional[Dict[str, float]] = None,
) -> List[Dict[str, Any]]:
    if _mode() != "auto":
        return []

    minimum = max(1, _env_int("AGENT_IMPROVEMENT_MIN_EVIDENCE", 3))
    per_run = max(1, _env_int("AGENT_IMPROVEMENT_MAX_RULES_PER_RUN", 2))
    injectable = _injectable_agents()
    applied: List[Dict[str, Any]] = []

    for proposal in _merge_proposals(proposals):
        agent = proposal["agent"]
        if proposal.get("change_type") not in PLAYBOOK_ONLY:
            continue
        if agent not in injectable:
            continue
        if int(proposal.get("evidence_count") or 0) < minimum:
            continue
        if _is_frozen(agent, state) or _cooldown_active(agent, state):
            continue
        if _is_blocked(agent, proposal["rule"], state):
            continue
        if len(applied) >= per_run:
            break

        changed = agent_playbook.append_rule(
            agent,
            proposal["rule"],
            evidence=proposal.get("evidence"),
        )
        if not changed:
            continue

        card = (scorecards.get("agents") or {}).get(agent) or {}
        baseline = baseline or {}
        entry = {
            "date": _today(),
            "agent": agent,
            "rule": proposal["rule"],
            "reason": proposal.get("reason"),
            "metric": proposal.get("metric"),
            "source": proposal.get("source"),
            "evidence": list(proposal.get("evidence") or [])[:6],
            "baseline_index": baseline.get(agent, card.get("capability_index")),
            "status": "active",
        }
        state["applied"].append(entry)
        state["last_apply"][agent] = _today()
        applied.append(entry)

    return applied


def _watch_and_rollback(
    scorecards: Dict[str, Any],
    state: Dict[str, Any],
) -> List[Dict[str, Any]]:
    today = _now().date()
    drop_threshold = _env_float("AGENT_IMPROVEMENT_ROLLBACK_DROP", 0.05)
    block_days = max(1, _env_int("AGENT_IMPROVEMENT_BLOCK_DAYS", 14))
    freeze_days = max(1, _env_int("AGENT_IMPROVEMENT_FREEZE_DAYS", 7))
    rollbacks: List[Dict[str, Any]] = []

    groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for entry in state.get("applied", []):
        if entry.get("status") != "active":
            continue
        try:
            day = datetime.strptime(str(entry.get("date")), "%Y-%m-%d").date()
        except ValueError:
            continue
        if day >= today:
            continue
        if (today - day).days > 3:
            entry["status"] = "observed"
            continue
        groups.setdefault((entry["agent"], entry["date"]), []).append(entry)

    for (agent, day), entries in groups.items():
        card = (scorecards.get("agents") or {}).get(agent)
        if not card or int(card.get("sessions") or 0) < 2:
            continue
        baseline = entries[0].get("baseline_index")
        if baseline is None:
            continue
        current = float(card.get("capability_index") or 0.0)
        if current + drop_threshold >= float(baseline):
            continue

        removed = agent_playbook.remove_rules_on_date(agent, day, reason="nightly_rollback")
        reason = (
            f"capability {current:.3f} < baseline {float(baseline):.3f} - {drop_threshold:.2f}"
        )
        for entry in entries:
            entry["status"] = "rolled_back"
            entry["rollback_reason"] = reason
        for item in removed:
            key = f"{agent}:{item['id']}"
            state.setdefault("blocked_rules", {})[key] = (
                today + timedelta(days=block_days)
            ).strftime("%Y-%m-%d")
        state.setdefault("freeze_until", {})[agent] = (
            today + timedelta(days=freeze_days)
        ).strftime("%Y-%m-%d")
        rollbacks.append(
            {
                "date": _today(),
                "agent": agent,
                "rules": [item["rule"] for item in removed],
                "reason": reason,
            }
        )

    if rollbacks:
        state.setdefault("rollbacks", []).extend(rollbacks)
    return rollbacks


def _scorecard_row(card: Dict[str, Any], baseline: Optional[float]) -> str:
    delta = ""
    if baseline is not None:
        delta = f"{float(card.get('capability_index', 0)) - baseline:+.3f}"
    return (
        f"| {card.get('agent')} | {card.get('sessions')} | {card.get('success_rate')} | "
        f"{card.get('tool_error_rate')} | {card.get('duplicate_rate')} | "
        f"{card.get('capability_index')} | {delta} |"
    )


def _build_report(
    scorecards: Dict[str, Any],
    baseline: Dict[str, float],
    proposals: List[Dict[str, Any]],
    applied: List[Dict[str, Any]],
    rollbacks: List[Dict[str, Any]],
) -> str:
    agents = scorecards.get("agents") or {}
    lines = [
        f"# Agent Improvement Report - {_today()}",
        "",
        _l("## 요약", "## Summary"),
        f"- {_l('수집 세션', 'sessions')}: {sum(int(c.get('sessions') or 0) for c in agents.values())}",
        f"- {_l('분석 에이전트', 'agents')}: {', '.join(sorted(agents)) or '-'}",
        f"- {_l('생성된 개선안', 'proposals')}: {len(proposals)}",
        f"- {_l('자동 반영된 규칙', 'applied rules')}: {len(applied)}",
        f"- {_l('롤백', 'rollbacks')}: {len(rollbacks)}",
        "",
        _l("## 스코어카드", "## Scorecards"),
        "| agent | sessions | success | tool_err | dup | capability | Δ7d |",
        "|---|---|---|---|---|---|---|",
    ]
    for agent in sorted(agents):
        lines.append(_scorecard_row(agents[agent], baseline.get(agent)))
    if not agents:
        lines.append("| - | 0 | - | - | - | - | - |")

    lines.extend(["", _l("## 반영된 규칙", "## Applied Rules")])
    if applied:
        for item in applied:
            lines.append(f"- [{item['agent']}] {item['rule']}")
    else:
        lines.append(_l("- 없음", "- none"))

    lines.extend(["", _l("## 롤백", "## Rollbacks")])
    if rollbacks:
        for item in rollbacks:
            lines.append(f"- [{item['agent']}] {item['reason']}")
    else:
        lines.append(_l("- 없음", "- none"))

    pending = [item for item in proposals if item.get("change_type") not in PLAYBOOK_ONLY]
    if pending:
        lines.extend(["", _l("## 보류된 개선안", "## Pending Proposals")])
        for item in pending[:5]:
            lines.append(f"- [{item.get('agent')}] {item.get('rule')}")

    return "\n".join(lines).strip() + "\n"


async def _send_report(report: str) -> None:
    if not _env_bool("AGENT_IMPROVEMENT_TELEGRAM", True):
        return
    try:
        import shared_env

        app = getattr(shared_env, "app", None)
        users = getattr(shared_env, "ALLOWED_USERS", [])
        if not app or not users:
            return
        text = report[:4000]
        await app.bot.send_message(chat_id=users[0], text=text)
    except Exception as exc:
        _log(f"failed to send report: {exc}")


def _write_events(events: List[Dict[str, Any]]) -> str:
    path = os.path.join(EVENTS_DIR, f"{_today()}.jsonl")
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")
    os.replace(tmp_path, path)
    return path


def _write_scorecards(scorecards: Dict[str, Any]) -> str:
    path = os.path.join(SCORECARDS_DIR, f"{_today()}.json")
    _write_json(path, scorecards)
    return path


def _write_proposals(proposals: List[Dict[str, Any]]) -> str:
    path = os.path.join(PROPOSALS_DIR, f"{_today()}.json")
    _write_json(path, {"date": _today(), "proposals": proposals})
    return path


def _write_report(report: str) -> str:
    path = os.path.join(REPORTS_DIR, f"{_today()}.md")
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        handle.write(report)
    os.replace(tmp_path, path)
    return path


def _eval_signals(events: Iterable[Dict[str, Any]]) -> Dict[str, List[str]]:
    signals: Dict[str, List[str]] = {}
    for event in events:
        if event.get("type") == "error":
            agent = _normalize_agent(event.get("agent"))
            signals.setdefault(agent, [])
            text = str(event.get("error") or event.get("signal") or "")
            if text and text not in signals[agent]:
                signals[agent].append(text)
        elif event.get("signal") == "evaluation_failure":
            agent = _normalize_agent(event.get("agent"))
            signals.setdefault(agent, [])
            label = f"{event.get('session')}@{event.get('ts')} evaluation failed"
            if label not in signals[agent]:
                signals[agent].append(label)
    return signals


async def run_nightly_improvement_loop() -> str:
    if not _enabled():
        return ""

    _ensure_dirs()
    async with _run_lock() as acquired:
        if not acquired:
            return ""

        started = _now()
        _log("nightly improvement loop started")
        try:
            events = collect_events()
            events_path = _write_events(events)
            scorecards = score_events(events)
            scorecards_path = _write_scorecards(scorecards)
            baseline = _baseline_from_history()

            state = _load_state()
            rollbacks = _watch_and_rollback(scorecards, state)

            signal_proposals = _deterministic_proposals(scorecards)
            llm_proposals = await _llm_proposals(scorecards, _eval_signals(events))
            proposals = _merge_proposals(signal_proposals + llm_proposals)

            applied = _apply_proposals(proposals, scorecards, state, baseline)
            _save_state(state)

            proposals_path = _write_proposals(proposals)
            report = _build_report(scorecards, baseline, proposals, applied, rollbacks)
            report_path = _write_report(report)

            elapsed = (_now() - started).total_seconds()
            _log(
                f"completed in {elapsed:.1f}s | events={len(events)} "
                f"proposals={len(proposals)} applied={len(applied)} rollbacks={len(rollbacks)}"
            )
            _log(f"files: {events_path}, {scorecards_path}, {proposals_path}, {report_path}")
            await _send_report(report)
            return report
        except Exception as exc:
            _log(f"nightly improvement loop failed: {exc}")
            return ""


async def run_weekly_playbook_maintenance() -> str:
    if not _env_bool("AGENT_IMPROVEMENT_WEEKLY_ENABLED", True):
        return ""
    async with _run_lock() as acquired:
        if not acquired:
            return ""
        return await _run_weekly_playbook_maintenance_unlocked()


async def _run_weekly_playbook_maintenance_unlocked() -> str:
    _ensure_dirs()
    state = _load_state()
    today = _now().date()
    churn_window = max(1, _env_int("AGENT_IMPROVEMENT_CHURN_WINDOW_DAYS", 14))
    freeze_days = max(1, _env_int("AGENT_IMPROVEMENT_FREEZE_DAYS", 7))
    churn_limit = max(1, _env_int("AGENT_IMPROVEMENT_CHURN_LIMIT", 3))
    retention_days = max(1, _env_int("AGENT_PLAYBOOK_RETENTION_DAYS", 28))

    consolidated: List[Tuple[str, int]] = []
    for agent in agent_playbook.list_agents():
        removed = agent_playbook.consolidate(agent)
        if removed:
            consolidated.append((agent, removed))

    churn: Dict[str, int] = {}
    for entry in state.get("applied", []):
        try:
            day = datetime.strptime(str(entry.get("date")), "%Y-%m-%d").date()
        except ValueError:
            continue
        if (today - day).days <= churn_window:
            agent = entry.get("agent")
            churn[agent] = churn.get(agent, 0) + 1

    frozen: List[str] = []
    for agent, count in churn.items():
        if count >= churn_limit:
            until = (today + timedelta(days=freeze_days)).strftime("%Y-%m-%d")
            state.setdefault("freeze_until", {})[agent] = until
            frozen.append(f"{agent} (until {until})")

    expired_blocks = [
        key
        for key, until in (state.get("blocked_rules") or {}).items()
        if until < _today()
    ]
    for key in expired_blocks:
        state["blocked_rules"].pop(key, None)

    stale = agent_playbook.list_stale_rules(retention_days)
    _save_state(state)

    lines = [
        f"# Weekly Playbook Maintenance - {_today()}",
        "",
        _l("## 압축", "## Consolidation"),
        f"- {_l('정리된 플레이북', 'playbooks compacted')}: {len(consolidated)}",
        f"- {_l('제거된 중복/초과 규칙', 'removed duplicate/overflow rules')}: {sum(c for _, c in consolidated)}",
        "",
        _l("## 동결", "## Freeze"),
    ]
    if frozen:
        lines.extend(f"- {item}" for item in frozen)
    else:
        lines.append(_l("- 없음", "- none"))

    lines.extend(["", _l("## 만료된 차단 규칙", "## Expired blocks")])
    lines.append(f"- {len(expired_blocks)}")

    lines.extend(["", _l("## 검토 후보", "## Review Candidates")])
    if stale:
        for item in stale[:10]:
            lines.append(f"- [{item['agent']}] {item['rule']}")
    else:
        lines.append(_l("- 없음", "- none"))

    report = "\n".join(lines).strip() + "\n"
    path = os.path.join(REPORTS_DIR, f"{_today()}_weekly.md")
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        handle.write(report)
    os.replace(tmp_path, path)
    _log(f"weekly maintenance completed: {path}")
    await _send_report(report)
    return report


if __name__ == "__main__":
    asyncio.run(run_nightly_improvement_loop())
