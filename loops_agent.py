"""
LOOPS.md: Field Notes on Agents That Run for Days
Based on Andrej Karpathy's principles for stable long-running agent systems.

Core Principles Implemented:
I.   Write the Loop, Not the Prompt
II.  Separate the Roles (Planner, Generator, Evaluator)
III. Negotiate the Contract First
IV.  Write to Disk, Not to Context
V.   Let the Loop Restart
VI.  Score the Subjective
VII. Read the Traces
VIII. Delete the Harness
IX.  The Bottleneck Always Moves
"""

import asyncio
import copy
import inspect
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple

from chat_agent_tools import *

from shared_env import *

from tool_validator import validated_execute_tool
from chrome_background import STARTED_SENTINEL

import i18n

# =================================================================
# Mapping for execution
# =================================================================

TOOL_MAP = {
    "start_chrome_task": start_chrome_task,
    "safe_bash": safe_bash,
    "read_file": read_file,
    "write_file": write_file,
    "list_dir": list_dir,
    "web_search": web_search,
    "read_web": read_web,
    "send_email": send_email,
    "analyze_swing_video": analyze_swing_video,
    "save_expense_to_db": save_expense_to_db,
    "get_expense_list_direct": get_expense_list_direct,
    "update_expense_in_db": update_expense_in_db,
    "delete_expense_from_db": delete_expense_from_db,
    "add_bot_schedule": add_bot_schedule,
    "remove_bot_schedule": remove_bot_schedule,
    "get_bot_schedules": get_bot_schedules,
    "create_notion_page_with_status": create_notion_page_with_status,
    "get_notion_pages_by_status": get_notion_pages_by_status,
    "update_notion_page_status_and_content": update_notion_page_status_and_content,
    "delete_notion_page": delete_notion_page,
    "get_wiki_detail": get_wiki_detail,
    # "search_messages": google_tool.search_messages,
    # "send_email": google_tool.send_email,
    # "get_upcoming_events": google_tool.get_upcoming_events,
    # "create_calendar_event": google_tool.create_event,
    "calendar_control": calendar_control,
    "get_weather": get_weather.get_weather,
    "get_weekly_weather": get_weather.get_weekly_weather,
    **get_ingredient_services_function_map(),
    "get_stock_summary": get_stock_summary,
    "get_place_info": place_explorer.get_place_info,
}


# =================================================================
# [LOOPS CONFIG]
# =================================================================
LOOPS_STATE_DIR = "trace_logs"
CONTRACT_FILE = f"{LOOPS_STATE_DIR}/contract.md"
PROGRESS_FILE = f"{LOOPS_STATE_DIR}/progress.md"
TRACE_FILE = f"{LOOPS_STATE_DIR}/trace.log"
MAX_ITERATIONS_PER_TASK = 8
MAX_CONTRACT_NEGOTIATION_ROUNDS = 3
MAX_TOOL_CALLS_PER_ITERATION = 3

# [FALLOVER CONFIG] - Principle: Last Resort Fallback
# Maximum evaluation rejections before harness forces approval
MAX_EVALUATION_REJECTIONS_BEFORE_FALLBACK = 3


# =================================================================
# [TRACE LOGGER] - Principle VII: Read the Traces
# =================================================================
class TraceLogger:
    """Append-only trace logger for debugging agent behavior."""

    @staticmethod
    def log(entry: dict, session_id: str = "default"):
        """Log a raw trace entry to disk."""
        os.makedirs(LOOPS_STATE_DIR, exist_ok=True)
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        trace_line = json.dumps({
            "timestamp": timestamp,
            "session": session_id,
            **entry
        }, ensure_ascii=False) + "\n"
        with open(TRACE_FILE, "a", encoding="utf-8") as f:
            f.write(trace_line)

    @staticmethod
    def log_conversation(role: str, content: str, session_id: str = "default"):
        """Log a conversation turn."""
        TraceLogger.log({
            "type": "conversation",
            "role": role,
            "content": content[:500]  # Truncate for readability
        }, session_id)

    @staticmethod
    def log_tool_call(tool_name: str, args: dict, result: str, session_id: str = "default"):
        """Log a tool call and its result."""
        TraceLogger.log({
            "type": "tool_call",
            "tool": tool_name,
            "args": str(args)[:200],
            "result": str(result)[:200]
        }, session_id)

    @staticmethod
    def log_error(error: str, session_id: str = "default"):
        """Log an error."""
        TraceLogger.log({
            "type": "error",
            "error": str(error)
        }, session_id)


