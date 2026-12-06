"""
i18n.py
=======
Central internationalization (i18n) module.

The active language is controlled by the ``language`` environment variable:
  - ``kor`` (default): Korean
  - ``eng``: English

The value is read dynamically on every call, so changing it at runtime
(e.g. from the web UI) takes effect immediately without a restart.

Responsibilities
----------------
1. Normalize / expose the active language.
2. Provide a small translation catalog for user-facing UI strings (``t``).
3. Provide inline localization helper (``localize``).
4. Provide directives that are injected into ENGLISH prompts so the model
   knows which language to answer in.
"""

import os

DEFAULT_LANGUAGE = "kor"

_KOREAN_ALIASES = {"kor", "ko", "kr", "korean", "ko-kr", "ko_kr"}
_ENGLISH_ALIASES = {"eng", "en", "english", "en-us", "en_us", "en-gb", "en_gb"}


def normalize_language(value) -> str:
    """Normalize arbitrary language input to ``kor`` or ``eng``."""
    if value is None:
        return DEFAULT_LANGUAGE
    v = str(value).strip().lower()
    if v in _ENGLISH_ALIASES:
        return "eng"
    if v in _KOREAN_ALIASES:
        return "kor"
    return DEFAULT_LANGUAGE


def get_language() -> str:
    """Return the active language code (``kor`` or ``eng``)."""
    raw = os.getenv("LANGUAGE") or os.getenv("language") or DEFAULT_LANGUAGE
    return normalize_language(raw)


def set_language(value) -> str:
    """Set the active language in the current process environment."""
    lang = normalize_language(value)
    os.environ["LANGUAGE"] = lang
    os.environ["language"] = lang
    return lang


def is_korean() -> bool:
    return get_language() == "kor"


def is_english() -> bool:
    return get_language() == "eng"


def output_language_name() -> str:
    """Human readable name of the output language (US spelling)."""
    return "Korean" if is_korean() else "English"


def output_language_directive() -> str:
    """A directive to embed into ENGLISH prompts so outputs follow the env language."""
    if is_korean():
        return "Respond ONLY in Korean (한국어) for all user-facing output."
    return "Respond ONLY in English for all user-facing output."


def localize(korean: str, english: str) -> str:
    """Return the Korean string when active language is Korean, else English."""
    return korean if is_korean() else english


