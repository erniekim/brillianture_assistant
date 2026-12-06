from shared_env import *
import cloudscraper
from bs4 import BeautifulSoup
import subprocess
import re
import os
import smtplib
import ssl
from typing import List, Dict, Any, Optional
from dotenv import load_dotenv
import requests
from golf_swing_anlayzer import handle_swing_analysis
from db import get_connection
from get_weather import get_weather
from stock_information.yahoo_finance import get_stock_price
try:
    import caldav
except ImportError as exc:  # caldav may be absent in older images
    caldav = None
    _CALDAV_IMPORT_ERROR = exc
import i18n
from chrome_background import (
    CHROME_BACKGROUND_TOOL,
    current_request,
    start_chrome_task,
)

# ========================= [INTEGRATED TOOLS] =========================

# ========================= [SHELL] =========================

ALLOWED_PATHS = [
    PROJECT_DIR,
    CODE_WORK_DIR
]

def validate_path(target_path: str) -> str:
    """Check that the target path is inside an allowed project folder and return its absolute path."""
    # 1. Convert the given path to an absolute path
    if not os.path.isabs(target_path):
        # By default, combine with PROJECT_DIR (can be chosen depending on context)
        full_path = os.path.normpath(os.path.join(PROJECT_DIR, target_path))
    else:
        full_path = os.path.normpath(target_path)

    # 2. Check that it starts with one of the allowed paths
    if any(full_path.startswith(allowed) for allowed in ALLOWED_PATHS):
        return full_path
    return None

def safe_bash(command: str, work_dir: str = PROJECT_DIR, timeout: int = None) -> str:
    """
    Bash-only execution function with security validation. (For CLI commands such as Xcode and Git)
    """
    # 1. Security filtering
    dangerous = [r'\bsudo\b', r'rm\s+-[rf]*\s+/', r'\bmkfs\b', r'>\s*/dev/', r'\bchown\b', r'\bchmod\b']
    if any(re.search(p, command, re.IGNORECASE) for p in dangerous):
        return "🚫 Blocked: Security violation (Dangerous command pattern)"

    # 2. Working directory validation
    target_cwd = validate_path(work_dir)
    if not target_cwd:
        return f"🚫 Blocked: Invalid working directory ({work_dir})"

    # 3. Smart timeout settings (10 minutes for Xcode builds, 60 seconds for general CLI)
    if timeout is not None:
        timeout_val = timeout
    elif any(x in command for x in ["xcodebuild", "simctl"]):
        timeout_val = 600
    else:
        timeout_val = 60

    try:
        custom_env = os.environ.copy()
        res = subprocess.run(
            command, 
            shell=True, 
            cwd=target_cwd, 
            capture_output=True, 
            text=True, 
            timeout=timeout_val, 
            env=custom_env
        )
        output = (res.stdout + res.stderr).strip()
        return output or "✅ Executed (No output)"

    except subprocess.TimeoutExpired:
        return f"❌ Timeout: Command exceeded {timeout_val}s limit."
    except Exception as e: 
        return f"❌ Bash Error: {str(e)}"

def read_file(path: str, **kwargs) -> str:
    """Read a file (performed safely based on validate_path)"""
    try:
        # kwargs absorbs arguments like timeout so no error occurs
        safe_path = validate_path(path)
        if not safe_path:
            return f"🚫 Access Denied: Path '{path}' is outside allowed directories."
            
        if not os.path.isfile(safe_path):
            return "❌ Read Error: Not a file or does not exist."

        with open(safe_path, "r", encoding="utf-8") as f:
            return f.read()
    except Exception as e:
        return f"❌ Read Error: {str(e)}"

def write_file(path: str, content: str, **kwargs) -> str:
    """Write a file (performed safely based on validate_path)"""
    try:
        # Ignore unexpected arguments such as 'timeout' via kwargs
        safe_path = validate_path(path)
        if not safe_path:
            print(i18n.localize(f"{safe_path} 경로가 권한이 없습니다.", f"Permission denied for path {safe_path}."))
            return "🚫 Access Denied: Path is outside allowed directories."
            
        os.makedirs(os.path.dirname(safe_path), exist_ok=True)
        with open(safe_path, "w", encoding="utf-8") as f:
            f.write(content)
        print(i18n.localize(f"{safe_path}파일을 성공적으로 저장 했습니다.", f"Successfully saved file {safe_path}."))
        return f"✅ File written successfully"
    except Exception as e:
        print(i18n.localize(f"{safe_path} 저장에 실패 하였습니다. {str(e)}", f"Failed to save {safe_path}. {str(e)}"))
        return f"❌ Write Error: {str(e)}"