# =================================================================
# [DISK STATE MANAGER] - Principle IV: Write to Disk, Not to Context
# =================================================================
class DiskStateManager:
    """Manages state files on disk for fault tolerance."""

    @staticmethod
    def init_state_dir():
        """Initialize the state directory and files if they don't exist."""
        os.makedirs(LOOPS_STATE_DIR, exist_ok=True)
        if not Path(CONTRACT_FILE).exists():
            with open(CONTRACT_FILE, "w", encoding="utf-8") as f:
                f.write("# Contract\n\nNo active contract.\n")
        if not Path(PROGRESS_FILE).exists():
            with open(PROGRESS_FILE, "w", encoding="utf-8") as f:
                f.write(f"# Progress Log\n\nCreated: {datetime.now()}\n")

    @staticmethod
    def save_contract(contract: dict):
        """Save a negotiated contract to disk as Markdown."""
        os.makedirs(LOOPS_STATE_DIR, exist_ok=True)
        with open(CONTRACT_FILE, "w", encoding="utf-8") as f:
            f.write("# Contract\n\n")
            f.write(f"**Task**: {contract.get('task', 'N/A')}\n\n")
            f.write(f"**Created**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n")
            f.write("## Checklist\n\n")
            for i, item in enumerate(contract.get('checklist', []), 1):
                f.write(f"- [ ] {item}\n")
            f.write("\n## Test Cases\n\n")
            for i, tc in enumerate(contract.get('test_cases', []), 1):
                f.write(f"{i}. {tc}\n")
            f.write("\n## Success Criteria\n\n")
            f.write(contract.get('success_criteria', 'N/A') + "\n")

    @staticmethod
    def load_contract() -> dict:
        """Load the current contract from disk."""
        if not Path(CONTRACT_FILE).exists():
            return {}
        with open(CONTRACT_FILE, "r", encoding="utf-8") as f:
            return {"raw": f.read()}

    @staticmethod
    def append_progress(step: str, op: str = "op", title: str = ""):
        """Append a progress entry to the progress log (append-only)."""
        os.makedirs(LOOPS_STATE_DIR, exist_ok=True)
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(PROGRESS_FILE, "a", encoding="utf-8") as f:
            f.write(f"## [{timestamp}] {op} | {title or step}\n")
            f.write(f"{step}\n\n")

    @staticmethod
    def load_progress() -> str:
        """Load the full progress log."""
        if not Path(PROGRESS_FILE).exists():
            return ""
        with open(PROGRESS_FILE, "r", encoding="utf-8") as f:
            return f.read()

    @staticmethod
    def reset_state():
        """Reset state files for a fresh start (Principle V: Let the Loop Restart)."""
        DiskStateManager.init_state_dir()
        TraceLogger.log({"type": "reset", "message": "State reset for fresh start"})


# =================================================================
# [JSON PARSER UTILITY] - Robust JSON extraction
# =================================================================
def extract_json_from_response(content: str, required_key: str = None) -> Optional[dict]:
    """
    Robust JSON extraction with multiple strategies.
    Handles nested structures, code blocks, and malformed JSON.
    """

    # Strategy 1: Find JSON in code blocks first
    code_block_matches = re.findall(r'```(?:json)?\s*(\{.*?\})\s*```', content, re.DOTALL)
    for match in code_block_matches:
        try:
            parsed = json.loads(match)
            if isinstance(parsed, dict):
                if required_key is None or required_key in parsed:
                    return parsed
        except json.JSONDecodeError:
            continue

    # Strategy 2: Find JSON by counting brace depth (handles arbitrary nesting)
    start_idx = content.find("{")
    if start_idx >= 0:
        depth = 0
        end_idx = start_idx
        for i in range(start_idx, len(content)):
            if content[i] == "{":
                depth += 1
            elif content[i] == "}":
                depth -= 1
                if depth == 0:
                    end_idx = i
                    break
        candidate = content[start_idx:end_idx+1]
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                if required_key is None or required_key in parsed:
                    return parsed
        except json.JSONDecodeError:
            pass

    # Strategy 3: Try to find smaller JSON objects with up to 3 levels of nesting
    json_matches = re.findall(r'\{[^{}]*(?:\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}[^{}]*)*\}', content, re.DOTALL)
    for match in json_matches:
        try:
            parsed = json.loads(match)
            if isinstance(parsed, dict):
                if required_key is None or required_key in parsed:
                    return parsed
        except json.JSONDecodeError:
            continue

    return None