# ---------------------------------------------------------------------------
# UI / message catalog
# ---------------------------------------------------------------------------
_MESSAGES = {
    "kor": {
        # Sidebar / navigation
        "brand_sub": "개인 에이전트 콘솔",
        "menu": "메뉴",
        "nav_chat": "대화 설정",
        "nav_company": "Company 모드 현황",
        "nav_sessions": "대화 세션",
        "nav_agent": "Agent 설정",
        "nav_env": ".env 설정",
        "agent_card_label": "CHAT 에이전트",
        "label_server": "서버",
        "label_model": "모델",
        "language": "언어",
        "language_kor": "한국어",
        "language_eng": "English",
        # Chat
        "chat_empty": "첫 메시지를 입력해 대화를 시작해 보세요.",
        "chat_title": "대화",
        "chat_sub": "사이드바의 메뉴로 이동하거나 메시지를 입력하세요.",
        "chat_input_placeholder": "메시지를 입력하세요…",
        "error_occurred": "에러가 발생했습니다: {0}",
        # New project modal
        "new_project_title": "🚀 신규 프로젝트 수행",
        "new_project_desc": "새롭게 수행할 프로젝트의 비즈니스 목표(Goal)를 입력해 주세요.",
        "new_project_goal_label": "비즈니스 Goal 입력",
        "new_project_goal_placeholder": "예: 2026년 하반기 B2B AI 챗봇 서비스 시장 조사 및 사업화 전략 수립",
        "new_project_run": "🚀 프로젝트 실행",
        "new_project_goal_required": "⚠️ 비즈니스 Goal을 입력해 주세요.",
        "new_project_started": "🎉 신규 프로젝트({0})가 성공적으로 시작되었습니다!",
        "cancel": "취소",
        "status_new_project": "🚀 [Web UI] 신규 프로젝트 실행: {0}",
        # Company dashboard
        "company_title": "Company 모드 파이프라인 현황",
        "company_sub": "프로젝트 진행 상황과 역할별 담당자(Agent)의 실시간 업무 산출물 및 파이프라인 맵을 모니터링합니다.",
        "no_project_history": "실행된 프로젝트 기록이 없습니다.",
        "no_saved_projects": "저장된 프로젝트가 없습니다.",
        "select_project": "프로젝트 선택",
        "refresh": "🔄 새로고침",
        "project_stop": "⏸️ 프로젝트 중단",
        "project_resume": "▶️ 프로젝트 재개",
        "project_stopped": "⏸️ **[{0}]** 프로젝트 중단 명령을 전달했습니다!",
        "goal_read_error": "Goal 파일을 읽는 중 오류가 발생했습니다: {0}",
        "goal_not_found": "해당 프로젝트의 Goal 정보를 찾을 수 없습니다.",
        "project_resumed": "🚀 **[{0}]** 프로젝트 재개 명령을 전달했습니다!",
        "status_project_stop": "⏸️ [Web UI] 프로젝트 중단 요청: {0}",
        "status_project_resume": "🚀 [Web UI] 프로젝트 재개 요청: {0}",
        "new_project_run_btn": "🚀 신규 프로젝트 수행",
        "tab_kanban": "📊 칸반 & 리포트 대시보드",
        "tab_arcade": "🎮 아케이드 파이프라인 맵",
        "project_goal": "🎯 Project Goal",
        "final_report": "🏆 프로젝트 최종 통합 리포트 (final_report.md)",
        "report_read_error": "리포트 읽기 오류: {0}",
        "metric_progress": "전체 진행률",
        "metric_done": "✅ 완료 업무",
        "metric_in_progress": "🔥 진행 중",
        "metric_todo": "⏳ 대기 중",
        "unit_count": "{0} 건",
        "kanban_todo": "⏳ 대기 중",
        "kanban_in_progress": "🔥 진행 중",
        "kanban_done": "✅ 완료",
        "no_tasks": "업무가 없습니다.",
        "badge_todo": "⏳ 대기",
        "badge_in_progress": "⚡ 작업중",
        "badge_done": "✅ 완료",
        "output_file_undecided": "산출물 미정",
        "artifact_list": "**📄 작업 산출물 목록 (Artifacts)**",
        "file_read_error": "파일을 읽을 수 없습니다: {0}",
        "project_goal_not_found": "프로젝트 목표를 찾을 수 없습니다.",
        "arcade_file_required": "`company_arcade.html` 파일이 필요합니다.",
        "role_researcher": "김조사 연구원",
        "role_architect": "박설계 아키텍트",
        "role_designer": "이디자인 디자이너",
        "role_marketer": "최마케 마케터",
        "role_pm": "정총괄 PM",
        "role_synthesizer": "한조합 분석가",
        "role_ceo": "강대표 CEO",
        "dept_research": "리서치팀",
        "dept_system": "시스템팀",
        "dept_uxui": "UX/UI팀",
        "dept_planning": "기획팀",
        "dept_pm": "프로젝트관리팀",
        "dept_data": "데이터팀",
        "dept_exec": "경영진",
        "dept_ops": "운영팀",
        "role_member": "{0} 담당자",
        # Arcade dashboard
        "arcade_goal_preparing": "프로젝트를 준비 중입니다...",
        "arcade_progress": "진행률:",
        "arcade_done": "완료:",
        "arcade_click_hint": "캐릭터 클릭 시 최신 내역",
        "arcade_tab_task": "업무 상세",
        "arcade_tab_pipeline": "파이프라인",
        "arcade_select_member": "담당자 선택",
        "arcade_select_member_hint": "맵에서 캐릭터를 클릭하여 최신 업무 확인",
        "arcade_flow_sender": "📤 지시자 (Sender)",
        "arcade_flow_assignee": "⚙️ 수행 담당자",
        "arcade_task_title": "업무명: -",
        "arcade_no_active_task": "현재 등록되었거나 진행 중인 업무가 없습니다.",
        "arcade_output_file": "생성 산출물:",
        "arcade_waiting_project": "신규 프로젝트 대기 중",
        "arcade_default_task_title": "업무 {0}",
        "arcade_no_task_desc": "상세 업무 설명 없음",
        "arcade_latest_step": "STEP {0} (최신 수행)",
        "arcade_no_task_history": "업무 기록 없음",
        "arcade_no_task_assigned": "현재 할당되었거나 수행 완료된 업무가 없습니다.",
        "arcade_no_pipeline": "등록된 업무 파이프라인이 없습니다.",
        "arcade_member_role": "담당자",
        "arcade_role_ceo": "경영진 승인",
        "arcade_role_pm": "프로젝트 총괄",
        "arcade_role_researcher": "리서치 분석",
        "arcade_role_architect": "시스템 설계",
        "arcade_role_designer": "UX/UI 디자인",
        "arcade_role_marketer": "마케팅/기획",
        "arcade_role_synthesizer": "데이터 종합",
        # Sessions
        "sessions_title": "대화 세션",
        "sessions_sub": "저장된 대화, 사고(Thinking), 도구 호출 기록입니다.",
        "no_sessions": "저장된 세션이 없습니다.",
        "total_sessions": "총 {0}개의 세션",
        "select_category": "카테고리 선택",
        "select_session": "세션 선택",
        "session_id": "세션 ID",
        "session_updated": "조회 시각",
        "session_model": "모델",
        "session_calls": "대화 / 도구 호출",
        "session_calls_value": "{0} 건 / {1}건",
        "thinking_length": "Thinking 길이",
        "thinking_length_value": "{0}자",
        "show_thinking": "💭 사고(Thinking) 표시",
        "show_tool_calls": "🔧 도구 호출 (Tool Calls) 표시",
        "no_thinking": "저장된 사고 기록 없음",
        "result_label": "결과: ",
        "none": "(없음)",
        "no_tool_calls": "호출된 tool_calls 없음",
        "conversation_content": "## 💬 대화 내용",
        # Agent settings
        "agent_title": "Agent 설정",
        "agent_sub": "에이전트별로 사용할 서버와 모델을 변경합니다. 저장 후 적용됩니다.",
        "agent_name": "에이전트 이름",
        "agent_server": "서버 (server_name)",
        "agent_model": "모델 (model)",
        "agent_ctx": "num_ctx (선택, 미지정 시 빈칸)",
        "agent_save": "Agent 설정 저장",
        "agent_saved": "'{0}' 설정을 저장했습니다. 다음 대화부터 적용됩니다.",
        # Company agents (dynamic roster)
        "nav_company_agents": "Company 에이전트 관리",
        "company_agents_title": "Company 에이전트 관리",
        "company_agents_sub": "Company 모드에서 사용할 역할(에이전트)을 동적으로 추가/수정/삭제합니다. 저장된 정의는 다음 프로젝트 실행 시 반영됩니다.",
        "agent_add_title": "➕ 새 에이전트 추가",
        "agent_field_key": "역할 키 (영문 소문자/숫자/밑줄)",
        "agent_field_name": "이름 (기본)",
        "agent_field_name_en": "이름 (영문)",
        "agent_field_avatar": "아바타 (이모지)",
        "agent_field_dept": "부서 (기본)",
        "agent_field_dept_en": "부서 (영문)",
        "agent_field_role_desc": "역할 설명 (기본)",
        "agent_field_role_desc_en": "역할 설명 (영문)",
        "agent_field_enabled": "활성화 (company_mode에서 사용)",
        "agent_field_capabilities": "역량 태그 (쉼표로 구분, 업무 재분배 기준)",
        "agent_capabilities_label": "🧩 역량: {0}",
        "agent_field_prompt": "에이전트 정의 (시스템 프롬프트)",
        "agent_add_btn": "에이전트 추가",
        "agent_added": "'{0}' 에이전트를 추가했습니다.",
        "agent_add_key_required": "역할 키를 입력하세요.",
        "agent_add_key_exists": "'{0}' 역할 키가 이미 존재합니다.",
        "agent_current_roster": "**현재 에이전트 ({0}개)**",
        "agent_ceo_badge": "CEO(총괄)",
        "company_agent_saved": "'{0}' 에이전트 정의를 저장했습니다. 다음 프로젝트 실행 시 반영됩니다.",
        "agent_delete_btn": "🗑️ 삭제",
        "agent_deleted": "'{0}' 에이전트를 삭제했습니다.",
        "agent_delete_ceo_blocked": "CEO 에이전트는 삭제할 수 없습니다.",
        # .env settings
        "env_title": ".env 설정",
        "env_sub": "프로젝트의 .env 값을 조회하고 변경합니다. 보안상 현재 값은 일부만 표시됩니다.",
        "env_warning": "⚠️ .env 키는 보안 토큰 / 비밀번호를 포함합니다. 외부에 공유하지 마세요.",
        "env_empty": ".env 파일이 비어 있습니다.",
        "env_total_keys": "총 {0}개 키를 확인했습니다.",
        "env_empty_value": "(비어 있음)",
        "env_current_value": "현재 값: {0}",
        "env_new_value": "새 값",
        "env_new_value_placeholder": "새 값을 입력하세요",
        "save": "저장",
        "env_saved": "'{0}' 값을 저장했습니다.",
        "env_enter_value": "새 값을 입력해 주세요.",
        "language_saved": "언어를 '{0}'(으)로 저장했습니다.",
    },
    "eng": {
        # Sidebar / navigation
        "brand_sub": "Personal Agent Console",
        "menu": "Menu",
        "nav_chat": "Chat",
        "nav_company": "Company Mode Status",
        "nav_sessions": "Chat Sessions",
        "nav_agent": "Agent Settings",
        "nav_env": ".env Settings",
        "agent_card_label": "CHAT AGENT",
        "label_server": "Server",
        "label_model": "Model",
        "language": "Language",
        "language_kor": "한국어",
        "language_eng": "English",
        # Chat
        "chat_empty": "Type your first message to start a conversation.",
        "chat_title": "Chat",
        "chat_sub": "Use the sidebar menu or type a message below.",
        "chat_input_placeholder": "Type a message…",
        "error_occurred": "An error occurred: {0}",
        # New project modal
        "new_project_title": "🚀 Start New Project",
        "new_project_desc": "Enter the business goal for the new project.",
        "new_project_goal_label": "Business Goal",
        "new_project_goal_placeholder": "e.g. Market research and go-to-market strategy for B2B AI chatbot services in H2 2026",
        "new_project_run": "🚀 Run Project",
        "new_project_goal_required": "⚠️ Please enter a business goal.",
        "new_project_started": "🎉 New project ({0}) has been started successfully!",
        "cancel": "Cancel",
        "status_new_project": "🚀 [Web UI] New project started: {0}",
        # Company dashboard
        "company_title": "Company Mode Pipeline Status",
        "company_sub": "Monitor project progress, real-time deliverables of each role (Agent), and the pipeline map.",
        "no_project_history": "No project history found.",
        "no_saved_projects": "No saved projects.",
        "select_project": "Select project",
        "refresh": "🔄 Refresh",
        "project_stop": "⏸️ Stop Project",
        "project_resume": "▶️ Resume Project",
        "project_stopped": "⏸️ Stop command sent for **[{}]**!".format("{0}"),
        "goal_read_error": "Error reading the goal file: {0}",
        "goal_not_found": "Could not find the goal information for this project.",
        "project_resumed": "🚀 Resume command sent for **[{}]**!".format("{0}"),
        "status_project_stop": "⏸️ [Web UI] Project stop requested: {0}",
        "status_project_resume": "🚀 [Web UI] Project resume requested: {0}",
        "new_project_run_btn": "🚀 Start New Project",
        "tab_kanban": "📊 Kanban & Report Dashboard",
        "tab_arcade": "🎮 Arcade Pipeline Map",
        "project_goal": "🎯 Project Goal",
        "final_report": "🏆 Final Integrated Report (final_report.md)",
        "report_read_error": "Error reading report: {0}",
        "metric_progress": "Overall Progress",
        "metric_done": "✅ Completed",
        "metric_in_progress": "🔥 In Progress",
        "metric_todo": "⏳ Pending",
        "unit_count": "{0}",
        "kanban_todo": "⏳ Pending",
        "kanban_in_progress": "🔥 In Progress",
        "kanban_done": "✅ Done",
        "no_tasks": "No tasks.",
        "badge_todo": "⏳ Pending",
        "badge_in_progress": "⚡ Working",
        "badge_done": "✅ Done",
        "output_file_undecided": "Output not decided",
        "artifact_list": "**📄 Work Artifacts**",
        "file_read_error": "Cannot read file: {0}",
        "project_goal_not_found": "Project goal not found.",
        "arcade_file_required": "`company_arcade.html` file is required.",
        "role_researcher": "Researcher Kim",
        "role_architect": "Architect Park",
        "role_designer": "Designer Lee",
        "role_marketer": "Marketer Choi",
        "role_pm": "PM Jung",
        "role_synthesizer": "Analyst Han",
        "role_ceo": "CEO Kang",
        "dept_research": "Research Team",
        "dept_system": "System Team",
        "dept_uxui": "UX/UI Team",
        "dept_planning": "Planning Team",
        "dept_pm": "Project Management",
        "dept_data": "Data Team",
        "dept_exec": "Executive",
        "dept_ops": "Operations",
        "role_member": "{0} Member",
        # Arcade dashboard
        "arcade_goal_preparing": "Preparing project...",
        "arcade_progress": "Progress:",
        "arcade_done": "Done:",
        "arcade_click_hint": "Click a character for the latest details",
        "arcade_tab_task": "Task Details",
        "arcade_tab_pipeline": "Pipeline",
        "arcade_select_member": "Select a member",
        "arcade_select_member_hint": "Click a character on the map to view the latest task",
        "arcade_flow_sender": "📤 Sender",
        "arcade_flow_assignee": "⚙️ Assignee",
        "arcade_task_title": "Task: -",
        "arcade_no_active_task": "There are no registered or in-progress tasks.",
        "arcade_output_file": "Output:",
        "arcade_waiting_project": "Waiting for a new project",
        "arcade_default_task_title": "Task {0}",
        "arcade_no_task_desc": "No detailed task description",
        "arcade_latest_step": "STEP {0} (Latest)",
        "arcade_no_task_history": "No task history",
        "arcade_no_task_assigned": "There are no assigned or completed tasks.",
        "arcade_no_pipeline": "No task pipeline registered.",
        "arcade_member_role": "Member",
        "arcade_role_ceo": "Executive Approval",
        "arcade_role_pm": "Project Lead",
        "arcade_role_researcher": "Research Analysis",
        "arcade_role_architect": "System Design",
        "arcade_role_designer": "UX/UI Design",
        "arcade_role_marketer": "Marketing/Planning",
        "arcade_role_synthesizer": "Data Synthesis",
        # Sessions
        "sessions_title": "Chat Sessions",
        "sessions_sub": "Saved conversations, thinking, and tool call records.",
        "no_sessions": "No saved sessions.",
        "total_sessions": "{0} sessions in total",
        "select_category": "Select category",
        "select_session": "Select session",
        "session_id": "Session ID",
        "session_updated": "Updated at",
        "session_model": "Model",
        "session_calls": "Messages / Tool calls",
        "session_calls_value": "{0} / {1}",
        "thinking_length": "Thinking length",
        "thinking_length_value": "{0} chars",
        "show_thinking": "💭 Show Thinking",
        "show_tool_calls": "🔧 Show Tool Calls",
        "no_thinking": "No saved thinking records",
        "result_label": "Result: ",
        "none": "(none)",
        "no_tool_calls": "No tool_calls",
        "conversation_content": "## 💬 Conversation",
        # Agent settings
        "agent_title": "Agent Settings",
        "agent_sub": "Change the server and model used by each agent. Changes apply after saving.",
        "agent_name": "Agent name",
        "agent_server": "Server (server_name)",
        "agent_model": "Model (model)",
        "agent_ctx": "num_ctx (optional, leave blank if unset)",
        "agent_save": "Save Agent Settings",
        "agent_saved": "Saved settings for '{0}'. It will apply from the next conversation.",
        # Company agents (dynamic roster)
        "nav_company_agents": "Company Agents",
        "company_agents_title": "Company Agent Management",
        "company_agents_sub": "Dynamically add, edit, or delete the roles (agents) used in Company mode. Saved definitions apply on the next project run.",
        "agent_add_title": "➕ Add New Agent",
        "agent_field_key": "Role key (lowercase letters/digits/underscore)",
        "agent_field_name": "Display name (default)",
        "agent_field_name_en": "Display name (English)",
        "agent_field_avatar": "Avatar (emoji)",
        "agent_field_dept": "Department (default)",
        "agent_field_dept_en": "Department (English)",
        "agent_field_role_desc": "Role description (default)",
        "agent_field_role_desc_en": "Role description (English)",
        "agent_field_enabled": "Enabled (use in company_mode)",
        "agent_field_capabilities": "Capability tags (comma-separated, used for task rebalancing)",
        "agent_capabilities_label": "🧩 Capabilities: {0}",
        "agent_field_prompt": "Agent definition (system prompt)",
        "agent_add_btn": "Add Agent",
        "agent_added": "Added agent '{0}'.",
        "agent_add_key_required": "Please enter a role key.",
        "agent_add_key_exists": "Role key '{0}' already exists.",
        "agent_current_roster": "**Current Agents ({0})**",
        "agent_ceo_badge": "CEO (Lead)",
        "company_agent_saved": "Saved definition for agent '{0}'. It will apply on the next project run.",
        "agent_delete_btn": "🗑️ Delete",
        "agent_deleted": "Deleted agent '{0}'.",
        "agent_delete_ceo_blocked": "The CEO agent cannot be deleted.",
        # .env settings
        "env_title": ".env Settings",
        "env_sub": "View and modify the project's .env values. For security, current values are partially masked.",
        "env_warning": "⚠️ .env keys contain security tokens / passwords. Do not share them externally.",
        "env_empty": ".env file is empty.",
        "env_total_keys": "Found {0} keys.",
        "env_empty_value": "(empty)",
        "env_current_value": "Current value: {0}",
        "env_new_value": "New value",
        "env_new_value_placeholder": "Enter a new value",
        "save": "Save",
        "env_saved": "Saved the value for '{0}'.",
        "env_enter_value": "Please enter a new value.",
        "language_saved": "Language saved as '{0}'.",
    },
}

# Backwards/forward compatible key aliases.
_KEY_ALIASES = {
    "nav_company": "nav_company",
}


def t(key: str, *args, **kwargs) -> str:
    """Translate a UI message key into the active language.

    Supports both positional (``{0}``) and named (``{name}``) formatting.
    Falls back to English, then to the raw key.
    """
    lang = get_language()
    table = _MESSAGES.get(lang, _MESSAGES["eng"])
    text = table.get(key)
    if text is None:
        text = _MESSAGES["eng"].get(key, key)
    if args or kwargs:
        try:
            return text.format(*args, **kwargs)
        except Exception:
            return text
    return text
