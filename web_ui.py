import asyncio
import json
import os
import re
import dotenv
from dotenv import load_dotenv
import requests
import textwrap
import streamlit as st
import streamlit.components.v1 as components  # HTML component rendering

import shared_env
import llm_agent_config
import i18n
import company_agents
from i18n import t
from chat_agent_runners import run_managed_agent
from llm_agent_config import (
    DEFAULT_AGENT_CONFIGS,
    get_agent_config,
    get_server_host,
)
import base64
import logging


class _DropStaleFragmentLogFilter(logging.Filter):
    def filter(self, record):
        try:
            return "does not exist anymore" not in record.getMessage()
        except Exception:
            return True


logging.getLogger("streamlit.runtime.app_session").addFilter(_DropStaleFragmentLogFilter())

def to_clean_html(html_str: str) -> str:
    """
    HTML 문자열의 모든 줄에서 앞뒤 공백을 제거하여
    Streamlit 마크다운이 코드 블록(<pre><code>)으로 오인하는 현상을 방지합니다.
    """
    if not html_str:
        return ""
    return "\n".join(line.strip() for line in html_str.splitlines() if line.strip())

def render_clean_markdown(text: str):
    """
    LLM 산출물 상단의 additional_tasks JSON 메타데이터,
    ```json / ```markdown 코드 블록 래핑, 진행률 로그 등을 완전 제거하여
    제목(#), 인용구(>), 표(|)가 정상 마크다운으로 렌더링되도록 합니다.
    """
    if not text or not isinstance(text, str):
        return

    # 1. Remove UTF-8 BOM and trim basic whitespace
    clean_text = text.lstrip('\ufeff').strip()

    # 2. Fully remove additional_tasks metadata in ```json ... ``` form attached at top of document
    clean_text = re.sub(
        r'^\s*```(?:json)?\s*\n?\s*\{[\s\S]*?"additional_tasks"[\s\S]*?\}\s*\n?\s*```\s*\n?',
        '',
        clean_text,
        flags=re.IGNORECASE
    ).strip()

    # 3. Fully remove raw JSON ({ "additional_tasks": ... }) attached at top of document
    if clean_text.startswith('{') and 'additional_tasks' in clean_text[:1000]:
        # Find the first markdown header (#, ##, etc.) or body start and remove JSON before it
        header_match = re.search(r'\n(?=#\s|##\s|###\s|>\s|\*\*|[a-zA-Z0-9가-힣]+)', clean_text)
        if header_match:
            clean_text = clean_text[header_match.start():].strip()
        else:
            clean_text = re.sub(r'^\s*\{[\s\S]*?"additional_tasks"[\s\S]*?\}\s*\n?', '', clean_text).strip()

    # 4. Remove progress/status logs (e.g., | 100% | (33/33) |)
    clean_text = re.sub(r'^(?:\|?\s*\d+%\s*\|?\s*\(\d+/\d+\)\s*\|?\s*\n?)+', '', clean_text).strip()

    # 5. Remove common indentation (prevent auto code-block conversion from 4-space indent)
    clean_text = textwrap.dedent(clean_text)

    # 6. Remove outermost ```markdown, ```md, ```json, ``` backtick lines
    lines = clean_text.splitlines()
    
    while lines and lines[0].strip().startswith("```"):
        lines.pop(0)

    while lines and lines[-1].strip() == "```":
        lines.pop()

    clean_text = "\n".join(lines).strip()

    # 7. Unwrap unnecessary ```markdown tags mixed in the body
    clean_text = re.sub(r'```(?:markdown|md)\s*\n?', '', clean_text, flags=re.IGNORECASE)

    # 8. Clean up unnecessary 4+ space indentation in normal sentences
    fixed_lines = []
    for line in clean_text.splitlines():
        stripped = line.strip()
        if line.startswith("    ") and not stripped.startswith(("-", "*", "+", ">", "|", "1.", "2.", "3.", "4.", "5.")):
            fixed_lines.append(line.lstrip())
        else:
            fixed_lines.append(line)

    final_markdown = "\n".join(fixed_lines).strip()

    # 9. Official Streamlit markdown rendering
    st.markdown(final_markdown, unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# Initialization: load .env from project root
# ---------------------------------------------------------------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(BASE_DIR, ".env")
load_dotenv(ENV_PATH, override=True)


def _format_env_value(value: str) -> str:
    """필요 시 .env 값에 큰따옴표를 적용합니다."""
    if value == "" or re.search(r'[\s#"\'\\]', value):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def update_env_var(key: str, value: str) -> None:
    """
    .env 파일의 키 값을 갱신합니다.

    docker-compose 에서 `./.env:/app/.env` 처럼 단일 파일 bind mount 하는 경우,
    python-dotenv 의 set_key() 는 임시 파일 생성 후 os.replace()(rename) 를 사용하므로
    EBUSY("Device or resource busy") 로 실패합니다.
    따라서 rename 없이 기존 파일을 in-place 로 다시 씁니다.
    (읽기 전용 마운트 등으로 실패하더라도 os.environ 은 반영하여 UI 는 정상 동작합니다.)
    """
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
                # Remove duplicate definitions of the same key that follow
            else:
                new_lines.append(line)

        if not replaced:
            if new_lines and not new_lines[-1].endswith("\n"):
                new_lines[-1] += "\n"
            new_lines.append(formatted)

        with open(ENV_PATH, "w", encoding="utf-8") as f:
            f.writelines(new_lines)
    except Exception as e:
        print(i18n.localize(f"⚠️ .env '{key}' 저장 실패: {e}", f"⚠️ Failed to save .env '{key}': {e}"))

    os.environ[key] = value

CHAT_SERVER_NAME = get_agent_config("chat").server_name
CHAT_MODEL = get_agent_config("chat").model

# ---------------------------------------------------------------------------
# Session state defaults
# ---------------------------------------------------------------------------
if "chat_history" not in st.session_state:
    st.session_state["chat_history"] = []
if "chat_display" not in st.session_state:
    st.session_state["chat_display"] = []
if "chat_error" not in st.session_state:
    st.session_state["chat_error"] = None
if "agent_status" not in st.session_state:
    st.session_state["agent_status"] = "idle"

st.set_page_config(page_title="Ernie & Rachel's AI", page_icon="◆", layout="wide")

# ---------------------------------------------------------------------------
# Design tokens + global styles
# ---------------------------------------------------------------------------
st.markdown("""
<style>
    :root {
        --bg:        #15171C;
        --surface:   #1B1E25;
        --surface-2: #21242C;
        --border:    rgba(255,255,255,0.08);
        --border-strong: rgba(255,255,255,0.16);
        --text:      #ECEAE5;
        --text-muted:#8B8F99;
        --accent:    #C98B5A;
        --accent-ink:#211710;
        --accent-soft: rgba(201,139,90,0.14);
        --radius-sm: 8px;
        --radius-md: 12px;
        --radius-lg: 18px;
    }

    html, body, [data-testid="stAppViewContainer"] {
        background: var(--bg) !important;
        color: var(--text);
        font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    }

    #MainMenu, footer {visibility: hidden;}
    
    [data-testid="stAppViewContainer"] > .main {
        padding-top: 1rem !important;
    }
    .block-container {
        padding-top: 1rem;
        max-width: 100% !important;
    }

    /* 재개 버튼 전용 그린 스타일 (언어 독립적 선택자) */
    div[data-testid="stColumn"] button[aria-label^="▶️"] {
        background: rgba(74, 222, 128, 0.15) !important;
        color: #4ade80 !important;
        border: 1px solid rgba(74, 222, 128, 0.4) !important;
    }
    div[data-testid="stColumn"] button[aria-label^="▶️"]:hover {
        background: rgba(74, 222, 128, 0.25) !important;
        border-color: #4ade80 !important;
    }

    /* 중단 버튼 전용 레드 스타일 (언어 독립적 선택자) */
    div[data-testid="stColumn"] button[aria-label^="⏸️"] {
        background: rgba(248, 113, 113, 0.15) !important;
        color: #f87171 !important;
        border: 1px solid rgba(248, 113, 113, 0.4) !important;
    }
    div[data-testid="stColumn"] button[aria-label^="⏸️"]:hover {
        background: rgba(248, 113, 113, 0.25) !important;
        border-color: #f87171 !important;
    }

    /* ---------------- Header & Toggle Button ---------------- */
    header[data-testid="stHeader"] {
        background: transparent !important;
    }
    
    [data-testid="stSidebarCollapsedControl"] {
        color: var(--text) !important;
        z-index: 999999 !important;
    }

    /* ---------------- Sidebar ---------------- */
    section[data-testid="stSidebar"] {
        background: var(--surface) !important;
        border-right: 1px solid var(--border);
    }
    section[data-testid="stSidebar"] .block-container {
        padding-top: 1.5rem;
    }

    #ernie-brand {
        font-family: 'Source Serif 4', Georgia, serif;
        font-size: 20px;
        letter-spacing: 0.2px;
        color: var(--text);
        margin: 0 0 2px 0;
    }
    #ernie-brand-sub {
        color: var(--text-muted);
        font-size: 12.5px;
        margin-bottom: 18px;
    }

    div[role="radiogroup"] { gap: 2px; }
    div[role="radiogroup"] label {
        padding: 9px 10px !important;
        border-radius: var(--radius-sm);
        transition: background 0.15s ease;
    }
    div[role="radiogroup"] label:hover { background: var(--surface-2); }
    div[role="radiogroup"] label span { color: var(--text) !important; font-size: 14px; }

    .ernie-agent-card {
        background: var(--surface-2);
        border: 1px solid var(--border);
        border-radius: var(--radius-md);
        padding: 12px 14px;
        margin-top: 4px;
    }
    .ernie-agent-card .label {
        color: var(--text-muted);
        font-size: 11.5px;
        margin-bottom: 6px;
    }
    .ernie-agent-card .row {
        display: flex;
        justify-content: space-between;
        font-size: 13px;
        color: var(--text);
        padding: 2px 0;
    }
    .ernie-agent-card .row b { color: var(--accent); font-weight: 600; }

    /* ---------------- Company Dashboard ---------------- */
    .company-card {
        background: var(--surface-2);
        border: 1px solid var(--border);
        border-radius: var(--radius-md);
        padding: 14px;
        margin-bottom: 12px;
        transition: border-color 0.2s ease;
    }
    .company-card.IN_PROGRESS {
        border-color: var(--accent);
        box-shadow: 0 0 10px rgba(201,139,90,0.15);
    }
    .company-card.DONE {
        border-color: rgba(74, 222, 128, 0.3);
    }
    .company-card.TODO {
        opacity: 0.85;
    }

    .status-tag {
        float: right;
        font-size: 11px;
        font-weight: 600;
        padding: 2px 8px;
        border-radius: 10px;
    }
    .status-tag.DONE { background: rgba(74,222,128,0.15); color: #4ade80; }
    .status-tag.IN_PROGRESS { background: rgba(201,139,90,0.2); color: var(--accent); }
    .status-tag.TODO { background: rgba(255,255,255,0.08); color: var(--text-muted); }

    /* ---------------- Chat Header ---------------- */
    .ernie-page-title {
        font-family: 'Source Serif 4', Georgia, serif;
        font-size: 22px;
        color: var(--text);
        margin: 0 0 4px 0;
    }
    .ernie-page-sub {
        color: var(--text-muted);
        font-size: 13.5px;
        margin-bottom: 20px;
    }

    .ernie-empty {
        text-align: center;
        color: var(--text-muted);
        font-size: 13.5px;
        margin-top: 60px;
    }

    /* ---------------- Inputs / Buttons ---------------- */
    button[data-testid="stBaseButton-primary"] {
        background: var(--accent) !important;
        color: var(--accent-ink) !important;
        border: none !important;
        border-radius: var(--radius-sm) !important;
        font-weight: 600 !important;
    }
    button[data-testid="stBaseButton-secondary"] {
        background: var(--surface-2) !important;
        color: var(--text) !important;
        border: 1px solid var(--border-strong) !important;
        border-radius: var(--radius-sm) !important;
    }
    button[data-testid="stBaseButton-secondary"]:hover {
        border-color: var(--accent) !important;
        color: var(--accent) !important;
    }

    .stTextInput input, .stTextArea textarea, .stSelectbox div[data-baseweb="select"] > div {
        background: var(--surface-2) !important;
        color: var(--text) !important;
        border: 1px solid var(--border-strong) !important;
        border-radius: var(--radius-sm) !important;
    }
    
    label, .stCaption p, .stMarkdown p, div[data-testid="stMarkdownContainer"] p {
        color: var(--text) !important;
    }
    .stCaption p { color: var(--text-muted) !important; font-size: 12.5px !important; }

    /* ---------------- Expander & Blocks ---------------- */
    .stExpander {
        border: 1px solid var(--border) !important;
        border-radius: var(--radius-md) !important;
        background: var(--surface) !important;
        overflow: hidden;
    }
    .stExpander summary { color: var(--text) !important; font-size: 13.5px !important; }

    .ernie-env-block {
        background: var(--surface-2);
        border: 1px solid var(--border);
        border-radius: var(--radius-sm);
        padding: 10px 12px;
        margin-bottom: 10px;
    }
    .ernie-env-key { font-weight: 600; color: var(--accent); font-size: 13px; }
    .ernie-env-val { color: var(--text-muted); font-size: 12.5px; margin-top: 2px; }

    hr, [data-testid="stDivider"] { border-color: var(--border) !important; }

    /* ---------------- 칸반 전용 스크롤 스타일 ---------------- */
    .kanban-scroll-container {
        max-height: 520px !important;
        overflow-y: auto !important;
        overflow-x: hidden !important;
        padding-right: 6px;
    }
    .kanban-scroll-container::-webkit-scrollbar {
        width: 5px;
    }
    .kanban-scroll-container::-webkit-scrollbar-track {
        background: rgba(255, 255, 255, 0.03);
        border-radius: 4px;
    }
    .kanban-scroll-container::-webkit-scrollbar-thumb {
        background: rgba(255, 255, 255, 0.2);
        border-radius: 4px;
    }
    .kanban-scroll-container::-webkit-scrollbar-thumb:hover {
        background: var(--accent);
    }
</style>
""", unsafe_allow_html=True)

# --------------------------------------------------------------------------------------
# Agent async execution proxy
# --------------------------------------------------------------------------------------
class StreamlitStatusProxy:
    def __init__(self, placeholder):
        self.placeholder = placeholder

    async def edit_text(self, text, parse_mode=None):
        clean_text = text.replace("<b>", "").replace("</b>", "")
        self.placeholder.caption(f"🔄 {clean_text}")


async def run_agent_for_streamlit(user_input, history, status_placeholder, server_name=None):
    if server_name is None:
        server_name = get_agent_config("chat").server_name
    status_proxy = StreamlitStatusProxy(status_placeholder)
    from shared_env import get_llm_locks
    locks = get_llm_locks()
    async with locks[server_name]:
        final_response, updated_history = await run_managed_agent(
            user_input=user_input,
            history=history,
            status_msg=status_proxy,
            model=get_agent_config("chat").model,
            user_id="streamlit_user",
            image_bytes=None,
        )
    return final_response, updated_history


def process_user_input(text_input, status_placeholder):
    if not text_input or len(text_input.strip()) == 0:
        return

    st.session_state.agent_status = "processing"
    st.session_state["chat_error"] = None
    st.session_state.chat_display.append({"role": "user", "content": text_input})
    try:
        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)

        import nest_asyncio
        nest_asyncio.apply()

        ai_response, updated_history = loop.run_until_complete(
            run_agent_for_streamlit(text_input, st.session_state.chat_history, status_placeholder)
        )
        st.session_state.chat_history = updated_history
        if ai_response:
            st.session_state.chat_display.append({"role": "assistant", "content": ai_response})
    except Exception as e:
        st.session_state["chat_error"] = str(e)
    finally:
        st.session_state.agent_status = "idle"

