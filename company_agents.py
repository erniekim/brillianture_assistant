"""
company_agents.py
=================
Registry module managing agent (role) definitions used in Company mode (virtual company).

Previously fixed statically as ``["ceo", "pm", "researcher", "designer", "architect", "marketer"]``,
this module uses ``agents/agents_config.json`` as the single source of truth so agents can be
added/edited/deleted dynamically from web_ui.

Schema of each agent definition entry::

    {
      "key": "ceo",              # Role identifier (lowercase English, used for files/assignment)
      "name": "CEO Kang",         # Display name (default)
      "name_en": "CEO Kang",      # Display name (English)
      "avatar": "👑",             # Emoji avatar
      "dept": "Executive",        # Department name (default)
      "dept_en": "Executive",     # Department name (English)
      "role_desc": "Executive Approval",  # One-line role description (default)
      "role_desc_en": "Executive Approval",
      "is_ceo": true,             # Whether this is the CEO (exactly one true)
      "enabled": true,            # Included when running company_mode
      "capabilities": ["research", "analysis"],  # List of capability tags
      "prompt": "..."             # Agent system prompt (definition content)
    }

``capabilities`` are used for task redistribution (load balancing). Agents sharing the same
capability tag are considered interchangeable for tasks; when TODO tasks concentrate on one
agent, they are reassigned to another agent.
"""

import os
import re
import json
import copy
from typing import Any, Dict, List, Optional

import agent_playbook
import i18n


_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
AGENTS_DIR = os.path.join(_BASE_DIR, "agents")
AGENTS_CONFIG_PATH = os.path.join(AGENTS_DIR, "agents_config.json")

_CEO_KEY = "ceo"

# Default (seed) agent definitions. Generated on first run if agents_config.json is missing;
# prompts are read from ``agents/<key>.md`` when available.
DEFAULT_AGENT_DEFS: List[Dict[str, Any]] = [
    {
        "key": "ceo",
        "name": "강대표 CEO",
        "name_en": "CEO Kang",
        "avatar": "👑",
        "dept": "경영진",
        "dept_en": "Executive",
        "role_desc": "경영진 승인",
        "role_desc_en": "Executive Approval",
        "is_ceo": True,
        "enabled": True,
        "capabilities": ["management", "strategy", "planning"],
    },
    {
        "key": "pm",
        "name": "정총괄 PM",
        "name_en": "PM Jung",
        "avatar": "📋",
        "dept": "프로젝트관리팀",
        "dept_en": "Project Management",
        "role_desc": "프로젝트 총괄",
        "role_desc_en": "Project Lead",
        "is_ceo": False,
        "enabled": True,
        "capabilities": ["planning", "management", "coordination"],
    },
    {
        "key": "researcher",
        "name": "김조사 연구원",
        "name_en": "Researcher Kim",
        "avatar": "🕵️‍♂️",
        "dept": "리서치팀",
        "dept_en": "Research Team",
        "role_desc": "리서치 분석",
        "role_desc_en": "Research Analysis",
        "is_ceo": False,
        "enabled": True,
        "capabilities": ["research", "analysis"],
    },
    {
        "key": "architect",
        "name": "박설계 아키텍트",
        "name_en": "Architect Park",
        "avatar": "🏗️",
        "dept": "시스템팀",
        "dept_en": "System Team",
        "role_desc": "시스템 설계",
        "role_desc_en": "System Design",
        "is_ceo": False,
        "enabled": True,
        "capabilities": ["engineering", "architecture", "analysis"],
    },
    {
        "key": "designer",
        "name": "이디자인 디자이너",
        "name_en": "Designer Lee",
        "avatar": "🎨",
        "dept": "UX/UI팀",
        "dept_en": "UX/UI Team",
        "role_desc": "UX/UI 디자인",
        "role_desc_en": "UX/UI Design",
        "is_ceo": False,
        "enabled": True,
        "capabilities": ["design", "ux"],
    },
    {
        "key": "marketer",
        "name": "최마케 마케터",
        "name_en": "Marketer Choi",
        "avatar": "📢",
        "dept": "기획팀",
        "dept_en": "Planning Team",
        "role_desc": "마케팅/기획",
        "role_desc_en": "Marketing/Planning",
        "is_ceo": False,
        "enabled": True,
        "capabilities": ["marketing", "planning", "writing"],
    },
    {
        "key": "synthesizer",
        "name": "한조합 분석가",
        "name_en": "Analyst Han",
        "avatar": "🧠",
        "dept": "데이터팀",
        "dept_en": "Data Team",
        "role_desc": "데이터 종합",
        "role_desc_en": "Data Synthesis",
        "is_ceo": False,
        "enabled": True,
        "capabilities": ["analysis", "writing", "synthesis"],
    },
]


# Per-agent default capability tags (fallback when the config file lacks capabilities)
_DEFAULT_CAPABILITIES: Dict[str, List[str]] = {
    d["key"]: list(d.get("capabilities", [])) for d in DEFAULT_AGENT_DEFS
}


def normalize_key(value: Any) -> str:
    """Normalize the role identifier, keeping only lowercase letters, digits, and underscores."""
    return re.sub(r"[^a-z0-9_]", "", str(value or "").strip().lower())


def _default_prompt(key: str) -> str:
    return f"You are a professional {key.upper()}."


def _load_prompt_from_md(key: str, fallback: str) -> str:
    path = os.path.join(AGENTS_DIR, f"{key}.md")
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                content = f.read().strip()
                if content:
                    return content
    except Exception as e:
        print(f"⚠️ [CompanyAgents] Failed to read prompt '{path}': {e}")
    return fallback


