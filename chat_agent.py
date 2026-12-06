"""
chat_agent.py
=============
Main Entry Point & Modular Facade for ChatAgent System
Modularized Architecture:
  - chat_tool_map.py          : Tool schema to function mappings (TOOL_MAP)
  - chat_agent_runners.py     : Core LLM orchestrator & ReAct/LOOPS execution engines
  - chat_tasks.py             : Scheduled & autonomous task processors (Notion, Daily, Code update)
  - chat_stock_tasks.py       : Autonomous stock analysis & trading heartbeat
  - chat_user_assistant.py    : Smart assistant & user log recording services
  - chat_telegram_handlers.py : Telegram command & media message handlers
  - chat_bot_service.py       : Bot lifecycle, background multiprocessing & polling runner
"""

import sys
import multiprocessing
import time

import i18n

from shared_env import *
from chat_agent_tools import *
from chat_tool_map import TOOL_MAP

from chat_agent_runners import (
    get_plan_from_llm,
    run_managed_agent,
    run_chat_agent,
    run_agent_scheduled,
    run_agent_autonomus_scheduled,
    run_agent_scheduled_studio,
    summary_worker
)

from chat_tasks import (
    process_schedule_task,
    process_schedule_review_task,
    process_code_update_task,
    process_daily_task,
    process_autonomus_task,
    autonomous_heartbeat,
    process_schedule,
    process_development_schedule
)

from chat_stock_tasks import (
    process_parallel_single_stock_task,
    analyze_single_stock_wrapper,
    extract_target_stocks,
    analyze_single_stock,
    autonomous_stock_heartbeat_dynamic
)

from chat_user_assistant import (
    handle_user_log,
    handle_user_assist,
    run_scheduled_user_assist,
    process_user_assistant
)

from chat_telegram_handlers import (
    send_telegram_message,
    handle_unified_message,
    error_handler,
    start,
    set_model,
    set_reasoning,
    set_heartbeat,
    set_business,
    set_business_goal,
    get_business_status,
    set_book_mode,
    process_development_manual,
    refresh_index_page,
    handle_opencode_command,
    handle_opencode_log_command,
    handle_create_video_command
)

from chat_bot_service import (
    answer_worker,
    post_init,
    post_stop,
    run_worker,
    run_telegram_system
)

from html_server import run_html_server

# =====================================================================
# Main System Entry Point
# =====================================================================
if __name__ == "__main__":
    tz_name= TIMEZONE
    os.environ["TZ"] = TIMEZONE

    # Synchronize the system C-level timezone in Unix/Linux (macOS, Docker) environments
    if hasattr(time, 'tzset'):
        time.tzset()
        
    print(f"🌍 [System] Timezone initialized to: {tz_name}")

    multiprocessing.freeze_support()

    get_llm_locks()
    
    # 1. Run the Telegram integration system as a background process
    telegram_process = multiprocessing.Process(
        target=run_telegram_system, 
        args=(input_queue, shared_business_mode),
        daemon=False
    )
    telegram_process.start()
    print(i18n.localize("🤖 [System] 텔레그램 통합 프로세스가 가동되었습니다.", "🤖 [System] Telegram integration process has started."))

    # 2. Add a process to serve static HTML from OUTPUT_BASE_DIR (default port: 8000)
    html_server_port = int(os.getenv("HTML_SERVER_PORT", 8000))
    html_server_process = multiprocessing.Process(
        target=run_html_server,
        args=(OUTPUT_BASE_DIR, html_server_port),
        daemon=True  # Set as daemon so it exits together with the parent process
    )
    html_server_process.start()

    # 2.5 (extra) HTTP API server for Mac app control (default port: 8790)
    try:
        from agent_http_api import start_agent_http_api
        start_agent_http_api()
        print(i18n.localize("🌐 [Agent API] 맥 앱 제어 API가 가동되었습니다.", "🌐 [Agent API] Mac app control API has started."))
    except Exception as e:
        print(i18n.localize(f"⚠️ [Agent API] 시작 실패: {e}", f"⚠️ [Agent API] Failed to start: {e}"))

    # 3. The main parent process renders the Streamlit Web UI
    print(i18n.localize("🌐 [System] 스트림릿 자비스 웹 엔진 서버를 연동합니다.", "🌐 [System] Connecting the Streamlit Jarvis web engine server."))
    import streamlit.web.cli as stcli
    
    sys.argv = ["streamlit", "run", "web_ui.py", "--server.headless=true"]
    sys.exit(stcli.main())

    
