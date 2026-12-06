"""
chat_tasks.py
=============
Scheduled and Autonomous Background Tasks
Includes Notion task processor, review processor, studio code update, daily task, and heartbeat.
"""

import os
import json
import traceback
import asyncio
from pathlib import Path
from datetime import datetime

import shared_env
from shared_env import *
from chat_agent_tools import *
from chat_agent_runners import (
    run_agent_scheduled,
    run_agent_autonomus_scheduled,
    run_agent_scheduled_studio
)
from chat_telegram_handlers import send_telegram_message
from heartbeat_notifier import (
    triage_heartbeat,
    should_send_notification,
    split_notification_metadata,
    record_notification,
)
import agent_playbook
import i18n


def _log_heartbeat_event(action: str, user_id, summary: str = "") -> None:
    try:
        from loops_agent import TraceLogger

        TraceLogger.log(
            {
                "type": "heartbeat",
                "action": action,
                "summary": (summary or "")[:200],
            },
            f"user_heartbeat_{user_id}",
        )
    except Exception:
        pass


async def process_schedule_task(before_status, after_status, reply_to_user_id=True):
    try:       
        token = os.getenv("NOTION_TOKEN")
        url = f"https://api.notion.com/v1/databases/{NOTION_DATABASE_ID_CODING}/query"
        
        headers = {
            "Authorization": f"Bearer {token}",
            "Notion-Version": "2022-06-28",
            "Content-Type": "application/json"
        }
        
        payload = {
            "filter": {
                "property": "Status",
                "select": {"equals": before_status}
            }
        }

        session = get_session()
        res = session.post(url, headers=headers, json=payload, timeout=10)
        res.raise_for_status()
        
        data = res.json()
        pages = data.get("results", [])

        if not pages:
            print(i18n.localize(f"🔔 '{before_status}' 상태의 항목이 없습니다.", f"🔔 No items with status '{before_status}'."))
            return
        
        print(i18n.localize(f"⚙️ 총 {len(pages)} 개의 {before_status} task를 {after_status}로 만듭니다.", f"⚙️ Converting {len(pages)} {before_status} tasks to {after_status}."))

        for page in pages:
            page_id = page["id"]
            properties = page["properties"]

            title_data = properties.get("Title", {}).get("title", [])
            page_title = "".join([t["text"]["content"] for t in title_data]) if title_data else "No Title"
            req_data = properties.get("Contents", {}).get("rich_text", [])
            request_text = "".join([t["text"]["content"] for t in req_data]) if req_data else ""

            feedback_data = properties.get("Feedback", {}).get("rich_text", [])
            feedback_text = "".join([t["text"]["content"] for t in feedback_data]) if feedback_data else ""

            analysis_context = f"""
            ### [SYSTEM ACTION: STRATEGIC BUSINESS ANALYSIS & NOTION UPDATE]
            You are an expert business strategy consultant and a Notion database management agent.
            Go beyond a simple summary: refine the given idea into a market-viable 'business model' and reflect the result.

            1. Target Information:
            - Page ID: {page_id}
            - Page Title: {page_title}
            - Target Status: {after_status}

            2. Materials for Analysis & Refinement:
            - Original idea/content: "{request_text}"
            - Additional feedback/revisions: "{feedback_text}"

            ### [REQUIRED STRATEGIC ANALYSIS]
            Before calling any tool, expand the content from the following 4 perspectives:
            1. **Value Proposition**: What customer pain points and core value does this business solve?
            2. **Target Audience**: Specifically, whom will you sell to? (Define the initial beachhead market)
            3. **Revenue Model**: How will you make money? (Diversify the revenue structure)
            4. **Action Plan**: What are 3 immediately actionable next steps?

            ### [TOOL ARGUMENTS CONFIGURATION]
            Immediately after finishing the analysis, call `update_notion_page_status_and_content` with the arguments below.

            - **page_id**: "{page_id}"
            - **status**: "{after_status}"
            - **content**: 
                - A completed business plan that includes the results of the 4 strategic analyses above.
                - Write it in a readable way using Markdown format.
                - It must be a final version that goes beyond merely applying feedback and closes gaps in the business logic.

            ### [OUTPUT RULES]
            - Immediately after finishing the analysis, call the tool and report to the user: "Completed business concretization and update for the Notion page ({page_title})."
            - Skip unnecessary responses such as preambles or "Understood", and start executing immediately.

            {i18n.output_language_directive()}
            """

            if not request_text:
                print(i18n.localize(f"⚠️ 페이지 ID {page_id} / {page_title}: {before_status} 내용이 비어있어 건너뜁니다.", f"⚠️ Page ID {page_id} / {page_title}: skipped because the {before_status} content is empty."))
                continue

            print(i18n.localize(f"⚙️ {page_title}의 {after_status} 생성 중: {page_id[:8]}...", f"⚙️ Creating {after_status} for {page_title}: {page_id[:8]}..."))

            async with get_agent_lock("schedule"):
                target_app = getattr(shared_env, "app", None)
                user_data = target_app.user_data[ALLOWED_USERS[0]] if (target_app and ALLOWED_USERS[0] in target_app.user_data) else {}
                history = user_data.get("history", [])
                history.append({"role": "user", "content": request_text})
                llm_result, history = await run_agent_scheduled(analysis_context, history, user_data.get("model", get_agent_config("schedule").model), ALLOWED_USERS[0])
                if reply_to_user_id and target_app:
                    try:
                        await send_telegram_message(target_app.bot, ALLOWED_USERS[0], llm_result)
                    except Exception as send_err:
                        print(i18n.localize(f"❌ [{ALLOWED_USERS[0]}] 메시지 전송 실패: {send_err}", f"❌ [{ALLOWED_USERS[0]}] Failed to send message: {send_err}"))

    except Exception as e:
        print(i18n.localize(f"❌ 오류 발생: {e}", f"❌ Error occurred: {e}"))