# =================================================================
# [PLANNER] - Principle II: Separate the Roles
# =================================================================
class Planner:
    """
    Responsible for breaking down user requests into executable tasks.
    Does NOT generate code or evaluate results.
    """

    @staticmethod
    async def create_plan(user_input: str, session_id: str = "default") -> dict:
        """
        Analyze user input and create a structured plan with tasks.
        Returns a plan dict with tasks, context, and metadata.
        """
        TraceLogger.log({
            "type": "planner",
            "action": "create_plan",
            "input": user_input[:200]
        }, session_id)

        planner_prompt = f"""You are a PLANNER AI. Your ONLY job is to break down user requests into actionable, verifiable tasks.

Rules:
1. Analyze the request thoroughly
2. Break it into small, sequential, verifiable steps
3. Define clear success criteria for each step
4. Output ONLY valid JSON

User Request: "{user_input}"

Output format (JSON only):
{{
    "summary": "One-line summary of the task",
    "tasks": [
        {{
            "name": "Task name",
            "description": "What to do",
            "verification": "How to verify it's done correctly"
        }}
    ],
    "success_criteria": "Overall criteria for task completion"
}}
"""

        try:
            response = await asyncio.to_thread(
                client.chat,
                model=PLANNER_MODEL,
                messages=[{"role": "user", "content": planner_prompt}],
                options={"temperature": 0.1}
            )
            content = response['message']['content']

            plan = extract_json_from_response(content)

            if plan is not None:
                TraceLogger.log_conversation("planner", json.dumps(plan, ensure_ascii=False), session_id)
                return plan
            else:
                # Fallback: treat entire input as single task
                return {
                    "summary": user_input,
                    "tasks": [{"name": user_input, "description": user_input, "verification": "User satisfaction"}],
                    "success_criteria": "Task completed successfully"
                }
        except Exception as e:
            TraceLogger.log_error(f"Planning failed: {e}", session_id)
            return {
                "summary": user_input,
                "tasks": [{"name": user_input, "description": user_input, "verification": "User satisfaction"}],
                "success_criteria": "Task completed successfully"
            }


