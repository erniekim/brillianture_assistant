"""
chat_telegram_handlers.py
=========================
Telegram Command and Message Handlers
Handles all user interactions from Telegram, including commands (/model, /reasoning, /business, /opencode, /create_video, etc.)
and unified multimodal messages (text, photos, videos).
"""

import os
import re
import html
import time
import json
import uuid
import asyncio
from datetime import datetime
from telegram import Update
from telegram.ext import ContextTypes

import shared_env
from shared_env import *
from chat_agent_tools import *
from chat_agent_runners import run_managed_agent
from chat_user_assistant import handle_user_log, handle_user_assist
from chrome_background import (
    current_request,
    has_pending_human,
    submit_human_response,
)
import i18n


def _generate_session_id(user_id: int) -> str:
    """Generate a unique session ID from user ID + timestamp (for per-session file management)"""
    return f"user_{user_id}_{int(time.time())}_{uuid.uuid4().hex[:8]}"


async def send_telegram_message(bot, chat_id: int | str, text: str, max_length: int = 4000, **kwargs):
    """
    Function that splits long text into chunks considering Telegram's message length limit (4096 chars)
    """
    if not text:
        return

    chunks = [text[i:i + max_length] for i in range(0, len(text), max_length)]
    
    for chunk in chunks:
        await bot.send_message(chat_id=chat_id, text=chunk, **kwargs)