async def process_schedule_review_task(status, reply_to_user_id=True):
    try:       
        token = os.getenv("NOTION_TOKEN")
        url = f"https://api.notion.com/v1/databases/{NOTION_DATABASE_ID_CODING}/query"
        
        headers = {
            "Authorization": f"Bearer {token}",
            "Notion-Version": "2022-06-28",
            "Content-Type": "application/json"
        }
        
        payload = {
            "filter": {
                "property": "Status",
                "select": {"equals": status}
            }
        }

        session = get_session()
        res = session.post(url, headers=headers, json=payload, timeout=10)
        res.raise_for_status()
        
        data = res.json()
        pages = data.get("results", [])

        if not pages:
            print(i18n.localize(f"🔔 '{status}' 상태의 항목이 없습니다.", f"🔔 No items with status '{status}'."))
            return
        
        print(i18n.localize(f"⚙️ 총 {len(pages)} 개의 {status} task를 리뷰 합니다.", f"⚙️ Reviewing {len(pages)} {status} tasks."))

        for page in pages:
            page_id = page["id"]
            properties = page["properties"]

            title_data = properties.get("Title", {}).get("title", [])
            page_title = "".join([t["text"]["content"] for t in title_data]) if title_data else "No Title"
            req_data = properties.get("Contents", {}).get("rich_text", [])
            request_text = "".join([t["text"]["content"] for t in req_data]) if req_data else ""

            context_for_llm = f"page_id: {page_id} | Title: {page_title} | Content: {request_text}"

            if not request_text:
                print(i18n.localize(f"⚠️ 페이지 ID {page_id} / {page_title}: {status} 내용이 비어있어 건너뜁니다.", f"⚠️ Page ID {page_id} / {page_title}: skipped because the {status} content is empty."))
                continue

            print(i18n.localize(f"⚙️ {page_title} 리뷰 중: {page_id[:8]}...", f"⚙️ Reviewing {page_title}: {page_id[:8]}..."))

            async with get_agent_lock("review"):
                target_app = getattr(shared_env, "app", None)
                user_data = target_app.user_data[ALLOWED_USERS[0]] if (target_app and ALLOWED_USERS[0] in target_app.user_data) else {}
                history = user_data.get("history", [])
                history.append({"role": "user", "content": request_text})
                llm_result, history = await run_agent_scheduled(context_for_llm, history, user_data.get("model", get_agent_config("review").model), ALLOWED_USERS[0], review_mode=True)
                if reply_to_user_id and target_app:
                    try:
                        await send_telegram_message(target_app.bot, ALLOWED_USERS[0], llm_result)
                    except Exception as send_err:
                        print(i18n.localize(f"❌ [{ALLOWED_USERS[0]}] 메시지 전송 실패: {send_err}", f"❌ [{ALLOWED_USERS[0]}] Failed to send message: {send_err}"))
            
            update_props = {
                "Contents": {"rich_text": safe_split(request_text)},
                "Feedback": {"rich_text": safe_split(llm_result)},
            }
            notion.pages.update(
                page_id=page_id,
                properties=update_props
            )

    except Exception as e:
        print(i18n.localize(f"❌ 오류 발생: {e}", f"❌ Error occurred: {e}"))