# --------------------------------------------------------------------------------------
# Sidebar menu
# --------------------------------------------------------------------------------------
with st.sidebar:
    st.markdown('<div id="ernie-brand">Ernie &amp; Rachel\'s AI</div>', unsafe_allow_html=True)
    st.markdown(f'<div id="ernie-brand-sub">{t("brand_sub")}</div>', unsafe_allow_html=True)

    # Language selection: reflect .env language value immediately
    _lang_options = ["kor", "eng"]
    _lang_labels = {"kor": t("language_kor"), "eng": t("language_eng")}
    _current_lang = i18n.get_language()
    selected_lang = st.selectbox(
        t("language"),
        _lang_options,
        index=_lang_options.index(_current_lang),
        format_func=lambda code: _lang_labels[code],
        key="language_selector",
    )
    if selected_lang != _current_lang:
        update_env_var("LANGUAGE", selected_lang)
        i18n.set_language(selected_lang)
        load_dotenv(ENV_PATH, override=True)
        st.rerun()

    _nav_keys = ["chat", "company", "company_agents", "sessions", "agent", "env"]
    _nav_labels = {
        "chat": t("nav_chat"),
        "company": t("nav_company"),
        "company_agents": t("nav_company_agents"),
        "sessions": t("nav_sessions"),
        "agent": t("nav_agent"),
        "env": t("nav_env"),
    }
    active = st.radio(
        t("menu"),
        _nav_keys,
        format_func=lambda key: _nav_labels[key],
        label_visibility="collapsed",
    )

    st.markdown("<div style='height:20px'></div>", unsafe_allow_html=True)
    st.markdown(
        f'<div class="ernie-agent-card">'
        f'<div class="label">{t("agent_card_label")}</div>'
        f'<div class="row"><span>{t("label_server")}</span><b>{CHAT_SERVER_NAME}</b></div>'
        f'<div class="row"><span>{t("label_model")}</span><b>{CHAT_MODEL}</b></div>'
        f'</div>',
        unsafe_allow_html=True,
    )

