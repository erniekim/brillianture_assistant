"""
chat_bot_service.py
===================
Telegram Application Lifecycle and Worker Orchestration
Manages bot initialization, shutdown, multiprocessing queues/processes, background scheduler, and polling runner.
"""

import os
import json
import asyncio
import multiprocessing
from datetime import datetime
from watchdog.observers import Observer
from telegram import BotCommand
from telegram.error import NetworkError, TimedOut
from telegram.ext import (
    ApplicationBuilder,
    ContextTypes,
    MessageHandler,
    filters,
    CommandHandler,
    Application
)

import shared_env
from shared_env import *
from chat_agent_tools import *
from chat_tool_map import TOOL_MAP
from chrome_background import CHROME_BACKGROUND_TOOL, chrome_runner, start_chrome_task
import loops_agent
from db import get_connection
from advanced_html_wiki import AdvancedLLMOrchestrator
from company_manager import start_company_worker
from opencode_service import OpencodeCliService
import i18n

from chat_tasks import (
    process_schedule_task,
    process_schedule_review_task,
    process_code_update_task,
    process_daily_task,
    autonomous_heartbeat,
    process_schedule,
    process_development_schedule
)
from chat_stock_tasks import autonomous_stock_heartbeat_dynamic
from chat_user_assistant import run_scheduled_user_assist, handle_user_log, handle_user_assist
from agent_improvement_loop import (
    run_nightly_improvement_loop,
    run_weekly_playbook_maintenance,
)
from chat_telegram_handlers import (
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
    handle_create_video_command,
    handle_create_image_command
)


async def answer_worker(application: Application, output_queue):
    """Loop that monitors output_queue and sends replies to Telegram"""
    print(i18n.localize("📡 Answer Worker: 결과 모니터링 시작...", "📡 Answer Worker: Starting result monitoring..."))
    try:
        while True:
            try:
                res = await asyncio.to_thread(output_queue.get)
                if res is None:
                    break

                status = res.get("status")
                content = res.get("data", i18n.localize("내용이 없습니다.", "No content."))
                target_user = ALLOWED_USERS[0]

                processed_answer = format_to_telegram_html(content)

                if status == "success":
                    await application.bot.send_message(
                        chat_id=target_user,
                        text=i18n.localize(f"🏢 <b>**에이전트 컴퍼니 보고서**</b>\n\n{processed_answer}", f"🏢 <b>**Agent Company Report**</b>\n\n{processed_answer}"),
                        parse_mode="HTML"
                    )
                else:
                    await application.bot.send_message(
                        chat_id=target_user,
                        text=i18n.localize(f"⚠️ <b>**컴퍼니 오류 알림**</b>\n\n{processed_answer}", f"⚠️ <b>**Company Error Alert**</b>\n\n{processed_answer}"),
                        parse_mode="HTML"
                    )

            except Exception as e:
                print(f"⚠️ Answer Worker Error: {e}")
                await asyncio.sleep(1)
    except (asyncio.CancelledError, KeyboardInterrupt):
        print(i18n.localize("📡 Answer Worker: 중단 신호에 의해 안전하게 종료됩니다.", "📡 Answer Worker: Shutting down safely due to a stop signal."))
    finally:
        print(i18n.localize("📡 Answer Worker: 리소스 정리를 완료했습니다.", "📡 Answer Worker: Resource cleanup complete."))


async def _set_bot_commands_with_retry(application: Application, commands) -> None:
    """Register the bot menu without killing startup on a transient network blip."""
    delay = 2.0
    attempts = 5
    for attempt in range(1, attempts + 1):
        try:
            await application.bot.set_my_commands(commands)
            return
        except (NetworkError, TimedOut) as e:
            if attempt >= attempts:
                print(
                    i18n.localize(
                        f"⚠️ 텔레그램 명령어 등록 실패, 봇은 계속 시작합니다: {e}",
                        f"⚠️ Could not register bot commands; continuing startup: {e}",
                    )
                )
                return
            print(
                i18n.localize(
                    f"⚠️ 텔레그램 연결 실패, {delay:.0f}초 후 재시도 ({attempt}/{attempts}): {e}",
                    f"⚠️ Telegram connection failed; retrying in {delay:.0f}s ({attempt}/{attempts}): {e}",
                )
            )
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30.0)