async def process_code_update_task(before_status="Code"):
    server_name = "studio"
    locks = get_llm_locks()

    try:
        token = os.getenv("NOTION_TOKEN")
        skill_file_path = Path("skills/SKILL.md")
        skill_context = ""
        if skill_file_path.exists():
            with open(skill_file_path, "r", encoding="utf-8") as f:
                skill_context = f.read()
        
        url = f"https://api.notion.com/v1/databases/{NOTION_DATABASE_ID_CODING}/query"
        headers = {
            "Authorization": f"Bearer {token}",
            "Notion-Version": "2022-06-28",
            "Content-Type": "application/json"
        }
        payload = {"filter": {"property": "Status", "select": {"equals": before_status}}}
        
        session = get_session()
        res = session.post(url, headers=headers, json=payload, timeout=10)
        res.raise_for_status()
        pages = res.json().get("results", [])

        if not pages:
            print(i18n.localize(f"🔔 '{before_status}' 상태의 항목이 없습니다.", f"🔔 No items with status '{before_status}'."))
            return

        for page in pages:
            page_id = page["id"]
            properties = page["properties"]
            page_title = "".join([t["text"]["content"] for t in properties.get("Title", {}).get("title", [])])
            request_text = "".join([t["text"]["content"] for t in properties.get("Contents", {}).get("rich_text", [])])
            project_slug = page_title.lower().replace(" ", "-")
            
            combined_context = f"""
            ### [TOP PRIORITY: DIRECTIVE]
            You are a developer who must write code right now.
            The **[THE MISSION]** below is a non-negotiable command, and every other technical guideline (`SKILL CONTEXT`) is merely a 'supporting tool' for implementing this mission.
            Current working root repository: '{CODE_WORK_DIR}'

            ### [THE MISSION]
            - **Task name**: {page_title}
            - **Implementation core**: 
            \"\"\"
            {request_text}
            \"\"\"
            **Command**: Implement the content above as actually working code without omitting a single line. Do not just sketch an abstract skeleton; write concrete logic.

            ### [OPERATIONAL CONSTRAINTS] (apply after implementing the core logic)
            1. **Technical guide**: {skill_context if skill_context else "Autonomously write the optimal code."}
            2. **Base workspace**: {CODE_WORK_DIR}
            3. **Isolation path**: Create files only inside `{CODE_WORK_DIR}/{project_slug}`.
            4. **Git workflow**: 
            - Branch: `feature/{page_id[:8]}-{project_slug}`
            - Commit message: "feat({project_slug}): implement core module for {page_title}"
            - Finally, create a PR and output `### DONE ###`.

            ### [EXECUTION RULE: CODE FIRST]
            - **Implementation over analysis**: In your first response, you must begin by creating at least one core logic file (`.py`, `.js`, etc.) with `write_file`.
            - **Detailed implementation**: Concretize the detailed business logic described in `request_text` into comments and functions in the code.
            - **Continuous execution**: Complete every step (implement -> commit -> PR) without stopping.

            {i18n.output_language_directive()}
            """

            print(i18n.localize(f"🚀 {page_title} 작업을 위해 SKILL.md를 포함한 에이전트를 가동합니다.", f"🚀 Starting the agent with SKILL.md for the {page_title} task."))

            max_iterations = 2
            current_iteration = 0
            history = []
            while True:
                async with get_agent_lock("studio"):
                    llm_result, history = await run_agent_scheduled_studio(
                        combined_context, 
                        history, 
                        MODEL_STUDIO, 
                        ALLOWED_USERS[0],
                        project_slug
                    )
                if "### DONE ###" in llm_result or current_iteration == max_iterations:
                    break
                print(i18n.localize("🔄 작업을 계속 진행합니다...", "🔄 Continuing the task..."))
                current_iteration += 1

            update_props = {
                "Status": {"select": {"name": "Done"}},
                "Feedback": {"rich_text": safe_split(llm_result)},
            }
            notion.pages.update(
                page_id=page_id,
                properties=update_props
            )
            
    except Exception as e:
        error_traceback = traceback.format_exc()
        print("="*50)
        print(i18n.localize(f"❌ 작업 처리 중 오류 발생: {e}", f"❌ Error occurred while processing the task: {e}"))
        print(i18n.localize(f"\n[상세 스택 트레이스]\n{error_traceback}", f"\n[Detailed Stack Trace]\n{error_traceback}"))
        print("="*50)