# --------------------------------------------------------------------------------------
# Chat rendering
# --------------------------------------------------------------------------------------
def _extract_chat_message(item):
    role, message = "", ""
    if isinstance(item, dict):
        role = str(item.get("role", "")).lower()
        message = item.get("content", "")
        if role in ["tool", "function"] or "city" in item or "temperature" in item:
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
        if role in ["tool", "function"]:
            return "", ""
    return role, message


def render_chat_history():
    history = st.session_state.get("chat_display") or []
    if not history:
        st.markdown(f'<div class="ernie-empty">{t("chat_empty")}</div>', unsafe_allow_html=True)
        return

    for item in history:
        role, message = _extract_chat_message(item)

        if message and len(str(message).strip()) > 0:
            is_user = role.startswith("user")
            avatar = "👤" if is_user else "🤖"
            with st.chat_message("user" if is_user else "assistant", avatar=avatar):
                st.markdown(message)

# --------------------------------------------------------------------------------------
# New project creation popup (modal) dialog
# --------------------------------------------------------------------------------------
@st.dialog(t("new_project_title"))
def create_new_project_modal():
    st.write(t("new_project_desc"))
    
    goal_input = st.text_area(
        t("new_project_goal_label"),
        placeholder=t("new_project_goal_placeholder"),
        height=140
    )
    
    col_submit, col_cancel = st.columns([1, 1])
    
    with col_submit:
        if st.button(t("new_project_run"), type="primary", use_container_width=True):
            if not goal_input.strip():
                st.warning(t("new_project_goal_required"))
            else:
                import datetime
                timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                new_proj_name = f"proj_{timestamp}"
                new_proj_dir = os.path.join(BASE_DIR, "storage", "projects", new_proj_name)
                os.makedirs(new_proj_dir, exist_ok=True)
                
                # Create 00_GOAL.md file
                goal_file_path = os.path.join(new_proj_dir, "00_GOAL.md")
                with open(goal_file_path, "w", encoding="utf-8") as f:
                    f.write(f"# Project Goal\n\n{goal_input.strip()}\n")
                
                # Activate business mode and send job to queue
                if hasattr(shared_env, "shared_business_mode"):
                    shared_env.shared_business_mode.value = True
                    
                if hasattr(shared_env, "input_queue"):
                    shared_env.input_queue.put({
                        "input": goal_input.strip(),
                        "project_dir": new_proj_dir,
                        "is_new": True  # <--- mark as new project
                    })
                    if hasattr(shared_env, "status_queue") and shared_env.status_queue is not None:
                        shared_env.status_queue.put(t("status_new_project", new_proj_name))
                
                st.success(t("new_project_started", new_proj_name))
                st.rerun()

    with col_cancel:
        if st.button(t("cancel"), use_container_width=True):
            st.rerun()