def list_dir(path: str = ".", **kwargs) -> str:
    """List a directory (performed safely based on validate_path)"""
    try:
        safe_path = validate_path(path)
        if not safe_path:
            return "🚫 Access Denied"
            
        if not os.path.isdir(safe_path):
            return "❌ List Error: Not a directory."

        return "\n".join(os.listdir(safe_path))
    except Exception as e:
        return f"❌ List Error: {str(e)}"

# ========================= [WEB] =========================

def web_search(
    query: str,
    categories: str = "",
    time_range: str = "",
    language: str = "",
    pageno: int = 1,
) -> str:
    clean_query = str(query).strip(' "{}[ ]')
    if not clean_query:
        return i18n.localize("검색어가 비어 있습니다.", "The search query is empty.")

    # If the query is news-related and no category is set, default to the news category
    q_lower = clean_query.lower()
    if not categories and any(
        marker in q_lower
        for marker in ("뉴스", "news", "속보", "headline", "보도")
    ):
        categories = "news"
        if not time_range:
            if any(marker in q_lower for marker in ("오늘", "today", "속보", "방금", "실시간")):
                time_range = "day"
            elif any(marker in q_lower for marker in ("이번 주", "this week", "주간")):
                time_range = "week"
            else:
                time_range = "month"

    if time_range and time_range not in ("day", "week", "month", "year"):
        time_range = ""
    try:
        pageno = max(1, int(pageno))
    except (TypeError, ValueError):
        pageno = 1

    params = {"q": clean_query, "format": "json"}
    if categories:
        params["categories"] = categories
    if time_range:
        params["time_range"] = time_range
    if language:
        params["language"] = language
    if pageno > 1:
        params["pageno"] = pageno

    try:
        response = requests.get(WEB_SEARCH_HOST, params=params, timeout=15)
    except Exception as e:
        return i18n.localize(
            f"❌ 검색 서버 연결 실패: {e}",
            f"❌ Failed to connect to the search server: {e}",
        )

    if response.status_code != 200:
        return i18n.localize(
            f"❌ 검색 실패 (HTTP {response.status_code}).",
            f"❌ Search failed (HTTP {response.status_code}).",
        )

    try:
        data = response.json()
    except Exception:
        return i18n.localize(
            "❌ 검색 서버 응답을 JSON으로 해석할 수 없습니다.",
            "❌ Could not parse the search server response as JSON.",
        )

    results = data.get("results") or []
    if not results:
        hint = i18n.localize(
            "검색 결과가 없습니다. 같은 쿼리를 반복하지 말고 검색어를 바꾸거나 "
            "categories/time_range를 조정해 보세요.",
            "No results. Do not repeat the same query; change the keywords or adjust "
            "categories/time_range.",
        )
        failed = data.get("unresponsive_engines") or []
        if failed:
            names = ", ".join(
                str(item[0]) if isinstance(item, (list, tuple)) else str(item)
                for item in failed
                if item
            )
            hint += i18n.localize(
                f" (응답 없음: {names})",
                f" (unresponsive: {names})",
            )
        return hint

    lines = []
    for idx, res in enumerate(results[:5], 1):
        title = str(res.get("title") or "").strip()
        url = str(res.get("url") or "").strip()
        content = re.sub(r"\s+", " ", str(res.get("content") or "")).strip()
        published = str(res.get("publishedDate") or "").strip()
        engine = str(res.get("engine") or "").strip()

        lines.append(f"{idx}. {title}")
        if url:
            lines.append(f"   URL: {url}")
        if published:
            lines.append(f"   Published: {published}")
        if engine:
            lines.append(f"   Engine: {engine}")
        if content:
            lines.append(f"   Summary: {content[:400]}")

    return "\n".join(lines)[:4000]
    
def read_web(url: str) -> str:
    ssl_context = ssl.create_default_context()
    ssl_context.set_ciphers('DEFAULT@SECLEVEL=1')
    # scraper = cloudscraper.create_scraper(browser={'browser': 'chrome', 'platform': 'windows', 'desktop': True})
    scraper = cloudscraper.create_scraper(
    browser={'browser': 'chrome', 'platform': 'windows', 'desktop': True},
        ssl_context=ssl_context
    )

    scraper.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept": "text/html,application/xhtml+xml",
        "Connection": "keep-alive"
    })
    try:
        response = scraper.get(url, timeout=15)
        response.raise_for_status()
        response.encoding = response.apparent_encoding
        soup = BeautifulSoup(response.text, 'html.parser')
        for element in soup(['nav', 'footer', 'header', 'script', 'style', 'aside']):
            element.decompose()
        text = soup.get_text(separator='\n')
        lines = [line.strip() for line in text.splitlines() if len(line.strip()) > 20]
        clean_text = '\n'.join(lines)
        if not clean_text or len(clean_text.strip()) < 50:
            return i18n.localize("상세 본문 추출 실패. 요약 정보를 활용하세요.", "Failed to extract the full body. Use the summary information instead.")
        return clean_text[:2000]
    except Exception as e:
        return i18n.localize(f"접속 실패: {str(e)}", f"Connection failed: {str(e)}")


