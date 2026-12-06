from shared_env import *
import os
import time
import glob
import json
import requests
import i18n
from watchdog.events import FileSystemEventHandler
from chat_agent_runners import run_agent_general

# --- Configuration (modify to fit your environment) ---
EXCLUDE_DIRS = [
    d.strip()
    for d in os.getenv("WIKI_EXCLUDE_DIRS", "common,streamlit_user,projects").split(",")
    if d.strip()
]  # list of excluded folder names

OLLAMA_API_URL = get_agent_config("wiki").resolved_host
MODEL_NAME = get_agent_config("wiki").model

class AdvancedLLMOrchestrator(FileSystemEventHandler):
    def __init__(self, loop, llm_locks):
        self.loop = loop
        self.llm_locks = llm_locks
        
        # set to collect changed files - deduplication
        self.pending_files = set()
        # timer task handle for debouncing
        self.debounce_task = None
        # worker task that runs the actual conversion
        self.worker_task = None

    def on_created(self, event):
        self.on_modified(event)

    def on_modified(self, event):
        if event.is_directory or not event.src_path.endswith(".md"):
            return

        path_parts = os.path.normpath(event.src_path).split(os.sep)
        if any(ex in path_parts for ex in EXCLUDE_DIRS):
            return
        
        # add the changed file to the set
        self.pending_files.add(event.src_path)
        
        # cancel any pending timer and reschedule (debounce core)
        if self.debounce_task and not self.debounce_task.done():
            self.loop.call_soon_threadsafe(self.debounce_task.cancel)
            
        # schedule batch processing to start after 2 seconds
        self.debounce_task = asyncio.run_coroutine_threadsafe(
            self.wait_and_trigger(), self.loop
        )

    async def wait_and_trigger(self):
        try:
            # wait 2 seconds for no further events (debounce)
            await asyncio.sleep(2.0)
            
            # debounce window elapsed; clear the timer
            self.debounce_task = None
            
            if self.worker_task and not self.worker_task.done():
                # if a worker is already running, it picks up pending_files; do not spawn a new one
                pass
            else:
                self.worker_task = asyncio.create_task(self.process_pending_files())
                
        except asyncio.CancelledError:
            pass

    async def process_pending_files(self):
        # create semaphore limiting concurrency to 3
        sem = asyncio.Semaphore(3)

        async def _sem_convert(file_path):
            async with sem:
                return await self._convert_single_file(file_path)

        while True:
            # copy queued files and clear the original set
            files_to_process = list(self.pending_files)
            self.pending_files.clear()
            
            if not files_to_process:
                break

            print(i18n.localize(f"🔄 총 {len(files_to_process)}개의 파일 변경 감지. 일괄 처리 시작...", f"🔄 Detected changes in {len(files_to_process)} files. Starting batch processing..."))

            # filter to files that still exist (not deleted in the meantime)
            valid_files = [fp for fp in files_to_process if os.path.exists(fp)]

            # process existing files concurrently, up to 3 at a time
            if valid_files:
                tasks = [_sem_convert(fp) for fp in valid_files]
                await asyncio.gather(*tasks)

            print(i18n.localize("✅ 이번 배치 파일 변환 완료.", "✅ Batch file conversion complete."))

    async def _convert_single_file(self, file_path):
        """기존 update_process 내부의 개별 파일 변환 로직 분리"""
        rel_path = os.path.relpath(file_path, ADVANCED_WIKI_ROOT_DIR)
        safe_name = rel_path.replace(os.sep, "_").replace(".md", ".html")
        
        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read()
            
        new_detail_html = await self.generate_detail_page(rel_path, content)
        
        if new_detail_html:
            os.makedirs(OUTPUT_BASE_DIR, exist_ok=True)
            with open(os.path.join(OUTPUT_BASE_DIR, safe_name), "w", encoding="utf-8") as f:
                f.write(new_detail_html)

    async def generate_detail_page(self, rel_path, content):
        server_name = get_agent_config("wiki").server_name
        print(i18n.localize(f"📄 상세 페이지 생성 중: {rel_path}", f"📄 Generating detail page: {rel_path}"))
        
        detail_prompt = f"""
        Write a detailed dashboard HTML based on the content of the file '{rel_path}'.
        Content: {content}
        
        Conditions:
        - A home button at the top that returns to 'index.html' is required.
        - If the data is primarily numeric, include Chart.js.
        - Use Tailwind CSS.
        - Output only the code.

        {i18n.output_language_directive()}
        """
        
        detail_html_res = await chat_with_fresh_client(
            messages=[{"role": "user", "content": detail_prompt}],
            model=MODEL_NAME
        )
        
        return self.extract_html(detail_html_res)

    async def refresh_index_page(self):
        server_name = get_agent_config("wiki").server_name
        print(i18n.localize("🗂️ 인덱스 페이지 스마트 갱신 작업 실행 중...", "🗂️ Running smart index page refresh..."))
        
        raw_groups = {}  
        
        for root, dirs, files in os.walk(OUTPUT_BASE_DIR):
            for file in files:
                if file.endswith(".html") and file != "index.html":
                    html_path = os.path.join(root, file)
                    rel_path = os.path.relpath(html_path, OUTPUT_BASE_DIR)
                    
                    mtime = os.path.getmtime(html_path)
                    formatted_date = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
                    
                    title = file.replace(".html", "")
                    try:
                        with open(html_path, "r", encoding="utf-8") as f:
                            content = f.read(2048)
                            title_match = re.search(r"<title>(.*?)</title>", content, re.IGNORECASE)
                            if title_match and title_match.group(1).strip():
                                title = title_match.group(1).strip()
                    except Exception:
                        pass

                    group_name = "기타 문서 (General)"
                    
                    proj_id_match = re.search(r"proj_\d{8}_\d{6}", rel_path)
                    task_match = re.search(r"\[(TASK-\d+)\]", title, re.IGNORECASE)
                    
                    if proj_id_match:
                        group_name = f"Project ({proj_id_match.group(0)})"
                    elif task_match:
                        group_name = f"Task ({task_match.group(1)})"
                    elif "stock" in rel_path.lower():
                        group_name = "주식/리포트 (Stock Reports)"

                    clean_title = re.sub(r"(Project Dashboard\s*[-|]?\s*|Dashboard\s*[-|]?\s*)", "", title, flags=re.IGNORECASE).strip()
                    if not clean_title:
                        clean_title = title

                    item = {
                        "raw_title": title,
                        "clean_title": clean_title,
                        "rel_path": rel_path,
                        "filename": file,
                        "updated_at": formatted_date,
                        "mtime": mtime
                    }

                    if group_name not in raw_groups:
                        raw_groups[group_name] = {
                            "latest_mtime": mtime,
                            "items": []
                        }
                    
                    raw_groups[group_name]["items"].append(item)
                    if mtime > raw_groups[group_name]["latest_mtime"]:
                        raw_groups[group_name]["latest_mtime"] = mtime

        sorted_groups = []
        for g_name, g_data in raw_groups.items():
            sorted_items = sorted(g_data["items"], key=lambda x: x["mtime"], reverse=True)
            sorted_groups.append({
                "group_name": g_name,
                "latest_mtime": g_data["latest_mtime"],
                "latest_updated_at": datetime.fromtimestamp(g_data["latest_mtime"]).strftime("%Y-%m-%d %H:%M"),
                "items": sorted_items
            })
            
        sorted_groups.sort(key=lambda x: x["latest_mtime"], reverse=True)

        print(i18n.localize(f"🔗 총 {len(sorted_groups)}개 그룹 시간순 정렬 및 수집 완료", f"🔗 Sorted and collected {len(sorted_groups)} groups by time"))

        index_file_path = os.path.join(OUTPUT_BASE_DIR, "index.html")

        agent_instruction = f"""
        Run the `write_file` tool to generate the enhanced 'index.html' dashboard file.

        [Save path]
        - Save path: {index_file_path}

        [Group document data sorted by time]
        {json.dumps(sorted_groups, indent=2, ensure_ascii=False)}

        [Design and feature requirements]
        1. **Tailwind CSS & Lucide Icons CDN**:
        - Include the Tailwind CDN (`https://cdn.tailwindcss.com`) and the Lucide Icon script.
        2. **Sorting and view control bar (Header Controls)**:
        - Configure a control area at the top right:
            * **View toggle buttons**: `[Grid Card view]` / `[Compact Table view]`
            * **Sort switcher**: `[Newest first (default)]` / `[By name]` (dynamically re-sort on click using JS)
        3. **Time-ordered layout (Accordion Group)**:
        - Render the data in `sorted_groups` order (the most recently updated group appears at the top).
        - In each group header, show the group name, document count, and a **last modified time (`latest_updated_at`)** badge together.
        - Render the documents within each group by default in newest-first order based on `mtime`.
        4. **Real-time search**:
        - When a keyword is entered, filter in real time to only items whose document title or group name matches.
        5. **Readability-focused styling**:
        - Highlight `clean_title` as the main title.
        - Visualize date/time information with a clear icon (`Clock`).
        - Apply hover and click action UX to the cards.
        6. **Completion condition**:
        - Run `write_file` immediately, without questions or any other textual explanation.
        - Include `### DONE ###` in your answer after generation is complete.

        {i18n.output_language_directive()}
        """

        async with self.llm_locks[server_name]:
            content = await run_agent_general(
                user_input=agent_instruction,
                model=MODEL_NAME,
            )

        print(i18n.localize("✅ 스마트 인덱스 페이지 갱신 완료.", "✅ Smart index page refresh complete."))
        return content

    async def rebuild_structured_dashboard(self):
        server_name = get_agent_config("wiki").server_name
        # 1. collect target files
        all_files = []
        for root, dirs, files in os.walk(ADVANCED_WIKI_ROOT_DIR):
            dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
            for file in files:
                if file.endswith(".md"):
                    all_files.append(os.path.join(root, file))

        # 2. analyze per-file context and build mapping
        context_data = {}
        file_mapping = {} # [added] store filename mapping info
        
        for f in all_files:
            rel_path = os.path.relpath(f, ADVANCED_WIKI_ROOT_DIR)
            # predefine the filename rule for generated detail pages (applied consistently)
            safe_html_name = rel_path.replace(os.sep, "_").replace(".md", ".html")
            
            with open(f, "r", encoding="utf-8") as content_file:
                context_data[rel_path] = content_file.read()
                file_mapping[rel_path] = safe_html_name # store mapping

        os.makedirs(OUTPUT_BASE_DIR, exist_ok=True)
        
        # 3. [Index Page generation] - include mapping info in prompt
        index_prompt = f"""
        You are a professional UI engineer. Write 'index.html' based on the provided data.
        
        [Data list and mapping]
        {json.dumps(file_mapping, indent=2, ensure_ascii=False)}
        
        Conditions:
        - Use the 'key' of the JSON data above as the title or description to display, and always use the 'value' as the href path of an <a> tag.
        - Use Tailwind CSS. 
        - Include card-style navigation that links to each file.
        - Output only the code.

        {i18n.output_language_directive()}
        """
        
        async with self.llm_locks[server_name]:
            index_html = await chat_with_fresh_client(
                messages=[{"role": "user", "content": index_prompt}],
                model=MODEL_NAME
            )
        
        if index_html:
            with open(os.path.join(OUTPUT_BASE_DIR, "index.html"), "w", encoding="utf-8") as f:
                f.write(self.extract_html(index_html))

        # 4. [Detail page generation] - use the predefined safe_html_name
        for rel_path, content in context_data.items():
            safe_name = file_mapping[rel_path] # use the name defined above as-is
            
            detail_prompt = f"""
            Write a detailed dashboard HTML based on the content of the file '{rel_path}'.
            Content: {content}
            
            Conditions:
            - A home button at the top that returns to 'index.html' is required.
            - If the data is primarily numeric, include Chart.js.
            - Output only the code.

            {i18n.output_language_directive()}
            """
            
            async with self.llm_locks[server_name]:
                detail_html = await chat_with_fresh_client(
                    messages=[{"role": "user", "content": detail_prompt}],
                    model=MODEL_NAME
                )
            
            if detail_html:
                with open(os.path.join(OUTPUT_BASE_DIR, safe_name), "w", encoding="utf-8") as f:
                    f.write(self.extract_html(detail_html))
        
        print(i18n.localize(f"✅ 구조화된 대시보드 저장 완료: {OUTPUT_BASE_DIR}", f"✅ Structured dashboard saved: {OUTPUT_BASE_DIR}"))

        # 5. [LLM-based final review and correction]
        print(i18n.localize("🤖 LLM이 대시보드 최종 검수를 시작합니다...", "🤖 LLM is starting the final review of the dashboard..."))
        
        # re-check the list of actually generated files
        final_files = [f for f in os.listdir(OUTPUT_BASE_DIR) if f.endswith(".html") and f != "index.html"]
        
        with open(os.path.join(OUTPUT_BASE_DIR, "index.html"), "r", encoding="utf-8") as f:
            current_index_html = f.read()

        correction_prompt = f"""
        You are a senior web QA engineer. Review the source code of the generated 'index.html' 
        and compare it with the actual file list to fix missing links or incorrect paths.

        [List of files that must actually exist]
        {final_files}

        [Current index.html source]
        {current_index_html}

        Conditions:
        - Every actual file must be included as a card.
        - The href path must exactly match the file name.
        - Fix any broken parts of the Tailwind CSS design.
        - Output only the corrected full HTML code.

        {i18n.output_language_directive()}
        """

        async with self.llm_locks[server_name]:
            corrected_index_res = await chat_with_fresh_client(
                messages=[{"role": "user", "content": correction_prompt}],
                model=MODEL_NAME
            )
            
        corrected_index_html = self.extract_html(corrected_index_res)
        
        # apply review results
        if corrected_index_html and len(corrected_index_html) > 100: # validity check
            with open(os.path.join(OUTPUT_BASE_DIR, "index.html"), "w", encoding="utf-8") as f:
                f.write(corrected_index_html)
            print(i18n.localize("✅ LLM 검수 및 수정 완료: index.html이 최적화되었습니다.", "✅ LLM review and revision complete: index.html has been optimized."))

    def extract_html(self, chat_response):
        if chat_response is None:
            return ""

        text = ""

        # 1. when chat_response itself is a dict
        if isinstance(chat_response, dict):
            msg = chat_response.get("message") or {}
            if isinstance(msg, dict):
                text = msg.get("content") or chat_response.get("content") or ""
            elif hasattr(msg, "content"):
                text = getattr(msg, "content", "") or ""
            else:
                text = str(chat_response.get("content") or "")

        # 2. when chat_response is an object with a message attribute
        elif hasattr(chat_response, "message"):
            msg = chat_response.message
            if isinstance(msg, dict):
                text = msg.get("content") or ""
            elif hasattr(msg, "content"):
                text = getattr(msg, "content", "") or ""
            else:
                text = str(msg or "")

        # 3. when chat_response is an object with a direct content attribute
        elif hasattr(chat_response, "content"):
            text = getattr(chat_response, "content", "") or ""

        # 4. when it is a string
        elif isinstance(chat_response, str):
            text = chat_response

        else:
            text = str(chat_response or "")

        # final safeguard: coerce to empty string if text is None or not a string
        if not isinstance(text, str):
            text = str(text) if text is not None else ""

        # parse HTML code block
        if "```html" in text:
            return text.split("```html")[1].split("```")[0].strip()
        elif "```" in text:
            # handle case with only backticks
            parts = text.split("```")
            if len(parts) > 1:
                return parts[1].strip()
        
        return text.strip()

    # migration function updated: added self and async handling
    async def migrate_existing_md_to_html(self):
        print(i18n.localize("🚀 마이그레이션 시작: 기존 MD 파일 스캔...", "🚀 Starting migration: scanning existing MD files..."))
        
        all_md_files = []
        for root, dirs, files in os.walk(ADVANCED_WIKI_ROOT_DIR):
            dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
            for file in files:
                if file.endswith(".md"):
                    all_md_files.append(os.path.join(root, file))

        if not all_md_files:
            print(i18n.localize("ℹ️ 변환할 기존 MD 파일이 없습니다.", "ℹ️ No existing MD files to convert."))
            return

        print(i18n.localize(f"📂 총 {len(all_md_files)}개 발견. LLM 변환 시작.", f"📂 Found {len(all_md_files)} files. Starting LLM conversion."))

        try:
            # call the internal async function
            await self.rebuild_structured_dashboard()
            print(i18n.localize("✅ 마이그레이션 완료.", "✅ Migration complete."))
        except Exception as e:
            print(i18n.localize(f"❌ 마이그레이션 중 오류: {e}", f"❌ Error during migration: {e}"))