# --------------------------------------------------------------------------------------
# 1. Chat settings (default screen)
# --------------------------------------------------------------------------------------
if active == "chat":
    st.markdown(f'<div class="ernie-page-title">{t("chat_title")}</div>', unsafe_allow_html=True)
    st.markdown(f'<div class="ernie-page-sub">{t("chat_sub")}</div>', unsafe_allow_html=True)
    
    render_chat_history()

    if st.session_state.get("chat_error"):
        st.error(t("error_occurred", st.session_state["chat_error"]))

    status_placeholder = st.empty()
    if prompt := st.chat_input(t("chat_input_placeholder")):
        process_user_input(prompt, status_placeholder)
        st.rerun()

# --------------------------------------------------------------------------------------
# 2. Company mode status (combined tabs: dashboard view vs arcade map view)
# --------------------------------------------------------------------------------------
elif active == "company":
    st.markdown(f'<div class="ernie-page-title">{t("company_title")}</div>', unsafe_allow_html=True)
    st.markdown(f'<div class="ernie-page-sub">{t("company_sub")}</div>', unsafe_allow_html=True)

    projects_dir = os.path.join(BASE_DIR, "storage", "projects")
    
    if not os.path.exists(projects_dir):
        st.markdown(f'<div class="ernie-empty">{t("no_project_history")}</div>', unsafe_allow_html=True)
    else:
        proj_folders = sorted(
            [f for f in os.listdir(projects_dir) if f.startswith("proj_")],
            reverse=True
        )

        if not proj_folders:
            st.markdown(f'<div class="ernie-empty">{t("no_saved_projects")}</div>', unsafe_allow_html=True)
        else:
            col_sel, col_btn1, col_btn2, col_btn3 = st.columns([3, 1, 1, 1])
            with col_sel:
                selected_proj = st.selectbox(t("select_project"), proj_folders, index=0, label_visibility="collapsed")
            with col_btn1:
                if st.button(t("refresh"), use_container_width=True):
                    st.rerun()

            # Check current backend shared business mode flag
            is_business_active = False
            if hasattr(shared_env, "shared_business_mode") and shared_env.shared_business_mode is not None:
                is_business_active = bool(shared_env.shared_business_mode.value)

            with col_btn2:
                if is_business_active:
                    if st.button(t("project_stop"), use_container_width=True):
                        if hasattr(shared_env, "shared_business_mode"):
                            shared_env.shared_business_mode.value = False
                        if hasattr(shared_env, "status_queue") and shared_env.status_queue is not None:
                            shared_env.status_queue.put(t("status_project_stop", selected_proj))
                        st.success(t("project_stopped", selected_proj))
                        st.rerun()
                else:
                    if st.button(t("project_resume"), use_container_width=True):
                        selected_proj_path = os.path.join(projects_dir, selected_proj)
                        goal_path = os.path.join(selected_proj_path, "00_GOAL.md")
                        
                        goal_text = ""
                        if os.path.exists(goal_path):
                            try:
                                with open(goal_path, "r", encoding="utf-8") as f:
                                    goal_content = f.read()
                                goal_text = re.sub(r"^#+\s*Project Goal\s*", "", goal_content, flags=re.IGNORECASE).strip()
                            except Exception as e:
                                st.error(t("goal_read_error", e))

                        if not goal_text:
                            st.error(t("goal_not_found"))
                        else:
                            if hasattr(shared_env, "shared_business_mode"):
                                shared_env.shared_business_mode.value = True
                            if hasattr(shared_env, "input_queue"):
                                shared_env.input_queue.put({
                                    "input": goal_text,
                                    "project_dir": selected_proj_path
                                })
                                if hasattr(shared_env, "status_queue") and shared_env.status_queue is not None:
                                    shared_env.status_queue.put(t("status_project_resume", selected_proj))
                                st.success(t("project_resumed", selected_proj))
                                st.rerun()

            selected_proj_path = os.path.join(projects_dir, selected_proj)

            with col_btn3:
                if st.button(t("new_project_run_btn"), use_container_width=True):
                    create_new_project_modal()

            # ------------------------------------------------------------------
            # Key: separate dashboard view and arcade map view via tab switching
            # ------------------------------------------------------------------
            tab1, tab2 = st.tabs([t("tab_kanban"), t("tab_arcade")])

            # Tab 1: existing kanban and markdown report
            with tab1:
                @st.fragment(run_every=2)
                def render_human_workflow_dashboard(proj_path):
                    tasks_json_path = os.path.join(proj_path, "01_TASKS.json")
                    if not os.path.exists(tasks_json_path):
                        alt_json = os.path.join(proj_path, "KANBAN_BOARD.json")
                        if os.path.exists(alt_json):
                            tasks_json_path = alt_json
                    goal_path = os.path.join(proj_path, "00_GOAL.md")

                    if os.path.exists(goal_path):
                        with open(goal_path, "r", encoding="utf-8") as f:
                            goal_content = f.read()
                        clean_goal = re.sub(r"^#+\s*Project Goal\s*", "", goal_content, flags=re.IGNORECASE).strip()
                        
                        goal_html = f"""
                        <div style="background:var(--surface-2); border-left:4px solid var(--accent); padding:12px 16px; border-radius:var(--radius-sm); margin-bottom:12px;">
                            <div style="font-size:11px; color:var(--accent); font-weight:700; text-transform:uppercase; letter-spacing:0.5px;">{t("project_goal")}</div>
                            <div style="font-size:14px; font-weight:600; color:var(--text); margin-top:2px;">{clean_goal}</div>
                        </div>
                        """
                        st.markdown(to_clean_html(goal_html), unsafe_allow_html=True)

                        target_final_report = os.path.join(proj_path, "final_report.md")
                        if os.path.exists(target_final_report):
                            with st.expander(t("final_report"), expanded=True):
                                try:
                                    with open(target_final_report, "r", encoding="utf-8") as ff:
                                        final_report_text = ff.read()
                                    
                                    # Render cleanly with official Streamlit container cards instead of HTML
                                    with st.container(border=True):
                                        render_clean_markdown(final_report_text)
                                        
                                except Exception as e:
                                    st.error(t("report_read_error", e))

                    wbs_data = None
                    if os.path.exists(tasks_json_path):
                        try:
                            with open(tasks_json_path, "r", encoding="utf-8") as f:
                                wbs_data = json.load(f)
                        except Exception:
                            pass

                    tasks = []
                    if wbs_data:
                        if isinstance(wbs_data, dict):
                            tasks = wbs_data.get("tasks", [])
                        elif isinstance(wbs_data, list):
                            tasks = wbs_data

                    if tasks:
                        total_cnt = len(tasks)
                        done_cnt = sum(1 for t in tasks if t.get("status") == "DONE")
                        in_prog_cnt = sum(1 for t in tasks if t.get("status") == "IN_PROGRESS")
                        todo_cnt = total_cnt - (done_cnt + in_prog_cnt)
                        progress_pct = int((done_cnt / total_cnt) * 100) if total_cnt > 0 else 0

                        m1, m2, m3, m4 = st.columns(4)
                        m1.metric(t("metric_progress"), f"{progress_pct}%")
                        m2.metric(t("metric_done"), t("unit_count", done_cnt))
                        m3.metric(t("metric_in_progress"), t("unit_count", in_prog_cnt))
                        m4.metric(t("metric_todo"), t("unit_count", todo_cnt))

                        st.progress(progress_pct / 100)
                        st.markdown("<div style='height:10px'></div>", unsafe_allow_html=True)

                        ROLE_PERSONAS = {}
                        for _agent in company_agents.load_agents():
                            ROLE_PERSONAS[_agent["key"].upper()] = {
                                "name": company_agents.localized(_agent, "name"),
                                "avatar": _agent.get("avatar", "🤖"),
                                "dept": company_agents.localized(_agent, "dept"),
                            }

                        kanban_columns = {
                            "TODO": {"title": t("kanban_todo"), "tasks": [], "accent": "rgba(255,255,255,0.1)"},
                            "IN_PROGRESS": {"title": t("kanban_in_progress"), "tasks": [], "accent": "var(--accent)"},
                            "DONE": {"title": t("kanban_done"), "tasks": [], "accent": "rgba(74, 222, 128, 0.5)"}
                        }

                        for idx, task in enumerate(tasks):
                            task_with_step = {**task, "step_num": idx + 1}
                            status = str(task.get("status", "TODO")).upper()
                            if status in kanban_columns:
                                kanban_columns[status]["tasks"].append(task_with_step)
                            else:
                                kanban_columns["TODO"]["tasks"].append(task_with_step)

                        kanban_cols = st.columns(3)

                        for col_idx, (status_key, col_data) in enumerate(kanban_columns.items()):
                            with kanban_cols[col_idx]:
                                t_list = col_data["tasks"]
                                header_html = f"""
                                <div style="background:var(--surface-2); padding:10px 14px; border-radius:var(--radius-sm); border-bottom:3px solid {col_data['accent']}; margin-bottom:12px; display:flex; justify-content:space-between; align-items:center;">
                                    <span style="font-weight:700; font-size:13.5px; color:var(--text);">{col_data['title']}</span>
                                    <span style="font-size:12px; color:var(--text-muted); font-weight:600; background:rgba(255,255,255,0.06); padding:2px 8px; border-radius:10px;">{len(t_list)}</span>
                                </div>
                                """
                                st.markdown(to_clean_html(header_html), unsafe_allow_html=True)

                                if not t_list:
                                    st.markdown(f'<div style="text-align:center; padding:24px 12px; color:var(--text-muted); font-size:12px; border:1px dashed var(--border); border-radius:var(--radius-md); margin-bottom:12px;">{t("no_tasks")}</div>', unsafe_allow_html=True)
                                else:
                                    cards_html_builder = []
                                    for task in t_list:
                                        role_key = str(task.get("assigned_to", "PM")).upper()
                                        persona = ROLE_PERSONAS.get(role_key, {"name": t("role_member", role_key), "avatar": "🤖", "dept": t("dept_ops")})
                                        status = task.get("status", "TODO")
                                        step_num = task.get("step_num", 1)

                                        status_badge = f'<span class="status-tag TODO">{t("badge_todo")}</span>'
                                        border_style = "opacity: 0.85;"
                                        if status == "IN_PROGRESS":
                                            status_badge = f'<span class="status-tag IN_PROGRESS">{t("badge_in_progress")}</span>'
                                            border_style = "border-color: var(--accent); background: rgba(201,139,90,0.08);"
                                        elif status == "DONE":
                                            status_badge = f'<span class="status-tag DONE">{t("badge_done")}</span>'
                                            border_style = "border-color: rgba(74, 222, 128, 0.4);"

                                        card_html = f"""
                                        <div class="company-card {status}" style="{border_style}">
                                            {status_badge}
                                            <div style="display:flex; align-items:center; gap:8px; margin-bottom:8px;">
                                                <span style="font-size:20px;">{persona['avatar']}</span>
                                                <div>
                                                    <div style="font-weight:700; font-size:12.5px; color:var(--text);">{persona['name']}</div>
                                                    <div style="font-size:10.5px; color:var(--text-muted);">{persona['dept']}</div>
                                                </div>
                                            </div>
                                            <div style="font-weight:600; font-size:13px; color:var(--text); margin-bottom:4px;">
                                                STEP {step_num}. {task.get("title", "")}
                                            </div>
                                            <div style="font-size:11.5px; color:var(--text-muted); line-height:1.4; height:36px; overflow:hidden; text-overflow:ellipsis;">
                                                {task.get("instruction", "")}
                                            </div>
                                            <div style="margin-top:8px; font-size:11px; color:var(--accent); font-weight:500;">
                                                📁 {task.get("output_file") or t("output_file_undecided")}
                                            </div>
                                        </div>
                                        """
                                        cards_html_builder.append(card_html)

                                    scroll_wrapper = f'<div class="kanban-scroll-container">{"".join(cards_html_builder)}</div>'
                                    st.markdown(to_clean_html(scroll_wrapper), unsafe_allow_html=True)

                    st.markdown("---")
                    st.markdown(t("artifact_list"))
                    
                    exclude_files = {"00_GOAL.md", "final_report.md"}
                    artifact_files = [f for f in os.listdir(proj_path) if f.endswith(".md") and f not in exclude_files]
                    artifact_files.sort()

                    if artifact_files:
                        art_tabs = st.tabs([f"📄 {fname}" for fname in artifact_files])
                        for tab, fname in zip(art_tabs, artifact_files):
                            with tab:
                                fpath = os.path.join(proj_path, fname)
                                try:
                                    with open(fpath, "r", encoding="utf-8") as af:
                                        content = af.read()
                                    render_clean_markdown(content)
                                except Exception as e:
                                    st.error(t("file_read_error", e))

                render_human_workflow_dashboard(selected_proj_path)

            # ------------------------------------------------------------------
            # Tab 2: arcade map & task inspector view (auto-refresh every 2s)
            # ------------------------------------------------------------------
            with tab2:
                @st.fragment(run_every=2)
                def render_arcade_dashboard(proj_path):
                    tasks_json_path = os.path.join(proj_path, "01_TASKS.json")
                    if not os.path.exists(tasks_json_path):
                        tasks_json_path = os.path.join(proj_path, "KANBAN_BOARD.json")

                    goal_path = os.path.join(proj_path, "00_GOAL.md")

                    clean_goal = t("project_goal_not_found")
                    if os.path.exists(goal_path):
                        try:
                            with open(goal_path, "r", encoding="utf-8") as gf:
                                clean_goal = re.sub(r"^#+\s*Project Goal\s*", "", gf.read(), flags=re.IGNORECASE).strip()
                        except Exception:
                            pass

                    raw_tasks_json = "[]"
                    if os.path.exists(tasks_json_path):
                        try:
                            with open(tasks_json_path, "r", encoding="utf-8") as tf:
                                task_data = json.load(tf)
                                if isinstance(task_data, dict):
                                    raw_tasks_json = json.dumps(task_data.get("tasks", []), ensure_ascii=False)
                                elif isinstance(task_data, list):
                                    raw_tasks_json = json.dumps(task_data, ensure_ascii=False)
                        except Exception:
                            pass

                    arcade_i18n = {
                        "goal_preparing": t("arcade_goal_preparing"),
                        "progress": t("arcade_progress"),
                        "done": t("arcade_done"),
                        "click_hint": t("arcade_click_hint"),
                        "tab_task": t("arcade_tab_task"),
                        "tab_pipeline": t("arcade_tab_pipeline"),
                        "select_member": t("arcade_select_member"),
                        "select_member_hint": t("arcade_select_member_hint"),
                        "flow_sender": t("arcade_flow_sender"),
                        "flow_assignee": t("arcade_flow_assignee"),
                        "task_title": t("arcade_task_title"),
                        "no_active_task": t("arcade_no_active_task"),
                        "output_file": t("arcade_output_file"),
                        "waiting_project": t("arcade_waiting_project"),
                        "default_task_title": t("arcade_default_task_title"),
                        "no_task_desc": t("arcade_no_task_desc"),
                        "latest_step": t("arcade_latest_step"),
                        "no_task_history": t("arcade_no_task_history"),
                        "no_task_assigned": t("arcade_no_task_assigned"),
                        "no_pipeline": t("arcade_no_pipeline"),
                        "member_role": t("arcade_member_role"),
                        "personas": {
                            _agent["key"].upper(): {
                                "name": company_agents.localized(_agent, "name"),
                                "role": company_agents.localized(_agent, "role_desc"),
                            }
                            for _agent in company_agents.load_agents()
                        },
                    }

                    html_file_path = os.path.join(BASE_DIR, "company_arcade.html")
                    if os.path.exists(html_file_path):
                        with open(html_file_path, "r", encoding="utf-8") as hf:
                            html_content = hf.read()
                        
                        inject_script = f"""
                        <script>
                            window.PROJECT_TASKS_DATA = {raw_tasks_json};
                            window.PROJECT_GOAL = {json.dumps(clean_goal, ensure_ascii=False)};
                            window.ARCADE_I18N = {json.dumps(arcade_i18n, ensure_ascii=False)};
                        </script>
                        """
                        
                        # Convert HTML string to base64 Data URI and render via st.iframe
                        full_html = inject_script + html_content
                        b64_html = base64.b64encode(full_html.encode('utf-8')).decode('utf-8')
                        data_uri = f"data:text/html;charset=utf-8;base64,{b64_html}"
                        
                        # Apply st.iframe
                        st.iframe(data_uri, height=580)
                    else:
                        st.error(t("arcade_file_required"))

                # Run arcade auto-refresh fragment
                render_arcade_dashboard(selected_proj_path)