# ========================= [EMAIL] =========================

def send_email(subject, summary):
    msg = MIMEMultipart()
    msg["From"] = EMAIL_SENDER
    msg["To"] = EMAIL_RECEIVER
    msg["Subject"] = subject

    body = f"""
📊 {subject}

{summary}

{i18n.localize("본 메일은 자동 생성되었습니다.", "This email was generated automatically.")}
"""
    msg.attach(MIMEText(body, "plain"))

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(EMAIL_SENDER, EMAIL_PASSWORD)
            server.send_message(msg)
        print(i18n.localize("📧 이메일 전송 성공!", "📧 Email sent successfully!"))
    except Exception as e:
        print(i18n.localize("❌ 이메일 전송 실패:", "❌ Email send failed:"), e)

# ========================= [SWING ANALYSIS] =========================

def analyze_swing_video(file_name: str) -> dict:
    
    return handle_swing_analysis(file_name)

# ========================= [EXPENSE] =========================

def save_expense_to_db(expense_type: str, amount: int, date: str, category: str, description: str) -> str:
    """
    Save structured expense data directly to the database.
    Receives the values extracted from sentences by the LLM as arguments.
    """
    conn = None
    cursor = None
    try:
        conn = get_connection() # Existing DB connection function
        cursor = conn.cursor()
        
        query = """
        INSERT INTO expenses (type, amount, date, category, description)
        VALUES (%s, %s, %s, %s, %s)
        """
        cursor.execute(query, (expense_type, amount, date, category, description))
        conn.commit()
        
        return i18n.localize(f"✅ DB 저장 성공: {date} | {description} | {amount:,}원 저장됨.", f"✅ Saved to DB: {date} | {description} | {amount:,} KRW saved.")
    except Exception as e:
        return i18n.localize(f"❌ DB 저장 실패: {str(e)}", f"❌ DB save failed: {str(e)}")
    finally:
        if cursor: cursor.close()
        if conn: conn.close()

def get_expense_list_direct(year_start: int, month_start: int, year_end: int, month_end: int) -> str:
    """
    Query expense records directly from the DB without an existing function.
    Fetch data from the start year/month through the end year/month.
    """
    
    conn = None
    cursor = None
    try:
        # 1. DB connection (using existing connection settings)
        conn = get_connection() 
        cursor = conn.cursor(dictionary=True)

        # 2. Direct query using parameters (date format optimized)
        # Start date: YYYY-MM-01; use BETWEEN to handle the last day of the end month
        start_date = f"{year_start}-{str(month_start).zfill(2)}-01"
        # For simple comparison, set the end to the day before the 1st of the next month, or compare by format
        end_period = f"{year_end}-{str(month_end).zfill(2)}"

        query = """
        SELECT id, date, type, amount, category, description
        FROM expenses
        WHERE DATE_FORMAT(date, '%Y-%m') BETWEEN %s AND %s
        ORDER BY date ASC
        """
        
        cursor.execute(query, (f"{year_start}-{str(month_start).zfill(2)}", end_period))
        rows = cursor.fetchall()

        if not rows:
            return i18n.localize(f"📅 {year_start}.{month_start} ~ {year_end}.{month_end} 기간에 데이터가 없습니다.", f"📅 No data found for the period {year_start}.{month_start} ~ {year_end}.{month_end}.")

        # 3. Convert to a list that is easy for the agent to read
        output = f"### [DB Direct Report: {year_start}/{month_start} ~ {year_end}/{month_end}]\n"
        total_in = 0
        total_out = 0
        
        for r in rows:
            dt = r['date'].strftime('%Y-%m-%d') if hasattr(r['date'], 'strftime') else r['date']
            output += i18n.localize(f"- {r['id']} | {dt} | {r['type']} | {r['category']} | {r['amount']:,}원 | {r['description']}\n", f"- {r['id']} | {dt} | {r['type']} | {r['category']} | {r['amount']:,} KRW | {r['description']}\n")
            
            if r['type'] == '수입': total_in += r['amount']
            elif r['type'] in ['지출', '투자']: total_out += r['amount']

        output += i18n.localize(f"\n💰 통계: 수입 {total_in:,}원 / 지출(투자 포함) {total_out:,}원", f"\n💰 Totals: income {total_in:,} KRW / expenses (incl. investments) {total_out:,} KRW")
        return output

    except Exception as e:
        return i18n.localize(f"❌ DB 직접 조회 오류: {str(e)}", f"❌ DB direct query error: {str(e)}")
    finally:
        if cursor: cursor.close()
        if conn: conn.close()