async def post_init(application: Application):
    """Function that runs background tasks right after the bot starts"""
    shared_env.app = application

    print(i18n.localize("🚀 Wiki DB 동기화 시작 (백그라운드)...", "🚀 Starting Wiki DB synchronization (background)..."))
    asyncio.create_task(sql_wiki.sync_all_md_files(COMMON_WIKI_PATH))

    output_queue = application.bot_data['output_queue']
    asyncio.create_task(answer_worker(application, output_queue))
    print(i18n.localize("✅ Answer Worker가 백그라운드 태스크로 등록되었습니다.", "✅ Answer Worker registered as a background task."))

    # Define the command list to register in the bot menu
    commands = [
        BotCommand("start", i18n.localize("봇 시작하기", "Start the bot")),
        BotCommand("model", i18n.localize("모델 설정", "Configure model")),
        BotCommand("reasoning", i18n.localize("추론 옵션 설정", "Configure reasoning options")),
        BotCommand("code", i18n.localize("개발 매뉴얼 처리", "Process development manual")),
        BotCommand("heartbeat", i18n.localize("하트비트 상태 설정", "Set heartbeat status")),
        BotCommand("business", i18n.localize("비즈니스 설정", "Business settings")),
        BotCommand("business_goal", i18n.localize("비즈니스 목표 설정", "Set business goal")),
        BotCommand("business_status", i18n.localize("비즈니스 상태 조회", "Check business status")),
        BotCommand("refresh_index", i18n.localize("인덱스 페이지 새로고침", "Refresh index page")),
        BotCommand("book", i18n.localize("북 모드 설정", "Set book mode")),
        BotCommand("opencode", i18n.localize("오픈코드 실행", "Run opencode")),
        BotCommand("opencode_log", i18n.localize("오픈코드 로그 확인", "Check opencode logs")),
        BotCommand("create_video", i18n.localize("비디오 생성", "Create video")),
        BotCommand("create_image", i18n.localize("이미지 생성", "Create image")),
        BotCommand("user_log", i18n.localize("사용자 로그 조회", "Check user logs")),
        BotCommand("user_assist", i18n.localize("사용자 지원", "User assist")),
    ]
    # Register the command list with the Telegram server (retry on transient network errors)
    await _set_bot_commands_with_retry(application, commands)

    scheduler.add_job(
        run_scheduled_user_assist, 
        "cron", 
        hour="8",
        minute="0",
        args=[application]
    )

    scheduler.add_job(
        autonomous_heartbeat, 
        "cron", 
        hour=os.getenv("HEARTBEAT_CRON_HOURS", "10-18/2"),
        minute=os.getenv("HEARTBEAT_CRON_MINUTE", "0"),
        args=[]
    )
    
    scheduler.add_job(
        autonomous_stock_heartbeat_dynamic,
        "cron",
        day_of_week="mon-fri",
        hour="9-15",
        minute="15", 
        args=[],
    )

    scheduler.add_job(
        run_nightly_improvement_loop,
        "cron",
        hour=os.getenv("AGENT_IMPROVEMENT_CRON_HOUR", "3"),
        minute=os.getenv("AGENT_IMPROVEMENT_CRON_MINUTE", "30"),
        id="agent_improvement_loop",
        replace_existing=True,
    )

    scheduler.add_job(
        run_weekly_playbook_maintenance,
        "cron",
        day_of_week="sun",
        hour=os.getenv("AGENT_IMPROVEMENT_WEEKLY_HOUR", "4"),
        minute=os.getenv("AGENT_IMPROVEMENT_WEEKLY_MINUTE", "0"),
        id="agent_improvement_weekly",
        replace_existing=True,
    )

    # Recover schedules saved in the DB
    conn = None
    cursor = None
    try:
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM bot_schedules")
        saved_jobs = cursor.fetchall()

        for job in saved_jobs:
            task_fn = TASK_MAPPING.get(job['task_name'])
            if task_fn:
                scheduler.add_job(
                    task_fn,
                    "cron",
                    hour=job['cron_hour'],
                    minute=job['cron_minute'],
                    args=json.loads(job['args_json']),
                    id=job['job_id']
                )
        print(i18n.localize(f"📅 DB로부터 {len(saved_jobs)}개의 스케줄을 복구했습니다.", f"📅 Recovered {len(saved_jobs)} schedules from the DB."))
    except Exception as e:
        print(i18n.localize(f"❌ 스케줄 복구 중 오류 발생: {e}", f"❌ Error while recovering schedules: {e}"))
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()

    scheduler.start()

    await mcp_manager.load_and_connect()
    print(i18n.localize(f"🚀 총 {len(mcp_manager.dynamic_tools)}개의 MCP 도구가 로드되었습니다.", f"🚀 Loaded {len(mcp_manager.dynamic_tools)} MCP tools in total."))

    shared_env.TOOLS = shared_env.TOOLS + mcp_manager.dynamic_tools + [CHROME_BACKGROUND_TOOL]
    mcp_manager.register_tool_map(TOOL_MAP)
    mcp_manager.register_tool_map(loops_agent.TOOL_MAP)
    TOOL_MAP["start_chrome_task"] = start_chrome_task
    loops_agent.TOOL_MAP["start_chrome_task"] = start_chrome_task
    print(i18n.localize(f"🚀 총 {len(shared_env.TOOLS)}개의 도구가 사용가능합니다", f"🚀 {len(shared_env.TOOLS)} tools are available in total."))

    current_loop = asyncio.get_running_loop()
    locks = get_llm_locks()

    handler = AdvancedLLMOrchestrator(current_loop, locks)
    application.bot_data['wiki_handler'] = handler

    observer = Observer()
    application.bot_data['wiki_observer'] = observer
    observer.schedule(handler, ADVANCED_WIKI_ROOT_DIR, recursive=True)
    print(i18n.localize(f"🚀 Ollama 기반 통합 서비스 시작 (감시 중: {ADVANCED_WIKI_ROOT_DIR})", f"🚀 Starting Ollama-based integrated service (watching: {ADVANCED_WIKI_ROOT_DIR})"))
    observer.start()

    # WhatsApp live-call voice bridge: routes transcribed utterances into
    # handle_unified_message on this same event loop (shares locks/tools/MCP).
    try:
        from voice_api import start_voice_api
        application.bot_data['voice_api_server'] = await start_voice_api()
    except Exception as e:
        print(i18n.localize(f"⚠️ Voice API 시작 실패: {e}", f"⚠️ Failed to start Voice API: {e}"))


