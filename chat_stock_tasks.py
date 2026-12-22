"""
chat_stock_tasks.py
===================
Autonomous Stock Market Analysis and Heartbeat Tasks
Implements dynamic target extraction, parallel multi-slot valuation, and automated trading execution.
"""

import os
import re
import json
import inspect
import asyncio
from datetime import datetime

import shared_env
from shared_env import *
from chat_agent_tools import *
from chat_tool_map import TOOL_MAP
from chat_tasks import process_autonomus_task
from tool_validator import validated_execute_tool
from stock_information.stock_functions import *
import agent_playbook
import i18n

MAX_TOOL_ITERATIONS = 10  # Max tool call iterations (prevent infinite loop)
 
async def process_parallel_single_stock_task(request_text: str, model=None, tools=None):
    """
    Dedicated function for parallel processing:
    - Does not use AsyncProcessLock (directly uses N parallel slots of the Ollama/LLM server)
    - Uses an independent single-session history instead of mixing shared app.user_data history
    """
    stock_cfg = get_agent_config("stock")
    if tools is None:
        tools = shared_env.TOOLS
    if model is None:
        model = stock_cfg.model
 
    now = datetime.now()
    current_date_str = now.strftime("%Y-%m-%d (%A) %H:%M:%S")
    session_id = f"stock_automation_{int(now.timestamp())}_{os.getpid()}"
 
    system_prompt = f"""You are a professional AI agent for Ernie and Rachel.
Current Time: {current_date_str}
 
Rules:
1. ReAct Mode: Think (internal) -> Call Tools -> Observe -> Final Answer.
2. Quality: You are a Lead Test Engineer.
3. Language: {i18n.output_language_directive()} Keep technical logs in English.
4. Tool Discipline: Once a tool has been called successfully and its result observed,
   do NOT call the same tool with the same arguments again. Summarize the result instead.
5. Conciseness: Do NOT repeat the same sentence or phrase. Keep the 'REASON' concise, logical, and under 3-4 sentences.
"""
    used_tools_in_session = []
 
    user_msg = {"role": "user", "content": request_text}
    prior_history = []
    current_turn = [user_msg]
 
    active_tools = tools
    last_tool_signature = None
    iteration = 0
 
    while True:
        # iteration += 1
 
        # # FIX #2: Infinite loop guard
        if iteration > MAX_TOOL_ITERATIONS:
            return "⚠️ 툴 호출이 반복되어 강제 종료했습니다. 잠시 후 다시 시도해주세요."
 
        messages = (
            [{"role": "system", "content": system_prompt}]
            + prior_history[-MAX_HISTORY:]
            + current_turn
        )
 
        # FIX #5: Fallback when the model doesn't support tools (function calling) and errors
        # Retry once without tools (safety net when swapping models)
        try:
            response = await chat_with_fresh_client(
                messages=messages,
                model=model,
                agent_name="stock",
                tools=active_tools,
                session_id=session_id
            )
        except Exception:
            if active_tools:
                active_tools = None
                response = await chat_with_fresh_client(
                    messages=messages,
                    model=model,
                    agent_name="stock",
                    tools=None,
                    session_id=session_id
                )
            else:
                raise
 
        msg = response['message']
        content = msg.get('content', '')
 
        # Manual JSON code block parsing correction (for models that don't support tool_calls
        # or respond with text only)
        if not msg.get("tool_calls") and content:
            json_match = re.search(r'```json\s*(.*?)\s*```', content, re.DOTALL)
            extracted_json = None
            if json_match:
                try:
                    extracted_json = json.loads(json_match.group(1).strip())
                except Exception:
                    pass
            else:
                try:
                    json_match = re.search(r'(\{.*\})', content, re.DOTALL)
                    if json_match:
                        extracted_json = json.loads(json_match.group(1).strip())
                except Exception:
                    pass
 
            if extracted_json and isinstance(extracted_json, dict):
                tool_name = extracted_json.get("tool_name") or extracted_json.get("name")
                params = extracted_json.get("params") or extracted_json.get("arguments") or extracted_json
                if isinstance(tool_name, str) and tool_name.strip():
                    if isinstance(params, dict):
                        params = {k: v for k, v in params.items() if k not in ["tool_name", "name", "params", "arguments"]}
                    msg["tool_calls"] = [{
                        "type": "function",
                        "function": {
                            "name": tool_name.strip(),
                            "arguments": params
                        }
                    }]
 
        if not msg.get("tool_calls"):
            current_turn.append(msg)
            prior_history.extend(current_turn)  # Merge for reference (return value is content only)
            return msg['content']
 
        current_turn.append(msg)
        tool_calls = msg.get("tool_calls")
 
        for tool in tool_calls:
            if hasattr(tool, "function"):
                t_name = tool.function.name
                t_args_raw = tool.function.arguments
            else:
                t_name = tool["function"]["name"]
                t_args_raw = tool["function"]["arguments"]
 
            # FIX #3: Handle models where arguments is a JSON string
            t_args = shared_env._parse_tool_args(t_args_raw)
 
            # FIX #4: Force stop when the same tool + same args is called consecutively
            tool_signature = (t_name, json.dumps(t_args, sort_keys=True, ensure_ascii=False))
            if tool_signature == last_tool_signature:
                stop_msg = f"⚠️ '{t_name}' 툴이 동일한 인자로 반복 호출되어 중단했습니다."
                current_turn.append({"role": "assistant", "content": stop_msg})
                prior_history.extend(current_turn)
                return stop_msg
            last_tool_signature = tool_signature
 
            used_tools_in_session.append(t_name)

            if t_name in TOOL_MAP:
                result = await validated_execute_tool(t_name, t_args, TOOL_MAP)
            else:
                result = "Error: Tool not found."

            current_turn.append({
                "role": "tool",
                "name": t_name,
                "content": str(result)
            })