def update_expense_in_db(expense_id: int, expense_type: str = None, amount: int = None, 
                         date: str = None, category: str = None, description: str = None) -> str:
    """
    Modify an existing expense record by its unique ID.
    Only the provided fields are selectively updated (patch).
    """
    conn = None
    cursor = None
    try:
        conn = get_connection()
        cursor = conn.cursor()

        # Dynamically build the fields to update
        update_fields = []
        params = []
        
        fields = {
            "type": expense_type,
            "amount": amount,
            "date": date,
            "category": category,
            "description": description
        }

        for key, value in fields.items():
            if value is not None:
                update_fields.append(f"{key} = %s")
                params.append(value)

        if not update_fields:
            return i18n.localize("⚠️ 수정할 내용이 전달되지 않았습니다.", "⚠️ No changes were provided.")

        params.append(expense_id)
        query = f"UPDATE expenses SET {', '.join(update_fields)} WHERE id = %s"
        
        cursor.execute(query, tuple(params))
        conn.commit()

        if cursor.rowcount == 0:
            return i18n.localize(f"❌ 수정 실패: ID {expense_id}에 해당하는 내역을 찾을 수 없습니다.", f"❌ Update failed: no record found for ID {expense_id}.")

        return i18n.localize(f"✅ DB 수정 성공: ID {expense_id} 내역이 업데이트되었습니다.", f"✅ DB update successful: record ID {expense_id} was updated.")

    except Exception as e:
        return i18n.localize(f"❌ DB 수정 오류: {str(e)}", f"❌ DB update error: {str(e)}")
    finally:
        if cursor: cursor.close()
        if conn: conn.close()

def delete_expense_from_db(expense_id: int) -> str:
    """
    Delete an expense record by its unique ID.
    """
    conn = None
    cursor = None
    try:
        conn = get_connection()
        cursor = conn.cursor()

        query = "DELETE FROM expenses WHERE id = %s"
        cursor.execute(query, (expense_id,))
        conn.commit()

        if cursor.rowcount == 0:
            return i18n.localize(f"❌ 삭제 실패: ID {expense_id}에 해당하는 내역이 없습니다.", f"❌ Delete failed: no record found for ID {expense_id}.")

        return i18n.localize(f"✅ DB 삭제 성공: ID {expense_id} 내역이 제거되었습니다.", f"✅ DB delete successful: record ID {expense_id} was removed.")

    except Exception as e:
        return i18n.localize(f"❌ DB 삭제 오류: {str(e)}", f"❌ DB delete error: {str(e)}")
    finally:
        if cursor: cursor.close()
        if conn: conn.close()

# ========================= [SCHEDULER] =========================

def add_bot_schedule(job_id: str, task_name: str, hour: int, minute: int, args: list = None) -> str:
    """
    Schedule a recurring background job or modify an existing schedule per the user's request.

    Args:
        job_id (str): Unique ID identifying the job.
            - For a new kind of job, create a meaningful English ID (e.g., 'morning_news', 'stock_check').
            - If the user asks to modify an existing schedule (time, etc.), check the existing ID with 'get_bot_schedules' first and use the same ID.
            - If a job with the same function already exists, do not create a new ID; reuse and overwrite the existing one.
        task_name (str): Name of the function to execute. Must be one of:
            - 'process_daily_task': news or daily summary work
        hour (int): Execution hour (0-23)
        minute (int): Execution minute (0-59)
        args (list): List of arguments to pass to the function (e.g., ["news keyword"])

    Returns:
        str: Success message for registration or modification
    """
    if task_name not in TASK_MAPPING:
        return i18n.localize(f"❌ 등록 실패: '{task_name}'은 지원되지 않는 작업입니다.", f"❌ Registration failed: '{task_name}' is not a supported task.")

    conn = None
    cursor = None
    try:
        conn = get_connection()
        cursor = conn.cursor()

        # 1. Save to the DB
        args_json = json.dumps(args) if args else "[]"
        query = """
        INSERT INTO bot_schedules (job_id, task_name, cron_hour, cron_minute, args_json)
        VALUES (%s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE 
            task_name=%s, cron_hour=%s, cron_minute=%s, args_json=%s
        """
        cursor.execute(query, (job_id, task_name, hour, minute, args_json, 
                               task_name, hour, minute, args_json))
        
        # 2. Register with the actual scheduler (remove and re-register if it already exists)
        if scheduler.get_job(job_id):
            scheduler.remove_job(job_id)
            
        scheduler.add_job(
            TASK_MAPPING[task_name],
            "cron",
            hour=hour,
            minute=minute,
            args=args or [],
            id=job_id
        )
        
        conn.commit()
        return i18n.localize(f"✅ 스케줄 등록 성공: [{job_id}] 매일 {hour:02d}:{minute:02d}에 실행됩니다.", f"✅ Schedule registered: [{job_id}] runs daily at {hour:02d}:{minute:02d}.")

    except Exception as e:
        return i18n.localize(f"❌ 스케줄 등록 오류: {str(e)}", f"❌ Schedule registration error: {str(e)}")
    finally:
        if cursor: cursor.close()
        if conn: conn.close()