async def process_daily_task(request_text, user_list=ALLOWED_USERS):
    try:       
        async with get_agent_lock("daily"):
            target_app = getattr(shared_env, "app", None)
            user_data = target_app.user_data[ALLOWED_USERS[0]] if (target_app and ALLOWED_USERS[0] in target_app.user_data) else {}
            history = user_data.get("history", [])
            history.append({"role": "user", "content": request_text})
            llm_result, history = await run_agent_scheduled(request_text, history, user_data.get("model", get_agent_config("daily").model), ALLOWED_USERS[0])
            
            if target_app:
                for user_id in user_list:
                    try:
                        await send_telegram_message(target_app.bot, user_id, llm_result)
                    except Exception as send_err:
                        print(i18n.localize(f"❌ [{user_id}] 메시지 전송 실패: {send_err}", f"❌ [{user_id}] Failed to send message: {send_err}"))

    except Exception as e:
        print(i18n.localize(f"❌ 오류 발생: {e}", f"❌ Error occurred: {e}"))


async def process_autonomus_task(request_text, model=None, user_list=ALLOWED_USERS, final_result=False, tools=None, history=None):
    if tools is None:
        tools = shared_env.TOOLS
    if model is None:
        model = get_agent_config("heartbeat").model

    try:       
        async with get_agent_lock("heartbeat"):
            target_app = getattr(shared_env, "app", None)
            user_data = target_app.user_data[ALLOWED_USERS[0]] if (target_app and ALLOWED_USERS[0] in target_app.user_data) else {}
            history = list(history) if history is not None else user_data.get("history", []).copy()
            history.append({"role": "user", "content": request_text})
            llm_result, history = await run_agent_autonomus_scheduled(request_text, history, model, ALLOWED_USERS[0], tools=tools)
            
            if final_result and llm_result and user_list and "[NO_REPORT]" not in llm_result and target_app and not re.search(r"action_required.*NO", llm_result, re.IGNORECASE):
                for user_id in user_list:
                    try:
                        await send_telegram_message(target_app.bot, user_id, llm_result)
                    except Exception as send_err:
                        print(i18n.localize(f"❌ [{user_id}] 메시지 전송 실패: {send_err}", f"❌ [{user_id}] Failed to send message: {send_err}"))
                        continue
                    try:
                        record_notification(llm_result, source="autonomous", user_id=user_id)
                    except Exception as record_err:
                        print(i18n.localize(
                            f"⚠️ 알림 기록 저장 실패: {record_err}",
                            f"⚠️ Failed to record notification state: {record_err}",
                        ))

            return llm_result, history

    except Exception as e:
        print(i18n.localize(f"❌ 오류 발생: {e}", f"❌ Error occurred: {e}"))
        return "ERROR", []