async def analyze_single_stock_wrapper(stock: dict, mission_text: str, env_info: str) -> dict:
    stock_prompt = f"""
{mission_text}

[Environment Information]
{env_info}

[Target Stock]
- Name: {stock['name']} ({stock['code']})

[Mission]
1. Check the target stock's balance, current price, and fundamental indicators via the query API.
2. Evaluate according to the value-investing trading rules and output in the format below:
   - When a trade is needed: ACTION: BUY/SELL | CODE: {stock['code']} | QTY: quantity | REASON: reason
   - When holding: ACTION: HOLD | CODE: {stock['code']} | REASON: reason for holding

{i18n.output_language_directive()}
"""
    result_text = await process_parallel_single_stock_task(stock_prompt, MODEL_HEARTBEAT)
    return {"stock": stock, "result": result_text}


async def extract_target_stocks(mission_text: str) -> list[dict]:
    """Step 1: Dynamically extract the list of target stocks to analyze from the prompt/mission file"""
    prompt = f"""
[Instructions]
Analyze the mission document below and extract the stock names and stock codes of 'Group A (or target stocks)' that are subject to analysis and trade evaluation.
Respond ONLY with the JSON format below, and never add Markdown code blocks or any other explanation.

[JSON Response Format]
{{
  "targets": [
    {{"code": "6-digit stock code", "name": "stock name"}}
  ]
}}

[Mission File Content]
{mission_text}
"""
    response_text = await process_parallel_single_stock_task(prompt, MODEL_STOCK_HEARTBEAT, tools=TOOLS_ANALYSIS_STOCKS)

    try:
        json_match = re.search(r'\{.*\}', response_text, re.DOTALL)
        if json_match:
            res_json = json.loads(json_match.group(0))
            return res_json.get("targets", [])
    except Exception as e:
        print(i18n.localize(f"⚠️ [extract_target_stocks] JSON 파싱 실패: {e}\nRaw Response: {response_text}", f"⚠️ [extract_target_stocks] JSON parsing failed: {e}\nRaw Response: {response_text}"))

    return []