# --------------------------------------------------------------------------------------
# 3. Company agent management (dynamic add/edit/delete)
# --------------------------------------------------------------------------------------
elif active == "company_agents":
    st.markdown(f'<div class="ernie-page-title">{t("company_agents_title")}</div>', unsafe_allow_html=True)
    st.markdown(f'<div class="ernie-page-sub">{t("company_agents_sub")}</div>', unsafe_allow_html=True)

    agents = company_agents.load_agents()
    existing_keys = {a["key"] for a in agents}

    with st.expander(t("agent_add_title"), expanded=False):
        with st.form("company_agent_add_form", clear_on_submit=True):
            add_key = st.text_input(t("agent_field_key"), placeholder="e.g. engineer")
            add_col1, add_col2 = st.columns(2)
            with add_col1:
                add_name = st.text_input(t("agent_field_name"), value="")
                add_avatar = st.text_input(t("agent_field_avatar"), value="🤖")
                add_role_desc = st.text_input(t("agent_field_role_desc"), value="")
            with add_col2:
                add_name_en = st.text_input(t("agent_field_name_en"), value="")
                add_dept = st.text_input(t("agent_field_dept"), value="")
                add_dept_en = st.text_input(t("agent_field_dept_en"), value="")
            add_caps = st.text_input(t("agent_field_capabilities"), value="", placeholder="research, analysis")
            add_enabled = st.checkbox(t("agent_field_enabled"), value=True)
            add_prompt = st.text_area(t("agent_field_prompt"), height=180)
            add_submitted = st.form_submit_button(t("agent_add_btn"), type="primary", use_container_width=True)

        if add_submitted:
            norm_key = company_agents.normalize_key(add_key)
            if not norm_key:
                st.error(t("agent_add_key_required"))
            elif norm_key in existing_keys:
                st.error(t("agent_add_key_exists", norm_key))
            else:
                base_name = add_name.strip() or norm_key.upper()
                base_dept = add_dept.strip()
                base_role = add_role_desc.strip()
                agents.append({
                    "key": norm_key,
                    "name": base_name,
                    "name_en": add_name_en.strip() or base_name,
                    "avatar": add_avatar.strip() or "🤖",
                    "dept": base_dept,
                    "dept_en": add_dept_en.strip() or base_dept,
                    "role_desc": base_role,
                    "role_desc_en": add_role_desc.strip() or base_role,
                    "is_ceo": False,
                    "enabled": add_enabled,
                    "capabilities": company_agents.normalize_capabilities(add_caps),
                    "prompt": add_prompt.strip() or f"You are a professional {norm_key.upper()}.",
                })
                company_agents.save_agents(agents)
                st.success(t("agent_added", norm_key.upper()))
                st.rerun()

    st.markdown("---")
    st.markdown(t("agent_current_roster", len(agents)))

    for idx, agent in enumerate(agents):
        key = agent["key"]
        is_ceo = bool(agent.get("is_ceo"))
        status_icon = "🟢" if agent.get("enabled", True) else "⚪"
        header = f"{status_icon} {agent.get('avatar', '🤖')} {company_agents.localized(agent, 'name')} · {key.upper()}"
        if is_ceo:
            header += f"  ·  {t('agent_ceo_badge')}"

        with st.expander(header):
            _caps_display = ", ".join(agent.get("capabilities", [])) or t("none")
            st.caption(t("agent_capabilities_label", _caps_display))
            with st.form(f"company_agent_edit_{key}"):
                st.text_input(t("agent_field_key"), value=key, disabled=True)
                e_col1, e_col2 = st.columns(2)
                with e_col1:
                    e_name = st.text_input(t("agent_field_name"), value=agent.get("name", ""))
                    e_avatar = st.text_input(t("agent_field_avatar"), value=agent.get("avatar", "🤖"))
                    e_dept = st.text_input(t("agent_field_dept"), value=agent.get("dept", ""))
                    e_role_desc = st.text_input(t("agent_field_role_desc"), value=agent.get("role_desc", ""))
                with e_col2:
                    e_name_en = st.text_input(t("agent_field_name_en"), value=agent.get("name_en", ""))
                    e_dept_en = st.text_input(t("agent_field_dept_en"), value=agent.get("dept_en", ""))
                    e_role_desc_en = st.text_input(t("agent_field_role_desc_en"), value=agent.get("role_desc_en", ""))
                    e_enabled = st.checkbox(t("agent_field_enabled"), value=agent.get("enabled", True))
                e_caps = st.text_input(t("agent_field_capabilities"), value=", ".join(agent.get("capabilities", [])))
                e_prompt = st.text_area(t("agent_field_prompt"), value=agent.get("prompt", ""), height=260)
                save_clicked = st.form_submit_button(t("save"), type="primary", use_container_width=True)

            if save_clicked:
                base_name = e_name.strip() or key.upper()
                base_dept = e_dept.strip()
                base_role = e_role_desc.strip()
                agents[idx]["name"] = base_name
                agents[idx]["name_en"] = e_name_en.strip() or base_name
                agents[idx]["avatar"] = e_avatar.strip() or "🤖"
                agents[idx]["dept"] = base_dept
                agents[idx]["dept_en"] = e_dept_en.strip() or base_dept
                agents[idx]["role_desc"] = base_role
                agents[idx]["role_desc_en"] = e_role_desc_en.strip() or base_role
                agents[idx]["enabled"] = e_enabled
                agents[idx]["capabilities"] = company_agents.normalize_capabilities(e_caps)
                agents[idx]["prompt"] = e_prompt.strip() or f"You are a professional {key.upper()}."
                company_agents.save_agents(agents)
                st.success(t("company_agent_saved", key.upper()))
                st.rerun()

            if is_ceo:
                st.caption(t("agent_delete_ceo_blocked"))
            else:
                if st.button(t("agent_delete_btn"), key=f"company_agent_delete_{key}"):
                    remaining = [a for a in agents if a["key"] != key]
                    company_agents.save_agents(remaining)
                    st.success(t("agent_deleted", key.upper()))
                    st.rerun()