def remove_bot_schedule(job_id: str) -> str:
    """Delete a job from the DB and scheduler based on job_id."""
    conn = None
    cursor = None
    try:
        conn = get_connection()
        cursor = conn.cursor()

        # 1. Delete from the DB
        cursor.execute("DELETE FROM bot_schedules WHERE job_id = %s", (job_id,))
        
        # 2. Delete from the scheduler
        if scheduler.get_job(job_id):
            scheduler.remove_job(job_id)
            conn.commit()
            return i18n.localize(f"✅ 스케줄 삭제 완료: {job_id}", f"✅ Schedule deleted: {job_id}")
        else:
            conn.commit()
            return i18n.localize(f"⚠️ 스케줄러에 {job_id}가 없지만 DB에서 정리되었습니다.", f"⚠️ {job_id} was not in the scheduler, but it was cleaned up from the DB.")

    except Exception as e:
        return i18n.localize(f"❌ 스케줄 삭제 오류: {str(e)}", f"❌ Schedule deletion error: {str(e)}")
    finally:
        if cursor: cursor.close()
        if conn: conn.close()

def get_bot_schedules() -> str:
    """Get the list of all currently registered schedules."""
    conn = None
    cursor = None
    try:
        conn = get_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM bot_schedules")
        rows = cursor.fetchall()

        if not rows:
            return i18n.localize("📅 등록된 스케줄이 없습니다.", "📅 No schedules registered.")

        output = i18n.localize("### 🕒 현재 등록된 스케줄 리스트\n", "### 🕒 Currently Registered Schedules\n")
        for r in rows:
            output += f"- ID: {r['job_id']} | Task: {r['task_name']} | Time: {r['cron_hour']:02d}:{r['cron_minute']:02d} | Args: {r['args_json']}\n"
        return output
    except Exception as e:
        return i18n.localize(f"❌ 조회 오류: {str(e)}", f"❌ Query error: {str(e)}")
    finally:
        if cursor: cursor.close()
        if conn: conn.close()

# ========================= [NOTION] =========================

def create_notion_page_with_status(title: str, status: str, content: str) -> str:
    """
    Create a new page in the Notion database and record the title, status, and content in the corresponding status field.
    
    Args:
        title (str): Title of the page to create
        status_name (str): Initial status value to set (e.g., 'Requirements', 'Done')
        content (str): Initial content to write to the Contents field (Rich Text)
    """
    try:

        # 1. Build new page properties
        # Uses the already-defined global variable NOTION_DATABASE_ID_CODING
        new_props = {
            "Title": {"title": [{"text": {"content": title}}]},
            "Status": {"select": {"name": status}}
        }
        
        # Add content to the Contents Rich Text field
        new_props["Contents"] = {"rich_text": safe_split(content)}

        # 2. Request creation of the page in the Notion database
        new_page = notion.pages.create(
            parent={"database_id": NOTION_DATABASE_ID_CODING},
            properties=new_props
        )

        page_id = new_page["id"]
        return i18n.localize(f"✅ Notion 신규 생성 성공: '{title}' 페이지가 생성되었고 ID는 {page_id[:8]}입니다.", f"✅ Notion page created: '{title}' was created with ID {page_id[:8]}.")

    except Exception as e:
        return i18n.localize(f"❌ Notion 생성 실패: {str(e)}", f"❌ Notion creation failed: {str(e)}")