async def analyze_single_stock(stock: dict, mission_text: str, env_info: str) -> dict:
    """Step 2: Analyze a single dynamically assigned stock in parallel in an 8k independent slot"""
    stock_prompt = f"""
{mission_text}

[Current Environment Information]
{env_info}

[Stock Assigned to This Slot]
- Name: {stock['name']} ({stock['code']})

[Required Guidelines - Buy Stage Branching Rules]
1. Before analysis and evaluation, you MUST call `inquire_domestic_stock_balance` to check the **current holding quantity** and **average purchase price** of {stock['name']}({stock['code']}).
2. **If holding quantity is 0**: treat it as a new entry and evaluate ONLY the '1st buy condition (safety margin of 15% or more discount)'.
3. **If holding quantity is 1 or more**: since it is already held, never apply the 1st buy condition again. Evaluate ONLY the **additional decline rate versus your existing average price (2nd buy if down 10% or more, 3rd buy if down 20% or more)** to decide on staged buying.

[Mission]
1. Check the target stock's balance, current price, and fundamental indicators (ROE, PER/PBR, dividend, etc.) via the query API.
2. According to the value-investing trading rules in the mission file and the [Required Guidelines] above, evaluate safety margin and BUY/SELL/HOLD.
3. Output the result in the format below:
   - When a trade is needed: ACTION: BUY/SELL | CODE: {stock['code']} | QTY: quantity | REASON: reason
   - When holding: ACTION: HOLD | CODE: {stock['code']} | REASON: reason for holding

{i18n.output_language_directive()}
"""
    result_text = await process_parallel_single_stock_task(
        stock_prompt, 
        MODEL_STOCK_HEARTBEAT,
        tools=TOOLS_ANALYSIS_STOCKS
    )
    print(i18n.localize(f"✅ [{stock['name']}] 분석 완료: {result_text}", f"✅ [{stock['name']}] Analysis complete: {result_text}"))
    return {"stock": stock, "result": result_text}


def sanitize_text(text: str, max_repeat: int = 3) -> str:
    """
    Function that prevents context pollution by keeping only the first pattern
    when the same word/phrase (1-20 chars) repeats consecutively
    """
    if not text:
        return ""
    # Detect when the same phrase within 1-20 chars repeats consecutively max_repeat (default 3) or more times
    pattern = r"(.{1,20}?)\1{" + str(max_repeat) + r",}"
    match = re.search(pattern, text)
    if match:
        # Keep only up to the first pattern and truncate the rest
        return text[:match.start() + len(match.group(1))].strip() + i18n.localize("\n[...반복/이상 텍스트 감지되어 자동 절단됨...]", "\n[...repeated/invalid text detected and auto-truncated...]")
    return text.strip()