async def handle_unified_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Detect text, photos, and videos and pass them to the unified agent (run_managed_agent).
    """
    user_id = update.effective_user.id
    msg = update.message
    
    chat_lock = get_agent_lock("chat")

    if user_id not in ALLOWED_USERS:
        await msg.reply_text(i18n.localize("❌ 접근이 거부되었습니다.", "❌ Access denied."))
        return

    # A paused browser job is waiting for the human to solve a challenge.
    hitl_reply = (msg.text or msg.caption or "").strip()
    hitl_chat_id = getattr(update.effective_chat, "id", None)
    if hitl_reply and not hitl_reply.startswith("/") and has_pending_human(hitl_chat_id):
        if submit_human_response(hitl_chat_id, hitl_reply):
            await msg.reply_text(
                i18n.localize(
                    "✅ 브라우저 작업에 전달했습니다. 잠시 후 이어서 진행합니다.",
                    "✅ Delivered to the browser task. It will continue shortly.",
                )
            )
            return

    # 1. Lock check and wait notice
    waiting_msg = None
    if await chat_lock.locked():
        waiting_msg = await msg.reply_text(i18n.localize("⏳ 다른 작업이 진행 중입니다. 잠시만 기다려 주세요!", "⏳ Another task is in progress. Please wait a moment!"))

    async with chat_lock:
        if waiting_msg:
            try:
                await waiting_msg.delete()
            except Exception:
                pass

        # Prepare common data
        current_model = context.user_data.get("model", MODEL)
        history = context.user_data.get("history", [])
        user_input = (msg.text or msg.caption or "").strip()
        
        image_bytes = None
        display_log = i18n.localize("💡 생각 중...", "💡 Thinking...")

        # 2. Preprocess by media type
        # A. Photo processing
        if msg.photo:
            photo_file = await msg.photo[-1].get_file()
            image_bytes = await photo_file.download_as_bytearray()
            display_log = i18n.localize("📸 이미지를 분석 중입니다...", "📸 Analyzing the image...")
            if not user_input:
                user_input = """
            1. [Objective Image Description]: List the text, objects, and numbers shown in the image exactly as they appear. (Do not guess.)
            2. [Intent Recognition]: Determine the most likely reason this image was sent. Use these defaults when no caption was given:
               - A payment receipt (restaurant, cafe, shop, transport) means: record it as an expense with save_expense_to_db.
               - A code error screenshot means: analyze the error and propose the fix.
               - A schedule / calendar image means: register the schedule.
               Only treat the intent as ambiguous if two different actions are both plausible AND no default above applies.
            3. [Execution Plan]: Act on the most likely intent. Do NOT stop at asking questions.
               - Fill missing fields with these defaults and state what you assumed in the final answer so the user can correct it:
                 * Expense amount = the amount actually paid (결제금액), NOT the pre-discount total (합계).
                 * Expense date = the date on the receipt.
                 * Expense category = by merchant type (cafe/restaurant/food = 식비, transport = 교통비, etc.).
                 * Description = store name + items.
               - Execute the tool call now (e.g. save_expense_to_db). Report the result and the assumptions in the final answer.
            4. Ask the user ONLY when one of these applies, and ask only that one thing:
               - The action is irreversible or moves money out (stock order, payment, transfer, delete, sending a message to someone else) -- never auto-execute these from a photo alone.
               - A key field needed for the action cannot be read at all (e.g. the paid amount or the date is unreadable).
               - Two different actions are both plausible and no default above applies.
               Trivial uncertainties (a name spelling, a table number, a loyalty stamp) are NOT a reason to ask -- record them as shown and mention them in the final answer.
            """

        # B. Video processing
        elif msg.video or (msg.document and msg.document.mime_type and msg.document.mime_type.startswith('video/')):
            video_obj = msg.video if msg.video else msg.document
            video_file = await video_obj.get_file()
            
            file_name = f"swing_{datetime.now().strftime('%H%M%S')}.mp4"
            file_path = os.path.join(PROJECT_DIR, file_name)
            await video_file.download_to_drive(file_path)
            
            display_log = i18n.localize(f"📹 영상 분석 준비 중 ({file_name})...", f"📹 Preparing video analysis ({file_name})...")
            video_instr = f"Analyze the just-uploaded video {file_name} using the analyze_swing_video tool."
            user_input = f"{user_input}\n{video_instr}".strip()

        status_msg = await msg.reply_text(display_log)

        session_id = _generate_session_id(user_id)

        effective_chat = getattr(update, "effective_chat", None)
        request_chat_id = getattr(effective_chat, "id", None)
        request_bot = getattr(context, "bot", None)
        if request_bot is None:
            request_bot = getattr(getattr(shared_env, "app", None), "bot", None)

        request_token = current_request.set({
            "user_input": user_input,
            "history": list(history),
            "model": current_model,
            "user_id": user_id,
            "chat_id": request_chat_id,
            "bot": request_bot,
            "main_loop": asyncio.get_running_loop(),
            "user_data": context.user_data,
            "source": "telegram" if request_chat_id else "other",
            "submitted": False,
        })

        try:
            answer, history = await run_managed_agent(
                user_input=user_input,
                history=history,
                status_msg=status_msg,
                model=current_model,
                user_id=user_id,
                session_id=session_id,
                image_bytes=image_bytes
            )

            processed_answer = format_to_telegram_html(answer)

            await status_msg.edit_text(
                i18n.localize(f"🤖 <b>최종 답변 ({current_model}):</b>\n\n{processed_answer}", f"🤖 <b>Final Answer ({current_model}):</b>\n\n{processed_answer}"), 
                parse_mode="HTML"
            )
            
            context.user_data["history"] = history

        except Exception as e:
            print(i18n.localize(f"❌ 통합 핸들러 에러: {e}", f"❌ Integrated handler error: {e}"))
            await status_msg.edit_text(i18n.localize(f"❌ 분석 중 오류가 발생했습니다: {str(e)}", f"❌ An error occurred during analysis: {str(e)}"))
        finally:
            current_request.reset(request_token)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    print(f"Exception while handling an update: {context.error}")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if user_id not in ALLOWED_USERS:
        await update.message.reply_text(i18n.localize("❌ 접근이 거부되었습니다.", "❌ Access denied."))
        return

    await update.message.reply_text(i18n.localize("ChatAgent 가동 시작.", "ChatAgent started."))


async def set_model(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if user_id not in ALLOWED_USERS:
        await update.message.reply_text(i18n.localize("❌ 접근이 거부되었습니다.", "❌ Access denied."))
        return

    if not context.args:
        current_model = context.user_data.get("model", MODEL)
        await update.message.reply_text(i18n.localize(f"현재 설정된 모델: {current_model}\n변경하려면 `/model 모델명`을 입력하세요.", f"Current model: {current_model}\nTo change it, enter `/model model_name`."))
        return

    new_model = context.args[0]
    context.user_data["model"] = new_model
    await update.message.reply_text(i18n.localize(f"✅ 모델이 `{new_model}`(으)로 변경되었습니다.", f"✅ The model has been changed to `{new_model}`."))


async def set_reasoning(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if user_id not in ALLOWED_USERS:
        await update.message.reply_text(i18n.localize("❌ 접근이 거부되었습니다.", "❌ Access denied."))
        return

    current_state = getattr(shared_env, "REASONING_MODES", False)
    shared_env.REASONING_MODES = not current_state
    
    await update.message.reply_text(i18n.localize(f"✅ 사고 방식이 `{shared_env.REASONING_MODES}`(으)로 변경되었습니다.", f"✅ The reasoning mode has been changed to `{shared_env.REASONING_MODES}`."))


async def set_heartbeat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    shared_heartbeat_status = context.bot_data['heartbeat_status']
    user_id = update.effective_user.id

    if user_id not in ALLOWED_USERS:
        await update.message.reply_text(i18n.localize("❌ 접근이 거부되었습니다.", "❌ Access denied."))
        return

    shared_mode_status = context.bot_data['business_mode_status']
    if shared_mode_status.value:
        await update.message.reply_text(i18n.localize("⏳ Business_mode가 동작 중 입니다. Business_mode가 완료되면 Heartbeat 기능이 자동으로 활성화 됩니다.", "⏳ Business Mode is running. Once Business Mode completes, the Heartbeat feature will be activated automatically."))
        return

    shared_heartbeat_status.value = not shared_heartbeat_status.value

    status = "ON" if shared_heartbeat_status.value else "OFF"
    await update.message.reply_text(i18n.localize(f"✅ Heartbeat 기능이 `{status}`(으)로 변경되었습니다.", f"✅ The Heartbeat feature has been changed to `{status}`."))


async def set_business(update: Update, context: ContextTypes.DEFAULT_TYPE):
    shared_mode = context.bot_data['business_mode']
    shared_mode_status = context.bot_data['business_mode_status']
    shared_heartbeat_status = context.bot_data['heartbeat_status']

    user_id = update.effective_user.id

    if user_id not in ALLOWED_USERS:
        await update.message.reply_text(i18n.localize("❌ 접근이 거부되었습니다.", "❌ Access denied."))
        return
    
    shared_mode.value = not shared_mode.value

    if shared_mode.value:
        shared_heartbeat_status.value = False
        shared_mode_status.value = True
        await update.message.reply_text(i18n.localize("✅ Heartbeat 기능을 `OFF`(으)로 변경 후 Business Mode 작업을 시작합니다.", "✅ Turning the Heartbeat feature `OFF`, then starting Business Mode."))
    else:
        await update.message.reply_text(i18n.localize("✅ 남아 있는 Business Mode 작업이 완료 되면 Heartbeat 기능을 켜도록 하겠습니다.", "✅ Once the remaining Business Mode tasks complete, the Heartbeat feature will be turned on."))


async def set_business_goal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if user_id not in ALLOWED_USERS:
        await update.message.reply_text(i18n.localize("❌ 접근이 거부되었습니다.", "❌ Access denied."))
        return

    if not context.args:
        await update.message.reply_text(i18n.localize(f"Business Goal을 설정하려면 `/business_goal <목표>`를 입력하세요.", f"To set a Business Goal, enter `/business_goal <goal>`."))
        return

    input_queue = context.bot_data['input_queue']
    new_goal = " ".join(context.args)

    while not input_queue.empty():
        try:
            input_queue.get_nowait()
        except Exception:
            break
    
    input_queue.put({
        "input": new_goal,
        "user_id": "CHANGE_GOAL"
    })
    await update.message.reply_text(i18n.localize(f"🎯 **비즈니스 목표가 업데이트되었습니다.**\n\n내용: `{new_goal}`\n\n🏢 에이전트들이 즉시 새로운 목표를 검토합니다.", f"🎯 **The business goal has been updated.**\n\nContent: `{new_goal}`\n\n🏢 The agents will review the new goal immediately."))


async def get_business_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if user_id not in ALLOWED_USERS:
        await update.message.reply_text(i18n.localize("❌ 접근이 거부되었습니다.", "❌ Access denied."))
        return
    
    status_q = context.bot_data.get('status_queue')
    
    if 'local_logs' not in context.bot_data:
        context.bot_data['local_logs'] = []
    
    local_logs = context.bot_data['local_logs']

    if status_q:
        while not status_q.empty():
            try:
                new_log = status_q.get_nowait()
                local_logs.append(new_log)
                if len(local_logs) > 50:
                    local_logs.pop(0)
            except Exception:
                break

    if not local_logs:
        status_report = i18n.localize("현재 기록된 업무 로그가 없습니다.", "No work logs recorded.")
    else:
        status_report = "\n".join([f"🔹 {l}" for l in local_logs[-10:]])
    
    processed_answer = format_to_telegram_html(status_report)
    header = i18n.localize("📊 <b>에이전트 업무 가동 현황</b>\n", "📊 <b>Agent Work Status</b>\n")
    divider = "<code>────────────────────</code>\n"
    
    if not status_report or "대기 중" in status_report or "no tasks" in status_report.lower():
        response_text = f"{header}{divider}{i18n.localize('<i>현재 업무가 없습니다.</i>', '<i>No tasks at the moment.</i>')}"
    else:
        response_text = f"{header}{divider}{processed_answer}"

    await update.message.reply_text(response_text, parse_mode="HTML")


async def set_book_mode(update: Update, context: ContextTypes.DEFAULT_TYPE):
    shared_mode = context.bot_data['book_mode']
    shared_mode_status = context.bot_data['book_mode_status']
    shared_heartbeat_status = context.bot_data['heartbeat_status']

    user_id = update.effective_user.id

    if user_id not in ALLOWED_USERS:
        await update.message.reply_text(i18n.localize("❌ 접근이 거부되었습니다.", "❌ Access denied."))
        return
    
    input_queue = context.bot_data['input_book_queue']

    if not shared_mode.value and not context.args and input_queue.empty():
        await update.message.reply_text(
            i18n.localize(
                "📖 Book Mode를 시작하기 위한 목표가 없습니다.\n\n"
                "목표를 함께 입력해 주세요.\n"
                "예시: `/book 파이썬 웹 스크래핑 책 쓰기`",
                "📖 There is no goal to start Book Mode.\n\n"
                "Please enter a goal along with the command.\n"
                "Example: `/book Write a Python web scraping book`",
            )
        )
        return

    if context.args:
        book_goal = " ".join(context.args)
        while not input_queue.empty():
            try:
                input_queue.get_nowait()
            except Exception:
                break

        input_queue.put({
            "input": book_goal,
            "user_id": "BOOK_GOAL"
        })
        await update.message.reply_text(i18n.localize(f"Book Mode의 목표를 [{book_goal}] 로 변경해서 시작합니다.", f"Starting Book Mode with the goal changed to [{book_goal}]."))

    shared_mode.value = not shared_mode.value

    if shared_mode.value:
        shared_heartbeat_status.value = False
        shared_mode_status.value = True
        await update.message.reply_text(i18n.localize("✅ Heartbeat 기능을 `OFF`(으)로 변경 후 Book Mode 작업을 시작합니다.", "✅ Turning the Heartbeat feature `OFF`, then starting Book Mode."))
    else:
        await update.message.reply_text(i18n.localize("✅ 남아 있는 Book Mode 작업이 완료 되면 Heartbeat 기능을 켜도록 하겠습니다.", "✅ Once the remaining Book Mode tasks complete, the Heartbeat feature will be turned on."))


async def process_development_manual(update: Update, context: ContextTypes.DEFAULT_TYPE):
    shared_heartbeat_status = context.bot_data['heartbeat_status']
    initial_status = shared_heartbeat_status.value

    shared_mode_status = context.bot_data['business_mode_status']
    if shared_mode_status.value:
        await update.message.reply_text(i18n.localize("⏳ Business_mode가 동작 중 입니다. Business_mode가 완료되고 나서 사용이 가능합니다.", "⏳ Business Mode is running. It can be used after Business Mode completes."))
        return

    shared_heartbeat_status.value = False
    await update.message.reply_text(i18n.localize(f"✅ Heartbeat 기능을 `{'ON' if shared_heartbeat_status.value else 'OFF'}`(으)로 변경 후 Code 개발 작업을 시작합니다.", f"✅ Turning the Heartbeat feature `{'ON' if shared_heartbeat_status.value else 'OFF'}`, then starting the code development task."))
    
    from chat_tasks import process_development_schedule
    await process_development_schedule()
    
    shared_heartbeat_status.value = initial_status
    await update.message.reply_text(i18n.localize(f"✅ Heartbeat 기능이 `{'ON' if shared_heartbeat_status.value else 'OFF'}`(으)로 변경되었고, Code 개발 작업을 완료합니다.", f"✅ The Heartbeat feature has been changed to `{'ON' if shared_heartbeat_status.value else 'OFF'}`, and the code development task is complete."))


async def refresh_index_page(update: Update, context: ContextTypes.DEFAULT_TYPE):
    target_app = getattr(shared_env, "app", None)
    handler = target_app.bot_data.get('wiki_handler') if target_app else None
    await update.message.reply_text(i18n.localize("✅ HTML 페이지의 index.html 파일 refresh 작업을 시작합니다.", "✅ Starting the refresh task for the HTML index.html file."))
    if handler:
        await handler.refresh_index_page()
    await update.message.reply_text(i18n.localize("✅ HTML 페이지의 index.html 파일 refresh 작업을 완료하였습니다.", "✅ Completed the refresh task for the HTML index.html file."))


async def handle_opencode_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handler for the /opencode "implementation content" command.
    Asynchronously runs OpencodeCliService's execute_goal and sends the result to Telegram.
    """
    user_id = update.effective_user.id

    if user_id not in ALLOWED_USERS:
        await update.message.reply_text(i18n.localize("❌ 접근이 거부되었습니다.", "❌ Access denied."))
        return

    args = list(context.args)

    # Parse optional model option: --model <model> | --model=<model> | -m <model>
    model = None
    while "--model" in args or "-m" in args:
        flag = "--model" if "--model" in args else "-m"
        idx = args.index(flag)
        if idx + 1 < len(args):
            model = args[idx + 1]
            del args[idx:idx + 2]
        else:
            del args[idx]
    for arg in list(args):
        for prefix in ("--model=", "-m="):
            if arg.startswith(prefix):
                model = arg[len(prefix):]
                args.remove(arg)
                break

    if not args:
        await update.message.reply_text(
            i18n.localize(
                "📌 사용법: `/opencode [--model provider/model] \"실행할 작업 내용\"`\n\n"
                "예시: `/opencode --model openai/gpt-5 \"user 인증 모듈을 테스트해줘\"`\n"
                "모델 생략 시 `OPENCODE_MODEL` 기본값을 사용합니다.",
                "📌 Usage: `/opencode [--model provider/model] \"task to run\"`\n\n"
                "Example: `/opencode --model openai/gpt-5 \"Test the user authentication module\"`\n"
                "If omitted, the `OPENCODE_MODEL` default is used.",
            )
        )
        return

    goal = " ".join(args)
    model_display = model or os.getenv("OPENCODE_MODEL") or i18n.localize("기본값", "default")
    opencode_service = context.bot_data.get('opencode_service')
    
    if not opencode_service:
        await update.message.reply_text(i18n.localize("❌ Opencode Service가 초기화되지 않았습니다.", "❌ Opencode Service is not initialized."))
        return

    status_msg = await update.message.reply_text(
        i18n.localize(
            f"🚀 <b>Opencode 원격 작업 시작</b>\n\n"
            f"작업: <code>{goal}</code>\n"
            f"모델: <code>{model_display}</code>\n\n"
            f"⏳ SSH를 통해 원격 맥에서 실행 중...",
            f"🚀 <b>Opencode remote task started</b>\n\n"
            f"Task: <code>{goal}</code>\n"
            f"Model: <code>{model_display}</code>\n\n"
            f"⏳ Running on the remote Mac via SSH...",
        ),
        parse_mode="HTML"
    )

    try:
        result = await opencode_service.execute_goal(goal, mode="auto", model=model)
        
        if result["status"] == "success":
            await status_msg.edit_text(
                i18n.localize(
                    f"✅ <b>Opencode 작업 완료</b>\n\n"
                    f"작업: <code>{goal}</code>\n\n"
                    f"상태: 성공 (Exit Code: 0)",
                    f"✅ <b>Opencode task complete</b>\n\n"
                    f"Task: <code>{goal}</code>\n\n"
                    f"Status: success (Exit Code: 0)",
                ),
                parse_mode="HTML"
            )
        else:
            error_msg = result.get("error", i18n.localize("알 수 없는 오류", "Unknown error"))
            await status_msg.edit_text(
                i18n.localize(
                    f"❌ <b>Opencode 작업 실패</b>\n\n"
                    f"작업: <code>{goal}</code>\n\n"
                    f"오류: <code>{error_msg}</code>",
                    f"❌ <b>Opencode task failed</b>\n\n"
                    f"Task: <code>{goal}</code>\n\n"
                    f"Error: <code>{error_msg}</code>",
                ),
                parse_mode="HTML"
            )
    except Exception as e:
        await status_msg.edit_text(
            i18n.localize(
                f"❌ <b>Opencode 작업 중 예외 발생</b>\n\n"
                f"오류: <code>{str(e)}</code>",
                f"❌ <b>Exception during Opencode task</b>\n\n"
                f"Error: <code>{str(e)}</code>",
            ),
            parse_mode="HTML"
        )


