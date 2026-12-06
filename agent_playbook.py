"""
agent_playbook.py
=================
File-based learned playbooks for agent self-improvement.

A playbook is an append-only list of short, evidence-backed operating rules that
are injected after an agent's base prompt. The nightly improvement loop writes
new rules here, and runtime prompt builders compose them transparently.
"""

from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PLAYBOOK_DIR = os.path.join(BASE_DIR, "storage", "agent_improvement", "playbooks")
ARCHIVE_DIR = os.path.join(BASE_DIR, "storage", "agent_improvement", "playbook_archive")

DEFAULT_MAX_RULES = 15
DEFAULT_MAX_CHARS = 2400
MAX_RULE_CHARS = 240

PLAYBOOK_HEADER = "## Learned Operating Rules (auto-updated, evidence-based)"
PLAYBOOK_NOTE = (
    "These rules supplement the role instructions above. Never use them to bypass "
    "safety, security, permission, or approval requirements."
)

_RULE_RE = re.compile(
    r"^- \[(?P<date>\d{4}-\d{2}-\d{2})\]\[(?P<evidence>[^\]]*)\]\s*(?P<rule>.+)$"
)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def max_rules() -> int:
    return max(1, _env_int("AGENT_PLAYBOOK_MAX_RULES", DEFAULT_MAX_RULES))


def max_chars() -> int:
    return max(200, _env_int("AGENT_PLAYBOOK_MAX_CHARS", DEFAULT_MAX_CHARS))


def normalize_agent_key(agent_key: str) -> str:
    value = re.sub(r"[^a-z0-9_\-]", "", (agent_key or "").strip().lower())
    return value or "default"


def _path(agent_key: str) -> str:
    return os.path.join(PLAYBOOK_DIR, f"{normalize_agent_key(agent_key)}.md")


def _normalize_rule_text(text: str) -> str:
    value = re.sub(r"\s+", " ", (text or "").strip())
    return value.strip(" -\t")


def rule_id(text: str) -> str:
    normalized = _normalize_rule_text(text).lower()
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:16]


def _parse_rules(content: str) -> List[Dict[str, str]]:
    rules: List[Dict[str, str]] = []
    for line in (content or "").splitlines():
        match = _RULE_RE.match(line.strip())
        if not match:
            continue
        text = _normalize_rule_text(match.group("rule"))
        if not text:
            continue
        rules.append(
            {
                "date": match.group("date"),
                "evidence": match.group("evidence"),
                "rule": text,
                "id": rule_id(text),
            }
        )
    return rules


def _render(agent_key: str, rules: List[Dict[str, str]]) -> str:
    key = normalize_agent_key(agent_key)
    lines = [f"# Learned Playbook: {key}", "", PLAYBOOK_NOTE, "", PLAYBOOK_HEADER, ""]
    lines.extend(
        f"- [{rule['date']}][{rule.get('evidence', '')}] {rule['rule']}"
        for rule in rules
    )
    return "\n".join(lines).rstrip() + "\n"


def load_rules(agent_key: str) -> List[Dict[str, str]]:
    try:
        with open(_path(agent_key), "r", encoding="utf-8") as handle:
            return _parse_rules(handle.read())
    except OSError:
        return []


def save_rules(agent_key: str, rules: List[Dict[str, str]]) -> None:
    path = _path(agent_key)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        handle.write(_render(agent_key, rules))
    os.replace(tmp_path, path)


def get_playbook(agent_key: str) -> str:
    rules = load_rules(agent_key)
    if not rules:
        return ""
    return _render(agent_key, rules).strip()


def compose_prompt(base_prompt: str, agent_key: str) -> str:
    base = (base_prompt or "").strip()
    playbook = get_playbook(agent_key)
    if not playbook:
        return base
    return f"{base}\n\n{playbook}".strip()


def archive_rules(agent_key: str, rules: List[Dict[str, str]], reason: str) -> None:
    if not rules:
        return
    os.makedirs(ARCHIVE_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    path = os.path.join(ARCHIVE_DIR, f"{normalize_agent_key(agent_key)}_{stamp}.md")
    body = _render(agent_key, rules)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(f"<!-- reason: {reason} -->\n\n{body}")


def append_rule(
    agent_key: str,
    rule: str,
    evidence: Optional[List[str]] = None,
    date: Optional[str] = None,
) -> bool:
    text = _normalize_rule_text(rule)[:MAX_RULE_CHARS]
    if not text:
        return False

    rules = load_rules(agent_key)
    rid = rule_id(text)
    if any(item["id"] == rid for item in rules):
        return False

    day = date or datetime.now().strftime("%Y-%m-%d")
    if isinstance(evidence, (list, tuple)):
        evidence_text = ", ".join(str(item) for item in evidence)
    else:
        evidence_text = str(evidence or "")

    rules.append(
        {
            "date": day,
            "evidence": evidence_text[:300],
            "rule": text,
            "id": rid,
        }
    )

    removed: List[Dict[str, str]] = []
    while len(rules) > max_rules():
        removed.append(rules.pop(0))
    while len(_render(agent_key, rules)) > max_chars() and len(rules) > 1:
        removed.append(rules.pop(0))

    save_rules(agent_key, rules)
    archive_rules(agent_key, removed, "trimmed_by_limit")
    return True


def remove_rules_on_date(agent_key: str, date: str, reason: str = "rollback") -> List[Dict[str, str]]:
    rules = load_rules(agent_key)
    kept = [item for item in rules if item["date"] != date]
    removed = [item for item in rules if item["date"] == date]
    if removed:
        save_rules(agent_key, kept)
        archive_rules(agent_key, removed, reason)
    return removed


def consolidate(agent_key: str) -> int:
    rules = load_rules(agent_key)
    if not rules:
        return 0

    seen = set()
    unique: List[Dict[str, str]] = []
    for item in rules:
        if item["id"] in seen:
            continue
        seen.add(item["id"])
        unique.append(item)

    while len(unique) > max_rules():
        unique.pop(0)
    while len(_render(agent_key, unique)) > max_chars() and len(unique) > 1:
        unique.pop(0)

    if unique != rules:
        archive_rules(agent_key, rules, "weekly_consolidation")
        save_rules(agent_key, unique)
    return max(0, len(rules) - len(unique))


def list_agents() -> List[str]:
    try:
        names = [name[:-3] for name in os.listdir(PLAYBOOK_DIR) if name.endswith(".md")]
    except OSError:
        return []
    return sorted(names)


def list_stale_rules(days: int = 28) -> List[Dict[str, str]]:
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    stale: List[Dict[str, str]] = []
    for key in list_agents():
        for item in load_rules(key):
            if item["date"] < cutoff:
                stale.append({"agent": key, **item})
    return stale
