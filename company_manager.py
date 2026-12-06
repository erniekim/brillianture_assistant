import shared_env
from shared_env import *
import json
import re
import os
import inspect
import asyncio
import uuid
from datetime import datetime
from typing import Dict, Any, Optional, Tuple, List
from chat_agent_tools import *
from advanced_html_wiki import AdvancedLLMOrchestrator
from book_mode_manager import BookModeManager
import i18n
import company_agents

COMPANY_TOOL_MAP = {
    "read_file": read_file,
    "write_file": write_file,
    "list_dir": list_dir,
    "web_search": web_search,
    "read_web": read_web,
    "get_wiki_detail": get_wiki_detail,
}


def repair_and_parse_json(json_str: str) -> Optional[Dict[str, Any]]:
    """Utility for normalizing, repairing, and parsing JSON strings"""
    if not json_str or not isinstance(json_str, str):
        return None
    
    clean_str = json_str.strip()
    
    json_match = re.search(r'```json\s*(.*?)\s*```', clean_str, re.DOTALL)
    if json_match:
        clean_str = json_match.group(1).strip()
    else:
        brace_match = re.search(r'(\{.*?\})', clean_str, re.DOTALL)
        if brace_match:
            clean_str = brace_match.group(1).strip()

    try:
        return json.loads(clean_str)
    except json.JSONDecodeError:
        pass

    try:
        return json.loads(clean_str, strict=False)
    except json.JSONDecodeError:
        pass

    try:
        fixed_str = re.sub(r'(?<=[:",\s])"\s*\n', '"', clean_str)
        return json.loads(fixed_str, strict=False)
    except Exception:
        return None