def get_notion_pages_by_status(status: str) -> str:
    """
    Search for pages with a specific Status in the Notion database.
    
    Args:
        status (str): Status name to query (e.g., 'Requirements', 'Done')
    """
    token = os.getenv("NOTION_TOKEN")
    # Use the already-defined variable NOTION_DATABASE_ID_CODING
    url = f"https://api.notion.com/v1/databases/{NOTION_DATABASE_ID_CODING}/query"
    
    headers = {
        "Authorization": f"Bearer {token}",
        "Notion-Version": "2022-06-28",
        "Content-Type": "application/json"
    }
    
    # Set filter conditions
    payload = {
        "filter": {
            "property": "Status",
            "select": {"equals": status}
        }
    }

    try:
        response = requests.post(url, headers=headers, json=payload, timeout=10)
        response.raise_for_status()
        data = response.json()
        pages = data.get("results", [])

        if not pages:
            return i18n.localize(f"📅 '{status}' 상태의 항목이 없습니다.", f"📅 No items with status '{status}'.")

        output = f"### [Found {len(pages)} pages with status: '{status}']\n"
        for page in pages:
            page_id = page["id"]
            props = page["properties"]
            
            # Extract Title (adjust if the Title field name differs)
            title_obj = props.get("Title", {}).get("title", [])
            page_title = "".join([t["text"]["content"] for t in title_obj]) if title_obj else "No Title"
            
            output += f"- {page_title} | ID: {page_id}\n"
            
        return output

    except Exception as e:
        return i18n.localize(f"❌ Notion 조회 오류: {str(e)}", f"❌ Notion query error: {str(e)}")

def update_notion_page_status_and_content(page_id: str, status: str, content: str, feedback: str = "") -> str:
    """
    Change the Status of a specific Notion page and update the corresponding status and Feedback fields.
    
    Args:
        page_id (str): ID of the Notion page to update
        status (str): Target status value to change to (e.g., 'Done', 'Requirements')
        content (str): Analysis content to write to the corresponding status field (Rich Text)
        feedback (str, optional): Feedback or change requests arising during review
    """
    try:
        # 1. Update basic properties (Status and the field named after that status)
        update_props = {
            "Status": {"select": {"name": status}},
            "Contents": {"rich_text": safe_split(content)}
        }
        
        # 2. Update the 'Feedback' property when feedback is provided
        # (The Notion database must have a Rich Text property named 'Feedback')
        if feedback:
            update_props["Feedback"] = {"rich_text": safe_split(feedback)}

        # 3. Execute the Notion page update
        notion.pages.update(
            page_id=page_id,
            properties=update_props
        )

        feedback_msg = i18n.localize(" (피드백 포함)", " (with feedback)") if feedback else ""
        return i18n.localize(f"✅ Notion 업데이트 성공: {page_id[:8]} -> '{status}'{feedback_msg}", f"✅ Notion updated: {page_id[:8]} -> '{status}'{feedback_msg}")

    except Exception as e:
        return i18n.localize(f"❌ Notion 업데이트 실패: {str(e)}", f"❌ Notion update failed: {str(e)}")
    
def delete_notion_page(page_id: str) -> str:
    """
    Deletes a specific page using its 'page_id'. 
    If you only know the title, call 'get_notion_pages_by_status' first to find the ID.
    """
    token = os.getenv("NOTION_TOKEN")
    url = f"https://api.notion.com/v1/pages/{page_id}"
    
    headers = {
        "Authorization": f"Bearer {token}",
        "Notion-Version": "2022-06-28",
        "Content-Type": "application/json"
    }
    
    try:
        # Perform the actual deletion (archive)
        response = requests.patch(url, headers=headers, json={"archived": True}, timeout=10)
        
        if response.status_code == 200:
            return f"✅ Successfully deleted page (ID: {page_id}). The item is now in the Trash."
        elif response.status_code == 404:
            return f"❌ Delete failed: Page ID '{page_id}' not found."
        else:
            return f"❌ Delete failed with status code: {response.status_code}"
    except Exception as e:
        return f"❌ Error during deletion: {str(e)}"

# ========================= [WIKI] =========================    

def get_wiki_detail(title: str) -> str:
    """Read the full detailed body of a wiki page."""
    content = sql_wiki.get_content_from_db_sync(title)
    if not content:
        return i18n.localize(f"'{title}'에 대한 상세 정보를 찾을 수 없습니다.", f"Could not find detailed information for '{title}'.")
    return content[:5000] # Limit detailed content to about 5000 characters

# ========================= [Calendar] =========================  
def get_caldav_client() -> caldav.DAVClient:

    apple_id = ICLOUD_APPLE_ID
    app_password = ICLOUD_APP_PASSWORD

    if not apple_id or not app_password:
        raise ValueError(i18n.localize("❌ .env 파일에 ICLOUD_APPLE_ID 및 ICLOUD_APP_PASSWORD 설정이 필요합니다.", "❌ ICLOUD_APPLE_ID and ICLOUD_APP_PASSWORD must be set in the .env file."))

    # iCloud CalDAV endpoint
    url = "https://caldav.icloud.com"
    return caldav.DAVClient(url=url, username=apple_id, password=app_password)