async def autonomous_stock_heartbeat_dynamic():
    target_app = getattr(shared_env, "app", None)
    if not target_app:
        return
    shared_heartbeat_status = target_app.bot_data.get('heartbeat_status')
    if not shared_heartbeat_status or shared_heartbeat_status.value is False:
        return

    now = datetime.now()
    current_date_str = now.strftime("%Y-%m-%d (%A) %H:%M:%S")
    env_info = i18n.localize(f"현재 시각: {current_date_str}", f"Current time: {current_date_str}")

    try:
        kr_holidays = holidays.KR(years=now.year)
        if now.date() in kr_holidays:
            holiday_name = kr_holidays.get(now.date())
            print(i18n.localize(f"🗓️ 공휴일({holiday_name})이므로 Stock 하트비트 실행을 스킵합니다.", f"🗓️ Skipping Stock heartbeat because it is a holiday ({holiday_name})."))
            return
    except Exception as e:
        print(i18n.localize(f"⚠️ 공휴일 조회 실패: {e}", f"⚠️ Failed to fetch holiday info: {e}"))

    mission_file_path = "agent_stock_mission_buffet.md"
    if not os.path.exists(mission_file_path):
        return

    with open(mission_file_path, "r", encoding="utf-8") as f:
        base_mission_text = f.read()

    async with get_agent_lock("stock"):
        print(i18n.localize("🔍 미션 파일에서 분석 타겟 종목 동적 추출 중...", "🔍 Dynamically extracting target stocks from the mission file..."))
        target_stocks = await extract_target_stocks(base_mission_text)
        
        if not target_stocks:
            print(i18n.localize("⚠️ 분석 대상 종목을 찾지 못했습니다.", "⚠️ No target stocks found for analysis."))
            return

        print(i18n.localize(f"-> 동적 추출된 타겟 종목 ({len(target_stocks)}개): {[s['name'] for s in target_stocks]}", f"-> Dynamically extracted target stocks ({len(target_stocks)}): {[s['name'] for s in target_stocks]}"))
        print(i18n.localize(f"\n🚀 {len(target_stocks)}개 종목에 대한 동적 병렬 분석 시작...", f"\n🚀 Starting dynamic parallel analysis for {len(target_stocks)} stocks..."))
        
        # analysis_tasks = [
        #     analyze_single_stock(stock, mission_text, env_info) 
        #     for stock in target_stocks
        # ]
        
        # parallel_results = await asyncio.gather(*analysis_tasks)

        analysis_blocks = []

        for stock in target_stocks:
        # await is required when calling async functions inside execute_full_stock_valuation
            result = await execute_full_stock_valuation(
                client=shared_env.kis_real_client,
                stock_code=stock['code'],
                stock_name=stock['name'],
                llm_url=shared_env.get_server_host(os.getenv("DECISION_SERVER") or "studio"),
                account_no=shared_env.kis_real_client.cano,
            )
            print(i18n.localize(f"✅ [{stock['name']}] 분석 완료: {result}", f"✅ [{stock['name']}] Analysis complete: {result}"))
            
            # Create text block to merge into Stage 2 prompt
            analysis_blocks.append(
                f"--- [{stock['name']}({stock['code']})] ---\n{result}"
            )

        # 2. Integrate all stocks' analysis results into a single text
        all_analysis_text = "\n\n".join(analysis_blocks)

    # 1. Integrate all stocks' Stage 1 analysis results into one (removed Python regex filtering)
    # cleaned_results = []
    # for item in parallel_results:
    #     # Sanitize repeated phrases to prevent propagation to Stage 2
    #     clean_res = sanitize_text(item.get('result', ''))
    #     cleaned_results.append(
    #         f"--- [{item['stock']['name']}({item['stock']['code']})] ---\n{clean_res}"
    #     )

    # all_analysis_text = "\n\n".join(cleaned_results)

    # 2. Delegate judgment and execution authority to Stage 2 LLM
    mission_text = agent_playbook.compose_prompt(base_mission_text, "stock")
    stage2_executor_prompt = f"""
{mission_text}

[Stage 1 Full Stock Analysis Result (Nimble State)]
{all_analysis_text}

[STAGE 2 MISSION: Final trade decision and order execution]
1. Review the Nimble analysis results of each stock comprehensively and decide whether there is any stock to actually buy/sell.
   - Mandatory trade execution condition: `action_required.choice` must be "YES" and `action_stage.choice` must be "BUY_STAGE_1~3" or "SELL_BUBBLE".
   - If `action_required.choice` is "NO" or `action_stage.choice` is "HOLD", do not proceed with any trade.

2. Only when there is a stock that meets the trade execution condition, call the `execute_planned_stock_order` tool -- NEVER `order_domestic_stock_cash`.
   - Pass stock_code, buy_sell, action_stage (the BUY_STAGE_1/2/3 or SELL_BUBBLE value from Stage 1), price (current price, or 0 for a market order), ord_dvsn and env_dv="real".
   - NEVER pass a quantity. The tool computes the quantity from the live balance and the possible-order API. Any qty you invent will be rejected.
   - If the tool returns ordered=false, do NOT retry with `order_domestic_stock_cash`. Report the tool's reason as-is.

3. If there is no stock to trade:
   - Never call the `order_domestic_stock_cash` tool.
   - Report with the message "All target stocks unmet trading conditions (maintain HOLD)" and summarize the key reasons (e.g., action_required=NO).

4. Reporting rules when an actual order was executed:
   - If you submitted an order via the `order_domestic_stock_cash` tool, never output "All target stocks unmet trading conditions" in the final report.
   - State the stock name, buy/sell type, order quantity, order price, and reason for each completed order.

5. Output Rules:
   - Never repeat the same word, sentence, or meaningless characters.
   - Write the final answer clearly and concisely in 3 sentences or fewer.

{i18n.output_language_directive()}
"""

    final_result, _ = await process_autonomus_task(
        stage2_executor_prompt,
        MODEL_STOCK_HEARTBEAT,
        [ALLOWED_USERS[0]],
        tools=TOOLS_ORDER_STOCKS_STAGE2,
        final_result=True
    )
    print(f"\n[Final Execution Result]\n{final_result}")