class CompanyManager:
    def __init__(self, model_name: Optional[str] = None, max_concurrent_tasks: int = 2):
        self.model = model_name or get_agent_config("company").model
        self.status_queue = None
        self.local_status_logs: List[str] = []
        self.agents: List[Dict[str, Any]] = []
        self.agents_prompts: Dict[str, str] = {}
        self.ceo_key: str = "ceo"
        self.reload_agents()
        
        # Set number of concurrently running agents (.env MAX_CONCURRENT_TASKS takes precedence, default 2)
        env_concurrent = os.getenv("MAX_CONCURRENT_TASKS")
        self.max_concurrent_tasks = int(env_concurrent) if env_concurrent else max_concurrent_tasks

    def set_status_queue(self, q):
        self.status_queue = q

    def _add_log(self, message: str):
        timestamp = datetime.now().strftime("%H:%M:%S")
        formatted_log = f"[{timestamp}] {message}"
        print(formatted_log)
        
        if self.status_queue:
            try:
                self.status_queue.put(formatted_log)
            except Exception as e:
                print(f"⚠️ [Log Queue Error]: {e}")
        self._update_local(formatted_log)

    def _update_local(self, log: str):
        self.local_status_logs.append(log)
        if len(self.local_status_logs) > 50:
            self.local_status_logs.pop(0)

    def get_current_status(self) -> str:
        if self.status_queue:
            while not self.status_queue.empty():
                try:
                    self._update_local(self.status_queue.get_nowait())
                except Exception:
                    break
        
        if not self.local_status_logs:
            return i18n.localize("현재 대기 중이거나 진행 중인 작업이 없습니다.", "There are no tasks currently waiting or in progress.")
        
        return "\n".join([f"🔹 {log}" for log in self.local_status_logs[-10:]])

    def reload_agents(self):
        """Reload agent definitions from `agents/agents_config.json`.

        When agents are added/removed/edited in web_ui, a separate worker process
        reflects the latest definitions through this method at the next project run.
        """
        try:
            self.agents = company_agents.load_agents()
        except Exception as e:
            print(f"⚠️ [CompanyAgents] Failed to load agents: {e}")
            self.agents = []
        self.agents_prompts = company_agents.get_agent_prompts(self.agents)
        self.ceo_key = company_agents.get_ceo_key(self.agents)

    def _active_role_keys(self) -> List[str]:
        """List of uppercase role keys for enabled agents."""
        return company_agents.get_role_keys(self.agents, enabled_only=True)

    def _worker_role_keys(self) -> List[str]:
        """List of role keys for worker agents (excluding the CEO)."""
        ceo_upper = (self.ceo_key or "ceo").upper()
        return [k for k in self._active_role_keys() if k != ceo_upper]

    def _default_worker_role(self) -> str:
        """Role key to assign by default when no assignee is set."""
        workers = self._worker_role_keys()
        if "PM" in workers:
            return "PM"
        return workers[0] if workers else "PM"

    def _share_capability(self, agent_a: Dict[str, Any], agent_b: Dict[str, Any]) -> bool:
        """Whether two agents share a capability and are interchangeable."""
        caps_a = company_agents.get_capabilities(agent_a)
        caps_b = company_agents.get_capabilities(agent_b)
        if not caps_a or not caps_b:
            return False
        return bool(caps_a & caps_b)

    def _redistribute_tasks(self, kanban_data: Dict[str, Any]) -> bool:
        """Redistribute (load-balance) TODO tasks to other waiting agents with the
        same capability when they concentrate on a particular agent.

        - Only active worker agents (excluding the CEO) are targeted.
        - Load is calculated from each agent's active tasks (TODO + IN_PROGRESS),
          moving tasks only to less busy agents.
        - Each agent keeps at least one TODO task.
        """
        tasks = kanban_data.get("tasks", [])
        workers = [
            a for a in self.agents
            if a.get("enabled", True) and not a.get("is_ceo")
        ]
        if len(workers) < 2:
            return False

        role_by_key = {a["key"].upper(): a for a in workers}

        def _role_of(task: Dict[str, Any]) -> str:
            return str(task.get("assigned_to") or "").upper()

        def _active_load(role: str) -> int:
            return sum(
                1 for t in tasks
                if _role_of(t) == role and t.get("status") in ("TODO", "IN_PROGRESS")
            )

        load = {key: _active_load(key) for key in role_by_key}
        moved_ids = set()
        changed = False

        # Each iteration performs one move with the greatest improvement.
        # (Moves only when load difference >= 2, so it converges; each task moves at most once)
        for _ in range(len(tasks) + 1):
            best = None  # (improvement, task, source_role, target_role)

            for src, agent in role_by_key.items():
                # Keep at least one task with the original assignee
                if load.get(src, 0) <= 1:
                    continue

                candidates = [
                    b for b in workers
                    if b["key"].upper() != src
                    and self._share_capability(agent, b)
                    and load.get(b["key"].upper(), 0) < load.get(src, 0)
                ]
                if not candidates:
                    continue

                target = min(candidates, key=lambda b: load.get(b["key"].upper(), 0))
                target_role = target["key"].upper()
                improvement = load.get(src, 0) - load.get(target_role, 0)

                # A load difference of 1 does not improve balance when moved
                if improvement < 2:
                    continue

                task = next(
                    (
                        t for t in tasks
                        if _role_of(t) == src
                        and t.get("status") == "TODO"
                        and t.get("id") not in moved_ids
                    ),
                    None,
                )
                if task is None:
                    continue

                if best is None or improvement > best[0]:
                    best = (improvement, task, src, target_role)

            if best is None:
                break

            _, task, src, target_role = best
            task["assigned_to"] = target_role
            task["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            task["reassigned_from"] = src
            load[src] = load.get(src, 0) - 1
            load[target_role] = load.get(target_role, 0) + 1
            moved_ids.add(task.get("id"))
            changed = True
            self._add_log(i18n.localize(
                f"⚖️ [CEO] 업무 재분배: [{task.get('id')}] '{task.get('title')}' 담당자를 {src} -> {target_role} 로 조정 (부하 분산)",
                f"⚖️ [CEO] Task rebalanced: [{task.get('id')}] '{task.get('title')}' assignee {src} -> {target_role} (load balancing)",
            ))

        return changed

    def _write_artifact(self, file_path: str, content: str):
        dir_name = os.path.dirname(file_path)
        if dir_name:
            os.makedirs(dir_name, exist_ok=True)
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(content)

    def _read_artifact(self, file_path: str) -> str:
        if not os.path.exists(file_path):
            return ""
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                return f.read()
        except Exception as e:
            self._add_log(i18n.localize(f"⚠️ 파일 읽기 오류 ({file_path}): {e}", f"⚠️ File read error ({file_path}): {e}"))
            return ""

    def _parse_json_safely(self, raw_text: str) -> Optional[Dict[str, Any]]:
        return repair_and_parse_json(raw_text)


    # ==========================================================
    # Helper to retrieve the existing project goal
    # ==========================================================
    def _get_project_goal(self, project_dir: str) -> Optional[str]:
        goal_path = os.path.join(project_dir, "00_GOAL.md")
        if os.path.exists(goal_path):
            existing_goal = self._read_artifact(goal_path)
            if existing_goal:
                return existing_goal.replace("# Project Goal\n\n", "").strip()
        return None
    
    # ==========================================================
    # Search for interrupted unfinished projects (resume only)
    # ==========================================================
    def _find_latest_unfinished_project_dir(self) -> Optional[str]:
        base_dir = "storage/projects"
        if not os.path.exists(base_dir):
            return None
        
        try:
            proj_dirs = [
                os.path.join(base_dir, d) for d in os.listdir(base_dir)
                if os.path.isdir(os.path.join(base_dir, d)) and d.startswith("proj_")
            ]
            # Sort by proj_YYYYMMDD_HHMMSS timestamp descending (newest first)
            proj_dirs.sort(key=lambda x: os.path.basename(x), reverse=True)

            for p_dir in proj_dirs:
                kanban_path = os.path.join(p_dir, "KANBAN_BOARD.json")
                if os.path.exists(kanban_path):
                    kanban_data = self._load_kanban(p_dir)
                    if isinstance(kanban_data, dict):
                        tasks = kanban_data.get("tasks", [])
                        # Check for remaining tasks in UNASSIGNED, TODO, or IN_PROGRESS state
                        unfinished = [
                            t for t in tasks 
                            if isinstance(t, dict) and t.get("status") in ["UNASSIGNED", "TODO", "IN_PROGRESS"]
                        ]
                        if unfinished:
                            return p_dir
        except Exception as e:
            self._add_log(i18n.localize(f"⚠️ [Company] 미완료 프로젝트 검색 중 오류: {e}", f"⚠️ [Company] Error while searching for unfinished projects: {e}"))
        
        return None

    # ==========================================================
    # Kanban dashboard data I/O utilities (condition 1)
    # ==========================================================
    def _get_kanban_paths(self, project_dir: str) -> Tuple[str, str]:
        json_path = os.path.join(project_dir, "KANBAN_BOARD.json")
        md_path = os.path.join(project_dir, "KANBAN_BOARD.md")
        return json_path, md_path

    def _load_kanban(self, project_dir: str) -> Dict[str, Any]:
        json_path, _ = self._get_kanban_paths(project_dir)
        if os.path.exists(json_path):
            try:
                with open(json_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                self._add_log(i18n.localize(f"⚠️ [Kanban] 파싱 오류: {e}", f"⚠️ [Kanban] Parse error: {e}"))
        return {"project_name": "Kanban Workspace", "tasks": []}

    def _save_kanban(self, project_dir: str, kanban_data: Dict[str, Any]) -> None:
        """Save JSON data and auto-generate a readable KANBAN_BOARD.md document"""
        json_path, md_path = self._get_kanban_paths(project_dir)
        self._write_artifact(json_path, json.dumps(kanban_data, indent=2, ensure_ascii=False))
        
        tasks = kanban_data.get("tasks", [])
        unassigned = [t for t in tasks if not t.get("assigned_to") or t.get("status") == "UNASSIGNED"]
        todo = [t for t in tasks if t.get("status") == "TODO" and t.get("assigned_to")]
        in_progress = [t for t in tasks if t.get("status") == "IN_PROGRESS"]
        done = [t for t in tasks if t.get("status") == "DONE"]
        failed = [t for t in tasks if t.get("status") == "FAILED"]

        md_content = i18n.localize("# 📋 칸반 대시보드 (Kanban Dashboard)\n", "# 📋 Kanban Dashboard\n")
        md_content += i18n.localize(f"*최종 갱신: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*\n\n", f"*Last updated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*\n\n")

        md_content += i18n.localize("## 📌 1. 담당자 미할당 (UNASSIGNED - CEO 확인 필요)\n", "## 📌 1. Unassigned (UNASSIGNED - CEO review required)\n")
        if not unassigned:
            md_content += i18n.localize("- *(없음)*\n", "- *(none)*\n")
        for t in unassigned:
            md_content += i18n.localize(f"- **[{t['id']}]** {t['title']} (생성자: {t.get('created_by', 'UNKNOWN')})\n", f"- **[{t['id']}]** {t['title']} (created by: {t.get('created_by', 'UNKNOWN')})\n")

        md_content += i18n.localize("\n## ⏳ 2. 대기 중 (TODO)\n", "\n## ⏳ 2. Pending (TODO)\n")
        if not todo:
            md_content += i18n.localize("- *(없음)*\n", "- *(none)*\n")
        for t in todo:
            md_content += f"- **[{t['id']}]** `[{t['assigned_to']}]` {t['title']}\n"

        md_content += i18n.localize("\n## 🚀 3. 진행 중 (IN_PROGRESS)\n", "\n## 🚀 3. In Progress (IN_PROGRESS)\n")
        if not in_progress:
            md_content += i18n.localize("- *(없음)*\n", "- *(none)*\n")
        for t in in_progress:
            md_content += f"- **[{t['id']}]** `[{t['assigned_to']}]` {t['title']}\n"

        md_content += i18n.localize("\n## ✅ 4. 완료 (DONE)\n", "\n## ✅ 4. Done (DONE)\n")
        if not done:
            md_content += i18n.localize("- *(없음)*\n", "- *(none)*\n")
        for t in done:
            md_content += f"- **[{t['id']}]** `[{t['assigned_to']}]` {t['title']} -> [{t.get('output_file', 'deliverable')}]({t.get('output_file', '')})\n"

        if failed:
            md_content += i18n.localize("\n## ❌ 5. 실패 (FAILED)\n", "\n## ❌ 5. Failed (FAILED)\n")
            for t in failed:
                md_content += f"- **[{t['id']}]** `[{t.get('assigned_to', 'N/A')}]` {t['title']}\n"

        self._write_artifact(md_path, md_content)

    # ==========================================================
    # CEO logic 1: generate new tasks from business goal (improved: receiver removed)
    # ==========================================================
    async def _ceo_generate_tasks_from_goal(
        self, goal: str, project_dir: str, user_id: str, llm_locks
    ) -> List[Dict[str, Any]]:
        server_name = get_agent_config("company").server_name
        report_content = self._read_artifact(os.path.join(project_dir, "PROJECT_REPORT.md"))

        ceo_system = (
            f"{self.agents_prompts.get(self.ceo_key, 'You are the CEO.')}\n\n"
            "You are the Chief Executive Officer (CEO).\n"
            "Analyze the business goal and current status, then decompose the project into actionable tasks for your team.\n"
            "Define explicit sender (task creator/assigner) and worker (assigned_to) for each task.\n"
            f"Available Roles: {', '.join(self._active_role_keys())}.\n\n"
            "OUTPUT FORMAT: ONLY a valid JSON object as below:\n"
            "{\n"
            '  "tasks": [\n'
            "    {\n"
            '      "title": "Task Title",\n'
            '      "instruction": "Detailed instruction...",\n'
            '      "sender": "CEO",\n'
            '      "assigned_to": "RESEARCHER",\n'
            '      "input_files": ["00_GOAL.md"],\n'
            '      "output_file": "02_RESEARCH.md"\n'
            "    }\n"
            "  ]\n"
            "}\n"
        )

        custom_config = StreamingHealthConfig(
            MAX_CONTENT_LENGTH=60000,
            MAX_THINKING_LENGTH=30000,
            MAX_TIMEOUT_RETRIES=1
        )

        user_prompt = f"Business Goal:\n{goal}\n\nCurrent Status/Report:\n{report_content if report_content else 'No report yet'}\n\nGenerate task JSON."

        try:
            async with llm_locks[server_name]:
                res = await chat_with_fresh_client(
                    messages=[
                        {"role": "system", "content": ceo_system},
                        {"role": "user", "content": user_prompt}
                    ],
                    model=self.model,
                    config=custom_config,
                    session_id=f"ceo_gen_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
                )

            raw_content = res.get('message', {}).get('content', '')
            parsed = self._parse_json_safely(raw_content)

            new_tasks = []
            if parsed and "tasks" in parsed and isinstance(parsed["tasks"], list):
                for idx, t in enumerate(parsed["tasks"], 1):
                    task_id = f"TASK-{uuid.uuid4().hex[:4].upper()}"
                    role = t.get("assigned_to", self._default_worker_role()).upper()
                    sender_role = t.get("sender", "CEO").upper()
                    
                    new_tasks.append({
                        "id": task_id,
                        "title": t.get("title", f"Goal Task {idx}"),
                        "instruction": t.get("instruction", ""),
                        "sender": sender_role,          # sender/instruction issuer (e.g. CEO)
                        "assigned_to": role,            # assignee/worker
                        "status": "TODO",
                        "created_by": sender_role,
                        "input_files": t.get("input_files", ["00_GOAL.md"]),
                        "output_file": t.get("output_file", f"0{idx+1}_{role.lower()}.md"),
                        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    })
            else:
                task_id = f"TASK-{uuid.uuid4().hex[:4].upper()}"
                fallback_worker = self._default_worker_role()
                ceo_upper = (self.ceo_key or "ceo").upper()
                new_tasks = [{
                    "id": task_id,
                    "title": "Initial business analysis and requirements definition",
                    "instruction": f"Research and requirements definition to achieve the goal: {goal}",
                    "sender": ceo_upper,
                    "assigned_to": fallback_worker,
                    "status": "TODO",
                    "created_by": ceo_upper,
                    "input_files": ["00_GOAL.md"],
                    "output_file": f"02_{fallback_worker}.md",
                    "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                }]

            return new_tasks
        except Exception as e:
            self._add_log(i18n.localize(f"⚠️ [CEO] 업무 생성 중 오류: {e}", f"⚠️ [CEO] Error while creating tasks: {e}"))
            return []

    # ==========================================================
    # CEO logic 2: review unassigned tasks and assign owners (condition 2)
    # ==========================================================
    async def _ceo_assign_unassigned_tasks(
        self, project_dir: str, kanban_data: Dict[str, Any], user_id: str, llm_locks
    ) -> bool:
        unassigned = [t for t in kanban_data.get("tasks", []) if not t.get("assigned_to") or t.get("status") == "UNASSIGNED"]
        if not unassigned:
            return False

        server_name = get_agent_config("company").server_name
        ceo_system = (
            f"{self.agents_prompts.get(self.ceo_key, 'You are the CEO.')}\n\n"
            "You are the CEO. Review unassigned tasks in the Kanban board and assign an appropriate role to each.\n"
            f"Available Roles: {', '.join(self._worker_role_keys())}.\n\n"
            "OUTPUT FORMAT: ONLY a JSON array as follows:\n"
            "[\n"
            '  {"id": "TASK-1234", "assigned_to": "ARCHITECT"}\n'
            "]\n"
        )

        custom_config = StreamingHealthConfig(
            MAX_CONTENT_LENGTH=60000,
            MAX_THINKING_LENGTH=30000,
            MAX_TIMEOUT_RETRIES=1
        )

        unassigned_info = [
            {"id": t["id"], "title": t["title"], "instruction": t.get("instruction", ""), "created_by": t.get("created_by", "UNKNOWN")}
            for t in unassigned
        ]

        try:
            async with llm_locks[server_name]:
                res = await chat_with_fresh_client(
                    messages=[
                        {"role": "system", "content": ceo_system},
                        {"role": "user", "content": f"Unassigned Tasks:\n{json.dumps(unassigned_info, ensure_ascii=False, indent=2)}"}
                    ],
                    model=self.model,
                    config=custom_config,
                    session_id=f"ceo_assign_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
                )

            raw_content = res.get('message', {}).get('content', '')
            parsed = self._parse_json_safely(raw_content)

            role_map = {}
            if isinstance(parsed, list):
                for item in parsed:
                    if isinstance(item, dict) and "id" in item and "assigned_to" in item:
                        role_map[item["id"]] = item["assigned_to"].upper()
            elif isinstance(parsed, dict) and "assignments" in parsed:
                for item in parsed["assignments"]:
                    if isinstance(item, dict) and "id" in item and "assigned_to" in item:
                        role_map[item["id"]] = item["assigned_to"].upper()

            default_worker = self._default_worker_role()
            for t in unassigned:
                tid = t["id"]
                assigned_role = role_map.get(tid, default_worker)
                t["assigned_to"] = assigned_role
                t["status"] = "TODO"
                t["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                self._add_log(i18n.localize(f"📌 [CEO] 미할당 업무 [{tid}] '{t['title']}' -> 담당자 '{assigned_role}' 지정 완료", f"📌 [CEO] Unassigned task [{tid}] '{t['title']}' -> assigned to '{assigned_role}'"))

            return True
        except Exception as e:
            self._add_log(i18n.localize(f"⚠️ [CEO] 담당자 할당 예외 발생, 기본 담당자 할당: {e}", f"⚠️ [CEO] Exception while assigning roles; falling back to default assignee: {e}"))
            fallback_role = self._default_worker_role()
            for t in unassigned:
                t["assigned_to"] = fallback_role
                t["status"] = "TODO"
                t["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            return False

    # ==========================================================
    # CEO logic 3: register/share comprehensive status report md (caching and parallel optimization)
    # ==========================================================
    async def _ceo_generate_report(
        self, project_dir: str, kanban_data: Dict[str, Any], user_id: str, llm_locks
    ) -> str:
        server_name = get_agent_config("company").server_name
        report_path = os.path.join(project_dir, "PROJECT_REPORT.md")
        master_index_path = os.path.join(project_dir, "MASTER_INDEX.md")
        cache_file_path = os.path.join(project_dir, "TASK_SUMMARIES_CACHE.json")

        tasks = kanban_data.get("tasks", [])
        done_tasks = [t for t in tasks if t.get("status") == "DONE" and t.get("output_file")]
        total_done = len(done_tasks)

        custom_config = StreamingHealthConfig(
            MAX_CONTENT_LENGTH=60000,
            MAX_THINKING_LENGTH=30000,
            MAX_TIMEOUT_RETRIES=1
        )

        # ------------------------------------------------------------------
        # Step 0: load summary cache file
        # ------------------------------------------------------------------
        summary_cache = {}
        if os.path.exists(cache_file_path):
            try:
                with open(cache_file_path, "r", encoding="utf-8") as cf:
                    summary_cache = json.load(cf)
            except Exception:
                summary_cache = {}

        # ------------------------------------------------------------------
        # Step 1 (Map): select new/modified deliverables and summarize in parallel
        # ------------------------------------------------------------------
        map_system = (
            "You are an executive assistant analyst.\n"
            f"Summarize the provided task deliverable content concisely in clear {i18n.output_language_name()}.\n"
            "Focus on core deliverables, key findings, decisions, and outcomes.\n"
            "Keep the summary clear, factual, structured, and under 300 words."
        )

        tasks_to_summarize = []
        for t in done_tasks:
            tid = t.get("id")
            out_file = t.get("output_file")
            fpath = os.path.join(project_dir, out_file) if out_file else None

            if not fpath or not os.path.exists(fpath):
                continue

            current_mtime = os.path.getmtime(fpath)
            cached_item = summary_cache.get(tid)

            # Classify as new summary target only when cache is missing or file mtime changed
            if not cached_item or cached_item.get("mtime") != current_mtime:
                tasks_to_summarize.append((t, fpath, current_mtime))

        # Run LLM summarization only when there are new/modified tasks
        if tasks_to_summarize:
            self._add_log(i18n.localize(f"📊 [CEO] 완료 업무 {total_done}개 중 신규/수정된 {len(tasks_to_summarize)}개 항목 요약 진행...", f"📊 [CEO] Summarizing {len(tasks_to_summarize)} new/updated items out of {total_done} completed tasks..."))

            async def _summarize_single_task(t_item, fpath, mtime):
                content = self._read_artifact(fpath)
                if not content or not content.strip():
                    return t_item.get("id"), None

                if len(content) < 500:
                    summary_text = content.strip()
                else:
                    try:
                        map_user = (
                            f"Task Title: {t_item.get('title')}\n"
                            f"Assignee: {t_item.get('assigned_to')}\n"
                            f"File Path: {t_item.get('output_file')}\n\n"
                            f"Content:\n{content}"
                        )
                        async with llm_locks[server_name]:
                            res = await chat_with_fresh_client(
                                messages=[
                                    {"role": "system", "content": map_system},
                                    {"role": "user", "content": map_user}
                                ],
                                model=self.model,
                                config=custom_config,
                                session_id=f"ceo_map_{t_item.get('id')}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
                            )
                        summary_text = res.get('message', {}).get('content', '').strip()
                    except Exception as e:
                        self._add_log(i18n.localize(f"⚠️ Task '{t_item.get('title')}' 요약 중 오류 발생: {e}", f"⚠️ Error while summarizing task '{t_item.get('title')}': {e}"))
                        summary_text = content[:500] + "..."

                formatted_summary = (
                    f"### Deliverable: [{t_item.get('title')}] ({t_item.get('output_file')})\n"
                    f"- **Assignee**: {t_item.get('assigned_to')}\n"
                    f"- **Status**: DONE\n"
                    f"- **Key Summary**:\n{summary_text}"
                )

                return t_item.get("id"), {
                    "mtime": mtime,
                    "summary": formatted_summary
                }

            # Summarize up to 3 items in parallel
            sum_sem = asyncio.Semaphore(3)
            async def _sem_wrapper(item):
                async with sum_sem:
                    return await _summarize_single_task(*item)

            new_summaries = await asyncio.gather(*[_sem_wrapper(item) for item in tasks_to_summarize])

            # Update cache with new summaries and save file
            for tid, cache_obj in new_summaries:
                if tid and cache_obj:
                    summary_cache[tid] = cache_obj

            self._write_artifact(cache_file_path, json.dumps(summary_cache, indent=2, ensure_ascii=False))
        else:
            if total_done > 0:
                self._add_log(i18n.localize(f"⚡ [CEO] 완료 업무 {total_done}개 캐시 요약 활용 (신규 요약 0건)", f"⚡ [CEO] Using cached summaries for {total_done} completed tasks (0 new summaries)"))

        # Assemble full completed-deliverable summary list from cache
        task_summaries = []
        for t in done_tasks:
            tid = t.get("id")
            if tid in summary_cache and "summary" in summary_cache[tid]:
                task_summaries.append(summary_cache[tid]["summary"])

        deliverables_summary = "\n\n".join(task_summaries) if task_summaries else "No completed deliverables yet."

        # ------------------------------------------------------------------
        # Step 2: slim down Kanban data
        # ------------------------------------------------------------------
        simple_kanban = {
            "total_tasks": len(tasks),
            "status_counts": {},
            "tasks": []
        }
        for t in tasks:
            status = t.get("status", "TODO")
            simple_kanban["status_counts"][status] = simple_kanban["status_counts"].get(status, 0) + 1
            simple_kanban["tasks"].append({
                "id": t.get("id"),
                "title": t.get("title"),
                "status": status,
                "assigned_to": t.get("assigned_to"),
                "output_file": t.get("output_file")
            })

        # ------------------------------------------------------------------
        # Step 3 (Reduce): write CEO's final comprehensive project report
        # ------------------------------------------------------------------
        ceo_system = (
            f"{self.agents_prompts.get(self.ceo_key, 'You are the CEO.')}\n\n"
            "You are the CEO. Synthesize the entire project status into a clear, comprehensive status report (`PROJECT_REPORT.md`).\n"
            "This document is accessible to everyone in every iteration.\n"
            "Include:\n"
            "1. Executive Summary & Goal Progress\n"
            "2. Current Kanban Dashboard Status\n"
            "3. Integrated Findings & Deliverable Map (with relative markdown links)\n"
            "4. Strategic Next Steps\n"
        )

        user_content = (
            f"Current Kanban Overview:\n{json.dumps(simple_kanban, indent=2, ensure_ascii=False)}\n\n"
            f"Summarized Deliverables:\n{deliverables_summary}\n\n"
            "Synthesize and write full Markdown for `PROJECT_REPORT.md`."
        )

        try:
            self._add_log(i18n.localize("🏆 [CEO] 종합 업무 진행 리포트 합성 작성 중 (Reduce)...", "🏆 [CEO] Synthesizing comprehensive project status report (Reduce)..."))
            async with llm_locks[server_name]:
                res = await chat_with_fresh_client(
                    messages=[
                        {"role": "system", "content": ceo_system},
                        {"role": "user", "content": user_content}
                    ],
                    model=self.model,
                    config=custom_config,
                    session_id=f"ceo_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
                )

            refreshed_report = res.get('message', {}).get('content', '')
            if refreshed_report:
                self._write_artifact(report_path, refreshed_report)
                self._write_artifact(master_index_path, refreshed_report)
                self._add_log(i18n.localize("📢 [CEO] 종합 업무 진행 리포트 (`PROJECT_REPORT.md`) 공유 및 갱신 완료", "📢 [CEO] Comprehensive project status report (`PROJECT_REPORT.md`) shared and updated"))
                return refreshed_report
        except Exception as e:
            self._add_log(i18n.localize(f"⚠️ [CEO] 종합 보고서 작성 실패: {e}", f"⚠️ [CEO] Failed to write the comprehensive report: {e}"))

        return i18n.localize("프로젝트 리포트 생성이 완료되었습니다.", "Project report generation is complete.")

    # ==========================================================
    # Worker execution & discovery of additional tasks (conditions 3, 4, 5)
    # ==========================================================
    async def _worker_execute_task(
        self, task: Dict[str, Any], project_dir: str, user_id: str, llm_locks
    ) -> Tuple[str, List[Dict[str, Any]]]:
        server_name = get_agent_config("company").server_name
        role = task.get("assigned_to") or self._default_worker_role()
        out_rel_path = task.get("output_file") or f"{role.lower()}_output.md"
        out_full_path = os.path.join(project_dir, out_rel_path)

        report_content = self._read_artifact(os.path.join(project_dir, "PROJECT_REPORT.md"))

        input_context = f"### TASK INSTRUCTION ###\n{task.get('instruction')}\n\n"
        input_context += "### REFERENCE DOCUMENTS ###\n"
        for in_rel_file in task.get("input_files", []):
            in_full_path = os.path.join(project_dir, in_rel_file)
            file_content = self._read_artifact(in_full_path)
            if file_content:
                input_context += f"\n--- [{in_rel_file}] ---\n{file_content}\n"

        base_persona = self.agents_prompts.get(role.lower(), f"You are a professional {role}.")

        worker_system = (
            f"{base_persona}\n\n"
            "=========================================================\n"
            "📢 [COMPREHENSIVE PROJECT REPORT & CONTEXT]\n"
            f"{report_content if report_content else '(initial comprehensive report)'}\n"
            "=========================================================\n\n"
            "### TASK INPUTS & REFERENCES ###\n"
            f"{input_context}\n\n"
            "### EXECUTION RULES ###\n"
            "1. Complete your task according to the instructions and save your output as a Markdown file (.md).\n"
            f"2. Write output directly to: `{out_full_path}` using `write_file` tool.\n"
            "3. IF during your task processing you identify additional tasks that MUST be done by other roles/departments, append them at the very end of your final response inside a JSON block format:\n"
            "```json\n"
            "{\n"
            '  "additional_tasks": [\n'
            "    {\n"
            '      "title": "New Task Title",\n'
            '      "instruction": "Detailed instruction for the new task",\n'
            '      "suggested_output_file": "0x_FILENAME.md"\n'
            "    }\n"
            "  ]\n"
            "}\n"
            "```\n"
            "Note: Additional tasks will be added to the Kanban board WITHOUT an assigned manager so that the CEO can inspect and assign them.\n"
            f"4. {i18n.output_language_directive()}\n"
        )

        custom_config = StreamingHealthConfig(
            MAX_CONTENT_LENGTH=60000,
            MAX_THINKING_LENGTH=30000,
            MAX_TIMEOUT_RETRIES=1
        )

        try:
            # async with llm_locks[server_name]:
            worker_res_tuple = await run_agent_autonomus_scheduled(
                user_input=task.get("instruction", ""),
                history=[],
                model=self.model,
                tools=shared_env.SHELL_CMD + shared_env.WEB_TOOLS + shared_env.WIKI_TOOLS,
                user_id=user_id,
                health_config=custom_config,
                custom_system_prompt=worker_system
            )

            worker_output = worker_res_tuple[0] if worker_res_tuple else ""

            # Ensure per-area md file is saved (condition 5)
            if not os.path.exists(out_full_path) and worker_output:
                self._write_artifact(out_full_path, worker_output)

            # Register discovered tasks for other owners without an assignee (condition 4)
            new_unassigned_tasks = []
            parsed_json = self._parse_json_safely(worker_output)
            if parsed_json and "additional_tasks" in parsed_json and isinstance(parsed_json["additional_tasks"], list):
                for t_item in parsed_json["additional_tasks"]:
                    if isinstance(t_item, dict) and t_item.get("title"):
                        new_task_id = f"TASK-{uuid.uuid4().hex[:4].upper()}"
                        out_file = t_item.get("suggested_output_file") or t_item.get("output_file") or f"subtask_{new_task_id}.md"
                        new_unassigned_tasks.append({
                            "id": new_task_id,
                            "title": t_item.get("title"),
                            "instruction": t_item.get("instruction", ""),
                            "assigned_to": None,  # No assignee (CEO to assign later)
                            "status": "UNASSIGNED",
                            "created_by": role,
                            "input_files": [out_rel_path],
                            "output_file": out_file,
                            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                        })

            return worker_output, new_unassigned_tasks

        except Exception as e:
            self._add_log(i18n.localize(f"❌ [{role}] 업무 수행 중 Exception 발생: {e}", f"❌ [{role}] Exception while executing task: {e}"))
            return "", []

    # ==========================================================
    # Batch-summarize all .md files under the project and generate final_report.md
    # ==========================================================
    async def generate_final_report(self, project_dir: str, user_id: str = "streamlit_user") -> bool:
        """
        Aggregate all .md files in the project (excluding final_report.md) and generate final_report.md via the CEO LLM.
        LLM locks and API calls are managed internally.
        """
        if not os.path.exists(project_dir):
            self._add_log(i18n.localize("⚠️ 프로젝트 경로가 존재하지 않습니다.", "⚠️ The project path does not exist."))
            return False

        # Collect all markdown files except final_report.md
        md_files = [
            f for f in os.listdir(project_dir)
            if f.endswith(".md") and f != "final_report.md"
        ]
        md_files.sort()

        if not md_files:
            self._add_log(i18n.localize("⚠️ 프로젝트 내 요약할 .md 파일이 존재하지 않습니다.", "⚠️ There are no .md files to summarize in the project."))
            return False

        combined_docs = ""
        for fname in md_files:
            fpath = os.path.join(project_dir, fname)
            content = self._read_artifact(fpath)
            if content:
                combined_docs += f"\n\n=========================================\n"
                combined_docs += f"📄 File: {fname}\n"
                combined_docs += f"=========================================\n"
                combined_docs += content

        ceo_system = (
            f"{self.agents_prompts.get(self.ceo_key, 'You are the CEO.')}\n\n"
            "You are the Chief Executive Officer (CEO).\n"
            "Review ALL project markdown documents generated during this project.\n"
            "Synthesize, consolidate, and clean up all findings, deliverables, architecture, plans, and reports into a single, comprehensive, highly-structured FINAL PROJECT REPORT.\n"
            f"The final report must be written in clear {i18n.output_language_name()}, cleanly formatted in Markdown without duplicate redundant info, providing an executive summary, detailed sub-sections for each topic/domain, and final conclusions.\n"
        )

        # Load LLM locks internally
        from shared_env import get_llm_locks
        llm_locks = get_llm_locks()

        server_name = get_agent_config("company").server_name
        custom_config = StreamingHealthConfig(
            MAX_CONTENT_LENGTH=80000,
            MAX_THINKING_LENGTH=30000,
            MAX_TIMEOUT_RETRIES=1
        )

        user_content = (
            f"Project Path: {project_dir}\n\n"
            f"Collected Markdown Documents:\n{combined_docs}\n\n"
            "Please generate the final comprehensive report (`final_report.md`)."
        )

        try:
            self._add_log(i18n.localize(f"📊 [{os.path.basename(project_dir)}] 최종 통합 리포트 생성 시작 ({len(md_files)}개 .md 분석)...", f"📊 [{os.path.basename(project_dir)}] Starting final integrated report generation (analyzing {len(md_files)} .md files)..."))
            async with llm_locks[server_name]:
                res = await chat_with_fresh_client(
                    messages=[
                        {"role": "system", "content": ceo_system},
                        {"role": "user", "content": user_content}
                    ],
                    model=self.model,
                    config=custom_config,
                    session_id=f"ceo_final_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
                )

            final_content = res.get('message', {}).get('content', '')
            if final_content:
                final_path = os.path.join(project_dir, "final_report.md")
                self._write_artifact(final_path, final_content)
                self._add_log(i18n.localize(f"✅ 최종 통합 리포트 저장 완료: {final_path}", f"✅ Final integrated report saved: {final_path}"))
                return True
        except Exception as e:
            self._add_log(i18n.localize(f"⚠️ [CEO] 최종 리포트 생성 중 오류 발생: {e}", f"⚠️ [CEO] Error while generating the final report: {e}"))
            return False

        return False
    
    # ==========================================================
    # Main project execution pipeline (Kanban loop)
    # ==========================================================
    async def run_company_flow(
        self, 
        user_goal: str, 
        user_id: str, 
        llm_locks, 
        shared_business_mode: Optional[Any] = None,
        resume_project_dir: Optional[str] = None,
        is_new: bool = False  # <--- added is_new parameter
    ) -> str:
        # Reflect agent definitions refreshed from web_ui at each run
        self.reload_agents()

        # 1. Resume handling (only when is_new is False and the directory exists)
        if resume_project_dir and os.path.exists(resume_project_dir) and not is_new:
            project_dir = resume_project_dir
            self._add_log(i18n.localize(f"🔄 [Company] 중단된 프로젝트 재개(Resume) (경로: {project_dir})", f"🔄 [Company] Resuming interrupted project (path: {project_dir})"))
            
            # Restore the existing goal from 00_GOAL.md
            goal_path = os.path.join(project_dir, "00_GOAL.md")
            if os.path.exists(goal_path):
                existing_goal = self._read_artifact(goal_path)
                if existing_goal:
                    user_goal = existing_goal.replace("# Project Goal\n\n", "").strip()

            kanban_data = self._load_kanban(project_dir)
            
            # Auto-reset IN_PROGRESS and FAILED tasks to TODO
            reset_count = 0
            for t in kanban_data.get("tasks", []):
                if t.get("status") in ["IN_PROGRESS", "FAILED"]:
                    t["status"] = "TODO"
                    t["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    reset_count += 1
            
            if reset_count > 0:
                self._add_log(i18n.localize(f"🔄 [Resume] 미완료/실패 작업 {reset_count}건을 'TODO'로 자동 복구했습니다.", f"🔄 [Resume] Automatically reset {reset_count} unfinished/failed task(s) to 'TODO'."))
                self._save_kanban(project_dir, kanban_data)

        # 2. New project execution handling
        else:
            if resume_project_dir:
                project_dir = resume_project_dir
            else:
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                project_dir = f"storage/projects/proj_{timestamp}"
            
            self._add_log(i18n.localize(f"🏢 [Company] 신규 프로젝트 시작 (경로: {project_dir})", f"🏢 [Company] Starting new project (path: {project_dir})"))
            
            goal_path = os.path.join(project_dir, "00_GOAL.md")
            self._write_artifact(goal_path, f"# Project Goal\n\n{user_goal}")

            kanban_data = self._load_kanban(project_dir)
            kanban_data["project_name"] = os.path.basename(project_dir)
            self._save_kanban(project_dir, kanban_data)

        max_cycles = 10
        cycle = 0

        while cycle < max_cycles:
            if shared_business_mode is not None and not shared_business_mode.value:
                self._add_log(i18n.localize("🛑 [Company] shared_business_mode가 False로 변경되어 실행을 중단하고 마무리를 진행합니다.", "🛑 [Company] shared_business_mode changed to False; stopping execution and finalizing."))
                break

            cycle += 1
            self._add_log(i18n.localize(f"🔄 [Company Kanban Loop] 사이클 #{cycle} 진행 중...", f"🔄 [Company Kanban Loop] Running cycle #{cycle}..."))

            kanban_data = self._load_kanban(project_dir)
            all_tasks = kanban_data.get("tasks", [])

            active_tasks = [t for t in all_tasks if t.get("status") in ["UNASSIGNED", "TODO", "IN_PROGRESS"]]
            if not active_tasks:
                self._add_log(i18n.localize("📋 [CEO] 칸반 대시보드에 활성 업무가 없습니다. 비즈니스 골 기반 업무 생성을 시작합니다.", "📋 [CEO] No active tasks on the Kanban board. Starting task generation based on the business goal."))
                new_tasks = await self._ceo_generate_tasks_from_goal(user_goal, project_dir, user_id, llm_locks)
                if new_tasks:
                    kanban_data["tasks"].extend(new_tasks)
                    self._save_kanban(project_dir, kanban_data)
                    all_tasks = kanban_data.get("tasks", [])
                else:
                    self._add_log(i18n.localize("ℹ️ [CEO] 더 이상 생성할 추가 업무가 없어 사이클을 종료합니다.", "ℹ️ [CEO] No further tasks to generate; ending the cycle."))
                    break

            if shared_business_mode is not None and not shared_business_mode.value:
                self._add_log(i18n.localize("🛑 [Company] shared_business_mode가 False로 변경되어 마무리를 진행합니다.", "🛑 [Company] shared_business_mode changed to False; finalizing."))
                break

            unassigned = [t for t in kanban_data.get("tasks", []) if not t.get("assigned_to") or t.get("status") == "UNASSIGNED"]
            if unassigned:
                self._add_log(i18n.localize(f"👑 [CEO] 미할당 업무 {len(unassigned)}건 확인 -> 담당자 지정 절차 진행", f"👑 [CEO] Found {len(unassigned)} unassigned task(s) -> proceeding with role assignment"))
                await self._ceo_assign_unassigned_tasks(project_dir, kanban_data, user_id, llm_locks)
                self._save_kanban(project_dir, kanban_data)

            if shared_business_mode is not None and not shared_business_mode.value:
                self._add_log(i18n.localize("🛑 [Company] shared_business_mode가 False로 변경되어 마무리를 진행합니다.", "🛑 [Company] shared_business_mode changed to False; finalizing."))
                break

            # Rebalance TODO tasks concentrated on one agent to agents with the same capability
            try:
                if self._redistribute_tasks(kanban_data):
                    self._save_kanban(project_dir, kanban_data)
            except Exception as e:
                self._add_log(i18n.localize(f"⚠️ [CEO] 업무 재분배 중 오류: {e}", f"⚠️ [CEO] Error during task rebalancing: {e}"))

            await self._ceo_generate_report(project_dir, kanban_data, user_id, llm_locks)

            todo_tasks = [t for t in kanban_data.get("tasks", []) if t.get("status") == "TODO" and t.get("assigned_to")]
            if not todo_tasks:
                self._add_log(i18n.localize("ℹ️ 현재 처리 대기(TODO) 중인 업무가 없습니다.", "ℹ️ There are no tasks currently pending (TODO)."))
                break

            # ------------------------------------------------------------------
            # 1. Batch extraction logic avoiding duplicate roles
            # Select only tasks of distinct assignees, up to max_concurrent_tasks
            # ------------------------------------------------------------------
            batch_tasks = []
            selected_roles = set()

            for task in todo_tasks:
                role = task.get("assigned_to", "UNKNOWN").upper()
                # Skip if this assignee is already in the batch (avoid duplicate assignees)
                if role in selected_roles:
                    continue
                
                batch_tasks.append(task)
                selected_roles.add(role)

                if len(batch_tasks) >= self.max_concurrent_tasks:
                    break

            if not batch_tasks:
                break

            # 2. Bulk-transition extracted batch tasks to IN_PROGRESS
            for task in batch_tasks:
                task_id = task["id"]
                role = task["assigned_to"]
                title = task["title"]
                self._add_log(i18n.localize(f"🚀 [{role}] 업무 개시 (병렬 실행): [{task_id}] {title}", f"🚀 [{role}] Task started (parallel execution): [{task_id}] {title}"))
                task["status"] = "IN_PROGRESS"
                task["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            
            self._save_kanban(project_dir, kanban_data)

            # 3. Parallel agent execution using asyncio.Semaphore
            sem = asyncio.Semaphore(self.max_concurrent_tasks)

            async def _worker_wrapper(task_item):
                async with sem:
                    if shared_business_mode is not None and not shared_business_mode.value:
                        return task_item, "", []
                    
                    output_content, new_unassigned_tasks = await self._worker_execute_task(
                        task=task_item,
                        project_dir=project_dir,
                        user_id=user_id,
                        llm_locks=llm_locks
                    )
                    return task_item, output_content, new_unassigned_tasks

            # 4. Run tasks of different assignees in parallel
            results = await asyncio.gather(*[_worker_wrapper(t) for t in batch_tasks])

            # 5. Apply completed execution results at once
            processed_any = False
            for task_item, output_content, new_unassigned_tasks in results:
                role = task_item["assigned_to"]

                if output_content:
                    task_item["status"] = "DONE"
                    task_item["result_summary"] = output_content[:300] + "..." if len(output_content) > 300 else output_content
                    self._add_log(i18n.localize(f"✅ [{role}] 업무 완료 및 결과 등록 완료 (산출물: {task_item.get('output_file')})", f"✅ [{role}] Task completed and result registered (output: {task_item.get('output_file')})"))
                else:
                    task_item["status"] = "FAILED"
                    self._add_log(i18n.localize(f"❌ [{role}] 업무 처리 실패", f"❌ [{role}] Task processing failed"))

                task_item["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                processed_any = True

                if new_unassigned_tasks:
                    self._add_log(i18n.localize(f"💡 [{role}] 연관 서브 작업 {len(new_unassigned_tasks)}건 발굴 -> 담당자 미할당 칸반 카드로 추가", f"💡 [{role}] Discovered {len(new_unassigned_tasks)} related subtask(s) -> added as unassigned Kanban cards"))
                    for nut in new_unassigned_tasks:
                        kanban_data["tasks"].append(nut)

            self._save_kanban(project_dir, kanban_data)
            await asyncio.sleep(1)

            if shared_business_mode is not None and not shared_business_mode.value:
                break

            if not processed_any:
                break

        final_report_success = await self.generate_final_report(project_dir, user_id)
        if final_report_success:
            return i18n.localize(f"✅ 최종 통합 리포트 저장 완료: {os.path.join(project_dir, 'final_report.md')}", f"✅ Final integrated report saved: {os.path.join(project_dir, 'final_report.md')}")
        else:
            return i18n.localize("⚠️ 최종 리포트 생성 실패", "⚠️ Failed to generate the final report")

    async def run_book_mode(self, topic: str, user_id: str, llm_locks) -> Dict[str, Any]:
        self._add_log(i18n.localize(f"📚 [Book Mode] 책 집필 시작: {topic}", f"📚 [Book Mode] Starting book writing: {topic}"))
        book_manager = BookModeManager(model_name=self.model, user_id=user_id)
        book_manager.set_status_queue(self.status_queue)
        
        result = await book_manager.write_complete_book(topic, llm_locks, server_name="studio")
        self._add_log(i18n.localize(f"📚 [Book Mode] 책 집필 완료: {result.get('title', 'Unknown')}", f"📚 [Book Mode] Book writing complete: {result.get('title', 'Unknown')}"))
        return result


# ==========================================
# Autonomous execution agent loop
# ==========================================
manager = CompanyManager()


async def run_agent_autonomus_scheduled(
    user_input: str, 
    history: list, 
    model: str, 
    user_id: str,
    tools: Optional[list] = None,
    health_config: Optional[StreamingHealthConfig] = None,
    custom_system_prompt: Optional[str] = None
) -> Optional[Tuple[str, list]]:
    
    now = datetime.now()
    current_date_str = now.strftime("%Y-%m-%d (%A) %H:%M:%S")
    session_id = f"company_{now.strftime('%Y%m%d_%H%M%S')}"

    if tools is None:
        tools = getattr(shared_env, "TOOLS", None)

    mem_context = await ChatMemory.load_context(user_id, user_input)
    manager._add_log(f"[{session_id}] Autonomous agent started. Input: {user_input[:100]}...")

    if custom_system_prompt:
        system_prompt = custom_system_prompt
    else:
        system_prompt = (
            f"You are a professional AI agent for Ernie and Rachel.\n"
            f"Current Time: {current_date_str}\n"
            f"Current Context: {mem_context}\n\n"
            "Rules:\n"
            "1. ReAct Mode: Think (internal) -> Call Tools -> Observe -> Final Answer.\n"
            "2. Continuity: Refer to MEMORY.md and TOPICS.md to understand the project state.\n"
            f"3. Language: {i18n.output_language_directive()}\n"
            "4. Saving Records: Use `write_file` tool to save deliverables as Markdown (.md).\n"
        )

    if not user_input or user_input.lower() in ["/exit", "quit"]:
        return None

    user_msg: Dict[str, Any] = {"role": "user", "content": user_input}
    prior_history = list(history)
    current_turn = [user_msg]

    used_tools_in_session = []
    last_tool_signature = None
    iteration = 0

    active_tools = tools
    max_iterations = getattr(shared_env, "MAX_TOOL_ITERATIONS", 10)
    max_hist = getattr(shared_env, "MAX_HISTORY", 10)

    while True:
        iteration += 1

        if iteration > max_iterations:
            fallback_msg = i18n.localize("⚠️ [Scheduled Agent] 툴 호출 최대 제한 횟수 초과로 중단되었습니다.", "⚠️ [Scheduled Agent] Stopped because the maximum number of tool calls was exceeded.")
            current_turn.append({"role": "assistant", "content": fallback_msg})
            prior_history.extend(current_turn)
            manager._add_log(f"[{session_id}] Autonomous loop exceeded MAX_TOOL_ITERATIONS ({max_iterations})")
            return fallback_msg, prior_history

        messages = (
            [{"role": "system", "content": system_prompt}]
            + prior_history[-max_hist:]
            + current_turn
        )

        try:
            response_obj = await chat_with_fresh_client(
                messages=messages,
                model=model,
                tools=active_tools,
                agent_name="company",
                config=health_config,
                session_id=session_id
            )
            msg = response_obj.get("message", {})
            content = msg.get("content") or ""
            tool_calls = msg.get("tool_calls", [])

        except Exception as e:
            manager._add_log(f"[{session_id}] Scheduled agent API call failed: {e}")
            if active_tools:
                active_tools = None
                try:
                    response_obj = await chat_with_fresh_client(
                        messages=messages,
                        model=model,
                        tools=None,
                        agent_name="company",
                        config=health_config,
                        session_id=session_id
                    )
                    msg = response_obj.get("message", {})
                    content = msg.get("content") or ""
                    tool_calls = []
                except Exception as retry_e:
                    err_msg = f"Error during agent execution: {str(retry_e)}"
                    current_turn.append({"role": "assistant", "content": err_msg})
                    prior_history.extend(current_turn)
                    return err_msg, prior_history
            else:
                err_msg = f"Error during agent execution: {str(e)}"
                current_turn.append({"role": "assistant", "content": err_msg})
                prior_history.extend(current_turn)
                return err_msg, prior_history

        if not tool_calls and content:
            extracted_json = repair_and_parse_json(content)

            if extracted_json and isinstance(extracted_json, dict):
                tool_name = extracted_json.get("tool_name") or extracted_json.get("name")
                params = extracted_json.get("params") or extracted_json.get("arguments") or extracted_json
                
                if isinstance(tool_name, str) and tool_name.strip():
                    if isinstance(params, dict):
                        params = {k: v for k, v in params.items() if k not in ["tool_name", "name", "params", "arguments"]}
                    else:
                        params = {}
                    
                    tool_call_id = f"call_{uuid.uuid4().hex[:8]}"
                    tool_calls = [{
                        "id": tool_call_id,
                        "type": "function",
                        "function": {
                            "name": tool_name.strip(),
                            "arguments": params
                        }
                    }]
                    msg["tool_calls"] = tool_calls

        if not tool_calls:
            current_turn.append(msg)
            prior_history.extend(current_turn)
            await ChatMemory.write_log(user_input, content, used_tools_in_session, user_id, None)
            manager._add_log(f"[{session_id}] Autonomous agent completed.")
            return content, prior_history

        current_turn.append(msg)

        for tool in tool_calls:
            if hasattr(tool, "function"):
                t_name = tool.function.name
                t_args_raw = tool.function.arguments
                t_call_id = getattr(tool, "id", f"call_{uuid.uuid4().hex[:8]}")
            elif isinstance(tool, dict) and "function" in tool:
                t_name = tool["function"]["name"]
                t_args_raw = tool["function"]["arguments"]
                t_call_id = tool.get("id", f"call_{uuid.uuid4().hex[:8]}")
            else:
                continue

            if isinstance(t_args_raw, dict):
                t_args = t_args_raw
            elif isinstance(t_args_raw, str):
                try:
                    t_args = json.loads(t_args_raw)
                except Exception:
                    try:
                        t_args = shared_env._parse_tool_args(t_args_raw)
                    except Exception:
                        t_args = {}
            else:
                t_args = {}

            try:
                args_str = json.dumps(t_args, sort_keys=True, ensure_ascii=False)
            except Exception:
                args_str = str(t_args)

            tool_signature = (t_name, args_str)
            if tool_signature == last_tool_signature:
                stop_msg = i18n.localize(
                    f"⚠️ '{t_name}' 툴이 동일한 인자로 중복 호출되어 중단했습니다.",
                    f"⚠️ Stopped because tool '{t_name}' was repeatedly called with identical arguments.",
                )
                current_turn.append({"role": "assistant", "content": stop_msg})
                prior_history.extend(current_turn)
                return stop_msg, prior_history

            last_tool_signature = tool_signature
            used_tools_in_session.append(t_name)

            default_map = getattr(shared_env, "TOOL_MAP", {}) or {}
            shared_company_map = getattr(shared_env, "COMPANY_TOOL_MAP", {}) or {}
            tool_map = {**default_map, **shared_company_map, **COMPANY_TOOL_MAP}

            if t_name in tool_map:
                target_func = tool_map[t_name]
                sig = inspect.signature(target_func)
                valid_params = sig.parameters.keys()
                has_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
                filtered_args = t_args if has_kwargs else {k: v for k, v in t_args.items() if k in valid_params}

                try:
                    if asyncio.iscoroutinefunction(target_func):
                        result = await target_func(**filtered_args)
                    else:
                        result = target_func(**filtered_args)
                    manager._add_log(f"[{session_id}] Tool {t_name} executed successfully.")
                except Exception as e:
                    result = f"Error during execution: {str(e)}"
                    manager._add_log(f"[{session_id}] Tool {t_name} execution error: {e}")
            else:
                result = "Error: Tool not found."

            tool_msg = {
                "role": "tool",
                "name": t_name,
                "tool_call_id": t_call_id,
                "content": str(result)
            }

            current_turn.append(tool_msg)


# --- Externally exposed functions ---

def get_current_business_status():
    return manager.get_current_status()

def init_manager_queue(q):
    manager.set_status_queue(q)

async def start_company_worker(
    input_queue, 
    output_queue, 
    status_queue, 
    input_book_queue, 
    shared_business_mode, 
    shared_business_mode_status, 
    shared_heartbeat_status, 
    shared_book_mode, 
    shared_book_mode_status, 
    llm_locks
):
    last_active_goal = None 
    status_set_flag = False
    last_book_topic = None

    manager.set_status_queue(status_queue)
    default_user = ALLOWED_USERS[0] if (isinstance(ALLOWED_USERS, (list, tuple)) and ALLOWED_USERS) else "default_user"

    try:
        while True:
            # 1. Book Mode handling
            if shared_book_mode.value:
                if not shared_book_mode_status.value:
                    shared_book_mode_status.value = True
                
                try:
                    book_topic = input_book_queue.get_nowait() if not input_book_queue.empty() else last_book_topic
                except Exception:
                    book_topic = last_book_topic

                if not book_topic:
                    await asyncio.sleep(5)
                    continue
                
                last_book_topic = book_topic.get('input', '') if isinstance(book_topic, dict) else book_topic
                
                try:
                    result = await manager.run_book_mode(last_book_topic, default_user, llm_locks)
                    output_queue.put({
                        "status": "success" if result.get('status') == 'completed' else "failed",
                        "data": i18n.localize(
                            f"📚 책 집필 완료\n제목: {result.get('title', 'N/A')}\n저장 위치: {result.get('book_dir', 'N/A')}",
                            f"📚 Book writing complete\nTitle: {result.get('title', 'N/A')}\nSaved at: {result.get('book_dir', 'N/A')}",
                        )
                    })
                except Exception as e:
                    output_queue.put({"status": "failed", "data": i18n.localize(f"📚 책 집필 오동작: {str(e)}", f"📚 Book writing error: {str(e)}")})
                finally:
                    # Guarantee state and flag recovery regardless of exceptions
                    shared_book_mode.value = False
                    shared_book_mode_status.value = False
                    shared_heartbeat_status.value = True

                await asyncio.sleep(10)
                continue
            
            # 2. Wait while Business Mode is disabled (common wait loop for Telegram/Web UI)
            if not shared_business_mode.value:
                if shared_business_mode_status.value:
                    shared_business_mode_status.value = False  # Worker status off

                if status_set_flag:
                    try:
                        loop = asyncio.get_running_loop()
                        orchestrator = AdvancedLLMOrchestrator(loop, llm_locks)
                        # await orchestrator.refresh_index_page()
                    except Exception as e:
                        print(i18n.localize(f"⚠️ [Company] 인덱스 페이지 갱신 실패: {e}", f"⚠️ [Company] Failed to refresh the index page: {e}"))
                    
                    shared_heartbeat_status.value = True
                    status_set_flag = False
                await asyncio.sleep(5)
                continue

            # 3. Execution handling while Business Mode is enabled
            try:
                status_set_flag = True
                shared_business_mode_status.value = True  # Reflect worker running status
                
                # Check input queue
                data = None
                if not input_queue.empty():
                    try:
                        data = input_queue.get_nowait()
                    except Exception:
                        data = None

                target_dir = None
                is_new_project = False

                if data is not None:
                    user_goal_input = data.get('input', '') if isinstance(data, dict) else str(data)
                    specified_project_dir = data.get('project_dir') if isinstance(data, dict) else None
                    is_new_project = data.get('is_new', False) if isinstance(data, dict) else False
                    
                    last_active_goal = user_goal_input
                    is_autonomous = False

                    # 1) Explicit new project request (is_new=True)
                    if is_new_project:
                        target_dir = specified_project_dir  # Pass new path (resume prevention handled by is_new flag in run_company_flow)
                        current_goal = user_goal_input
                        print(i18n.localize(f"🚀 [Worker] 신규 프로젝트 수행: {target_dir or '경로 자동 생성 예정'}", f"🚀 [Worker] Running new project: {target_dir or 'path to be auto-generated'}"))

                    # 2) Explicit resume request for a specific existing project path
                    elif specified_project_dir and os.path.exists(specified_project_dir):
                        target_dir = specified_project_dir
                        current_goal = user_goal_input

                    # 3) For other general input requests, search for unfinished project with same goal
                    else:
                        latest_unfinished_dir = manager._find_latest_unfinished_project_dir()
                        if latest_unfinished_dir:
                            existing_goal = manager._get_project_goal(latest_unfinished_dir)
                            if existing_goal and existing_goal.strip() == user_goal_input.strip():
                                target_dir = latest_unfinished_dir
                                current_goal = user_goal_input
                            else:
                                target_dir = None
                                current_goal = user_goal_input
                        else:
                            target_dir = None
                            current_goal = user_goal_input

                else:
                    # Autonomous execution mode when no queue input
                    is_autonomous = True
                    latest_unfinished_dir = manager._find_latest_unfinished_project_dir()
                    
                    if latest_unfinished_dir:
                        target_dir = latest_unfinished_dir
                        current_goal = "RESUME_PREVIOUS_PROJECT"
                    elif last_active_goal:
                        current_goal = f"CONTINUE_PREVIOUS_TASK: {last_active_goal}"
                    else:
                        current_goal = "REVIEW_KNOWLEDGE_BASE_AND_FIND_TASKS"

                # Run run_company_flow (pass is_new flag explicitly)
                result = await manager.run_company_flow(
                    current_goal, 
                    default_user, 
                    llm_locks, 
                    shared_business_mode=shared_business_mode,
                    resume_project_dir=target_dir,
                    is_new=is_new_project
                )
                
                if not is_autonomous:
                    output_queue.put({"status": "success", "data": result})

                sleep_time = 10 if not is_autonomous else 30 
                await asyncio.sleep(sleep_time)
            
            except Exception as e:
                print(f"⚠️ Error in Company Worker: {e}")
                await asyncio.sleep(10)
    finally:
        shared_business_mode_status.value = False
        print(i18n.localize("🏢 Company Worker: 비동기 루프를 종료합니다.", "🏢 Company Worker: Shutting down the async loop."))