def calendar_control(action: str, calendar_name: str = "집", **kwargs) -> str:
    if caldav is None:
        return (
            "❌ Calendar Tool Error: the 'caldav' library is not installed "
            f"({_CALDAV_IMPORT_ERROR}). Run `pip install caldav`."
        )
    try:
        client = get_caldav_client()
        principal = client.principal()
        
        # Search for the calendar with the given name
        calendars = principal.calendars()
        target_calendar = None
        for cal in calendars:
            if cal.name == calendar_name:
                target_calendar = cal
                break
        
        if not target_calendar:
            return f"❌ Calendar '{calendar_name}' not found."

        # ----------------------------------------------------
        # 1. READ (read schedule)
        # ----------------------------------------------------
        if action == "read":
            days = kwargs.get('days', 7)
            start_limit = datetime.now()
            end_limit = start_limit + td(days=days)

            events = target_calendar.date_search(start=start_limit, end=end_limit)
            
            output = []
            for e in events:
                # caldav >= 2.0 uses icalendar; vobject is no longer bundled.
                component = e.icalendar_component
                if component is None:
                    continue

                summary = component.get('summary')
                summary_val = str(summary) if summary is not None else "No Title"

                start_dt = component.get('dtstart')
                start_raw = getattr(start_dt, 'dt', start_dt)
                start_val = str(start_raw) if start_raw is not None else "None"

                location = component.get('location')
                loc_val = str(location) if location is not None else "None"

                uid = component.get('uid')
                uid_val = str(uid) if uid is not None else "None"

                output.append(f"{summary_val} | {start_val} | Loc:{loc_val} | ID:{uid_val}")
            
            return "\n".join(output) if output else "No events found."

        # ----------------------------------------------------
        # 2. ADD (add schedule)
        # ----------------------------------------------------
        elif action == "add":
            summary = kwargs.get('summary', 'New Event')
            location = kwargs.get('location', '')
            start_str = kwargs.get('start')  # Format: 'YYYY-MM-DD HH:MM:SS'
            end_str = kwargs.get('end')      # Format: 'YYYY-MM-DD HH:MM:SS'

            dt_format = "%Y-%m-%d %H:%M:%S"
            start_dt = datetime.strptime(start_str, dt_format)
            end_dt = datetime.strptime(end_str, dt_format)

            target_calendar.save_event(
                dtstart=start_dt,
                dtend=end_dt,
                summary=summary,
                location=location
            )
            return "✅ Event added successfully"

        # ----------------------------------------------------
        # 3. UPDATE (modify schedule)
        # ----------------------------------------------------
        elif action == "update":
            event_id = kwargs.get('event_id')
            new_summary = kwargs.get('summary')

            if not event_id:
                return "❌ Event ID (uid) is required for update."

            # Search schedule by UID
            event = target_calendar.event_by_uid(event_id)

            with event.edit_icalendar_component() as component:
                if new_summary:
                    component['summary'] = new_summary

            # Apply changes
            event.save()
            return "✅ Update Success"

        else:
            return "❌ Invalid action"

    except caldav.lib.error.AuthorizationError:
        return i18n.localize("❌ iCloud CalDAV 인증 실패: Apple ID 또는 앱 전용 암호를 확인하세요.", "❌ iCloud CalDAV authentication failed: check your Apple ID or app-specific password.")
    except Exception as e:
        return f"❌ Calendar Tool Error: {str(e)}"

# ========================= [Ingredient Manager] =========================  
def list_ingredients() -> List[dict]:
    """
    Query all ingredient inventory items.
    Returns: Ingredient list (each item includes id, name, unit, current_quantity, min_quantity, category, expiry_date, is_low_stock, is_expired)
    """
    ingredients = ingredient_services.list_all_ingredients()
    return [
        {
            "id": ing.id,
            "name": ing.name,
            "unit": ing.unit,
            "current_quantity": ing.current_quantity,
            "min_quantity": ing.min_quantity,
            "category": ing.category,
            "expiry_date": ing.expiry_date,
            "is_low_stock": ing.is_low_stock(),
            "is_expired": ing.is_expired(),
        }
        for ing in ingredients
    ]