async def post_stop(application: Application):
    """Cleanup function called when the bot stops"""
    await asyncio.to_thread(chrome_runner.shutdown)
    await mcp_manager.shutdown()
    try:
        await shared_env.close_shared_llm_clients()
    except Exception:
        pass
    try:
        from llm_agent_config import close_ollama_async_clients, close_ollama_clients

        await asyncio.to_thread(close_ollama_clients)
        await close_ollama_async_clients()
    except Exception:
        pass
    sql_wiki.close_all()
    observer = application.bot_data.get('wiki_observer')
    if observer:
        print("Stopping Wiki Observer...")
        observer.stop()
        observer.join()
        print("✅ Wiki Observer stopped.")


def run_worker(input_queue, output_queue, status_queue, input_book_queue, shared_business_mode, shared_business_mode_status, shared_heartbeat_status, shared_book_mode, shared_book_mode_status):
    """Entry point executed in the child process"""
    # Re-initialize LLM locks in the child process.
    # multiprocessing.Manager() uses shared memory/sockets under the hood,
    # so calling get_llm_locks() here gives us synchronized locks across processes
    # without needing to pickle/unpickle the manager object.
    import llm_agent_config
    llm_locks = llm_agent_config.get_llm_locks()
    
    try:
        asyncio.run(start_company_worker(
            input_queue, output_queue, status_queue, input_book_queue,
            shared_business_mode, shared_business_mode_status, shared_heartbeat_status,
            shared_book_mode, shared_book_mode_status, llm_locks
        ))
    except KeyboardInterrupt:
        pass
    finally:
        print(i18n.localize("🏢 Agent Process: 정상적으로 종료되었습니다.", "🏢 Agent Process: Exited normally."))