# =================================================================
# [GENERATOR] - Principle II: Separate the Roles
# =================================================================
class Generator:
    """
    Responsible for executing tasks and generating outputs.
    Does NOT plan or evaluate. Only generates based on contracts.
    """

    @staticmethod
    async def execute_task(
        task: dict,
        contract: dict,
        history: list,
        model: str,
        status_msg=None,
        user_id: int = None,
        session_id: str = "default"
    ) -> Tuple[str, list]:
        """
        Execute a single task using the ReAct loop.
        Returns (result, updated_history).
        """
        TraceLogger.log({
            "type": "generator",
            "action": "execute_task",
            "task": task.get("name", "unknown")
        }, session_id)

        now = datetime.now()
        current_date_str = now.strftime("%Y-%m-%d (%A) %H:%M:%S")

        # [OPTIMIZATION] Knowledge Graph Subgraph Extraction
        # Extract relevant subgraph from Neo4j based on task description for context-rich, lightweight prompt
        kg_subgraph_text = ""
        try:
            from chat_graph_wiki_manager import WikiGraph
            graph = WikiGraph()
            task_desc = task.get("description", task.get("name", ""))
            # Use the full task description as seed keywords for 2-hop traversal
            subgraph_results = await graph.get_related_context_2hop([task_desc], scope = "global")
            if subgraph_results:
                kg_subgraph_text = f"\n## Relevant Knowledge Graph Subgraph (2-hop)\nThe following knowledge graph context was extracted based on your task description. Use this as supporting context.\n{subgraph_results}\n"
        except Exception as e:
            # Graceful degradation: KG failure should not block task execution
            kg_subgraph_text = f"\n## Knowledge Graph Subgraph\n(Extraction skipped due to error: {e})\n"

        mem_context = await ChatMemory.load_context(user_id or 0, task.get("description", ""))

        # Build system prompt with contract context and KG subgraph
        contract_raw = DiskStateManager.load_contract().get("raw", "No contract loaded.")
        system_prompt = f"""You are a GENERATOR AI for Ernie and Rachel.
Current Time: {current_date_str}
Current Context: {mem_context}
{kg_subgraph_text}## Active Contract
{contract_raw}

## Current Task
Name: {task.get('name', 'N/A')}
Description: {task.get('description', 'N/A')}
Verification: {task.get('verification', 'N/A')}

Rules:
1. ReAct Mode: Think -> Call Tools -> Observe -> Final Answer
2. Follow the contract strictly
3. Use tools to accomplish the task - BUT limit tool calls to {MAX_TOOL_CALLS_PER_ITERATION} per turn
4. After gathering information from tools, ALWAYS synthesize the results into a comprehensive analysis
5. Do NOT just repeat or concatenate tool results - analyze, summarize, and provide insights
6. Language: {i18n.output_language_directive()} Keep technical logs in English.
7. If you need to save files, use the write_file tool
8. Browser Tasks: For ANY request that needs a real browser (open a URL, click, type,
   log in, scrape a dynamic page), call `start_chrome_task` with the complete goal.
   Do NOT call chrome-devtools tools directly. The final result is delivered to the
   user's chat when the background job finishes.
9. When doing research: search 2-3 times, read key sources, then write your analysis
"""

        user_msg = {"role": "user", "content": task.get("description", task.get("name", ""))}
        history.append(user_msg)
        used_tools = []
        tool_call_count_in_current_iteration = 0

        iteration = 0
        async with get_llm_locks()["studio"]:
            while iteration < MAX_ITERATIONS_PER_TASK:
                iteration += 1
                messages = [{"role": "system", "content": system_prompt}] + history[-MAX_HISTORY:]

                # response = await asyncio.to_thread(
                #     client.chat,
                #     model=model,
                #     messages=messages,
                #     tools=TOOLS,
                #     options={"temperature": 0.1}
                # )

                response = await chat_with_fresh_client(messages, MODEL_HEARTBEAT)

                msg = response['message']

                # No tool calls -> final answer
                if not msg.get("tool_calls"):
                    content = msg.get("content", "")
                    TraceLogger.log_conversation("generator", content[:500], session_id)
                    history.append(msg)
                    DiskStateManager.append_progress(content, "result", task.get("name", ""))
                    return content, history

                # Execute tool calls (limit per iteration to prevent infinite loops)
                history.append(msg)
                tool_calls_to_process = msg.get("tool_calls", [])[:MAX_TOOL_CALLS_PER_ITERATION]

                for tool in tool_calls_to_process:
                    tool_call_count_in_current_iteration += 1

                    if hasattr(tool, "function"):
                        t_name = tool.function.name
                        t_args = tool.function.arguments
                    else:
                        t_name = tool["function"]["name"]
                        t_args = tool["function"]["arguments"]

                    used_tools.append(t_name)
                    TraceLogger.log_tool_call(t_name, t_args, "executing", session_id)

                    if t_name in TOOL_MAP:
                        result = await validated_execute_tool(t_name, t_args, TOOL_MAP)
                    else:
                        result = "Error: Tool not found."

                    if str(result).startswith(STARTED_SENTINEL):
                        ack = str(result).split("\n", 1)[1] if "\n" in str(result) else str(result)
                        history.append({
                            "role": "tool",
                            "name": t_name,
                            "content": ack
                        })
                        history.append({"role": "assistant", "content": ack})
                        TraceLogger.log({
                            "type": "loops_agent",
                            "action": "chrome_background_started",
                            "tool": t_name
                        }, session_id)
                        return str(result), history

                    TraceLogger.log_tool_call(t_name, t_args, str(result)[:200], session_id)
                    history.append({
                        "role": "tool",
                        "name": t_name,
                        "content": str(result)
                    })

                # After executing tools, check if we've done enough research and should synthesize
                # Count recent tool results in history
                recent_tool_results = [h for h in history[-8:] if h.get("role") == "tool"]
                if len(recent_tool_results) >= 3 and iteration >= 2:
                    # Force synthesis: add a system hint to produce final answer
                    history.append({
                        "role": "system",
                        "content": "You have gathered enough information from tools. Now synthesize all the research results into a comprehensive analysis. Do NOT make more tool calls - write your final answer based on what you've learned."
                    })

        # Max iterations reached - force a final synthesis from accumulated tool results
        tool_results = [h.get("content", "") for h in history if h.get("role") == "tool"]
        forced_result = f"Research Summary (max iterations reached):\n\n" + "\n\n".join(tool_results[:5])
        TraceLogger.log_conversation("generator", forced_result[:500], session_id)
        history.append({"role": "assistant", "content": forced_result})
        DiskStateManager.append_progress(forced_result, "result", task.get("name", ""))
        return forced_result, history