async def autonomous_heartbeat():
    target_app = getattr(shared_env, "app", None)
    if not target_app:
        return
    shared_heartbeat_status = target_app.bot_data.get('heartbeat_status')
    
    if not shared_heartbeat_status or shared_heartbeat_status.value is False:
        return
    
    if not os.path.exists("agent_mission.md"):
        return

    with open("agent_mission.md", "r", encoding="utf-8") as f:
        base_mission_text = f.read()

    now = datetime.now()
    current_date_str = now.strftime("%Y-%m-%d (%A) %H:%M:%S")
    
    # Check whether it's a weekend or a Korean public holiday
    is_weekend = now.weekday() >= 5  # 5: Saturday, 6: Sunday
    holiday_info = "Weekday (no holiday)"

    try:
        kr_holidays = holidays.KR(years=now.year)
        if now.date() in kr_holidays:
            holiday_name = kr_holidays.get(now.date())
            holiday_info = f"Public holiday ({holiday_name})"
        elif is_weekend:
            holiday_info = f"Weekend ({now.strftime('%A')})"
    except Exception as e:
        if is_weekend:
            holiday_info = f"Weekend ({now.strftime('%A')})"

    user_id = ALLOWED_USERS[0]

    try:
        logs_text = await wiki_graph.get_user_logs(str(user_id), limit=50)
    except Exception as e:
        print(i18n.localize(
            f"⚠️ [Heartbeat] 사용자 로그 조회 실패: {e}",
            f"⚠️ [Heartbeat] Failed to load user logs: {e}",
        ))
        logs_text = ""

    triage = await triage_heartbeat(base_mission_text, logs_text, holiday_info, now, user_id=user_id)
    if not triage.get("should_act"):
        _log_heartbeat_event("triage_skip", user_id)
        print(i18n.localize(
            "🧭 [Heartbeat] Nimble 판단: 지금 알릴 정보가 없어 이번 주기를 건너뜁니다.",
            "🧭 [Heartbeat] Nimble triage: nothing needs delivery now; skipping this cycle.",
        ))
        return

    candidates = triage.get("candidates") or []
    sent = triage.get("sent") or []
    print(i18n.localize(
        f"🧭 [Heartbeat] Nimble 트리거: {triage.get('action_type')} (focus={triage.get('focus_key')})",
        f"🧭 [Heartbeat] Nimble trigger: {triage.get('action_type')} (focus={triage.get('focus_key')})",
    ))
    logs_context = "\n".join(
        f"- ({item['target_date']}) {(item.get('content') or '')[:500]}"
        for item in candidates[:8]
    ) or "(No user logs requiring attention for today/tomorrow.)"
    already_context = "\n".join(
        f"- {(item.get('summary') or '')[:300]}"
        for item in sent[-8:] if item.get("summary")
    ) or "(None)"

    focus_key = triage.get("focus_key")
    focus_note = ""
    if focus_key:
        focus = next((item for item in candidates if item["key"] == focus_key), None)
        if focus:
            focus_note = f"\n- Nimble focus: ({focus['target_date']}) {focus['content'][:500]}"

    morning_brief_context = (
        "already delivered (never repeat a general weather/schedule briefing)"
        if triage.get("morning_brief_already_delivered")
        else "not delivered yet"
    )

    mission_text = agent_playbook.compose_prompt(base_mission_text, "heartbeat")

    action_prompt = f"""{mission_text}

[HEARTBEAT CONTEXT]
- Current time: {current_date_str}
- Today's date type: {holiday_info}
- Nimble trigger: {triage.get('action_type', 'FALLBACK')}
- Morning brief: {morning_brief_context}
- User logs needing attention:
{logs_context}{focus_note}
- Already notified today (never repeat these):
{already_context}

[HEARTBEAT TASK]
Check the mission and the context above, using the available tools when needed, and decide whether the user must be informed right now.
- Only deliver genuinely new, timely, or actionable information. Do not produce a generic morning briefing, weather recap, or a full list of today's tasks.
- Respect the mission schedule and weekend/holiday rules.
- Never create future scheduled tasks; only report what is needed at this moment.
- If there is nothing new or necessary to tell the user, output exactly [NO_REPORT] and nothing else.
- If there is something to tell, write a concise Telegram message. At the very end add one line:
  [NOTIFY_SUMMARY: <one-line summary, max 200 chars, no brackets>]

{i18n.output_language_directive()}
"""

    result, _ = await process_autonomus_task(
        action_prompt,
        MODEL_HEARTBEAT,
        [user_id],
        final_result=False,
        tools=WEB_TOOLS + ETC_TOOLS + WIKI_TOOLS + WEATHER_TOOLS + TOOLS_ANALYSIS_STOCKS,
        history=[],
    )

    if not result or result == "ERROR":
        _log_heartbeat_event("no_result", user_id)
        print(i18n.localize(
            "🧭 [Heartbeat] LLM 결과가 없어 전송하지 않습니다.",
            "🧭 [Heartbeat] No LLM result; nothing to send.",
        ))
        return
    if "[NO_REPORT]" in result.upper():
        _log_heartbeat_event("no_report", user_id)
        print(i18n.localize(
            "🧭 [Heartbeat] 보고할 내용이 없다고 판단했습니다.",
            "🧭 [Heartbeat] The agent decided there is nothing to report.",
        ))
        return

    message, notify_summary = split_notification_metadata(result)
    if not message or "[NO_REPORT]" in message.upper():
        _log_heartbeat_event("empty_message", user_id)
        return

    if not await should_send_notification(message, now, user_id=user_id):
        _log_heartbeat_event("duplicate_skip", user_id, notify_summary or message)
        return

    try:
        await send_telegram_message(target_app.bot, user_id, message)
        record_notification(
            message,
            focus_key=focus_key,
            source="heartbeat",
            now=now,
            summary=notify_summary,
            user_id=user_id,
        )
        _log_heartbeat_event("sent", user_id, notify_summary or message)
        print(i18n.localize(
            "✅ [Heartbeat] 새 정보를 전송하고 당일 알림 기록에 저장했습니다.",
            "✅ [Heartbeat] Sent new information and recorded it for today.",
        ))
    except Exception as send_err:
        _log_heartbeat_event("send_failed", user_id)
        print(i18n.localize(
            f"❌ [{user_id}] 메시지 전송 실패: {send_err}",
            f"❌ [{user_id}] Failed to send message: {send_err}",
        ))