def run_telegram_system(input_queue, shared_business_mode):
    """
    Entry point function for the Telegram bot system.
    Starts the multiprocessing queues, company worker process, Application build, and polling.
    """
    locks = get_llm_locks()
    shared_env.llm_locks = locks
    
    # shared_business_mode = multiprocessing.Value('b', False)
    shared_business_mode_status = multiprocessing.Value('b', False)
    shared_heartbeat_status = multiprocessing.Value('b', True)
    shared_book_mode = multiprocessing.Value('b', False)
    shared_book_mode_status = multiprocessing.Value('b', False)
    
    # input_queue = multiprocessing.Queue()
    input_book_queue = multiprocessing.Queue()
    output_queue = multiprocessing.Queue()
    status_queue = multiprocessing.Queue()
    opencode_status_queue = multiprocessing.Queue()

    opencode_service = OpencodeCliService(opencode_status_queue=opencode_status_queue)

    worker_process = multiprocessing.Process(
        target=run_worker, 
        args=(
            input_queue, output_queue, status_queue, input_book_queue,
            shared_business_mode, shared_business_mode_status, shared_heartbeat_status,
            shared_book_mode, shared_book_mode_status
        ), 
        daemon=False
    )
    worker_process.start()
    print("🏢 Agent Company Process is running in background.")

    # input_queue.put({
    #     "input": CURRENT_COMPANY_GOAL,
    #     "user_id": "SYSTEM_INIT"
    # })
    # print(f"📥 Initial goal delivered to the company worker: {CURRENT_COMPANY_GOAL[:30]}...")

    input_book_queue.put({
        "input": i18n.localize(
            DEFAULT_BOOK_GOAL,
            "I want to publish a book about building agents with current LLMs and building services through vibe coding.",
        ),
        "user_id": "SYSTEM_INIT"
    })

    TASK_MAPPING["process_schedule_task"] = process_schedule_task
    TASK_MAPPING["process_daily_task"] = process_daily_task

    for f in [MEMORY_FILE, TOPICS_FILE]:
        if not os.path.exists(f):
            with open(f, "w", encoding="utf-8") as file:
                file.write(f"# ChatAgent {f}\nCreated: {datetime.now()}\n")
    
    application = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).concurrent_updates(True).post_init(post_init).post_stop(post_stop).build()
    application.add_error_handler(error_handler)

    shared_env.app = application

    application.bot_data['business_mode'] = shared_business_mode
    application.bot_data['business_mode_status'] = shared_business_mode_status
    application.bot_data['heartbeat_status'] = shared_heartbeat_status
    application.bot_data['book_mode'] = shared_book_mode
    application.bot_data['book_mode_status'] = shared_book_mode_status
    application.bot_data['input_queue'] = input_queue
    application.bot_data['output_queue'] = output_queue
    application.bot_data['status_queue'] = status_queue
    application.bot_data['input_book_queue'] = input_book_queue
    application.bot_data['opencode_status_queue'] = opencode_status_queue
    application.bot_data['opencode_service'] = opencode_service

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("model", set_model))
    application.add_handler(CommandHandler("reasoning", set_reasoning))
    application.add_handler(CommandHandler("code", process_development_manual))
    application.add_handler(CommandHandler("heartbeat", set_heartbeat))
    application.add_handler(CommandHandler("business", set_business))
    application.add_handler(CommandHandler("business_goal", set_business_goal))
    application.add_handler(CommandHandler("business_status", get_business_status))
    application.add_handler(CommandHandler("refresh_index", refresh_index_page))
    application.add_handler(CommandHandler("book", set_book_mode))
    application.add_handler(CommandHandler("opencode", handle_opencode_command))
    application.add_handler(CommandHandler("opencode_log", handle_opencode_log_command))
    application.add_handler(CommandHandler("create_video", handle_create_video_command))
    application.add_handler(CommandHandler("create_image", handle_create_image_command))
    application.add_handler(CommandHandler("user_log", handle_user_log))
    application.add_handler(CommandHandler("user_assist", handle_user_assist))

    application.add_handler(MessageHandler(
        (filters.TEXT & (~filters.COMMAND)) | 
        filters.PHOTO |                       
        filters.VIDEO |                       
        filters.Document.VIDEO,               
        handle_unified_message                
    ))

    print("🚀 ChatAgent Telegram Bot is Online.")
    application.run_polling()