# --------------------------------------------------------------------------------------
# 4. Conversation session list
# --------------------------------------------------------------------------------------
elif active == "sessions":
    st.markdown(f'<div class="ernie-page-title">{t("sessions_title")}</div>', unsafe_allow_html=True)
    st.markdown(f'<div class="ernie-page-sub">{t("sessions_sub")}</div>', unsafe_allow_html=True)

    sessions = shared_env.SessionManager.list_sessions()
    if not sessions:
        st.markdown(f'<div class="ernie-empty">{t("no_sessions")}</div>', unsafe_allow_html=True)
    else:
        st.caption(t("total_sessions", len(sessions)))

        categorized_sessions = {}
        for s in sessions:
            sid = s["session_id"]
            parts = sid.split("_")
            category = parts[0] if len(parts) > 1 else "Uncategorized"
            
            if category not in categorized_sessions:
                categorized_sessions[category] = []
            categorized_sessions[category].append(s)

        categories = sorted(list(categorized_sessions.keys()))
        col_cat, col_sess = st.columns([1, 2])
        
        with col_cat:
            selected_category = st.selectbox(
                t("select_category"),
                categories,
                format_func=lambda c: f"📁 {c} ({len(categorized_sessions[c])})"
            )

        filtered_sessions = categorized_sessions[selected_category]

        with col_sess:
            selected_id = st.selectbox(
                t("select_session"),
                [s["session_id"] for s in filtered_sessions],
                index=0,
            )

        st.markdown("<div style='height:14px'></div>", unsafe_allow_html=True)

        meta_info = next((s for s in filtered_sessions if s["session_id"] == selected_id), None)
        session_detail = shared_env.SessionManager.load_session(selected_id) or {}

        if meta_info:
            meta_html = (
                f'<div class="ernie-env-block">'
                f'<div class="ernie-env-key">{t("session_id")}</div>'
                f'<div class="ernie-env-val">{meta_info["session_id"]}</div>'
                f'<div class="ernie-env-key">{t("session_updated")}</div>'
                f'<div class="ernie-env-val">{meta_info["updated_at"]}</div>'
                f'<div class="ernie-env-key">{t("session_model")}</div>'
                f'<div class="ernie-env-val">{meta_info["model"]}</div>'
                f'<div class="ernie-env-key">{t("session_calls")}</div>'
                f'<div class="ernie-env-val">{t("session_calls_value", meta_info["messages_count"], meta_info["tool_calls_count"])}</div>'
                f'<div class="ernie-env-key">{t("thinking_length")}</div>'
                f'<div class="ernie-env-val">{t("thinking_length_value", meta_info["thinking_chars"])}</div>'
                f'</div>'
            )
            st.markdown(meta_html, unsafe_allow_html=True)

            with st.expander(t("show_thinking"), expanded=False):
                thinking_content = session_detail.get("thinking")
                if thinking_content:
                    st.markdown(thinking_content)
                else:
                    st.caption(t("no_thinking"))

            with st.expander(t("show_tool_calls"), expanded=False):
                tool_calls = session_detail.get("tool_calls", [])
                if tool_calls:
                    for tc in tool_calls:
                        st.code(
                            json.dumps(
                                {k: v for k, v in tc.items() if k != "result"},
                                ensure_ascii=False,
                                indent=2,
                            ),
                            language="json",
                        )
                        st.caption(t("result_label") + str(tc.get("result", "") or t("none")))
                else:
                    st.caption(t("no_tool_calls"))

            st.markdown("---")
            st.markdown(t("conversation_content"))
            
            conversations = session_detail.get("conversations", [])
            for c in reversed(conversations):
                role = str(c.get("role", "")).lower()
                content = str(c.get("content", "") or "").strip()
                if not content:
                    continue
                
                is_user = role.startswith("user")
                avatar = "👤" if is_user else "🤖"
                with st.chat_message("user" if is_user else "assistant", avatar=avatar):
                    st.markdown(content)