async def handle_opencode_log_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handler for the /opencode_log command.
    Fetches the latest logs from opencode_status_queue and sends them to Telegram.
    """
    user_id = update.effective_user.id

    if user_id not in ALLOWED_USERS:
        await update.message.reply_text(i18n.localize("❌ 접근이 거부되었습니다.", "❌ Access denied."))
        return

    opencode_service = context.bot_data.get('opencode_service')
    
    if not opencode_service:
        await update.message.reply_text(i18n.localize("❌ Opencode Service가 초기화되지 않았습니다.", "❌ Opencode Service is not initialized."))
        return

    tail_lines = 20
    if context.args:
        try:
            tail_lines = int(context.args[0])
        except ValueError:
            pass

    logs = opencode_service.get_latest_logs(tail_lines=tail_lines)
    processed_logs = format_to_telegram_html(logs)

    await update.message.reply_text(
        i18n.localize(
            f"📋 <b>Opencode 원격 작업 로그 (최근 {tail_lines}줄)</b>\n\n"
            f"<code>{processed_logs}</code>",
            f"📋 <b>Opencode remote task log (last {tail_lines} lines)</b>\n\n"
            f"<code>{processed_logs}</code>",
        ),
        parse_mode="HTML"
    )


async def handle_create_video_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Plans per-scene (Scene) prompts and narration based on the user's topic,
    generates the video via the comfy_video_generator tool, then sends it to Telegram.
    Usage: /create_video [video topic or content]
    """
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    msg = update.message

    if user_id not in ALLOWED_USERS:
        await msg.reply_text(i18n.localize("❌ 접근이 거부되었습니다.", "❌ Access denied."))
        return

    user_input = " ".join(context.args).strip()
    if not user_input:
        await msg.reply_text(
            i18n.localize(
                "⚠️ **사용법 안내**\n\n"
                "명령어 뒤에 만들고 싶은 영상의 주제나 내용을 입력해 주세요.\n"
                "예시: `/create_video 완벽한 골프 스윙 자세 가이드`",
                "⚠️ **Usage**\n\n"
                "Enter the topic or content of the video you want to create after the command.\n"
                "Example: `/create_video Complete guide to a perfect golf swing posture`",
            ),
            parse_mode="Markdown"
        )
        return

    status_msg = await msg.reply_text(i18n.localize("🎬 **[1/3] 영상 기획 및 상세 프롬프트 생성 중...**", "🎬 **[1/3] Planning the video and generating detailed prompts...**"), parse_mode="Markdown")

    try:
        planning_prompt = f"""
            You are an expert director and prompt engineer for factual, real-world educational videos, specializing in clean and professional American illustration styles with strict visual continuity. 
            Based on the user's request, your task is to plan a sequence of scenes containing a detailed image generation prompt and an accompanying English narration for each scene.

            To prevent model breakdown and ensure structural clarity across different subjects (objects, environments, processes, or characters), each scene prompt must focus on a single, clean, highly distinct visual stage rather than complex multi-stage descriptions.

            Strictly adhere to these Style, Consistency & Fact-Based Rules:
            1. **Unified Visual Style & Stability:** To ensure visual continuity across all scenes, every single `prompt` must begin with the exact core style anchor: "A consistent American digital illustration in a unified graphic style, bold shapes, flat graphic design, clean vector lines, ". Strictly avoid anime, manga, or Japanese art styles. Keep the overall color palette, rendering technique, and aesthetic completely stable across scenes.
            2. **Strict Real-World Accuracy:** Do NOT invent, add, or imagine unrequested hardware, fictional sensors, futuristic add-ons, or unreal modifications to real-world objects. Stick strictly to official standards, factory specifications, and authentic environments.
            3. **Faithful Representation:** Describe standard and recognizable professional appearances accurately without fictional exaggeration or merging multiple unrelated subjects into a single frame.
            4. **English Output:** Both the image prompt (`prompt`) and the narration (`narration`) must be written in professional, natural, and cinematic **English**.

            The output must be strictly in the following **JSON format (a list of dictionaries)** with no extra wrapping or markdown wrappers outside the JSON structure:

            [
                {{
                    "prompt": "A consistent American digital illustration in a unified graphic style, bold shapes, flat graphic design, clean vector lines, showing a clear view of [describe single clear subject and exact composition for scene 1], 16:9 widescreen",
                    "narration": "Professional and clear English narration text explaining this scene."
                }},
                {{
                    "prompt": "A consistent American digital illustration in a unified graphic style, bold shapes, flat graphic design, clean vector lines, showing a clear view of [describe single clear subject and exact composition for scene 2], 16:9 widescreen",
                    "narration": "Professional and clear English narration text explaining this scene."
                }}
            ]

            [User Request]: {user_input}
            """
        video_cfg = get_agent_config("video")
        session_id = _generate_session_id(user_id)
        async with get_agent_lock("video"):
            response = await chat_with_fresh_client([{"role": "user", "content": planning_prompt}], model=video_cfg.model, agent_name="video", session_id=session_id)
            
        answer = response['message']['content']
        match = re.search(r'\[\s*\{.*?\}\s*\]', answer, re.DOTALL)
        if match:
            test_scenes = json.loads(match.group(0))
        else:
            raise ValueError(i18n.localize("LLM이 올바른 JSON 구조로 신 기획안을 생성하지 못했습니다.", "The LLM failed to generate the scene plan in a valid JSON structure."))

        await status_msg.edit_text(i18n.localize("🎨 **[2/3] ComfyUI 영상 생성 툴 실행 중 (시간이 소요됩니다)...**", "🎨 **[2/3] Running the ComfyUI video generation tool (this may take a while)...**"), parse_mode="Markdown")

        video_result = comfy_video_generator.create_subscriber_video_from_prompts(
            scenes_json_str=json.dumps(test_scenes),
            output_filename=f"generated_video_{int(time.time())}.mp4",
        )
        result_data = json.loads(video_result)
        if result_data.get("status") != "success":
            raise Exception(i18n.localize(f"영상 생성 실패: {result_data.get('message', '알 수 없는 오류')}", f"Video generation failed: {result_data.get('message', 'Unknown error')}"))

        video_path = result_data.get("video_path")

        await status_msg.edit_text(i18n.localize("📤 **[3/3] 완성된 영상을 텔레그램으로 전송 중...**", "📤 **[3/3] Sending the finished video to Telegram...**"), parse_mode="Markdown")

        if video_path and os.path.exists(video_path):
            with open(video_path, 'rb') as f:
                await context.bot.send_video(
                    chat_id=chat_id,
                    video=f,
                    caption=i18n.localize(f"✨ **영상 제작 완료!**\n\n- 주제: {user_input}", f"✨ **Video creation complete!**\n\n- Topic: {user_input}"),
                    parse_mode="Markdown"
                )
            await status_msg.edit_text(i18n.localize("✅ **영상 제작 및 텔레그램 전송이 완료되었습니다!**", "✅ **Video creation and Telegram delivery are complete!**"), parse_mode="Markdown")
        else:
            raise FileNotFoundError(i18n.localize("생성된 비디오 파일 경로를 찾을 수 없습니다.", "Could not find the path of the generated video file."))

    except Exception as e:
        error_str = i18n.localize(f"❌ 영상 제작 중 오류가 발생했습니다: {str(e)}", f"❌ An error occurred during video creation: {str(e)}")
        print(error_str)
        try:
            await status_msg.edit_text(error_str)
        except Exception:
            await msg.reply_text(error_str)