# =================================================================
# [EVALUATOR] - Principle II: Separate the Roles
# =================================================================
class Evaluator:
    """
    Responsible for evaluating generated outputs against the contract.
    Does NOT plan or generate. Only evaluates.

    **Verification Strategy: Evidence Matching (not Truth Verification)**
    - Instead of asking "Is this statement true?", ask "Does this report stay within the scope of the provided reference data?"
    - Check if citation/formatting conventions are followed
    - Cross-verify claims against the provided data sources
    """

    @staticmethod
    async def evaluate(
        task: dict,
        result: str,
        contract: dict,
        model: str,
        session_id: str = "default",
        reference_data: str = None
    ) -> dict:
        """
        Evaluate if the result meets the contract requirements using evidence matching.
        Returns evaluation dict with pass/fail and feedback.

        Args:
            reference_data: Optional raw data/context that was provided to the generator.
                            The evaluator will verify that the result stays within this data scope.
        """
        TraceLogger.log({
            "type": "evaluator",
            "action": "evaluate",
            "task": task.get("name", "unknown")
        }, session_id)

        # Build reference data section for evidence matching
        if reference_data:
            reference_section = f"""
## Reference Data (for Evidence Matching)
The following data was provided to the generator. Verify that the result stays within this scope.
{reference_data[:3000]}
"""
        else:
            reference_section = """
## Reference Data (for Evidence Matching)
No specific reference data was provided. Focus on format compliance and contract adherence.
"""

        evaluation_prompt = f"""You are an EVALUATOR AI. Your ONLY job is to perform FORMAT-BASED CROSS-VERIFICATION, NOT truth verification.

**CRITICAL: Do NOT try to determine if statements are factually true/false. Instead, verify:**

## Contract Requirements
Task: {task.get('name', 'N/A')}
Description: {task.get('description', 'N/A')}
Verification Criteria: {task.get('verification', 'N/A')}

## Generated Result
{result[:2000]}

## Contract Checklist
{chr(10).join(f"- {item}" for item in contract.get('checklist', []))}

{reference_section}

## Evaluation Criteria (Evidence Matching, NOT Truth Verification)

1. **Scope Compliance (40%)**: Does the result stay within the scope of the provided reference data?
    - Are there claims that go beyond what the reference data supports?
    - Is the result derived from the provided data rather than external assumptions?

2. **Format Compliance (30%)**: Does the result follow the required format/citation conventions?
    - Are sources cited properly if required?
    - Is the structure consistent with the contract requirements?

3. **Contract Adherence (30%)**: Does it meet all contract checklist items?
    - Are all deliverables addressed?
    - Are the test cases satisfied?

**Output ONLY valid JSON:**
{{
    "pass": true/false,
    "score": 1-10,
    "feedback": "Specific feedback focusing on scope compliance, format adherence, and contract fulfillment",
    "suggestions": ["suggestion1", "suggestion2"],
    "scope_violations": ["list any claims that exceed reference data scope"],
    "format_issues": ["list any format/citation issues"]
}}
"""

        try:
            async with get_llm_locks()["studio"]:
                response = await chat_with_fresh_client([{"role": "user", "content": evaluation_prompt}], MODEL_HEARTBEAT)

            content = response['message']['content']

            evaluation = extract_json_from_response(content, required_key="pass")

            if evaluation is not None:
                TraceLogger.log_conversation("evaluator", json.dumps(evaluation, ensure_ascii=False), session_id)
                return evaluation
            else:
                return {
                    "pass": False,
                    "score": 0,
                    "feedback": "Could not parse evaluation",
                    "suggestions": [],
                    "scope_violations": [],
                    "format_issues": []
                }
        except Exception as e:
            TraceLogger.log_error(f"Evaluation failed: {e}", session_id)
            return {
                "pass": False,
                "score": 0,
                "feedback": f"Evaluation error: {e}",
                "suggestions": [],
                "scope_violations": [],
                "format_issues": []
            }


# =================================================================
# [CONTRACT NEGOTIATOR] - Principle III: Negotiate the Contract First
# =================================================================
class ContractNegotiator:
    """
    Facilitates contract negotiation between Generator and Evaluator
    before any actual work begins.
    """

    @staticmethod
    async def negotiate_contract(
        plan: dict,
        model: str,
        session_id: str = "default"
    ) -> dict:
        """
        Negotiate a verifiable contract based on the plan.
        Generator proposes, Evaluator reviews, iterate until agreement.
        """
        TraceLogger.log({
            "type": "contract_negotiator",
            "action": "start_negotiation"
        }, session_id)

        # Generator proposes initial contract
        proposer_prompt = f"""You are a Generator proposing a contract for the following task.

Task Summary: {plan.get('summary', 'N/A')}
Tasks:
{chr(10).join(f"- {t.get('name', '')}: {t.get('description', '')}" for t in plan.get('tasks', []))}

Create a verifiable contract with:
1. A clear checklist of deliverables
2. Specific test cases that can verify completion
3. Clear success criteria

Output ONLY valid JSON:
{{
    "task": "Overall task description",
    "checklist": ["deliverable 1", "deliverable 2"],
    "test_cases": ["test case 1", "test case 2"],
    "success_criteria": "Clear criteria for success"
}}
"""

        contract = None
        for round_num in range(MAX_CONTRACT_NEGOTIATION_ROUNDS):
            try:
                # Generator proposes
                async with get_llm_locks()["studio"]:
                    response = await chat_with_fresh_client([{"role": "user", "content": proposer_prompt}], MODEL_HEARTBEAT)

                content = response['message']['content']
                contract = extract_json_from_response(content)

                if contract is None:
                    continue

                # Evaluator reviews
                reviewer_prompt = f"""You are an Evaluator reviewing this proposed contract.

Proposed Contract:
{json.dumps(contract, ensure_ascii=False, indent=2)}

Original Plan:
{json.dumps(plan, ensure_ascii=False, indent=2)}

Review criteria:
1. Are all tasks from the plan covered?
2. Are the test cases specific and verifiable?
3. Are the success criteria clear and measurable?

If the contract is good, respond with: {{"approved": true}}
If improvements are needed, respond with:
{{"approved": false, "feedback": "what to improve", "suggested_changes": ["change1"]}}

Output ONLY valid JSON.
"""

                async with get_llm_locks()["studio"]:
                    review_response = await chat_with_fresh_client([{"role": "user", "content": reviewer_prompt}], MODEL_HEARTBEAT)

                review_content = review_response['message']['content']
                review = extract_json_from_response(review_content, required_key="approved")

                if review is not None and review.get("approved", False):
                    TraceLogger.log({
                        "type": "contract_negotiator",
                        "action": "contract_approved",
                        "round": round_num
                    }, session_id)
                    break
                else:
                    # Incorporate feedback
                    proposer_prompt = f"""Your previous contract proposal received this feedback:
{json.dumps(review, ensure_ascii=False, indent=2) if review else "No feedback parsed."}

Please revise the contract to address the feedback.

Original Plan:
{json.dumps(plan, ensure_ascii=False, indent=2)}

Output ONLY valid JSON with the revised contract:
{{
    "task": "...",
    "checklist": [...],
    "test_cases": [...],
    "success_criteria": "..."
}}
"""
            except Exception as e:
                TraceLogger.log_error(f"Contract negotiation round {round_num} failed: {e}", session_id)
                continue

        # If no contract was approved, use the last proposed one
        if not contract:
            contract = {
                "task": plan.get("summary", "N/A"),
                "checklist": [t.get("description", "") for t in plan.get("tasks", [])],
                "test_cases": [t.get("verification", "") for t in plan.get("tasks", [])],
                "success_criteria": plan.get("success_criteria", "Task completed")
            }

        # Save contract to disk
        DiskStateManager.save_contract(contract)
        DiskStateManager.append_progress("Contract negotiated and saved", "contract", "Contract Negotiation")

        TraceLogger.log({
            "type": "contract_negotiator",
            "action": "contract_finalized",
            "contract": str(contract)[:500]
        }, session_id)

        return contract