# --------------------------------------------------------------------------------------
# 5. Agent settings
# --------------------------------------------------------------------------------------
elif active == "agent":
    st.markdown(f'<div class="ernie-page-title">{t("agent_title")}</div>', unsafe_allow_html=True)
    st.markdown(f'<div class="ernie-page-sub">{t("agent_sub")}</div>', unsafe_allow_html=True)

    names = list(DEFAULT_AGENT_CONFIGS.keys())
    sel = st.selectbox(t("agent_name"), names)
    cfg = get_agent_config(sel)

    server_names = sorted(
        set(
            [get_server_host(k) for k in DEFAULT_AGENT_CONFIGS if get_server_host(k) in ("mini", "studio", "local")]
            + ["mini", "studio", "local"]
        )
    )
    try:
        sidx = server_names.index(cfg.server_name)
    except ValueError:
        sidx = 0

    col_a, col_b = st.columns(2)
    with col_a:
        new_server = st.selectbox(t("agent_server"), server_names, index=sidx)
    with col_b:
        new_model = st.text_input(t("agent_model"), value=cfg.model)

    new_ctx = st.text_input(t("agent_ctx"), value="" if cfg.num_ctx is None else str(cfg.num_ctx))

    if st.button(t("agent_save"), type="primary"):
        norm = sel.strip().lower()
        key_server = f"AGENT_{norm.upper()}_SERVER"
        key_model = f"AGENT_{norm.upper()}_MODEL"
        key_ctx = f"AGENT_{norm.upper()}_NUM_CTX"

        update_env_var(key_server, new_server)
        update_env_var(key_model, new_model)
        os.environ[key_server] = new_server
        os.environ[key_model] = new_model

        if new_ctx.strip():
            update_env_var(key_ctx, new_ctx.strip())
            os.environ[key_ctx] = new_ctx.strip()
        else:
            if key_ctx in os.environ:
                del os.environ[key_ctx]

        load_dotenv(ENV_PATH, override=True)
        st.success(t("agent_saved", sel))
        st.rerun()