async def handle_create_image_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Generates an image using ComfyUI based on the user's prompt and sends it to Telegram.
    Usage: /create_image [image description or prompt]
    """
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    msg = update.message

    if user_id not in ALLOWED_USERS:
        await msg.reply_text(i18n.localize("❌ 접근이 거부되었습니다.", "❌ Access denied."))
        return

    user_input = " ".join(context.args).strip()
    if not user_input:
        await msg.reply_text(
            i18n.localize(
                "⚠️ **사용법 안내**\n\n"
                "명령어 뒤에 만들고 싶은 이미지의 내용을 입력해 주세요.\n"
                "예시: `/create_image 사이버펑크 도시의 야경을 달리는 스포츠카`",
                "⚠️ **Usage**\n\n"
                "Enter the content of the image you want to create after the command.\n"
                "Example: `/create_image A sports car racing through a cyberpunk city at night`",
            ),
            parse_mode="Markdown"
        )
        return

    status_msg = await msg.reply_text(i18n.localize("🎨 **[1/2] 프롬프트 최적화 및 ComfyUI 이미지 생성 요청 중...**", "🎨 **[1/2] Optimizing the prompt and requesting ComfyUI image generation...**"), parse_mode="Markdown")

    try:
        # Use LLM to convert Korean/vague input into a high-quality ComfyUI English prompt
        prompt_refine_query = f"""
            You are an expert prompt engineer for Stable Diffusion and ComfyUI.
            Convert the following user input into a detailed, high-quality, descriptive English image prompt.
            Focus on lighting, framing, texture, and mood. Avoid quality buzzwords like 'masterpiece' or '8k'.
            Output ONLY the raw English prompt string, without any additional explanations, quotes, or JSON formatting.

            [User Input]: {user_input}
            """

        video_cfg = get_agent_config("video")
        session_id = _generate_session_id(user_id)
        async with get_agent_lock("video"):
            response = await chat_with_fresh_client(
                [{"role": "user", "content": prompt_refine_query}], 
                model=video_cfg.model, 
                agent_name="video",
                session_id=session_id
            )

        refined_prompt = response['message']['content'].strip()

        # Execute ComfyUI image generation
        await status_msg.edit_text(i18n.localize("🖼️ **[2/2] ComfyUI에서 이미지 생성 중 (잠시만 기다려 주세요)...**", "🖼️ **[2/2] Generating the image in ComfyUI (please wait a moment)...**"), parse_mode="Markdown")

        # Calling synchronous code (using existing comfy_video_generator instance)
        image_result = comfy_video_generator.generate_single_image(
            prompt_text=refined_prompt
        )

        if image_result.get("status") != "success":
            raise Exception(i18n.localize(f"이미지 생성 실패: {image_result.get('message', '알 수 없는 오류')}", f"Image generation failed: {image_result.get('message', 'Unknown error')}"))

        image_path = image_result.get("image_path")

        # Send image to Telegram
        if image_path and os.path.exists(image_path):
            with open(image_path, 'rb') as photo:
                caption_text = i18n.localize(
                    f"✨ **이미지 제작 완료!**\n\n"
                    f"📝 **입력한 주제:** {user_input}\n"
                    f"⚙️ **적용된 프롬프트:** `{refined_prompt}`",
                    f"✨ **Image creation complete!**\n\n"
                    f"📝 **Entered topic:** {user_input}\n"
                    f"⚙️ **Applied prompt:** `{refined_prompt}`",
                )
                await context.bot.send_photo(
                    chat_id=chat_id,
                    photo=photo,
                    caption=caption_text,
                    parse_mode="Markdown"
                )
            await status_msg.delete()  # Delete status message
            
            # Clean up temporary files (optional)
            if os.path.exists(image_path):
                os.remove(image_path)
        else:
            raise FileNotFoundError(i18n.localize("생성된 이미지 파일 경로를 찾을 수 없습니다.", "Could not find the path of the generated image file."))

    except Exception as e:
        error_str = i18n.localize(f"❌ 이미지 제작 중 오류가 발생했습니다: {str(e)}", f"❌ An error occurred during image creation: {str(e)}")
        print(error_str)
        try:
            await status_msg.edit_text(error_str)
        except Exception:
            await msg.reply_text(error_str)