# =================================================================
# [LOOPS AGENT] - Main Orchestrator
# =================================================================
class LoopsAgent:
    """
    Main agent orchestrator implementing LOOPS.md principles.

    Flow:
      1. Planner creates plan
      2. ContractNegotiator negotiates contract
      3. For each task:
       a. Generator executes
       b. Evaluator evaluates
       c. If fail and retries < MAX, Generator re-executes with feedback
       d. If retries exhausted, Loop Restarts (Principle V)
       e. If evaluation rejections exceed threshold, harness forces approval (Fallback)
      4. Final summary
    """

    def __init__(self, session_id: str = "default"):
        self.session_id = session_id
        # [NEW] Commit DAG-based snapshot storage for rollback
        # Maps session_id -> {task_index -> {iteration: history_snapshot}}
        self._snapshots: dict[str, dict[int, dict[int, list]]] = {}
        DiskStateManager.init_state_dir()
        TraceLogger.log({
            "type": "loops_agent",
            "action": "initialized",
            "session": session_id
        }, session_id)

    async def run(
        self,
        user_input: str,
        history: list,
        model: str,
        status_msg=None,
        user_id: int = None
    ) -> Tuple[str, list]:
        """
        Main entry point for the LOOPS agent.
        Returns (final_result, updated_history).
        """
        TraceLogger.log({
            "type": "loops_agent",
            "action": "run_started",
            "input": user_input[:200]
        }, self.session_id)

        # Step 1: Planning
        if status_msg:
            try:
                await status_msg.edit_text(i18n.localize("📋 **작업 계획 수립 중...**", "📋 **Creating task plan...**"), parse_mode="Markdown")
            except:
                pass

        plan = await Planner.create_plan(user_input, self.session_id)
        DiskStateManager.append_progress(f"Plan created: {plan.get('summary', 'N/A')}", "plan", "Planning")

        # Step 2: Contract Negotiation
        if status_msg:
            try:
                await status_msg.edit_text(i18n.localize("🤝 **계약 협상 중...**", "🤝 **Negotiating contract...**"), parse_mode="Markdown")
            except:
                pass

        contract = await ContractNegotiator.negotiate_contract(plan, model, self.session_id)

        # Step 3: Execute tasks with evaluation loop
        final_results = []
        for idx, task in enumerate(plan.get("tasks", [])):
            task_result = await self._execute_task_with_evaluation(
                task, contract, history, model, status_msg, user_id, idx
            )

            if str(task_result).startswith(STARTED_SENTINEL):
                ack = (
                    str(task_result).split("\n", 1)[1]
                    if "\n" in str(task_result)
                    else str(task_result)
                )
                DiskStateManager.append_progress(ack, "final", "Chrome Background")
                TraceLogger.log({
                    "type": "loops_agent",
                    "action": "chrome_background_started",
                    "task": task.get("name", "")
                }, self.session_id)
                return ack, history

            final_results.append({
                "task": task.get("name", ""),
                "result": task_result
            })

        # Step 4: Final Summary
        if status_msg:
            try:
                await status_msg.edit_text(i18n.localize("🏁 **모든 작업 완료. 최종 응답 생성 중...**", "🏁 **All tasks complete. Generating final response...**"), parse_mode="Markdown")
            except:
                pass

        summary_prompt = f"""Summarize the following task execution results for the user.

Original Request: {user_input}

Task Results:
{json.dumps(final_results, ensure_ascii=False, indent=2)}

Provide a clear, concise summary in {i18n.output_language_name()}.
"""

        try:
            #  response = await asyncio.to_thread(
            #      client.chat,
            #      model=model,
            #      messages=[{"role": "user", "content": summary_prompt}],
            #      options={"temperature": 0.1}
            #   )
            async with get_llm_locks()["studio"]:
                response = await chat_with_fresh_client([{"role": "user", "content": summary_prompt}], MODEL_HEARTBEAT)

            final_summary = response['message']['content']
        except Exception as e:
            final_summary = f"Summary generation failed: {e}"

        DiskStateManager.append_progress(final_summary, "final", "Final Summary")
        TraceLogger.log({
            "type": "loops_agent",
            "action": "run_completed",
            "summary": final_summary[:200]
        }, self.session_id)

        return final_summary, history

    async def _execute_task_with_evaluation(
        self,
        task: dict,
        contract: dict,
        history: list,
        model: str,
        status_msg=None,
        user_id: int = None,
        task_index: int = 0
    ) -> str:
        """
        Execute a single task with evaluation and retry loop.
        Implements Principle V: Let the Loop Restart.
        Implements Fallback: Force approval after MAX_EVALUATION_REJECTIONS_BEFORE_FALLBACK rejections.
        Implements Commit DAG-based Rollback: Snapshot history before each iteration, rollback on failure.
        """
        total_tasks = len(contract.get('checklist', [1]))
        if total_tasks == 0:
            total_tasks = 1

        iteration = 0
        accumulated_feedback = []
        rejection_count = 0  # Track evaluation rejections for fallback logic

        # Initialize snapshot storage for this task if not exists
        if self.session_id not in self._snapshots:
            self._snapshots[self.session_id] = {}
        if task_index not in self._snapshots[self.session_id]:
            self._snapshots[self.session_id][task_index] = {}

        while iteration < MAX_ITERATIONS_PER_TASK:
            iteration += 1

            if status_msg:
                try:
                    await status_msg.edit_text(
                        i18n.localize(f"🔄 **단계 {task_index + 1} | 시도 {iteration}/{MAX_ITERATIONS_PER_TASK}**\n\n{task.get('name', 'N/A')}", f"🔄 **Step {task_index + 1} | Attempt {iteration}/{MAX_ITERATIONS_PER_TASK}**\n\n{task.get('name', 'N/A')}"),
                        parse_mode="Markdown"
                    )
                except:
                    pass

            DiskStateManager.append_progress(
                f"Executing (attempt {iteration}): {task.get('name', '')}",
                "execute",
                task.get('name', '')
            )

            # [NEW] Create Deepcopy Snapshot before Generator execution
            # This serves as the commit point for rollback on Evaluator failure
            self._snapshots[self.session_id][task_index][iteration] = copy.deepcopy(history)

            # Build feedback context for retries
            feedback_context = ""
            if accumulated_feedback:
                feedback_context = f"""
## Previous Feedback (from attempts {list(range(1, iteration))})
{chr(10).join(f"- {fb}" for fb in accumulated_feedback)}

Address the feedback above in this attempt.
"""

            # Generator executes
            result, history = await Generator.execute_task(
                task, contract, history, model, status_msg, user_id, self.session_id
            )

            if str(result).startswith(STARTED_SENTINEL):
                return result

            # Evaluator evaluates
            evaluation = await Evaluator.evaluate(
                task, result, contract, model, self.session_id
            )

            if evaluation.get("pass", False):
                # [NEW] Clean up snapshot for successful task
                self._snapshots[self.session_id][task_index].pop(iteration, None)

                DiskStateManager.append_progress(
                    f"✅ PASSED: {task.get('name', '')}",
                    "pass",
                    task.get('name', '')
                )
                TraceLogger.log({
                    "type": "task_evaluation",
                    "action": "passed",
                    "task": task.get("name", ""),
                    "score": evaluation.get("score", 0)
                }, self.session_id)
                return result

            # [NEW] Evaluator Failed: Rollback History to Previous Snapshot
            # Pop the current snapshot (it's now invalid due to failure)
            self._snapshots[self.session_id][task_index].pop(iteration, None)

            # Find the last valid snapshot to rollback to (previous iteration)
            last_valid_snapshot = None
            prev_iter_for_log = None
            for prev_iter in range(1, iteration):
                if prev_iter in self._snapshots[self.session_id].get(task_index, {}):
                    last_valid_snapshot = self._snapshots[self.session_id][task_index][prev_iter]
                    prev_iter_for_log = prev_iter
                    break

            # Rollback history to the last valid snapshot (if exists)
            if last_valid_snapshot is not None:
                history[:] = last_valid_snapshot.copy()
                TraceLogger.log({
                    "type": "rollback",
                    "action": "history_rolled_back",
                    "task": task.get("name", ""),
                    "from_iteration": iteration,
                    "to_snapshot_iter": prev_iter_for_log
                }, self.session_id)

            # Failed - accumulate feedback for retry
            rejection_count += 1
            feedback = evaluation.get("feedback", "No feedback provided")
            suggestions = evaluation.get("suggestions", [])
            accumulated_feedback.append(feedback)

            DiskStateManager.append_progress(
                f"❌ FAILED (attempt {iteration}, rejection #{rejection_count}): {feedback}",
                "fail",
                task.get('name', '')
            )

            TraceLogger.log({
                "type": "task_evaluation",
                "action": "failed",
                "task": task.get("name", ""),
                "feedback": feedback,
                "iteration": iteration,
                "rejection_count": rejection_count
            }, self.session_id)

            # [FALLOVER LOGIC] - Last Resort: Force approval after too many rejections
            if rejection_count >= MAX_EVALUATION_REJECTIONS_BEFORE_FALLBACK:
                fallback_note = f"""
⚠️ [HARNESS FALLBACK ACTIVATED]
Evaluation rejected this result {rejection_count} times.
Harness is force-approving the draft to prevent infinite loops.

Original Feedback History:
{chr(10).join(f"- {fb}" for fb in accumulated_feedback)}
"""
                final_result = f"{result}\n\n---\n{fallback_note}"

                TraceLogger.log({
                    "type": "harness_fallback",
                    "action": "force_approved",
                    "task": task.get("name", ""),
                    "rejection_count": rejection_count,
                    "feedback_history": accumulated_feedback
                }, self.session_id)

                DiskStateManager.append_progress(
                    f"⚠️ HARNESS FALLBACK: Force-approved after {rejection_count} rejections",
                    "fallback",
                    task.get('name', '')
                )

                return final_result

            # [NEW] Add ROLLBACK FEEDBACK to system message for retry
            # This informs the Generator that previous attempt was rolled back due to evaluator rejection
            if iteration < MAX_ITERATIONS_PER_TASK:
                rollback_notice = f"[ROLLBACK: Previous attempt was rejected by Evaluator and rolled back.]"
                history.append({
                    "role": "system",
                    "content": f"{rollback_notice} Feedback: {feedback}\nSuggestions: {', '.join(suggestions[:3]) if suggestions else 'None'}\nPlease retry, addressing this feedback with a different approach."
                })

        # Clean up snapshots for this task after loop completes
        self._snapshots[self.session_id].pop(task_index, None)

        # If max iterations reached without fallback trigger, return last result with failure note
        TraceLogger.log({
            "type": "task_restart",
            "action": "max_iterations_reached",
            "task": task.get("name", "")
        }, self.session_id)
        return f"[MAX RETRIES REACHED] Last result: {result}\n\nFeedback: {chr(10).join(accumulated_feedback)}"

    def restart(self):
        """
        Hard reset for restart (Principle V: Let the Loop Restart).
        Clears temporary state but keeps the contract.
        """
        TraceLogger.log({
            "type": "loops_agent",
            "action": "hard_restart"
        }, self.session_id)
        # [NEW] Clear all snapshots on restart
        self._snapshots.clear()
        # Don't delete contract - that's the source of truth
        DiskStateManager.append_progress("Hard restart initiated", "restart", "System")


# =================================================================
# [LEGACY COMPATIBILITY WRAPPER]
# =================================================================
async def run_loops_agent(
    user_input: str,
    history: list,
    status_msg=None,
    model: str = MODEL,
    user_id: int = None,
    session_id: str = "default"
) -> Tuple[str, list]:
    """
    Convenience wrapper to run the LOOPS agent.
    Compatible with the existing run_managed_agent signature.
    """
    agent = LoopsAgent(session_id)
    return await agent.run(user_input, history, model, status_msg, user_id)


# =================================================================
# [STANDALONE TEST]
# =================================================================
if __name__ == "__main__":
    async def main():
        agent = LoopsAgent("test_session")
        result, _ = await agent.run(
            "Hello, please demonstrate your capabilities.",
            [],
            MODEL
        )
        print(f"\n\nFinal Result:\n{result}")

    asyncio.run(main())