def normalize_agent(agent: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize an agent definition dict, filling missing fields with defaults."""
    key = normalize_key(agent.get("key"))
    name = str(agent.get("name") or key.upper())
    dept = str(agent.get("dept") or "")
    role_desc = str(agent.get("role_desc") or "")
    if "capabilities" in agent:
        capabilities = normalize_capabilities(agent.get("capabilities"))
    else:
        capabilities = list(_DEFAULT_CAPABILITIES.get(key, []))
    return {
        "key": key,
        "name": name,
        "name_en": str(agent.get("name_en") or name),
        "avatar": str(agent.get("avatar") or "🤖"),
        "dept": dept,
        "dept_en": str(agent.get("dept_en") or dept),
        "role_desc": role_desc,
        "role_desc_en": str(agent.get("role_desc_en") or role_desc),
        "is_ceo": bool(agent.get("is_ceo", key == _CEO_KEY)),
        "enabled": bool(agent.get("enabled", True)),
        "capabilities": capabilities,
        "prompt": str(agent.get("prompt") or _default_prompt(key)),
    }


def normalize_capabilities(value: Any) -> List[str]:
    """Normalize capability input into a list of lowercase strings.

    Accepts both lists and comma-separated strings.
    """
    if value is None:
        return []
    if isinstance(value, str):
        raw = value.split(",")
    elif isinstance(value, (list, tuple, set)):
        raw = value
    else:
        raw = [str(value)]

    result: List[str] = []
    for item in raw:
        token = re.sub(r"[^a-z0-9_\- ]", "", str(item).strip().lower()).strip()
        token = re.sub(r"\s+", "_", token)
        if token and token not in result:
            result.append(token)
    return result


def get_capabilities(agent: Dict[str, Any]) -> set:
    """Return the set of capability tags for an agent."""
    return set(normalize_capabilities(agent.get("capabilities")))


def _seed_default_agents() -> List[Dict[str, Any]]:
    agents: List[Dict[str, Any]] = []
    for definition in DEFAULT_AGENT_DEFS:
        item = copy.deepcopy(definition)
        item["prompt"] = _load_prompt_from_md(item["key"], _default_prompt(item["key"]))
        agents.append(normalize_agent(item))
    return agents


def load_agents() -> List[Dict[str, Any]]:
    """Load the list of agent definitions.

    Uses ``agents/agents_config.json`` if it exists; otherwise seeds with defaults,
    saves, and returns them.
    """
    if os.path.exists(AGENTS_CONFIG_PATH):
        try:
            with open(AGENTS_CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            raw_agents = data.get("agents") if isinstance(data, dict) else data
            if isinstance(raw_agents, list) and raw_agents:
                agents = [
                    normalize_agent(a)
                    for a in raw_agents
                    if isinstance(a, dict) and normalize_key(a.get("key"))
                ]
                if agents:
                    return _ensure_single_ceo(agents)
        except Exception as e:
            print(f"⚠️ [CompanyAgents] Failed to load '{AGENTS_CONFIG_PATH}': {e}")

    agents = _seed_default_agents()
    save_agents(agents)
    return agents


def save_agents(agents: List[Dict[str, Any]]) -> None:
    """Save the list of agent definitions to a JSON file."""
    normalized = [normalize_agent(a) for a in agents if isinstance(a, dict) and normalize_key(a.get("key"))]
    normalized = _ensure_single_ceo(normalized)
    os.makedirs(AGENTS_DIR, exist_ok=True)
    payload = {"agents": normalized}
    with open(AGENTS_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def _ensure_single_ceo(agents: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Ensure exactly one CEO exists."""
    if not agents:
        return agents

    ceo_indices = [i for i, a in enumerate(agents) if a.get("is_ceo")]
    if not ceo_indices:
        fallback = next((i for i, a in enumerate(agents) if a["key"] == _CEO_KEY), 0)
        for i, a in enumerate(agents):
            a["is_ceo"] = (i == fallback)
    elif len(ceo_indices) > 1:
        first = ceo_indices[0]
        for i, a in enumerate(agents):
            a["is_ceo"] = (i == first)
    return agents


def get_enabled_agents(agents: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    agents = agents if agents is not None else load_agents()
    return [a for a in agents if a.get("enabled", True)]


def get_agent_prompts(agents: Optional[List[Dict[str, Any]]] = None) -> Dict[str, str]:
    """Return a dict of the form ``{role_key: prompt}``.

    Combines each agent's base prompt with the playbook learned by the overnight improvement loop.
    """
    agents = agents if agents is not None else load_agents()
    prompts = {a["key"]: a.get("prompt") or _default_prompt(a["key"]) for a in agents}
    return {
        key: agent_playbook.compose_prompt(prompt, key)
        for key, prompt in prompts.items()
    }


def get_ceo_key(agents: Optional[List[Dict[str, Any]]] = None) -> str:
    agents = agents if agents is not None else load_agents()
    if not agents:
        return _CEO_KEY
    for a in agents:
        if a.get("is_ceo") and a.get("enabled", True):
            return a["key"]
    for a in agents:
        if a.get("is_ceo"):
            return a["key"]
    for a in agents:
        if a["key"] == _CEO_KEY:
            return a["key"]
    return agents[0]["key"]


def get_role_keys(agents: Optional[List[Dict[str, Any]]] = None, enabled_only: bool = True) -> List[str]:
    """Return the list of uppercase role keys (enabled agents only by default)."""
    if agents is None:
        agents = load_agents()
    if enabled_only:
        agents = [a for a in agents if a.get("enabled", True)]
    return [a["key"].upper() for a in agents]


def localized(agent: Dict[str, Any], field: str) -> str:
    """Return the display value for the current language (fall back to the other language if missing)."""
    base = str(agent.get(field) or "")
    alt = str(agent.get(f"{field}_en") or "")
    if i18n.is_korean():
        return base or alt
    return alt or base