# --------------------------------------------------------------------------------------
# 6. .env settings
# --------------------------------------------------------------------------------------
elif active == "env":
    st.markdown(f'<div class="ernie-page-title">{t("env_title")}</div>', unsafe_allow_html=True)
    st.markdown(f'<div class="ernie-page-sub">{t("env_sub")}</div>', unsafe_allow_html=True)
    st.warning(t("env_warning"))

    load_dotenv(ENV_PATH, override=True)
    loaded = dotenv.dotenv_values(ENV_PATH)
    keys = [k for k in loaded if k]

    if not keys:
        st.warning(t("env_empty"))
    else:
        st.caption(t("env_total_keys", len(keys)))
        for k in keys:
            val = loaded.get(k, "")
            if len(val) > 4:
                masked = val[:4] + "..." + str(len(val)) + ("자" if i18n.is_korean() else " chars")
            elif val:
                masked = "······"
            else:
                masked = t("env_empty_value")

            with st.expander(f"{k}   ·   {masked}"):
                st.markdown(
                    f'<div class="ernie-env-block">'
                    f'<div class="ernie-env-key">{k}</div>'
                    f'<div class="ernie-env-val">{t("env_current_value", masked)}</div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
                col1, col2 = st.columns([4, 1])
                with col1:
                    new_val = st.text_input(t("env_new_value"), key=f"env_new_{k}", label_visibility="collapsed", placeholder=t("env_new_value_placeholder"))
                with col2:
                    if st.button(t("save"), key=f"env_btn_{k}", use_container_width=True):
                        if new_val:
                            update_env_var(k, new_val)
                            os.environ[k] = new_val
                            st.success(t("env_saved", k))
                            st.rerun()
                        else:
                            st.error(t("env_enter_value"))