def add_ingredient(name: str, unit: str = "pcs", current_quantity: float = 0.0,
                   min_quantity: float = 1.0, category: str = "기타",
                   expiry_date: str = "") -> dict:
    """
    Register a new ingredient in inventory.
    Args:
        name: Ingredient name
        unit: Measurement unit (default: pcs)
        current_quantity: Initial quantity (default: 0)
        min_quantity: Minimum stock threshold (default: 1)
        category: Category (default: 기타)
        expiry_date: Expiry date (YYYY-MM-DD format, required)
    Returns: Registered ingredient info
    """
    ingredient = ingredient_services.add_new_ingredient(name, unit, current_quantity, min_quantity, category, expiry_date)
    return ingredient.to_dict()


def get_ingredient(ingredient_id: int) -> Optional[dict]:
    """
    Query detailed info for a specific ingredient.
    Args:
        ingredient_id: Unique ingredient ID
    Returns: Ingredient info or None
    """
    ingredient = ingredient_services.get_ingredient(ingredient_id)
    if ingredient:
        return ingredient.to_dict()
    return None


def receive_stock(ingredient_id: int, quantity: float, note: str = "") -> dict:
    """
    Perform stock receiving.
    Args:
        ingredient_id: Unique ingredient ID
        quantity: Receiving quantity
        note: Memo (optional)
    Returns: Created transaction record
    """
    tx = ingredient_services.receive_stock(ingredient_id, quantity, note)
    return tx.to_dict()


def consume_stock(ingredient_id: int, quantity: float, note: str = "") -> dict:
    """
    Perform stock consumption (usage).
    Args:
        ingredient_id: Unique ingredient ID
        quantity: Usage quantity
        note: Memo (optional)
    Returns: Created transaction record
    Raises:
        ValueError: Raised when the ingredient is missing or stock is insufficient
    """
    tx = ingredient_services.consume_stock(ingredient_id, quantity, note)
    return tx.to_dict()


def remove_ingredient(ingredient_id: int) -> dict:
    """
    Remove an ingredient from inventory.
    Args:
        ingredient_id: Unique ID of the ingredient to delete
    Returns: {"success": True/False}
    """
    success = ingredient_services.remove_ingredient(ingredient_id)
    return {"success": success}


def get_low_stock_report() -> List[dict]:
    """
    Query ingredients below the minimum stock threshold.
    Returns: List of low-stock ingredients
    """
    low_stock = ingredient_services.get_low_stock_report()
    return [ing.to_dict() for ing in low_stock]


def get_transaction_history(ingredient_id: int) -> List[dict]:
    """
    Query transaction history for a specific ingredient.
    Args:
        ingredient_id: Unique ingredient ID
    Returns: List of transaction records
    """
    transactions = ingredient_services.get_transaction_history(ingredient_id)
    return [tx.to_dict() for tx in transactions]


def get_all_transactions() -> List[dict]:
    """
    Query all transaction history.
    Returns: List of all transaction records
    """
    transactions = ingredient_services.get_all_transactions()
    return [tx.to_dict() for tx in transactions]


def get_inventory_summary() -> dict:
    """
    Query the overall inventory summary.
    Returns: {total_items, low_stock_count, expired_count, categories, low_stock_items, expired_items}
    """
    return ingredient_services.get_inventory_summary()


def update_ingredient(ingredient_id: int, **kwargs) -> Optional[dict]:
    """
    Modify an existing ingredient's info.
    Args:
        ingredient_id: Unique ID of the ingredient to modify
        **kwargs: Fields to modify (some of name, unit, current_quantity, min_quantity, category, expiry_date)
    Returns: Modified ingredient info or None
    """
    ingredient = ingredient_services.update_ingredient_info(ingredient_id, **kwargs)
    if ingredient:
        return ingredient.to_dict()
    return None

def get_ingredient_services_function_map() -> dict:
    """
    Return the mapping from tool name to actual function.
    When the LLM returns a tool name, the actual function can be invoked via this mapping.
    """
    return {
        "list_ingredients": list_ingredients,
        "add_ingredient": add_ingredient,
        "get_ingredient": get_ingredient,
        "receive_stock": receive_stock,
        "consume_stock": consume_stock,
        "remove_ingredient": remove_ingredient,
        "get_low_stock_report": get_low_stock_report,
        "get_transaction_history": get_transaction_history,
        "get_all_transactions": get_all_transactions,
        "get_inventory_summary": get_inventory_summary,
        "update_ingredient": update_ingredient,
    }

# ========================= [Yahoo Finance] =========================  



def get_stock_summary(symbol: str, period: str = "5d") -> dict:
    """
    Perform stock price lookup and summary at once. Returns text ready for direct use in an LLM response.

    Args:
        symbol: Stock symbol
        period: Lookup period

    Returns:
        Formatted summary string
    """
    
    return get_stock_price(symbol, period)