async def process_schedule():
    if getattr(shared_env, "TASK_JOB_RUNNING", False):
        print(i18n.localize("⚠️ 이전 스케줄 작업이 아직 완료되지 않았습니다. 이번 실행은 건너뜁니다.", "⚠️ The previous scheduled task is not complete yet. Skipping this run."))
        return
    
    shared_env.TASK_JOB_RUNNING = True
    
    try:
        await process_schedule_task("Requirements", "Wait for Review", reply_to_user_id=False)
        await process_schedule_review_task("Wait for Review", reply_to_user_id=False)
    except Exception as e:
        print(i18n.localize(f"❌ 스케줄 작업 중 오류 발생: {e}", f"❌ Error occurred during the scheduled task: {e}"))
    finally:
        shared_env.TASK_JOB_RUNNING = False


async def process_development_schedule():
    if getattr(shared_env, "TASK_DEVELOPMENT_JOB_RUNNING", False):
        print(i18n.localize("⚠️ 이전 스케줄 작업이 아직 완료되지 않았습니다. 이번 실행은 건너뜁니다.", "⚠️ The previous scheduled task is not complete yet. Skipping this run."))
        return

    target_app = getattr(shared_env, "app", None)
    if target_app:
        handler = target_app.bot_data.get('wiki_handler')
        if handler:
            await handler.refresh_index_page()

    shared_env.TASK_DEVELOPMENT_JOB_RUNNING = True
    
    try:
        await process_code_update_task("Code")
    except Exception as e:
        print(i18n.localize(f"❌ 스케줄 작업 중 오류 발생: {e}", f"❌ Error occurred during the scheduled task: {e}"))
    finally:
        shared_env.TASK_DEVELOPMENT_JOB_RUNNING = False
