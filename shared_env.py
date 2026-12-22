from apscheduler.schedulers.asyncio import AsyncIOScheduler
from typing import List, Dict, Any, Optional
import pytz
from naver_mail.naver_mail import NaverEmail
from notion_client import Client as NotionClient
from dotenv import load_dotenv, set_key
import asyncio
from ollama import Client, AsyncClient
from openai import OpenAI  # OpenAI SDK usage
import chromadb
import os
import i18n
import json
from chat_sql_wiki_manager import SQLWikiManager
from chat_graph_wiki_manager import WikiGraph
from chat_tool_google import GoogleAssistantTools
from stock_information.kis_api_tools import KISTradingDirectClient
from chat_mcp_manager import *
from sentence_transformers import SentenceTransformer
from datetime import datetime, timedelta as td
from email.mime.text import MIMEText
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
import html
import re
from ingredient_manager.ingredient_services import InventoryService
from location_information.location_comprehensive_information import IntegratedPlaceExplorer
from video_tool.comfy_video_tool import ComfyVideoTool
import httpx
import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry
import inspect
import multiprocessing
from async_redis_lock import AsyncRedisLock
import uuid
from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance, 
    VectorParams, 
    PointStruct, 
    Filter, 
    FieldCondition, 
    MatchValue
)
import time
import logging
from typing import Optional, List, Dict, Any, Tuple
from dataclasses import dataclass
import holidays  # pip install holidays required

raw_users = os.getenv("ALLOWED_USERS", "")
ALLOWED_USERS = [int(user_id.strip()) for user_id in raw_users.split(",") if user_id.strip()]

# model_lock = asyncio.Lock()
# llm_locks = {
#     "mini": asyncio.Lock(),
#     "studio": asyncio.Lock()
# }
llm_locks = None
manager = None
# llm_locks is now a set of locks safely shared across processes.
app = None

summary_queue = asyncio.Queue()

# Load credentials
load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
NOTION_TOKEN = os.getenv("NOTION_TOKEN")
NOTION_DATABASE_ID = os.getenv("NOTION_DATABASE_ID")
NOTION_DATABASE_ID_TASK = os.getenv("NOTION_DATABASE_ID_TASK")
NOTION_DATABASE_ID_CODING = os.getenv("NOTION_DATABASE_ID_CODING")
NAVER_ID = os.getenv("NAVER_ID")
NAVER_SECRET = os.getenv("NAVER_SECRET")
KAKAO_KEY = os.getenv("KAKAO_KEY")
PROJECT_DIR = os.getenv("PROJECT_DIR", os.getcwd())
EMAIL_SENDER = os.getenv("EMAIL_SENDER")
EMAIL_RECEIVER = os.getenv("EMAIL_RECEIVER")
EMAIL_PASSWORD = os.getenv("EMAIL_PASSWORD")
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")
OLLAMA_HOST_STUDIO = os.getenv("OLLAMA_HOST_STUDIO", "http://169.254.96.105:11434")
WEB_SEARCH_HOST = os.getenv("WEB_SEARCH_HOST", "http://localhost:8888/search")
KIS_APP_KEY = os.getenv("KIS_APP_KEY")
KIS_APP_SECRET = os.getenv("KIS_APP_SECRET")
KIS_APP_REAL_KEY = os.getenv("KIS_APP_REAL_KEY")
KIS_APP_REAL_SECRET = os.getenv("KIS_APP_REAL_SECRET")
KIS_CANO = os.getenv("KIS_CANO")
KIS_REAL_CANO = os.getenv("KIS_REAL_CANO")
""".env에서 인증 정보를 가져와 iCloud CalDAV 클라이언트를 생성합니다."""
ICLOUD_APPLE_ID = os.getenv("ICLOUD_APPLE_ID")
ICLOUD_APP_PASSWORD = os.getenv("ICLOUD_APP_PASSWORD")
TIMEZONE = os.getenv("TIMEZONE", "Asia/Seoul")
MYSQL_ROOT_PASSWORD = os.getenv("MYSQL_ROOT_PASSWORD")
MYSQL_DATABASE = os.getenv("MYSQL_DATABASE")

# client = Client(host='http://mac-mini.local:11434')
# client = Client(host='http://Rachelsui-iMac.local:11434')
# =================================================================
# [CORE CONFIG] OpenAI SDK & MLX-LM Connection
# =================================================================
# clientMlx = OpenAI(
#     base_url="http://localhost:8000/v1",
#     api_key="mlx-m2-max-power" # dummy key used because this is a local server
# )

# clientMlxStudio = OpenAI(
#     base_url="http://mac-studio.local:8000/v1",
#     api_key="mlx-m4-max-power" # dummy key used because this is a local server
# )

# =================================================================
# Ollama Tool Definitions (Schema)
# =================================================================

SHELL_CMD = [
    {
        "type": "function",
        "function": {
            "name": "safe_bash",
            "description": "Executes Bash shell commands with security validation. Supports complex tasks such as Xcode builds and simulator control (simctl). [Caution] 1) When building with Xcode, you MUST add the '-derivedDataPath ./build' option to isolate build files inside the project. 2) Build tasks are allowed up to 600 seconds, but other general commands must complete within 60 seconds. 3) Use the xcrun simctl command to control the simulator.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "Bash command to execute (e.g., 'xcodebuild -scheme MyProject -derivedDataPath ./build')"
                    },
                    "work_dir": {
                        "type": "string",
                        "description": "Working directory path in which to run the command (defaults to the project root)."
                    },
                    "timeout": {
                        "type": "integer",
                        "description": "Command execution timeout in seconds. Recommended: up to 600 for Xcode builds, 60 for general commands."
                    }
                },
                "required": ["command"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read file content.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write or overwrite file content.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"}
                },
                "required": ["path", "content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files in directory.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"]
            }
        }
    },
]

WEB_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": (
                "Search the web for information. For recent news, pass "
                "categories='news' and time_range='week' or 'month'. "
                "If results are insufficient, change the query or parameters; "
                "never repeat the exact same search."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "categories": {
                        "type": "string",
                        "description": "SearXNG category, e.g. 'general' or 'news'."
                    },
                    "time_range": {
                        "type": "string",
                        "description": "Recency filter: day, week, month, or year."
                    },
                    "language": {
                        "type": "string",
                        "description": "Language code, e.g. 'ko' or 'en'."
                    },
                    "pageno": {
                        "type": "integer",
                        "description": "Page number (1-based)."
                    }
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "read_web",
            "description": "Read content from a web page.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"]
            }
        }
    },
]

ETC_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "send_email",
            "description": "Send an email.",
            "parameters": {
                "type": "object",
                "properties": {
                    "subject": {"type": "string"},
                    "summary": {"type": "string"}
                },
                "required": ["subject", "summary"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "analyze_swing_video",
            "description": "Analyze golf swing video and return insights.",
            "parameters": {
                "type": "object",
                "properties": {"file_name": {"type": "string"}},
                "required": ["file_name"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "calendar_control",
            "description": "Reads, adds, and updates events in the '집' calendar based on iCloud CalDAV. Works immediately against the '집' calendar without a separate list lookup.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["read", "add", "update"],
                        "description": "Action to perform: read events (read), add events (add), update events (update)"
                    },
                    "calendar_name": {
                        "type": "string",
                        "enum": ["집"],
                        "default": "집",
                        "description": "Target calendar name. Default is '집'."
                    },
                    "summary": {
                        "type": "string",
                        "description": "Event title (required for add and update)"
                    },
                    "start": {
                        "type": "string",
                        "description": "Start date-time. Must follow the 'YYYY-MM-DD HH:MM:SS' format. (e.g., 2026-04-24 14:00:00)"
                    },
                    "end": {
                        "type": "string",
                        "description": "End date-time. Must follow the 'YYYY-MM-DD HH:MM:SS' format."
                    },
                    "days": {
                        "type": "integer",
                        "default": 7,
                        "description": "Period to query in days (used for read. Queries from today through N days ahead)"
                    },
                    "event_id": {
                        "type": "string",
                        "description": "Unique UID of the event, required for update. You must first obtain the ID via read."
                    }
                },
                "required": ["action"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_stock_summary",
            "description": "Fetches summary information for the specified stock symbol, such as current price, change rate, and period high/low, as human-readable text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {
                        "type": "string",
                        "description": "Stock symbol to query (e.g., 'AAPL', 'TSLA' for the US market; '005930.KS', '035420.KS' for the Korean market)"
                    },
                    "period": {
                        "type": "string",
                        "description": "Period for which to query stock price data",
                        "enum": ["1d", "5d", "1mo", "3mo", "6mo", "1y", "5y"],
                        "default": "5d"
                    }
                },
                "required": ["symbol"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_place_info",
            "description": "Fetches the address, coordinates, and nearby restaurants and tourist attractions for the specified place name. Supports both locations in Korea (using the Naver/Kakao API) and overseas locations (using OpenStreetMap).",
            "parameters": {
                "type": "object",
                "properties": {
                    "location_name": {
                        "type": "string",
                        "description": "Name of the place to query (e.g., '영종도 인스파이어', '강남역 맛집', '에펠탑', '도쿄 타워')"
                    }
                },
                "required": ["location_name"]
            }
        }
    },
]

EXPENSE_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "save_expense_to_db",
            "description": "Save structured expense/income data to the database. Convert relative dates (today, yesterday) to YYYY-MM-DD and units (만원, ten-thousand KRW) to full numbers.",
            "parameters": {
                "type": "object",
                "properties": {
                    "expense_type": {"type": "string", "enum": ["지출", "수입", "투자", "저축"]},
                    "amount": {"type": "integer", "description": "Final calculated amount (e.g., 10000)"},
                    "date": {"type": "string", "description": "Date in YYYY-MM-DD format"},
                    "category": {"type": "string", "enum": ["식비", "교통", "월급", "기타", "주식", "예금", "가상자산"]},
                    "description": {"type": "string", "description": "Brief details of the transaction"}
                },
                "required": ["expense_type", "amount", "date", "category", "description"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_expense_list_direct",
            "description": "Directly query the database for expense records using year and month parameters.",
            "parameters": {
                "type": "object",
                "properties": {
                    "year_start": {"type": "integer"},
                    "month_start": {"type": "integer", "minimum": 1, "maximum": 12},
                    "year_end": {"type": "integer"},
                    "month_end": {"type": "integer", "minimum": 1, "maximum": 12}
                },
                "required": ["year_start", "month_start", "year_end", "month_end"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "update_expense_in_db",
            "description": "Update an existing expense record in the database using its unique ID. Only provided fields will be updated (Patch).",
            "parameters": {
                "type": "object",
                "properties": {
                    "expense_id": {"type": "integer", "description": "Unique ID of the expense record to update"},
                    "expense_type": {"type": "string", "enum": ["지출", "수입", "투자", "저축"]},
                    "amount": {"type": "integer", "description": "Updated amount (e.g., 10000)"},
                    "date": {"type": "string", "description": "Updated date in YYYY-MM-DD format"},
                    "category": {"type": "string", "enum": ["식비", "교통", "월급", "기타", "주식", "예금", "가상자산"]},
                    "description": {"type": "string", "description": "Updated details of the transaction"}
                },
                "required": ["expense_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "delete_expense_from_db",
            "description": "Delete an expense record from the database using its unique ID.",
            "parameters": {
                "type": "object",
                "properties": {
                    "expense_id": {"type": "integer", "description": "Unique ID of the expense record to delete"}
                },
                "required": ["expense_id"]
            }
        }
    },
]

BOT_SCHEDULE_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "add_bot_schedule",
            "description": "Create a new recurring schedule or update an existing one. To update, you MUST use 'get_bot_schedules' first to retrieve the existing job_id and pass it here. Re-use the same job_id for tasks with the same purpose to prevent duplicates.",
            "parameters": {
                "type": "object",
                "properties": {
                    "job_id": {
                        "type": "string", 
                        "description": "Unique identifier for the schedule (e.g., 'morning_news', 'daily_summary'). Use the existing ID when updating."
                    },
                    "task_name": {
                        "type": "string", 
                        "enum": ["process_daily_task"],
                        "description": "The name of the task function to execute."
                    },
                    "hour": {
                        "type": "integer", 
                        "minimum": 0, 
                        "maximum": 23, 
                        "description": "Hour in 24-hour format (0-23)."
                    },
                    "minute": {
                        "type": "integer", 
                        "minimum": 0, 
                        "maximum": 59, 
                        "description": "Minute (0-59)."
                    },
                    "args": {
                        "type": "array", 
                        "items": {"type": "string"}, 
                        "description": "Optional arguments for the task, such as keywords or topics."
                    }
                },
                "required": ["job_id", "task_name", "hour", "minute"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "remove_bot_schedule",
            "description": "Remove an existing schedule using its job_id.",
            "parameters": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string", "description": "Unique identifier for the schedule to remove"}
                },
                "required": ["job_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_bot_schedules",
            "description": "Retrieve a list of all currently registered schedules.",
            "parameters": {
                "type": "object",
                "properties": {}
            }
        }
    },
]

NOTION_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "create_notion_page_with_status",
            "description": "Create a NEW page in Notion. Use this tool when the user asks to 'add', 'create', 'register', or 'set a new item' in the Notion database. Do not look for existing pages; just create a new one.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "The title of the new page."},
                    "status": {"type": "string", "description": "The initial status (e.g., 'Requirements')."},
                    "content": {"type": "string", "description": "The text to be written in the Contents field."}
                },
                "required": ["title", "status", "content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "update_notion_page_status_and_content",
            "description": "Updates an EXISTING Notion page's status, its corresponding content field, and optional review feedback.",
            "parameters": {
                "type": "object",
                "properties": {
                    "page_id": {
                        "type": "string", 
                        "description": "The ID of the Notion page to update."
                    },
                    "status": {
                        "type": "string", 
                        "description": "The new status name (e.g., 'Done', 'Requirements')."
                    },
                    "content": {
                        "type": "string", 
                        "description": "The main analysis or requirement content for the Contents field."
                    },
                    "feedback": {
                        "type": "string", 
                        "description": "Optional: Detailed feedback or reasons for failing the review. Required when moving status back to 'Requirements'."
                    }
                },
                "required": ["page_id", "status", "content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_notion_pages_by_status",
            "description": "Searches for pages in the Notion database that match a specific status (e.g., 'Requirements', 'Done'). Returns a list of page titles and IDs.",
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {
                        "type": "string",
                        "description": "The status value to filter by."
                    }
                },
                "required": ["status"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "delete_notion_page",
            "description": "Deletes (archives) a specific Notion page. This tool requires a precise 'page_id'. If you only know the page title, you MUST first call 'get_notion_pages_by_status' to find the corresponding 'page_id' before calling this function.",
            "parameters": {
                "type": "object",
                "properties": {
                    "page_id": {
                        "type": "string",
                        "description": "The unique identifier of the Notion page to delete (e.g., '147983c2-xxxx-xxxx'). This ID must be obtained from search or list tools."
                    }
                },
                "required": ["page_id"]
            }
        }
    },
]

WIKI_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_wiki_detail",
            "description": "Retrieves the detailed content of a specific wiki page.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {
                        "type": "string",
                        "description": "The title of the wiki page to retrieve."
                    }
                },
                "required": ["title"]
            }
        }
    },
]


WEATHER_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Fetches the current weather information (temperature, feels-like temperature, humidity, wind speed, etc.) for the specified city. Defaults to Seoul.",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {
                        "type": "string",
                        "description": "English name of the city to query weather for (e.g., 'Seoul', 'Tokyo', 'New York')"
                    }
                },
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_weekly_weather",
            "description": "Fetches the weekly weather forecast for the specified city (7-day temperatures, weather conditions, precipitation, etc.). Use this to check the weather for a specific date or the trend over the next few days.",
            "parameters": {
            "type": "object",
            "properties": {
                "city": {
                "type": "string",
                "description": "English name of the city to query weather for (e.g., 'Seoul', 'Gimpo', 'New York'). If omitted, 'Seoul' is used as the default."
                }
            },
            "required": []
            }
        }
    },
]

INGREDIENT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_ingredients",
            "description": "Retrieves the list of all ingredient inventory items. Also indicates whether stock is low.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "add_ingredient",
            "description": "Registers a new ingredient in the inventory. You can specify the ingredient name, unit, initial quantity, minimum stock threshold, and category.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "Ingredient name (e.g., carrot, flour)"
                    },
                    "unit": {
                        "type": "string",
                        "description": "Measurement unit (kg, g, l, ml, pcs, box, bag, bottle, can). Default: pcs"
                    },
                    "current_quantity": {
                        "type": "number",
                        "description": "Initial stock quantity. Default: 0"
                    },
                    "min_quantity": {
                        "type": "number",
                        "description": "Minimum stock threshold (triggers a low-stock alert when below this). Default: 1"
                    },
                    "category": {
                        "type": "string",
                        "description": "Category (e.g., vegetables, fruits, meat, dairy, seasoning, other). Default: 기타"
                    },
                    "expiry_date": {
                        "type": "string", 
                        "description": "Expiry date (YYYY-MM-DD format, required). e.g., 2026-06-30"
                    },
                },
                "required": [
                    "name"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_ingredient",
            "description": "Retrieves detailed information about a specific ingredient.",
            "parameters": {
                "type": "object",
                "properties": {
                "ingredient_id": {
                    "type": "integer",
                    "description": "Unique ID of the ingredient to query"
                }
                },
                "required": [
                    "ingredient_id"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "receive_stock",
            "description": "Performs a stock-in (receiving) operation. Increases the stock of the specified ingredient and creates a transaction record.",
            "parameters": {
                "type": "object",
                "properties": {
                "ingredient_id": {
                    "type": "integer",
                    "description": "Unique ID of the ingredient to receive"
                },
                "quantity": {
                    "type": "number",
                    "description": "Quantity to receive (must be greater than 0)"
                },
                "note": {
                    "type": "string",
                    "description": "Optional note (e.g., 'purchased at the mart')"
                }
                },
                "required": [
                    "ingredient_id",
                    "quantity"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "consume_stock",
            "description": "Performs a stock-out (usage) operation. Decreases the stock of the specified ingredient and creates a transaction record. An error occurs if stock is insufficient.",
            "parameters": {
                "type": "object",
                "properties": {
                "ingredient_id": {
                    "type": "integer",
                    "description": "Unique ID of the ingredient to consume"
                },
                "quantity": {
                    "type": "number",
                    "description": "Quantity to use (must be greater than 0 and less than or equal to current stock)"
                },
                "note": {
                    "type": "string",
                    "description": "Optional note (e.g., 'making kimchi')"
                }
                },
                "required": [
                    "ingredient_id",
                    "quantity"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "remove_ingredient",
            "description": "Deletes a specific ingredient from inventory. Associated transaction records are also deleted.",
            "parameters": {
                "type": "object",
                "properties": {
                "ingredient_id": {
                    "type": "integer",
                    "description": "Unique ID of the ingredient to delete"
                }
                },
                "required": [
                    "ingredient_id"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_low_stock_report",
            "description": "Retrieves the list of ingredients at or below the minimum stock threshold.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_transaction_history",
            "description": "Retrieves the stock-in/stock-out transaction history for a specific ingredient.",
            "parameters": {
                "type": "object",
                "properties": {
                "ingredient_id": {
                    "type": "integer",
                    "description": "Unique ID of the ingredient to query"
                }
                },
                "required": [
                    "ingredient_id"
                ]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_all_transactions",
            "description": "Retrieves the full transaction history for all ingredients.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_inventory_summary",
            "description": "Retrieves an overall inventory summary. Includes the total number of ingredients, the number of low-stock ingredients, the distribution by category, and the list of low-stock ingredients.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "update_ingredient",
            "description": "Updates information for an existing ingredient. You may pass only some of the name, unit, current_quantity, min_quantity, and category fields.",
            "parameters": {
                "type": "object",
                "properties": {
                    "ingredient_id": {
                        "type": "integer",
                        "description": "Unique ID of the ingredient to update"
                    },
                    "name": {
                        "type": "string",
                        "description": "New ingredient name"
                    },
                    "unit": {
                        "type": "string",
                        "description": "New measurement unit"
                    },
                    "current_quantity": {
                        "type": "number",
                        "description": "New current quantity"
                    },
                    "min_quantity": {
                        "type": "number",
                        "description": "New minimum stock threshold"
                    },
                    "category": {
                        "type": "string",
                        "description": "New category"
                    },
                    "expiry_date": {
                        "type": "string", 
                        "description": "New expiry date (YYYY-MM-DD format)"
                    },
                },
                "required": [
                    "ingredient_id"
                ]
            }
        }
    },
]

TOOLS_ANALYSIS_STOCKS = [
    {
        "type": "function",
        "function": {
        "name": "inquire_domestic_stock_balance",
        "description": "Retrieves the domestic stock balance, holdings, valuation amount, and deposit status of the Korea Investment & Securities account.",
        "parameters": {
            "type": "object",
            "properties": {
            "env_dv": {
                "type": "string",
                "description": "Investment environment ('demo': paper trading, 'real': live trading). Default 'demo'.",
                "enum": ["demo", "real"],
                "default": "demo"
            },
            "inqr_dvsn": {
                "type": "string",
                "description": "Query type ('01': by loan date, '02': by stock). Default '01'.",
                "enum": ["01", "02"],
                "default": "01"
            }
            }
        }
        }
    },
    {
        "type": "function",
        "function": {
        "name": "get_domestic_stock_price",
        "description": "Uses the Korea Investment & Securities OPEN API to retrieve quote summary information for a domestic stock, such as current price, order book, and change rate. Can be queried by stock code or stock name.",
        "parameters": {
            "type": "object",
            "properties": {
            "stock_code": {
                "type": "string",
                "description": "6-digit stock code to query (e.g., '005930', '000660')"
            },
            "env_dv": {
                "type": "string",
                "description": "Investment environment ('demo': paper trading, 'real': live trading). Default 'demo'.",
                "enum": ["demo", "real"],
                "default": "demo"
            }
            },
            "required": ["stock_code"]
        }
        }
    },
    {
        "type": "function",
        "function": {
        "name": "get_domestic_stock_daily_chart",
        "description": "Retrieves the price trend of a domestic stock by day/week/month period.",
        "parameters": {
            "type": "object",
            "properties": {
            "stock_code": {
                "type": "string",
                "description": "6-digit stock code to query (e.g., '005930')"
            },
            "start_date": {
                "type": "string",
                "description": "Query start date (YYYYMMDD format, e.g., '20260101')"
            },
            "end_date": {
                "type": "string",
                "description": "Query end date (YYYYMMDD format, e.g., '20260131')"
            },
            "period_code": {
                "type": "string",
                "description": "Period type ('D': daily, 'W': weekly, 'M': monthly). Default 'D'.",
                "enum": ["D", "W", "M"],
                "default": "D"
            },
            "env_dv": {
                "type": "string",
                "description": "Investment environment ('demo': paper trading, 'real': live trading). Default 'demo'.",
                "enum": ["demo", "real"],
                "default": "demo"
            }
            },
            "required": ["stock_code", "start_date", "end_date"]
        }
        }
    },
    {
        "type": "function",
        "function": {
        "name": "get_domestic_stock_news_title",
        "description": "Retrieves the latest news and disclosure titles related to a stock or industry. (Supported only in the live trading environment)",
        "parameters": {
            "type": "object",
            "properties": {
            "stock_code": {
                "type": "string",
                "description": "6-digit stock code to query (leave empty for all news)"
            },
            "keyword": {
                "type": "string",
                "description": "Keyword to search news titles"
            },
            "env_dv": {
                "type": "string",
                "description": "Investment environment ('demo': paper trading, 'real': live trading). Default 'demo'.",
                "enum": ["demo", "real"],
                "default": "demo"
            }
            }
        }
        }
    },
    {
        "type": "function",
        "function": {
        "name": "inquire_domestic_stock_psbl_order",
        "description": "Retrieves the quantity and amount available for buying/selling.",
        "parameters": {
            "type": "object",
            "properties": {
            "stock_code": {
                "type": "string",
                "description": "6-digit stock code to query"
            },
            "price": {
                "type": "integer",
                "description": "Order unit price (limit price, or 0 for a market order)"
            },
            "ord_dvsn": {
                "type": "string",
                "description": "Order type ('00': limit, '01': market). Default '00'.",
                "default": "00"
            },
            "buy_sell_dvsn": {
                "type": "string",
                "description": "Trade type ('01': sellable, '02': buyable). Default '02'.",
                "enum": ["01", "02"],
                "default": "02"
            },
            "env_dv": {
                "type": "string",
                "description": "Investment environment ('demo': paper trading, 'real': live trading). Default 'demo'.",
                "enum": ["demo", "real"],
                "default": "demo"
            }
            },
            "required": ["stock_code", "price"]
        }
        }
    },
    {
        "type": "function",
        "function": {
        "name": "inquire_domestic_stock_daily_ccld",
        "description": "Retrieves the daily execution history (order/execution history).",
        "parameters": {
            "type": "object",
            "properties": {
            "start_date": {
                "type": "string",
                "description": "Query start date (YYYYMMDD format)"
            },
            "end_date": {
                "type": "string",
                "description": "Query end date (YYYYMMDD format)"
            },
            "ccld_dvsn": {
                "type": "string",
                "description": "Execution type ('00': all, '01': executed, '02': unexecuted). Default '00'.",
                "enum": ["00", "01", "02"],
                "default": "00"
            },
            "inqr_dvsn": {
                "type": "string",
                "description": "Query order ('00': descending, '01': ascending). Default '00'.",
                "enum": ["00", "01"],
                "default": "00"
            },
            "env_dv": {
                "type": "string",
                "description": "Investment environment ('demo': paper trading, 'real': live trading). Default 'demo'.",
                "enum": ["demo", "real"],
                "default": "demo"
            }
            },
            "required": ["start_date", "end_date"]
        }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_foreign_institution_total",
            "description": "Retrieves the real-time/intraday estimated ranking of domestic institutions' and foreigners' traded stocks. (Supported only in the live trading environment)",
            "parameters": {
                "type": "object",
                "properties": {
                    "market_code": {
                    "type": "string",
                    "description": "Market classification code to query ('0000': all, '0001': KOSPI, '1001': KOSDAQ). Default '0000'.",
                    "default": "0000"
                    },
                    "div_cls": {
                    "type": "string",
                    "description": "Sorting basis ('0': by quantity, '1': by amount). Default '0'.",
                    "enum": ["0", "1"],
                    "default": "0"
                    },
                    "rank_sort": {
                    "type": "string",
                    "description": "Ranking sort type ('0': top net buying, '1': top net selling). Default '0'.",
                    "enum": ["0", "1"],
                    "default": "0"
                    },
                    "etc_cls": {
                    "type": "string",
                    "description": "Investor type ('0': all, '1': foreign, '2': institutional, '3': other). Default '0'.",
                    "enum": ["0", "1", "2", "3"],
                    "default": "0"
                    }
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
        "name": "inquire_financial_ratio",
        "description": "Retrieves key financial ratios of a domestic stock (PER, PBR, ROE, ROA, EPS, BPS, etc.). (Live trading environment only)",
        "parameters": {
            "type": "object",
            "properties": {
            "stock_code": {
                "type": "string",
                "description": "6-digit domestic stock code to query (e.g., '005930')"
            },
            "div_cls": {
                "type": "string",
                "description": "Quarter classification code ('0': annual settlement, '1': quarterly). Default '0'.",
                "enum": ["0", "1"],
                "default": "0"
            }
            },
            "required": ["stock_code"]
        }
        }
    },
    {
        "type": "function",
        "function": {
        "name": "inquire_balance_sheet",
        "description": "Retrieves balance sheet items of a domestic stock (current assets, non-current assets, total liabilities, total equity, etc.). (Live trading environment only)",
        "parameters": {
            "type": "object",
            "properties": {
            "stock_code": {
                "type": "string",
                "description": "6-digit domestic stock code to query (e.g., '005930')"
            },
            "div_cls": {
                "type": "string",
                "description": "Quarter classification code ('0': annual settlement, '1': quarterly). Default '0'.",
                "enum": ["0", "1"],
                "default": "0"
            }
            },
            "required": ["stock_code"]
        }
        }
    },
    {
        "type": "function",
        "function": {
        "name": "inquire_income_statement",
        "description": "Retrieves income statement items of a domestic stock (revenue, operating profit, net income, etc.). (Live trading environment only)",
        "parameters": {
            "type": "object",
            "properties": {
            "stock_code": {
                "type": "string",
                "description": "6-digit domestic stock code to query (e.g., '005930')"
            },
            "div_cls": {
                "type": "string",
                "description": "Quarter classification code ('0': annual settlement, '1': quarterly). Default '0'.",
                "enum": ["0", "1"],
                "default": "0"
            }
            },
            "required": ["stock_code"]
        }
        }
    },
    {
        "type": "function",
        "function": {
        "name": "inquire_dividend_info",
        "description": "Retrieves the detailed dividend record of a domestic stock based on the Korea Securities Depository (dividend amount, record date, etc.) for the specified period. (Live trading environment only)",
        "parameters": {
            "type": "object",
            "properties": {
            "stock_code": {
                "type": "string",
                "description": "6-digit domestic stock code to query (e.g., '005930')"
            },
            "start_date": {
                "type": "string",
                "description": "Query start date (YYYYMMDD format). If not specified, the date one year before the current date is used.",
                "default": ""
            },
            "end_date": {
                "type": "string",
                "description": "Query end date (YYYYMMDD format). If not specified, the current date is used.",
                "default": ""
            }
            },
            "required": ["stock_code"]
        }
        }
    },
]

TOOLS_ORDER_STOCKS = [
    {
        "type": "function",
        "function": {
        "name": "inquire_domestic_stock_balance",
        "description": "Retrieves the domestic stock balance, holdings, valuation amount, and deposit status of the Korea Investment & Securities account.",
        "parameters": {
            "type": "object",
            "properties": {
            "env_dv": {
                "type": "string",
                "description": "Investment environment ('demo': paper trading, 'real': live trading). Default 'demo'.",
                "enum": ["demo", "real"],
                "default": "demo"
            },
            "inqr_dvsn": {
                "type": "string",
                "description": "Query type ('01': by loan date, '02': by stock). Default '01'.",
                "enum": ["01", "02"],
                "default": "01"
            }
            }
        }
        }
    },
    {
        "type": "function",
        "function": {
        "name": "inquire_domestic_stock_psbl_order",
        "description": "Retrieves the quantity and amount available for buying/selling.",
        "parameters": {
            "type": "object",
            "properties": {
            "stock_code": {
                "type": "string",
                "description": "6-digit stock code to query"
            },
            "price": {
                "type": "integer",
                "description": "Order unit price (limit price, or 0 for a market order)"
            },
            "ord_dvsn": {
                "type": "string",
                "description": "Order type ('00': limit, '01': market). Default '00'.",
                "default": "00"
            },
            "buy_sell_dvsn": {
                "type": "string",
                "description": "Trade type ('01': sellable, '02': buyable). Default '02'.",
                "enum": ["01", "02"],
                "default": "02"
            },
            "env_dv": {
                "type": "string",
                "description": "Investment environment ('demo': paper trading, 'real': live trading). Default 'demo'.",
                "enum": ["demo", "real"],
                "default": "demo"
            }
            },
            "required": ["stock_code", "price"]
        }
        }
    },
    {
        "type": "function",
        "function": {
        "name": "inquire_domestic_stock_daily_ccld",
        "description": "Retrieves the daily execution history (order/execution history).",
        "parameters": {
            "type": "object",
            "properties": {
            "start_date": {
                "type": "string",
                "description": "Query start date (YYYYMMDD format)"
            },
            "end_date": {
                "type": "string",
                "description": "Query end date (YYYYMMDD format)"
            },
            "ccld_dvsn": {
                "type": "string",
                "description": "Execution type ('00': all, '01': executed, '02': unexecuted). Default '00'.",
                "enum": ["00", "01", "02"],
                "default": "00"
            },
            "inqr_dvsn": {
                "type": "string",
                "description": "Query order ('00': descending, '01': ascending). Default '00'.",
                "enum": ["00", "01"],
                "default": "00"
            },
            "env_dv": {
                "type": "string",
                "description": "Investment environment ('demo': paper trading, 'real': live trading). Default 'demo'.",
                "enum": ["demo", "real"],
                "default": "demo"
            }
            },
            "required": ["start_date", "end_date"]
        }
        }
    },
    {
        "type": "function",
        "function": {
        "name": "order_domestic_stock_cash",
        "description": "Executes a cash buy or sell order for a domestic stock.",
        "parameters": {
            "type": "object",
            "properties": {
            "stock_code": {
                "type": "string",
                "description": "6-digit stock code to order"
            },
            "qty": {
                "type": "integer",
                "description": "Order quantity (integer of 1 or more)"
            },
            "price": {
                "type": "integer",
                "description": "Order unit price (price for a limit order; enter 0 for a market order '01')",
                "default": 0
            },
            "buy_sell": {
                "type": "string",
                "description": "Trade direction ('BUY': buy, 'SELL': sell)",
                "enum": ["BUY", "SELL"],
                "default": "BUY"
            },
            "ord_dvsn": {
                "type": "string",
                "description": "Order type code ('00': limit, '01': market). Default '00'.",
                "enum": ["00", "01"],
                "default": "00"
            },
            "env_dv": {
                "type": "string",
                "description": "Investment environment ('demo': paper trading, 'real': live trading). Default 'demo'.",
                "enum": ["demo", "real"],
                "default": "demo"
            }
            },
            "required": ["stock_code", "qty"]
        }
        }
    },
]

# Stage 2 (autonomous heartbeat) may ONLY use this list: the direct
# order tool is excluded, so the LLM cannot invent a quantity.
# Quantity is computed inside execute_planned_stock_order.
TOOLS_ORDER_STOCKS_STAGE2 = [
    {
        "type": "function",
        "function": {
        "name": "inquire_domestic_stock_balance",
        "description": "Retrieves the domestic stock balance, holdings, valuation amount, and deposit status of the Korea Investment & Securities account.",
        "parameters": {
            "type": "object",
            "properties": {
            "env_dv": {
                "type": "string",
                "description": "Investment environment ('demo': paper trading, 'real': live trading). Default 'demo'.",
                "enum": ["demo", "real"],
                "default": "demo"
            },
            "inqr_dvsn": {
                "type": "string",
                "description": "Query type ('01': by loan date, '02': by stock). Default '01'.",
                "enum": ["01", "02"],
                "default": "01"
            }
            }
        }
        }
    },
    {
        "type": "function",
        "function": {
        "name": "inquire_domestic_stock_psbl_order",
        "description": "Retrieves the quantity and amount available for buying/selling.",
        "parameters": {
            "type": "object",
            "properties": {
            "stock_code": {
                "type": "string",
                "description": "6-digit stock code to query"
            },
            "price": {
                "type": "integer",
                "description": "Order unit price (limit price, or 0 for a market order)"
            },
            "ord_dvsn": {
                "type": "string",
                "description": "Order type ('00': limit, '01': market). Default '00'.",
                "default": "00"
            },
            "buy_sell_dvsn": {
                "type": "string",
                "description": "Trade type ('01': sellable, '02': buyable). Default '02'.",
                "enum": ["01", "02"],
                "default": "02"
            },
            "env_dv": {
                "type": "string",
                "description": "Investment environment ('demo': paper trading, 'real': live trading). Default 'demo'.",
                "enum": ["demo", "real"],
                "default": "demo"
            }
            },
            "required": ["stock_code", "price"]
        }
        }
    },
    {
        "type": "function",
        "function": {
        "name": "execute_planned_stock_order",
        "description": "Plans the order quantity from the live balance and possible-order API, then executes the cash order. Pass buy_sell and action_stage only -- NEVER pass a quantity; quantity is computed by the tool and the order is refused if the balance or possible-order lookup fails.",
        "parameters": {
            "type": "object",
            "properties": {
            "stock_code": {
                "type": "string",
                "description": "6-digit stock code to order"
            },
            "buy_sell": {
                "type": "string",
                "description": "Trade direction ('BUY': buy, 'SELL': sell)",
                "enum": ["BUY", "SELL"]
            },
            "action_stage": {
                "type": "string",
                "description": "Stage from Stage 1 ('BUY_STAGE_1', 'BUY_STAGE_2', 'BUY_STAGE_3' for BUY, 'SELL_BUBBLE' for SELL)",
                "enum": ["BUY_STAGE_1", "BUY_STAGE_2", "BUY_STAGE_3", "SELL_BUBBLE"]
            },
            "price": {
                "type": "integer",
                "description": "Order unit price (price for a limit order; enter 0 for a market order '01')",
                "default": 0
            },
            "ord_dvsn": {
                "type": "string",
                "description": "Order type code ('00': limit, '01': market). Default '00'.",
                "enum": ["00", "01"],
                "default": "00"
            },
            "env_dv": {
                "type": "string",
                "description": "Must be 'real': this tool orders on the live account.",
                "enum": ["real"],
                "default": "real"
            }
            },
            "required": ["stock_code", "buy_sell", "action_stage"]
        }
        }
    },
]

MAIL_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_naver_emails",
            "description": "Retrieves the Naver email list and part of the message bodies. You can specify filter conditions such as read status, query period, title search keyword, and number of emails to fetch.",
            "parameters": {
            "type": "object",
            "properties": {
                "is_unread_only": {
                    "type": "boolean",
                    "description": "Whether to query only unread emails. If True, queries only unread emails; if False, queries all emails. Default True.",
                    "default": True
                },
                "start_date": {
                    "type": "string",
                    "description": "Query start date (YYYYMMDD format). If specified, only emails on or after that date are fetched."
                },
                "end_date": {
                    "type": "string",
                    "description": "Query end date (YYYYMMDD format). If specified, only emails on or before that date are fetched."
                },
                "search_keyword": {
                    "type": "string",
                    "description": "Email title search keyword. Specify this to search only for emails containing a particular word or keyword."
                },
                "max_count": {
                    "type": "integer",
                    "description": "Maximum number of emails to query. Default 10.",
                    "default": 10
                }
            },
            "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_gmail",
            "description": "Searches Gmail for emails by a specific keyword or sender.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string", 
                        "description": "Gmail search operator (e.g., 'from:naver', 'subject:meeting', 'after:2026/04/01')"
                    },
                    "max_results": {
                        "type": "integer",
                        "description": "Maximum number of emails to fetch (default: 5)"
                    }
                },
                "required": ["query"]
            }
        }
    },
    # {
    #     "type": "function",
    #     "function": {
    #         "name": "send_gmail",
        #         "description": "Compose and send an email to the recipient.",
    #         "parameters": {
    #             "type": "object",
    #             "properties": {
        #                 "to": {"type": "string", "description": "Recipient email address"},
        #                 "subject": {"type": "string", "description": "Email subject"},
        #                 "body": {"type": "string", "description": "Email body content"}
    #             },
    #             "required": ["to", "subject", "body"]
    #         }
    #     }
    # },
    # 
]

TOOLS = SHELL_CMD + WEB_TOOLS + ETC_TOOLS + BOT_SCHEDULE_TOOLS + NOTION_TOOLS + WIKI_TOOLS + EXPENSE_TOOLS + WEATHER_TOOLS + INGREDIENT_TOOLS + TOOLS_ANALYSIS_STOCKS + TOOLS_ORDER_STOCKS + MAIL_TOOLS

# =================================================================
# [CORE CONFIG] OLLAMA & Agent-based LLM Management
# =================================================================
from llm_agent_config import (
    get_server_host,
    get_agent_config,
    get_agent_lock,
    get_llm_locks,
    get_ollama_client,
    get_async_ollama_client,
    AgentLLMConfig,
    DynamicLLMLocks
)

client = get_ollama_client(agent_name="chat")

notion = NotionClient(auth=os.getenv("NOTION_TOKEN"))

# ========================= [CONFIG] =========================
MAX_DISPLAY_CHARS = 3000
MODEL = get_agent_config("chat").model
MODEL_STUDIO = get_agent_config("studio").model
MODEL_HEARTBEAT = get_agent_config("heartbeat").model
MODEL_STOCK_HEARTBEAT = get_agent_config("stock").model
STUDIO_IP = "192.168.0.10"
PROJECT_DIR = os.getenv("PROJECT_DIR", os.getcwd())
CODE_WORK_DIR = os.getenv("CODE_WORK_DIR", "/workspace/coding")
MEMORY_FILE = "MEMORY.md"      # Detailed technical log (Procedural)
TOPICS_FILE = "TOPICS.md"      # Project milestones (Semantic)
MAX_HISTORY = 20               # Conversation context retention limit
WIKI_SCHEMA_FILE = "WIKI_SCHEMA.md"
OLLAMA_EMBED_URL = get_server_host("mini") + "/api/embeddings"
EMBED_MODEL = "bge-m3:567m"
PLANNER_MODEL = get_agent_config("planner").model
MAX_HISTORY = 10
TASK_MAPPING = {}
TASK_JOB_RUNNING = False
TASK_DEVELOPMENT_JOB_RUNNING = False
REASONING_MODES = False
# HEARTBEAT_ENABLES = True
BUSINESS_MODE = False
COMMON_WIKI_PATH = "storage/common/wiki"
ADVANCED_WIKI_ROOT_DIR = "storage"  # Top-level folder to watch
# embed_model = SentenceTransformer('jhgan/ko-sroberta-multitask')
COMFY_UI_HOST = os.getenv("COMFY_UI_HOST", "http://localhost:8188")
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
OUTPUT_BASE_DIR = os.path.join(PROJECT_ROOT, "Business", "Execution_Dashboard")

CURRENT_COMPANY_GOAL = "개인이 정확하고 확실하게 성공할 수 있는 월 1000만원 이상의 수익을 낼 수 있는 창업을 위한 상세 준비 방안을 준비해 줘."
DEFAULT_BOOK_GOAL = "현재의 AI의 llm을 활용한 agent 구성과 Vibe coding을 통한 서비스 구성과 관련된 책을 출간하고 싶어."

mcp_manager = MCPRuntimeManager()
sql_wiki = SQLWikiManager()
wiki_graph = WikiGraph()
google_tool = GoogleAssistantTools()
naver_email_tool = NaverEmail()
ingredient_services = InventoryService()
place_explorer = IntegratedPlaceExplorer(NAVER_ID, NAVER_SECRET, KAKAO_KEY)

input_queue = multiprocessing.Queue()
shared_business_mode = multiprocessing.Value('b', False)

# chroma_client = chromadb.Client()
# CHROMA_PATH = os.environ.get("CHROMA_PATH", "./storage/chroma")
# chroma_client = chromadb.PersistentClient(path=CHROMA_PATH)

QDRANT_PATH = os.environ.get("QDRANT_PATH", "./storage/qdrant")
qdrant_client = QdrantClient(path=QDRANT_PATH)

COLLECTION_NAME = "memory"
# Create the collection initially if it does not exist (768 dimensions: based on ko-sroberta-multitask)
if not qdrant_client.collection_exists(COLLECTION_NAME):
    qdrant_client.create_collection(
        collection_name=COLLECTION_NAME,
        vectors_config=VectorParams(size=768, distance=Distance.COSINE),
    )


kis_client = KISTradingDirectClient(
        app_key=KIS_APP_KEY,
        app_secret=KIS_APP_SECRET,
        cano=KIS_CANO,
        acnt_prdt_cd="01",
        is_demo=True
    )
kis_real_client = KISTradingDirectClient(
        app_key=KIS_APP_REAL_KEY,
        app_secret=KIS_APP_REAL_SECRET,
        cano=KIS_REAL_CANO,
        acnt_prdt_cd="01",
        is_demo=False
    )
comfy_video_generator = ComfyVideoTool(server_address=COMFY_UI_HOST)
# collection = chroma_client.get_or_create_collection(name="memory")

# Use an asynchronous scheduler
scheduler = AsyncIOScheduler(timezone=pytz.timezone('Asia/Seoul'))

def safe_split(text, limit=1500):  # Set to 1500 characters with headroom rather than exactly 2000
    if not text:
        return []
    
    chunks = []
    # Iterate through the text up to the limit length and trim it
    for i in range(0, len(text), limit):
        chunk_content = text[i:i + limit]
        chunks.append({
            "type": "text",
            "text": {
                "content": chunk_content
            }
        })
    return chunks

def format_to_telegram_html(text, max_len=3000):
    # 1. Trim the beginning (keep the most recent content)
    if len(text) > max_len:
        text = "..." + text[-max_len:]

    # 2. Basic escaping (most important: replace <, >, &, etc. with text)
    text = re.sub(r'<br\s*/?>', '\n', text, flags=re.IGNORECASE)
    text = re.sub(r'</?(?:b|strong)>',
                  lambda m: '\x01/B\x01' if m.group(0).startswith('</') else '\x01B\x01',
                  text, flags=re.IGNORECASE)
    text = re.sub(r'</?(?:i|em)>',
                  lambda m: '\x01/I\x01' if m.group(0).startswith('</') else '\x01I\x01',
                  text, flags=re.IGNORECASE)
    safe_text = html.escape(text)

    # 3. Bold (**text** -> <b>text</b>)
    # Use non-greedy matching to prevent unclosed **
    safe_text = re.sub(r'\*\*(.*?)\*\*', r'<b>\1</b>', safe_text)
    safe_text = (safe_text
                 .replace('\x01B\x01', '<b>').replace('\x01/B\x01', '</b>')
                 .replace('\x01I\x01', '<i>').replace('\x01/I\x01', '</i>'))
    safe_text = safe_text.replace('<b><b>', '<b>').replace('</b></b>', '</b>')

    # 4. Table handling
    lines = safe_text.split('\n')
    formatted_lines = []
    for line in lines:
        header = re.match(r'^\s*#{1,6}\s+(.*)$', line)
        if header:
            title = header.group(1).strip()
            formatted_lines.append(title if title.startswith('<b>') else f'<b>{title}</b>')
        elif '|' in line and '---' not in line:
            cells = [cell.strip() for cell in line.split('|') if cell.strip()]
            if cells:
                formatted_lines.append("• " + " : ".join(cells))
        elif '---' in line and '|' in line:
            continue
        else:
            formatted_lines.append(line)
    
    result = "\n".join(formatted_lines)

    # 5. [Key] Force-repair unclosed tags
    # If <b> is open at the end of truncated text without </b>, append it
    for tag in ('b', 'i'):
        while result.count(f'</{tag}>') > result.count(f'<{tag}>'):
            result = result.replace(f'</{tag}>', '', 1)
        missing = result.count(f'<{tag}>') - result.count(f'</{tag}>')
        if missing > 0:
            result += f'</{tag}>' * missing
        
    return result

# ============================================================================
# Exception and settings classes
# ============================================================================

class StreamingHealthException(Exception):
    """스트리밍 응답 건강성 문제 발생 시 예외"""
    pass

class TimeoutException(Exception):
    """타임아웃 발생 시 예외"""
    pass

class ConnectionFailureException(Exception):
    """연결 실패 발생 시 예외"""
    pass

@dataclass
class StreamingHealthConfig:
    """스트리밍 응답 건강성 및 타임아웃 설정"""
    RESPONSE_TIMEOUT: float = 300.0          # Total response timeout (seconds)
    CHUNK_TIMEOUT: float = 300.0             # Inter-chunk receive timeout (seconds)
    CONNECT_TIMEOUT: float = 300.0           # Connection timeout (seconds)
    
    MAX_CONTENT_LENGTH: int = 30000         # Maximum content length (characters)
    MAX_THINKING_LENGTH: int = 20000         # Maximum thinking length (characters)
    
    MAX_CONNECTION_RETRIES: int = 5         # Number of connection-failure retries
    MAX_TIMEOUT_RETRIES: int = 3            # Number of timeout/health retries
    INITIAL_RETRY_DELAY: float = 2.0        # Initial retry delay (seconds)
    
    VERBOSE: bool = True


class StreamingResponseMonitor:
    """스트리밍 응답 모니터링 클래스"""
    
    def __init__(self, config: StreamingHealthConfig):
        self.config = config
        self.start_time = None
        self.last_chunk_time = None
        self.content_length = 0
        self.thinking_length = 0
        self.chunk_count = 0
        self.logger = logging.getLogger("StreamingMonitor")
    
    def start_monitoring(self):
        self.start_time = time.time()
        self.last_chunk_time = self.start_time
        self.content_length = 0
        self.thinking_length = 0
        self.chunk_count = 0
    
    def on_chunk_received(self, chunk: Dict[str, Any]) -> Optional[str]:
        self.chunk_count += 1
        current_time = time.time()
        
        # 1. Check inter-chunk receive timeout
        chunk_wait_time = current_time - self.last_chunk_time
        if chunk_wait_time > self.config.CHUNK_TIMEOUT:
            return i18n.localize(f"⏱️ 청크 수신 타임아웃 ({chunk_wait_time:.1f}s > {self.config.CHUNK_TIMEOUT}s)", f"⏱️ Chunk receive timeout ({chunk_wait_time:.1f}s > {self.config.CHUNK_TIMEOUT}s)")
        
        # 2. Check total response time timeout
        total_time = current_time - self.start_time
        if total_time > self.config.RESPONSE_TIMEOUT:
            return i18n.localize(f"⏱️ 전체 응답 타임아웃 ({total_time:.1f}s > {self.config.RESPONSE_TIMEOUT}s)", f"⏱️ Total response timeout ({total_time:.1f}s > {self.config.RESPONSE_TIMEOUT}s)")
        
        # 3. Check content length limit
        if 'message' in chunk and 'content' in chunk.get('message', {}):
            delta = chunk['message']['content']
            if delta:
                self.content_length += len(delta)
                if self.content_length > self.config.MAX_CONTENT_LENGTH:
                    return i18n.localize(f"📏 콘텐츠 길이 초과 ({self.content_length} > {self.config.MAX_CONTENT_LENGTH}자)", f"📏 Content length exceeded ({self.content_length} > {self.config.MAX_CONTENT_LENGTH} chars)")
        
        # 4. Check thinking length limit
        if 'message' in chunk and 'thinking' in chunk.get('message', {}):
            delta = chunk['message']['thinking']
            if delta:
                self.thinking_length += len(delta)
                if self.thinking_length > self.config.MAX_THINKING_LENGTH:
                    return i18n.localize(f"🧠 Thinking 길이 초과 ({self.thinking_length} > {self.config.MAX_THINKING_LENGTH}자)", f"🧠 Thinking length exceeded ({self.thinking_length} > {self.config.MAX_THINKING_LENGTH} chars)")
        
        self.last_chunk_time = current_time
        return None

    def log_stats(self):
        if self.config.VERBOSE:
            elapsed = time.time() - self.start_time if self.start_time else 0
            self.logger.info(
                f"스트리밍 완료: {elapsed:.2f}s | 청크: {self.chunk_count} | "
                f"콘텐츠: {self.content_length}자 | thinking: {self.thinking_length}자"
            )

# ============================================================================
# SessionManager - session-based file management
# ============================================================================


class SessionManager:
    """세션 ID 기준으로 대화 및 Thinking 정보를 파일로 관리"""

    SESSIONS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sessions")

    # Keep only the recent portion of session files so they do not grow indefinitely (adjustable via environment variables)
    MAX_FILE_BYTES = int(float(os.getenv("SESSION_MAX_FILE_MB", "2")) * 1024 * 1024)
    MAX_MESSAGES = int(os.getenv("SESSION_MAX_MESSAGES", "500"))
    MAX_TOOL_CALLS = int(os.getenv("SESSION_MAX_TOOL_CALLS", "500"))
    MAX_THINKING_BYTES = int(float(os.getenv("SESSION_MAX_THINKING_MB", "1")) * 1024 * 1024)
    MAX_UI_MESSAGES = int(os.getenv("SESSION_UI_MAX_MESSAGES", "300"))
    TAIL_SCAN_BYTES = 256 * 1024

    @staticmethod
    def _ensure_dir():
        os.makedirs(SessionManager.SESSIONS_DIR, exist_ok=True)

    @staticmethod
    def _session_dir(session_id: str) -> str:
        return os.path.join(SessionManager.SESSIONS_DIR, session_id)

    @staticmethod
    def _tail_bytes(path: str, max_bytes: int, drop_partial_line: bool = True) -> bytes:
        """파일 끝에서 max_bytes만큼 읽는다. 기본적으로 잘린 첫 줄은 버린다."""
        try:
            with open(path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                start = max(0, size - max_bytes)
                f.seek(start)
                data = f.read()
            if start > 0 and drop_partial_line:
                newline = data.find(b"\n")
                data = data[newline + 1:] if newline >= 0 else b""
            return data
        except OSError:
            return b""

    @staticmethod
    def _trim_jsonl(path: str, max_bytes: int, max_lines: int) -> int | None:
        """JSONL 파일이 한도를 넘으면 최근 줄만 남긴다. 남긴 줄 수를 반환."""
        try:
            if os.path.getsize(path) <= max_bytes:
                return None
        except OSError:
            return None

        lines = [line for line in SessionManager._tail_bytes(path, max_bytes).splitlines() if line.strip()]
        if len(lines) > max_lines:
            lines = lines[-max_lines:]

        tmp_path = path + ".tmp"
        try:
            with open(tmp_path, "wb") as f:
                if lines:
                    f.write(b"\n".join(lines) + b"\n")
            os.replace(tmp_path, path)
        except OSError:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            return None
        return len(lines)

    @staticmethod
    def _trim_text(path: str, max_bytes: int) -> bool:
        """텍스트 파일이 한도를 넘으면 최근 내용만 남긴다."""
        try:
            if os.path.getsize(path) <= max_bytes:
                return False
        except OSError:
            return False

        data = SessionManager._tail_bytes(path, max_bytes, drop_partial_line=False)
        tmp_path = path + ".tmp"
        try:
            with open(tmp_path, "wb") as f:
                f.write(data)
            os.replace(tmp_path, path)
            return True
        except OSError:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            return False

    @staticmethod
    def format_timestamp(ts=None):
        if ts is None:
            ts = datetime.now()
        if isinstance(ts, float):
            ts = datetime.fromtimestamp(ts)
        return ts.strftime("%Y-%m-%dT%H:%M:%S")
    
    @staticmethod
    def create_session(session_id: str, metadata: dict = None) -> str:
        """세션 디렉토리 및 파일 생성 (이미 존재하면 내용을 보존)"""
        SessionManager._ensure_dir()
        session_dir = SessionManager._session_dir(session_id)
        os.makedirs(session_dir, exist_ok=True)

        meta_path = os.path.join(session_dir, "metadata.json")
        meta_data = {}
        if os.path.isfile(meta_path):
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    meta_data = json.load(f)
            except (json.JSONDecodeError, OSError):
                meta_data = {}

        if not meta_data:
            meta_data = {
                "session_id": session_id,
                "created_at": SessionManager.format_timestamp(),
                "updated_at": None,
                "messages_count": 0,
                "tool_calls_count": 0,
                "thinking_chars": 0,
                "content_chars": 0,
            }
        meta_data["session_id"] = session_id
        if metadata:
            meta_data.update({k: v for k, v in metadata.items() if v is not None})

        SessionManager._save_meta(meta_path, meta_data)

        thinking_path = os.path.join(session_dir, "thinking.md")
        if not os.path.isfile(thinking_path):
            with open(thinking_path, "w", encoding="utf-8") as f:
                f.write(f"# Session: {session_id}\n\n")

        tool_calls_path = os.path.join(session_dir, "tool_calls.jsonl")
        if not os.path.isfile(tool_calls_path):
            with open(tool_calls_path, "w", encoding="utf-8"):
                pass

        return session_dir
    
    @staticmethod
    def _load_meta(meta_path: str) -> dict | None:
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return None

    @staticmethod
    def _save_meta(meta_path: str, meta: dict) -> None:
        tmp_path = meta_path + ".tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, meta_path)
        except OSError:
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    @staticmethod
    def append_message(session_id: str, role: str, content: str) -> None:
        """대화 메시지 누적 (conversation.jsonl)"""
        content = content or ""
        SessionManager._ensure_dir()
        session_dir = SessionManager._session_dir(session_id)
        os.makedirs(session_dir, exist_ok=True)

        conversation_path = os.path.join(session_dir, "conversation.jsonl")
        message_obj = {
            "timestamp": SessionManager.format_timestamp(),
            "role": role,
            "content": content,
        }
        with open(conversation_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(message_obj, ensure_ascii=False) + "\n")

        kept = SessionManager._trim_jsonl(
            conversation_path,
            SessionManager.MAX_FILE_BYTES,
            SessionManager.MAX_MESSAGES,
        )

        meta_path = os.path.join(session_dir, "metadata.json")
        meta = SessionManager._load_meta(meta_path)
        if meta is not None:
            if kept is None:
                meta["messages_count"] = meta.get("messages_count", 0) + 1
            else:
                meta["messages_count"] = kept
            meta["content_chars"] = meta.get("content_chars", 0) + len(content)
            meta["updated_at"] = message_obj["timestamp"]
            if str(role).lower().startswith("user"):
                first_line = next((line.strip() for line in content.splitlines() if line.strip()), "")
                if first_line:
                    meta["title"] = first_line[:60]
            SessionManager._save_meta(meta_path, meta)

    @staticmethod
    def append_user_turn(session_id: str, content: str) -> None:
        """새 사용자 발화만 기록한다. 같은 발화가 반복되는 에이전트 루프는 중복 저장하지 않는다."""
        content = content or ""
        if not content.strip():
            return

        conversation_path = os.path.join(SessionManager._session_dir(session_id), "conversation.jsonl")
        if os.path.isfile(conversation_path):
            tail = SessionManager._tail_bytes(conversation_path, SessionManager.TAIL_SCAN_BYTES)
            for raw in reversed(tail.splitlines()):
                try:
                    obj = json.loads(raw.decode("utf-8"))
                except (json.JSONDecodeError, UnicodeDecodeError):
                    continue
                if str(obj.get("role", "")).lower() == "user":
                    if obj.get("content", "") == content:
                        return
                    break

        SessionManager.append_message(session_id, "user", content)

    @staticmethod
    def append_thinking(session_id: str, thinking_text: str) -> None:
        """Thinking 내용 누적 (thinking.md, 최근 구간만 유지)"""
        if not thinking_text:
            return

        SessionManager._ensure_dir()
        session_dir = SessionManager._session_dir(session_id)
        os.makedirs(session_dir, exist_ok=True)

        thinking_path = os.path.join(session_dir, "thinking.md")
        with open(thinking_path, "a", encoding="utf-8") as f:
            f.write(f"### Thinking ({SessionManager.format_timestamp()})\n```\n{thinking_text}\n```\n\n")

        SessionManager._trim_text(thinking_path, SessionManager.MAX_THINKING_BYTES)

        meta_path = os.path.join(session_dir, "metadata.json")
        meta = SessionManager._load_meta(meta_path)
        if meta is not None:
            meta["thinking_chars"] = meta.get("thinking_chars", 0) + len(thinking_text)
            SessionManager._save_meta(meta_path, meta)

    @staticmethod
    def append_tool_call(session_id: str, tool_name: str, args: dict, result: str = None) -> None:
        """Tool Call 기록 누적 (최근 구간만 유지)"""
        SessionManager._ensure_dir()
        session_dir = SessionManager._session_dir(session_id)
        os.makedirs(session_dir, exist_ok=True)

        tool_calls_path = os.path.join(session_dir, "tool_calls.jsonl")
        tool_obj = {
            "timestamp": SessionManager.format_timestamp(),
            "tool_name": tool_name,
            "args": args or {},
            "result": result or "",
        }
        with open(tool_calls_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(tool_obj, ensure_ascii=False) + "\n")

        SessionManager._trim_jsonl(
            tool_calls_path,
            SessionManager.MAX_FILE_BYTES,
            SessionManager.MAX_TOOL_CALLS,
        )

        meta_path = os.path.join(session_dir, "metadata.json")
        meta = SessionManager._load_meta(meta_path)
        if meta is not None:
            meta["tool_calls_count"] = meta.get("tool_calls_count", 0) + 1
            SessionManager._save_meta(meta_path, meta)
    
    @staticmethod
    def complete_session(session_id: str, metadata_updates: dict = None) -> None:
        """세션 완료 메타데이터 업데이트"""
        SessionManager._ensure_dir()
        session_dir = SessionManager._session_dir(session_id)
        meta_path = os.path.join(session_dir, "metadata.json")

        meta = SessionManager._load_meta(meta_path)
        if meta is not None:
            meta["updated_at"] = SessionManager.format_timestamp()
            if metadata_updates:
                meta.update(metadata_updates)
            SessionManager._save_meta(meta_path, meta)
    
    @staticmethod
    def list_sessions() -> list[dict]:
        """세션 목록 (최신 우선) 반환: session_id / title / updated_at / msgs / tools / thinking_chars

        대화 파일 전체를 매번 읽지 않고 metadata.json을 우선 사용한다.
        예전 세션(metadata에 title 없음)만 한 번 마이그레이션하며, 이때 파일을 압축한다.
        """
        d = os.path.join(SessionManager.SESSIONS_DIR)
        if not os.path.isdir(d):
            return []

        sessions = []
        for entry in os.listdir(d):
            meta_path = os.path.join(d, entry, "metadata.json")
            if not os.path.isfile(meta_path):
                continue
            meta = SessionManager._load_meta(meta_path)
            if meta is None:
                continue

            conv_path = os.path.join(d, entry, "conversation.jsonl")
            kept = SessionManager._trim_jsonl(
                conv_path,
                SessionManager.MAX_FILE_BYTES,
                SessionManager.MAX_MESSAGES,
            )
            if kept is not None:
                meta["messages_count"] = kept

            if "title" not in meta:
                line_count = kept or 0
                last_user = ""
                if os.path.isfile(conv_path) and kept is None:
                    try:
                        with open(conv_path, "r", encoding="utf-8") as f:
                            for line in f:
                                line = line.strip()
                                if not line:
                                    continue
                                line_count += 1
                                try:
                                    obj = json.loads(line)
                                except json.JSONDecodeError:
                                    continue
                                if str(obj.get("role", "")).lower() == "user":
                                    last_user = str(obj.get("content", ""))
                    except OSError:
                        pass
                elif os.path.isfile(conv_path):
                    tail = SessionManager._tail_bytes(conv_path, SessionManager.TAIL_SCAN_BYTES)
                    for raw in reversed(tail.splitlines()):
                        try:
                            obj = json.loads(raw.decode("utf-8"))
                        except (json.JSONDecodeError, UnicodeDecodeError):
                            continue
                        if str(obj.get("role", "")).lower() == "user":
                            last_user = str(obj.get("content", ""))
                            break

                meta["title"] = last_user.splitlines()[0].strip()[:60] if last_user else ""
                if kept is None:
                    meta["messages_count"] = line_count or meta.get("messages_count", 0)
                else:
                    meta["messages_count"] = kept
                SessionManager._save_meta(meta_path, meta)
            elif kept is not None:
                SessionManager._save_meta(meta_path, meta)

            sessions.append({
                "session_id": entry,
                "created_at": meta.get("created_at", ""),
                "updated_at": meta.get("updated_at") or meta.get("created_at", ""),
                "model": meta.get("model", ""),
                "host": meta.get("host", ""),
                "messages_count": meta.get("messages_count", 0) or 0,
                "tool_calls_count": meta.get("tool_calls_count", 0),
                "thinking_chars": meta.get("thinking_chars", 0),
                "title": meta.get("title", ""),
            })

        sessions.sort(key=lambda s: s.get("updated_at", ""), reverse=True)
        return sessions
    
    @staticmethod
    def load_session(session_id: str) -> dict | None:
        """세션 파일 내용(대화, 생각, 도구 호출)을 최근 구간만 반환"""
        session_dir = SessionManager._session_dir(session_id)
        meta_path = os.path.join(session_dir, "metadata.json")
        talk_path = os.path.join(session_dir, "conversation.jsonl")
        think_path = os.path.join(session_dir, "thinking.md")
        tool_path = os.path.join(session_dir, "tool_calls.jsonl")

        if not os.path.isfile(meta_path):
            return None

        meta = SessionManager._load_meta(meta_path) or {}

        conversations = []
        if os.path.isfile(talk_path):
            SessionManager._trim_jsonl(
                talk_path,
                SessionManager.MAX_FILE_BYTES,
                SessionManager.MAX_MESSAGES,
            )
            tail = SessionManager._tail_bytes(talk_path, SessionManager.MAX_FILE_BYTES)
            for line in tail.splitlines():
                try:
                    conversations.append(json.loads(line.decode("utf-8")))
                except (json.JSONDecodeError, UnicodeDecodeError):
                    continue
            if len(conversations) > SessionManager.MAX_UI_MESSAGES:
                conversations = conversations[-SessionManager.MAX_UI_MESSAGES:]

        thinking_text = ""
        if os.path.isfile(think_path):
            SessionManager._trim_text(think_path, SessionManager.MAX_THINKING_BYTES)
            thinking_text = SessionManager._tail_bytes(
                think_path,
                SessionManager.MAX_THINKING_BYTES,
                drop_partial_line=False,
            ).decode("utf-8", errors="ignore")

        tool_calls = []
        if os.path.isfile(tool_path):
            SessionManager._trim_jsonl(
                tool_path,
                SessionManager.MAX_FILE_BYTES,
                SessionManager.MAX_TOOL_CALLS,
            )
            tail = SessionManager._tail_bytes(tool_path, SessionManager.MAX_FILE_BYTES)
            for line in tail.splitlines():
                try:
                    tool_calls.append(json.loads(line.decode("utf-8")))
                except (json.JSONDecodeError, UnicodeDecodeError):
                    continue
            if len(tool_calls) > SessionManager.MAX_UI_MESSAGES:
                tool_calls = tool_calls[-SessionManager.MAX_UI_MESSAGES:]

        return {
            **meta,
            "conversations": conversations,
            "thinking": thinking_text,
            "tool_calls": tool_calls,
        }
# ============================================================================
# Nimble SystemOne integration
# ============================================================================

async def check_should_log_user_input(user_input: str, llm_url: str = "http://localhost:11434",
    llm_model: str = "nimble") -> bool:
    """
    Nimble SystemOne을 통해 입력 내용이 user_log 저장 대상인지(True/False)만 판단합니다.
    """
    model = (llm_model or os.getenv("DECISION_MODEL") or "nimble").strip()
    nimble_url = llm_url.rstrip("/") + "/v1/systemone"
    cleaned_input = user_input.strip() if user_input else ""
    if not cleaned_input:
        return False

    payload = {
        "model": model,
        "state": {
            "user_input": cleaned_input,
            "word_count": len(cleaned_input.split()),
        },
        "questions": {
            "should_log": {
                "type": "choice",
                "instructions": "Determine whether the user input represents a task, schedule note, event, memo, or action item to be logged.",
                "criteria": {
                    "YES": "user_input contains a schedule, todo, memo, task, target date, or personal activity to remember",
                    "NO": "user_input is a general query, continuous conversation, analysis request, greeting, or simple question"
                }
            }
        }
    }

    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            res = await client.post(nimble_url, json=payload)
            res.raise_for_status()
            print(f"✅ [Nimble Router Fallback] Response: {res.status_code} | {res.text}")
            response_json = res.json()

            return response_json.get("answers", {}).get("should_log", {}).get("choice") == "YES"
    except Exception as e:
        print(f"⚠️ [Nimble Router Fallback] {e}")
        return False


async def check_should_continue_tool_calls(
    assistant_output: str,
    user_input: str = "",
    llm_url: str = "http://localhost:11434",
    llm_model: str | None = None
) -> bool:
    """
    Nimble SystemOne을 통해 LLM이 툴 호출 없이 반환한 응답이
    '완료된 최종 답변'인지, 아니면 '계획/중간 단계로서 실제 툴 실행이 남아있는지'만 판단합니다.

    True  -> 아직 툴을 호출하지 않았고 사용자 요청이 완료되지 않았으므로 재요청 필요
    False -> 완전한 최종 답변/질문/인사 등 추가 툴 실행이 불필요
    """
    model = (llm_model or os.getenv("DECISION_MODEL") or "nimble").strip()
    nimble_url = llm_url.rstrip("/") + "/v1/systemone"
    cleaned_output = assistant_output.strip() if assistant_output else ""
    if not cleaned_output:
        return False

    payload = {
        "model": model,
        "state": {
            "user_input": (user_input or "").strip(),
            "assistant_output": cleaned_output,
        },
        "questions": {
            "should_continue": {
                "type": "choice",
                "instructions": "Determine whether the assistant output is an unfinished plan or in-progress step that still requires actually executing tools to fulfill the user request, rather than a completed final answer.",
                "criteria": {
                    "YES": "assistant_output only describes a plan, intentions, or next steps and announces actions to perform, but has NOT actually executed any tool and the user request is not yet fulfilled",
                    "NO": "assistant_output is a complete final answer, a clarifying question to the user, a greeting, or a simple informational response that needs no further tool execution"
                }
            }
        }
    }

    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            res = await client.post(nimble_url, json=payload)
            res.raise_for_status()
            print(f"✅ [Nimble Continue Check] Response: {res.status_code} | {res.text}")
            response_json = res.json()

            return response_json.get("answers", {}).get("should_continue", {}).get("choice") == "YES"
    except Exception as e:
        print(f"⚠️ [Nimble Continue Check] {e}")
        return False

# ============================================================================
# Improved chat_with_fresh_client function
# ============================================================================

# Reuse one httpx connection pool per (event loop, host, timeout) instead of
# constructing a new AsyncClient on every LLM turn. The old behaviour leaked
# sockets/FDs in long-running processes; including the loop keeps clients from
# being shared across the main loop and the Chrome worker thread's loop.
_shared_llm_clients: dict[tuple[object, str, float, float], AsyncClient] = {}


def _get_shared_llm_client(
    host: str, response_timeout: float, connect_timeout: float
) -> AsyncClient:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    key = (loop, host, float(response_timeout), float(connect_timeout))
    client = _shared_llm_clients.get(key)
    if client is None:
        client = AsyncClient(
            host=host,
            timeout=httpx.Timeout(response_timeout, connect=connect_timeout),
        )
        _shared_llm_clients[key] = client
    return client


async def close_shared_llm_clients() -> None:
    """Close every pooled LLM client (call on shutdown)."""
    clients = list(_shared_llm_clients.values())
    _shared_llm_clients.clear()
    for client in clients:
        inner = getattr(client, "_client", None)
        if inner is not None:
            try:
                await inner.aclose()
            except Exception:
                pass


async def chat_with_fresh_client(
    messages,
    model: str = None,
    num_ctx: int = None,
    tools: list = None,
    think: bool = None,
    host: str = None,
    server_name: str = None,
    agent_name: str = None,
    temperature: float = None,
    repeat_penalty: float = 1.15,
    timeout_sec: float = 1200.0,
    config: Optional[StreamingHealthConfig] = None,
    session_id: str = None,
     **kwargs
):
    """
    에이전트 또는 서버별 비동기 클라이언트를 동적으로 생성하고 스트리밍을 통해 응답을 조립합니다.
    
    개선사항:
    - 타임아웃 보호 및 응답 건강성 모니터링 (청크 간격 및 최대 길이)
    - 연결 에러 및 타임아웃 발생 시 단계별 백오프 재시도
    - 상세 통계 및 예외 추적 로깅
    - session_id 제공 시 세션 단위 파일 저장 (conversation.jsonl, thinking.md, tool_calls.jsonl)
    """
    # Configure the Config object (reflected when timeout_sec is passed)
    if config is None:
        config = StreamingHealthConfig(RESPONSE_TIMEOUT=timeout_sec)
    elif timeout_sec != 1200.0:
        config.RESPONSE_TIMEOUT = timeout_sec

    logger = logging.getLogger("ChatClient")

    # ========== 1. Determine Target Host and Model ==========
    if agent_name:
        cfg = get_agent_config(agent_name)
        target_host = host or cfg.resolved_host
        target_model = model or cfg.model
        target_num_ctx = num_ctx if num_ctx is not None else cfg.num_ctx
        target_temp = temperature if temperature is not None else cfg.temperature
    else:
        if host:
            target_host = host
        elif server_name:
            target_host = get_server_host(server_name)
        else:
            target_host = None
            if model:
                for a_name in ["stock", "heartbeat", "studio", "coder", "wiki", "book", "company", "video"]:
                    if get_agent_config(a_name).model == model:
                        target_host = get_agent_config(a_name).resolved_host
                        break
            if not target_host:
                target_host = get_server_host("studio")

        target_model = model or get_agent_config("studio").model
        target_num_ctx = num_ctx
        target_temp = temperature if temperature is not None else 0.2

    if tools is None:
        tools = TOOLS

    # options configuration section
    thinking_limit_chars = config.MAX_THINKING_LENGTH

    num_predict = max(10240, int(thinking_limit_chars * 0.55) + 3072)

    options = {
        "temperature": target_temp,
        "repeat_penalty": repeat_penalty,
        "top_k": 40,
        "top_p": 0.9,
        "num_predict": num_predict,
    }
    if target_num_ctx is not None:
        options["num_ctx"] = target_num_ctx

# ========== 1.5. Session file management (optional) ==========
    if session_id:
        SessionManager.create_session(session_id, {
             "host": target_host,
             "model": target_model,
             "agent_name": agent_name,
        })
        # Instead of overwriting the full messages on every call, record only the last user utterance once.
        # (Prevents the file from growing O(n^2) because the same history is repeatedly saved in the agent loop)
        latest_user = None
        for msg in reversed(messages):
            if msg.get("role") == "user" and (msg.get("content") or "").strip():
                latest_user = msg.get("content")
                break
        if latest_user:
            SessionManager.append_user_turn(session_id, latest_user)

# ========== 2. Retry control variables ==========
    connection_attempts = 0
    timeout_attempts = 0

    while True:
        try:
            monitor = StreamingResponseMonitor(config)
            monitor.start_monitoring()

            local_client = _get_shared_llm_client(
                target_host,
                config.RESPONSE_TIMEOUT,
                config.CONNECT_TIMEOUT,
            )

            if config.VERBOSE:
                logger.info(
                    f"💬 [Streaming] host: {target_host} | model: '{target_model}' | "
                    f"timeout: {config.RESPONSE_TIMEOUT}s 메시지 전송 시작..."
                )

            full_response = None
            content_chunks = []
            tool_calls = []
            thinking = []

            # ========== 3. Streaming monitoring receive ==========
            stream_gen = None
            try:
                stream_gen = await local_client.chat(
                    model=target_model,
                    messages=messages,
                    tools=tools,
                    think=think,
                    options=options,
                    stream=True
                )

                async for chunk in stream_gen:
                    # Response health check
                    health_issue = monitor.on_chunk_received(chunk)
                    if health_issue:
                        raise StreamingHealthException(health_issue)

                    if full_response is None:
                        full_response = chunk

                    if 'message' in chunk:
                        delta_content = chunk['message'].get('content')
                        if delta_content:
                            content_chunks.append(delta_content)

                        delta_tools = chunk['message'].get('tool_calls')
                        if delta_tools:
                            tool_calls.extend(delta_tools)                                

                        delta_thinking = chunk['message'].get('thinking')
                        if delta_thinking:
                            thinking.append(delta_thinking)                                

            except asyncio.TimeoutError:
                raise TimeoutException(f"스트리밍 응답시간이 {config.RESPONSE_TIMEOUT}초를 초과했습니다.")
            finally:
                # Release the upstream response even when streaming is interrupted,
                # otherwise the pooled connection stays checked out.
                if stream_gen is not None:
                    aclose = getattr(stream_gen, "aclose", None)
                    if aclose:
                        try:
                            await aclose()
                        except Exception:
                            pass

            # ========== 4. Reassemble response structure ==========
            assembled_message = {
                "role": "assistant",
                "content": "".join(content_chunks) if content_chunks else None,
            }
            if thinking:
                assembled_message["thinking"] = "".join(thinking)
            if tool_calls:
                assembled_message["tool_calls"] = tool_calls

            if full_response is None:
                full_response = {"message": assembled_message}
            else:
                full_response["message"] = assembled_message

            if session_id:
                SessionManager.append_thinking(
                    session_id, assembled_message.get("thinking", "")
                )
                SessionManager.append_message(
                    session_id, "assistant", assembled_message.get("content") or ""
                )

                for tool in assembled_message.get("tool_calls") or []:
                    tool_name = "unknown"
                    parsed_args = {}                    
                    if isinstance(tool, dict):
                        # 1. Support both OpenAI format (tool.function.name) and Ollama format (tool.name)
                        function_info = tool.get("function") if isinstance(tool.get("function"), dict) else tool
                        
                        tool_name = function_info.get("name") or tool.get("name") or "unknown"
                        tool_args = function_info.get("arguments") or tool.get("arguments") or {}

                        # 2. Branch based on whether arguments is already a dict or a str(JSON)
                        if isinstance(tool_args, str):
                            try:
                                parsed_args = json.loads(tool_args)
                            except json.JSONDecodeError:
                                parsed_args = {"raw_args": tool_args}  # Preserve the original string when parsing fails
                        elif isinstance(tool_args, dict):
                            parsed_args = tool_args
                        else:
                            parsed_args = {}

                    # 3. Save only when a valid tool name is extracted
                    if tool_name != "unknown":
                        SessionManager.append_tool_call(session_id, tool_name, parsed_args)

            monitor.log_stats()
            logger.info(f"✅ [Success] 응답 성공적 수신완료 ({target_host})")
            
            if session_id:
                SessionManager.complete_session(session_id, {
                    "end_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                    "host": target_host,
                    "model": target_model,
                })
            
            return full_response

        # ========== 5. Per-exception retry handling ==========
        except (httpx.ConnectTimeout, httpx.ConnectError) as e:
            connection_attempts += 1
            if connection_attempts <= config.MAX_CONNECTION_RETRIES:
                wait_time = config.INITIAL_RETRY_DELAY * connection_attempts
                logger.warning(
                    f"🔗 [Connection Retry] 연결 실패 ({target_host}). "
                    f"{wait_time:.1f}초 후 재시도... ({connection_attempts}/{config.MAX_CONNECTION_RETRIES}): {e}"
                )
                await asyncio.sleep(wait_time)
            else:
                logger.error(f"🔴 [Connection Failed] 최대 연결 재시도 횟수 초과: {target_host}")
                raise ConnectionFailureException(f"호스트 연결 실패: {target_host}") from e

        except (TimeoutException, StreamingHealthException) as e:
            timeout_attempts += 1
            if timeout_attempts <= config.MAX_TIMEOUT_RETRIES:
                wait_time = config.INITIAL_RETRY_DELAY * timeout_attempts
                logger.warning(
                    f"⏱️ [Health/Timeout Retry] {e}. "
                    f"{wait_time:.1f}초 후 재시도... ({timeout_attempts}/{config.MAX_TIMEOUT_RETRIES})"
                )
                await asyncio.sleep(wait_time)
            else:
                logger.error(f"🔴 [Timeout Failed] 최대 타임아웃 재시도 횟수 초과: {e}")
                raise e

        except Exception as e:
            logger.error(f"🔴 [Unexpected Error] 처리 중 알 수 없는 예외 발생: {e}")
            raise e

# =================================================================
# Migration
# =================================================================

async def migrate_all_md_files():
    """
    Storage 폴더 및 모든 하위 폴더의 MD 파일을 탐색하여 
    Vector DB(common)와 BM25 인덱스에 저장합니다.
    """
    if not os.path.exists(COMMON_WIKI_PATH):
        print(i18n.localize(f"❌ 경로를 찾을 수 없습니다: {COMMON_WIKI_PATH}", f"❌ Path not found: {COMMON_WIKI_PATH}"))
        return

    print(i18n.localize(f"📂 '{COMMON_WIKI_PATH}' 전체 탐색 및 마이그레이션 시작...", f"📂 Starting full scan and migration of '{COMMON_WIKI_PATH}'..."))

    bm25_corpus = []
    bm25_metadata = []
    file_count = 0

    # Use os.walk to traverse all subfolders
    for root, dirs, files in os.walk(COMMON_WIKI_PATH):
        for filename in files:
            if filename.endswith('.md'):
                file_path = os.path.join(root, filename)
                
                # Extract relative path (e.g., storage/books/demo.md -> books/demo.md)
                relative_path = os.path.relpath(file_path, COMMON_WIKI_PATH)
                folder_name = os.path.dirname(relative_path)
                
                try:
                    with open(file_path, 'r', encoding='utf-8') as f:
                        content = f.read()
                    
                    title = filename.replace('.md', '')
                    
                    # 1. Save to Vector DB (user_id is fixed to common)
                    # Including folder information in the title makes search more effective.
                    display_title = f"[{folder_name}] {title}" if folder_name else title
                    
                    await save_to_vector_db(
                        text=content, 
                        user_id="common", 
                        doc_type="wiki", 
                        title=display_title
                    )
                    
                    # 2. Collect BM25 data
                    bm25_corpus.append(content)
                    bm25_metadata.append({
                        "title": display_title,
                        "filename": filename,
                        "relative_path": relative_path,
                        "user_id": "common"
                    })
                    
                    file_count += 1
                    print(i18n.localize(f"✅ 처리 완료 ({file_count}): {relative_path}", f"✅ Processed ({file_count}): {relative_path}"))

                except Exception as e:
                    print(i18n.localize(f"⚠️ 오류 발생 ({relative_path}): {e}", f"⚠️ Error occurred ({relative_path}): {e}"))

    # 3. Update the BM25 index file
    migration_data = {
        "corpus": bm25_corpus,
        "metadata": bm25_metadata,
        "updated_at": str(datetime.now())
    }
    
    with open("bm25_index.json", "w", encoding="utf-8") as f:
        json.dump(migration_data, f, ensure_ascii=False, indent=4)

    print(i18n.localize(f"\n✨ 총 {file_count}개의 파일 마이그레이션 완료.", f"\n✨ Migrated {file_count} files in total."))

async def migrate_old_wiki_to_graph():
    print("🚀 [MIGRATION] Starting Wiki to Graph migration...")
    all_pages = await sql_wiki.get_all_pages()
    
    # 💡 [Key] Move the loop inside the try block
    for i, page in enumerate(all_pages):
        try:
            title = page.get('title')
            content = page.get('content', '')
            print(f"[{i+1}/{len(all_pages)}] Processing: {title}")

            extract_prompt = f"""
            당신은 지식 그래프 추출 전문가입니다. 
            제공된 텍스트에서 핵심 엔티티 간의 관계를 3개만 추출하여 JSON 리스트 형식으로 답변하세요.
            규칙: [["주체", "관계", "객체"]] 형태만 출력. 다른 설명 없음.
            텍스트: {content[:1500]}

            **중요**: JSON 형식이 깨질 수 있으니, 출력은 반드시 순수 JSON 리스트 형태로만 해주세요.
            """

            response = await asyncio.to_thread(
                client.chat,
                model=MODEL,
                messages=[{"role": "user", "content": extract_prompt}],
                options={"temperature": 0.1, "num_predict": 500}
            )

            raw_content = response.message.content if hasattr(response, 'message') else response['message']['content']

            # response = await asyncio.to_thread(
            #         clientMlx.chat.completions.create,
            #         model=MODEL,
            #         messages=[{"role": "user", "content": extract_prompt}],
            #         temperature=0.1,
            #         stream=False
            #     )

            # raw_content = response.choices[0].message.content

            clean_content = re.sub(r'```json|```', '', raw_content).strip()
            
            relations = []
            json_match = re.search(r'\[\s*\[.*\]\s*\]', clean_content, re.DOTALL)
            
            if json_match:
                relations = json.loads(json_match.group())
            elif not relations:
                try:
                    parsed = json.loads(clean_content)
                    if isinstance(parsed, list): relations = parsed
                except: pass

            final_relations = []
            for item in relations:
                if isinstance(item, list) and len(item) >= 3:
                    final_relations.append([str(item[0]), str(item[1]), str(item[2])])

            if final_relations:
                # 💡 [Key] Query fix (remove datetime())
                with wiki_graph.driver.session() as session:
                    for sub, rel, obj in final_relations:
                        session.run("""
                            MERGE (s:Entity {name: $sub})
                            MERGE (o:Entity {name: $obj})
                            MERGE (s)-[r:RELATED {type: $rel}]->(o)
                            SET r.page_id = $pid
                        """, sub=sub, rel=rel, obj=obj, pid=title)
                print(f"✅ Success: {title}")
            
        except Exception as e:
            print(f"❌ Failed to migrate {title}: {str(e)}")
        
        await asyncio.sleep(0.1)

    print("✅ [MIGRATION] Completed.")

# 
def get_session():
    session = requests.Session()
    retry_strategy = Retry(
        total=5, # Total number of attempts
        backoff_factor=1, # Wait interval (1s, 2s, 4s...)
        status_forcelist=[429, 500, 502, 503, 504], # HTTP status codes to retry
        allowed_methods=["POST"] # Notion Query uses the POST method
    )
    adapter = HTTPAdapter(max_retries=retry_strategy)
    session.mount("https://", adapter)
    return session

def _parse_tool_args(raw_args):
    """
    모델마다 tool arguments 포맷이 다를 수 있음:
    - dict로 오는 경우 (정상)
    - JSON 문자열로 오는 경우 (일부 gemma / 구버전 ollama 포맷)
    """
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str):
        try:
            return json.loads(raw_args)
        except json.JSONDecodeError:
            return {}
    return {}
 

def robust_json_recovery(raw_json):
    raw_json = raw_json.strip()
    
    if not raw_json:
        return {"pages": []}
        
    try:
        return json.loads(raw_json)
    except json.JSONDecodeError as e:
        print(i18n.localize(f"⚠️ [WIKI] JSON 파싱 실패 ({e}). 복구 시도 중...", f"⚠️ [WIKI] JSON parsing failed ({e}). Attempting recovery..."))
        
        # Clean up leftover Markdown backticks
        clean_text = re.sub(r'```json\s*|\s*```', '', raw_json).strip()
        
        try:
            return json.loads(clean_text)
        except Exception:
            pass

        fixed_json = clean_text
        
        # 1. Check for an open quote and close it
        unescaped_quotes = len(re.findall(r'(?<!\\)"', fixed_json))
        if unescaped_quotes % 2 != 0:
            fixed_json += '"'
            
        # 2. Close as many braces/brackets as are open
        open_braces = fixed_json.count('{') - fixed_json.count('}')
        open_brackets = fixed_json.count('[') - fixed_json.count(']')
        
        if open_brackets > 0:
            fixed_json += ']' * open_brackets
        if open_braces > 0:
            fixed_json += '}' * open_braces
            
        try:
            return json.loads(fixed_json)
        except Exception as final_e:
            content_match = re.search(r'"content":\s*"(.*)', raw_json, re.DOTALL)
            if content_match:
                recovered_text = content_match.group(1).rstrip('"} \n')
                return {"pages": [{"content": recovered_text}]}
            
            # On parse failure, return the default structure instead of raising to prevent process interruption
            return {
                "pages": [{
                    "title": "Recovered_Document",
                    "content": raw_json
                }]
            }

# =================================================================
# [CORE UTILS] Embedding and file optimization functions
# =================================================================

_embed_model: Optional[SentenceTransformer] = None


def _get_embed_model() -> SentenceTransformer:
    """임베딩 모델을 한 번만 로드하고 캐시하여 반환"""
    global _embed_model
    if _embed_model is None:
        print(i18n.localize("🚀 임베딩 모델을 처음 로드합니다...", "🚀 Loading the embedding model for the first time..."))
        _embed_model = SentenceTransformer('jhgan/ko-sroberta-multitask')
    return _embed_model


async def embed(text: str):
    """비동기 텍스트 임베딩 생성"""
    try:
        model = _get_embed_model()
        embedding = await asyncio.to_thread(model.encode, text)
        return embedding.tolist()
    except Exception as e:
        print(f"⚠️ Embedding error: {e}")
        return [0.0] * 768


def read_last_n_chars(file_path, n=500):
    """파일의 마지막 N자만 효율적으로 읽기"""
    if not os.path.exists(file_path): 
        return ""
    with open(file_path, "rb") as f:
        try:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(size - n, 0))
            return f.read().decode("utf-8", errors="ignore")
        except: 
            return ""


async def save_to_vector_db(text, user_id, doc_type="memory", title=None):
    """
    doc_type: "memory" (일반 대화) 또는 "wiki" (Obsidian 문서)
    title: wiki일 경우 파일명 (예: "Tesla_FSD_2026")
    """
    try:
        vector = await embed(text)
        payload = {
            "text": text,
            "user_id": user_id,
            "timestamp": str(datetime.now()),
            "type": doc_type
        }
        if title:
            payload["title"] = title

        # Save point (use UUID to prevent asynchronous/concurrency ID collisions)
        qdrant_client.upsert(
            collection_name=COLLECTION_NAME,
            points=[
                PointStruct(
                    id=str(uuid.uuid4()),
                    vector=vector,
                    payload=payload
                )
            ]
        )
    except Exception as e:
        print(f"⚠️ Vector DB save error: {e}")


async def retrieve_from_vector_db(query, user_id, k=3):
    """질의와 유사한 과거 메모리 검색"""
    try:
        query_vec = await embed(query)
        
        # Set user_id filter
        query_filter = Filter(
            must=[
                FieldCondition(
                    key="user_id",
                    match=MatchValue(value=user_id)
                )
            ]
        )

        search_result = qdrant_client.search(
            collection_name=COLLECTION_NAME,
            query_vector=query_vec,
            query_filter=query_filter,
            limit=k
        )

        # Return only the list of text documents
        return [hit.payload.get("text", "") for hit in search_result]
    except Exception as e:
        print(f"⚠️ Vector retrieve error: {e}")
        return []


async def retrieve_wiki_from_vector_db(query, user_id="common", k=3):
    """유사 메모리 검색 (메타데이터 포함)"""
    try:
        query_vec = await embed(query)
        
        query_filter = Filter(
            must=[
                FieldCondition(
                    key="user_id",
                    match=MatchValue(value=user_id)
                )
            ]
        )

        search_result = qdrant_client.search(
            collection_name=COLLECTION_NAME,
            query_vector=query_vec,
            query_filter=query_filter,
            limit=k
        )

        combined_results = []
        for hit in search_result:
            payload = dict(hit.payload)
            content = payload.pop("text", "")  # Extract the text field into content and separate it from metadata
            combined_results.append({
                "content": content,
                "metadata": payload
            })
            
        return combined_results
    except Exception as e:
        print(f"⚠️ Vector retrieve error: {e}")
        return []

# =================================================================
# [LLM WIKI SYSTEM] Knowledge base management
# =================================================================
class LLMWiki:
    @staticmethod
    def get_wiki_paths():
        base_path = COMMON_WIKI_PATH
        for sd in ["Concepts", "Resources", "Logs"]:
            os.makedirs(os.path.join(base_path, sd), exist_ok=True)
        return {
            "base": base_path,
            "index": os.path.join(base_path, "index.md"),
            "schema": os.path.join(base_path, "WIKI_SCHEMA.md")
        }

    @staticmethod
    def load_global_wiki_context() -> str:
        """모든 유저에게 동일하게 주입될 공통 지식 맵"""
        paths = LLMWiki.get_wiki_paths()
        index_content = ""
        if os.path.exists(paths["index"]):
            with open(paths["index"], "r", encoding="utf-8") as f:
                index_content = f.read()
        
        return f"\n### [GLOBAL KNOWLEDGE WIKI]\n{index_content if index_content else 'No shared knowledge yet.'}\n"

    @staticmethod
    async def retrieve_relevant_wiki(query: str, user_id: str, top_k: int = 2) -> str:
        try:
            # 1. Search Vector DB (semantic similarity)
            vector_results = await retrieve_wiki_from_vector_db(query, user_id=user_id, k=top_k)
            vector_titles = [res.get("metadata", {}).get("title") for res in vector_results]

            # 2. Search SQL DB (exact keyword matching)
            sql_titles = await sql_wiki.search_keyword(query, top_k=top_k)

            # 3. Remove duplicates and merge priorities
            final_titles = []
            seen = set()
            for t in vector_titles + sql_titles:
                if t and t not in seen:
                    final_titles.append(t)
                    seen.add(t)
                    if len(final_titles) >= top_k: break

            # 4. Read content (either fetch directly from the DB or use the existing LLMWiki tool)
            context_fragments = []
            for title in final_titles:
                # Fetching content directly from the DB is fastest
                content = await sql_wiki.get_content_from_db(title) 
                if content:
                    context_fragments.append(f"### Reference: [[{title}]]\n{content}")

            # print(f"✅ Retrieved {len(context_fragments)} wiki entries for query: '{query}'")

            return "\n\n".join(context_fragments) if context_fragments else "관련 지식을 찾지 못했습니다."

        except Exception as e:
            print(f"⚠️ Hybrid Search Error: {e}")
            return ""

    @staticmethod
    def read_wiki_content(title: str) -> str:
        """Obsidian 파일 본문 읽기"""
        paths = LLMWiki.get_wiki_paths()
        clean_title = title.replace("[[", "").replace("]]", "").strip()
        target_path = os.path.join(paths["base"], "Concepts", f"{clean_title}.md")
        
        if os.path.exists(target_path):
            with open(target_path, "r", encoding="utf-8") as f:
                content = f.read()
                # Remove YAML frontmatter (optional)
                if content.startswith("---"):
                    return content.split("---", 2)[-1].strip()
                return content
        return ""

    @staticmethod
    async def update_wiki_with_lock(task, result, model):
        """통합 Wiki 업데이트 (PII 제거 및 일반화 필수)"""
        paths = LLMWiki.get_wiki_paths()
        
        # Separate system prompt and user prompt
        system_prompt = """당신은 Obsidian 지식 관리 전문가이자 JSON 출력 전용 엔진입니다.
        반드시 Markdown code block 없이 오직 순수한 JSON 객체만 반환하십시오."""

        generalization_prompt = f"""
        <task>
        제공된 데이터를 바탕으로 Obsidian 지식 베이스에 적합한 마크다운 문서를 생성하여 JSON 형식으로 출력하십시오.
        - Task: {task}
        - Result: {result}
        </task>

        <rules>
        1. PII Masking: 개인정보(이름, IP, 경로 등)는 반드시 '{{USER}}', '{{IP}}', '{{PATH}}'로 치환하십시오.
        2. Wiki Links: 핵심 기술 용어 및 개념은 반드시 [[개념명]] 형식의 내부 링크로 작성하십시오.
        3. YAML Frontmatter: 'content' 필드 최상단에 tags, date, category를 포함한 YAML 블록을 작성하십시오.
        4. Output Format: 지정된 JSON 스키마만 출력하십시오.
        5. Content Limit: 'content'의 마크다운 본문은 공백 포함 600자 이내로 요약하십시오.
        </rules>

        [출력 JSON 스키마]
        {{
            "pages": [
                {{
                    "title": "문서_제목_파일명",
                    "tags": ["태그1", "태그2"],
                    "content": "--- \\n tags: [] \\n date: YYYY-MM-DD \\n --- \\n # 본문...",
                    "index_entry": "인덱스용 요약 한 줄"
                }}
            ]
        }}
        """

        try:
            print(f"🚀 Sending generalization request to model '{model}' for task: '{task}'")
            response = await asyncio.to_thread(
                client.chat,
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": generalization_prompt}
                ],
                format="json",
                options={
                    "temperature": 0.1,
                    "num_predict": 4096,
                    "repeat_penalty": 1.2
                }
            )

            # print(f"response: {response}")
            
            # Safely parse the response object/dict structure
            raw_json = ""
            if isinstance(response, dict):
                raw_json = response.get('message', {}).get('content', '')
            else:
                raw_json = getattr(getattr(response, 'message', None), 'content', '')

            # Remove gemma4's <thought> reasoning tag and Markdown code block
            if raw_json:
                raw_json = re.sub(r'<thought>.*?</thought>', '', raw_json, flags=re.DOTALL)
                raw_json = re.sub(r'```json\s*|\s*```', '', raw_json).strip()

            # If the response is empty, force-set the fallback data structure
            if not raw_json:
                print(i18n.localize("⚠️ [WIKI] 모델로부터 유효한 JSON 문자열을 받지 못했습니다. Fallback 구조를 적용합니다.", "⚠️ [WIKI] Did not receive a valid JSON string from the model. Applying fallback structure."))
                safe_task_title = "".join(c for c in task if c.isalnum() or c in (' ', '_', '-')).strip().replace(" ", "_")[:20]
                data = {
                    "pages": [{
                        "title": safe_task_title or "Untitled_Note",
                        "content": f"--- \n date: {datetime.now().strftime('%Y-%m-%d')} \n ---\n # {task}\n\n{result}",
                        "index_entry": f"Task executed: {task[:30]}"
                    }]
                }
            else:
                # Perform parsing and recovery
                data = robust_json_recovery(raw_json)

            # 2. Verify and recover structure (in case the pages key is missing)
            pages = data.get("pages", [])
            if not pages and ("title" in data or "content" in data):
                # If Gemma returned a flat structure without a pages list, convert it to a list manually
                pages = [{
                    "title": data.get("title", "Updated_Technical_Note"),
                    "content": data.get("content", str(data)),
                    "action": "create"
                }]

            # 3. Execute file save
            for page in pages:
                raw_title = page.get('title', 'Untitled')
                safe_title = "".join(c for c in raw_title if c.isalnum() or c in (' ', '_', '-')).strip().replace(" ", "_")
                page['safe_title'] = safe_title  # Save the normalized title
                # Write PII-free safe knowledge to a file
                LLMWiki._write_to_files(paths["base"], page)
                await save_to_vector_db(
                    text=page['content'], 
                    user_id="common", # Assign the common ID because this is the shared wiki
                    doc_type="wiki", 
                    title=safe_title
                )
            
            # 4. Update the index
            index_msg = data.get("index_entry") or f"Knowledge updated on {datetime.now().date()}"
            LLMWiki._update_index(paths["index"], index_msg, safe_title)
            print(f"✅ [WIKI] Obsidian Index updated: [[{safe_title}]]")
            print(f"✅ [WIKI] Global Wiki successfully updated with {len(pages)} page(s).")
            # print(LLMWiki.inspect_wiki_structure())
        except Exception as e:
            print(f"❌ [WIKI] Update failed: {e}")

    @staticmethod
    def inspect_wiki_structure() -> str:
        """
        [Global 버전] 통합 Wiki의 구성 상태를 요약합니다. 
        개인정보가 제거된 공통 지식 맵을 LLM이 한눈에 파악할 수 있게 합니다.
        """
        # Get the common path (remove the user_id argument)
        paths = LLMWiki.get_wiki_paths()
        base_path = paths["base"]
        index_path = paths["index"]

        if not os.path.exists(index_path):
            return "🌐 Global Wiki is currently empty. No shared knowledge indexed yet."

        # 1. Read the table of contents (index.md)
        try:
            with open(index_path, "r", encoding="utf-8") as f:
                index_content = f.read()
        except Exception as e:
            index_content = f"Error reading index: {e}"
        
        # 2. Compute overall page statistics (including subfolders such as concepts and sources)
        all_pages = []
        try:
            for root, dirs, files in os.walk(base_path):
                for file in files:
                    if file.endswith(".md"):
                        # Extract only the filenames and list them
                        all_pages.append(file)
        except Exception as e:
            print(f"⚠️ Walk error: {e}")

        # 3. Generate a summary string for LLM reference
        summary = [
            "--- [GLOBAL KNOWLEDGE BASE OVERVIEW] ---",
            f"📍 Location: {base_path}",
            f"📄 Total Pages: {len(all_pages)} documents found.",
            f"📅 Last Updated: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            "\n[Current Knowledge Map (Index)]",
            index_content,
            "------------------------------------------"
        ]

        return "\n".join(summary)

    @staticmethod
    def _write_to_files(base_path, page_data):
        """실제 파일 시스템 반영"""
        target_dir = os.path.join(base_path, "Concepts")
        os.makedirs(target_dir, exist_ok=True)

        # Use the already computed safe_title; if absent, check again here
        safe_title = page_data.get('safe_title')
        if not safe_title:
            safe_title = "".join(c for c in page_data['title'] if c.isalnum() or c in (' ', '_', '-')).strip().replace(" ", "_")
            
        file_path = os.path.join(target_dir, f"{safe_title}.md")
        
        mode = "a" if page_data.get('action') == "append" else "w"
        content = page_data['content']

        with open(file_path, mode, encoding="utf-8") as f:
            if mode == "a":
                f.write(f"\n\n--- [Updated: {datetime.now().date()}] ---\n")
            f.write(content)

    @staticmethod
    def _update_index(index_path, entry, title=None):
        """Index.md에 Obsidian 링크 형식으로 추가"""
        timestamp = datetime.now().strftime("%Y-%m-%d")
        # If a title exists, include a [[title]] link so it can be opened directly in Obsidian
        link_str = f"[[{title}]]" if title else "New Entry"
        with open(index_path, "a", encoding="utf-8") as f:
            f.write(f"- {timestamp}: {link_str} - {entry}\n")

# =================================================================
# [CORE MEMORY SYSTEM] Integrated memory management
# =================================================================
class ChatMemory:
    @staticmethod
    def get_user_path(user_id):
        path = f"storage/{user_id}"
        os.makedirs(path, exist_ok=True)
        return os.path.join(path, MEMORY_FILE), os.path.join(path, TOPICS_FILE)

    @staticmethod
    async def load_context(user_id, user_input=None) -> str:
        """Vector DB + File + Wiki 통합 컨텍스트 로드"""
        # memory_file, topic_file = ChatMemory.get_user_path(user_id)
        
        # # 1. Task context (files/vectors)
        # work_context = "\n### [WORKING CONTEXT]\n"
        # if os.path.exists(topic_file):
        #     work_context += f"**Milestones**: {read_last_n_chars(topic_file, 500)}\n"
        
        # if user_input:
        #     memories = await retrieve_from_vector_db(user_input, user_id, k=3)
        #     if memories:
        #         work_context += f"**Relevant Past Memories**:\n" + "\n".join(memories) + "\n"

        # work_context += f"**Recent Logs**: {read_last_n_chars(memory_file, 100)}\n"

        # 2. Technical knowledge (Wiki)
        # wiki_context = await LLMWiki.retrieve_relevant_wiki(user_input, user_id="common", top_k=2)
        # 1. Load only the wiki summary (compressed to roughly 1,000-1,500 characters)
        wiki_summaries = await sql_wiki.retrieve_relevant_wiki_summaries(user_input, top_k=3)


        # Load graph-based relational context (extract key words from the input - simple split)
        # keywords = user_input.split() if user_input else []
        keywords = re.findall(r'\b\w{2,}\b', user_input) if user_input else []
        graph_context = await wiki_graph.get_related_context(keywords, scope = "global")

        print(i18n.localize(f"✅ Full Context loaded. Wiki: {len(wiki_summaries)}자, Graph: {len(graph_context)}자", f"✅ Full Context loaded. Wiki: {len(wiki_summaries)} chars, Graph: {len(graph_context)} chars"))

        context = f"""
        ### [Available Knowledge]
        {wiki_summaries}

        {graph_context}

        **Note**: 상세 내용이 필요하면 `get_wiki_detail` 툴을 사용하세요.
        """

        return context

    @staticmethod
    async def write_log(user_input: str, ai_response: str, tools_used: List[str], user_id: str, status_msg = None):
        """기록 저장 및 비동기 프로세스 트리거"""
        memory_file, _ = ChatMemory.get_user_path(user_id)
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        tool_info = f" [Tools: {', '.join(tools_used)}]" if tools_used else ""

        entry = f"\n---\n### {timestamp}{tool_info}\n"
        entry += f"**Task**: {user_input[:200]}\n"
        entry += f"**Result**: {ai_response[:300]}\n"

        if status_msg:
            await status_msg.edit_text(i18n.localize("💾 **메모리에 지식 기록 중...**", "💾 **Saving knowledge to memory...**"), parse_mode="Markdown")
        # 1. Save file
        with open(memory_file, "a", encoding="utf-8") as f:
            f.write(entry)

        async def process_background_tasks():
            try:
                # 🔥 Save to vector DB (important)
                await save_to_vector_db(entry, user_id)
                # current_model = context.user_data.get("model", MODEL)

                wiki_data = await LLMWiki.update_wiki_with_lock(
                    task=user_input,
                    result=ai_response,
                    model="gemma4:e4b-mlx"
                )

                # 3. 🔥 Extract and store Graph DB relations (Gemma 3 1B recommended)
                if wiki_data and 'content' in wiki_data:
                    # Ultra-lightweight prompt for relation extraction
                    extract_prompt = f"Extract 3 main [subject, relation, object] triplets from this text in JSON format: {wiki_data['content']}"
                    raw_relations = await asyncio.to_thread(
                        client.chat,
                        model="llama3.2:1b",
                        messages=[{"role": "user", "content": extract_prompt}],
                        format="json",
                        options={
                            "temperature": 0.1,
                            "num_predict": 400,      # 400 is sufficient for extraction
                            "repeat_penalty": 1.3,   # Strengthen repetition prevention
                            "num_thread": 4          # Utilize M2 cores
                        }
                    )
                    
                    try:
                        # relations = json.loads(raw_relations)
                        # await wiki_graph.add_knowledge(relations, page_id=wiki_data.get('page_id'))
                        print(f"Graph updated for {user_input[:20]}")
                        json_match = re.search(r'\[\s*\s*\[.*\]\s*\]', raw_relations, re.DOTALL)
                        if json_match:
                            relations = json.loads(json_match.group())
                            await wiki_graph.add_knowledge(relations, page_id=wiki_data.get('page_id'))
                            print(f"✅ Graph update success: {len(relations)} triplets")
                        else:
                            # If it is not a list, attempt a fallback
                            relations = json.loads(raw_relations)
                            if isinstance(relations, list):
                                await wiki_graph.add_knowledge(relations, page_id=wiki_data.get('page_id'))
                    except:
                        pass
            except Exception as e:
                print(f"Error in background task: {e}")

            # 3. Update the integrated Wiki (use common path + wait for lock)
            # asyncio.create_task(
            #     LLMWiki.update_wiki_with_lock(
            #         task=user_input,
            #         result=ai_response,
            #         model="gemma3:4b"
            #         # model="qwen3.5:4b"
            #     )
            # )
        asyncio.create_task(process_background_tasks())

        # 4. Manage file size
        if os.path.getsize(memory_file) > 7680:
            ChatMemory.summarize_to_topics(user_id)

    @staticmethod
    def summarize_to_topics(user_id):
        """메모리 최적화 (Pruning)"""
        memory_file, topic_file = ChatMemory.get_user_path(user_id)
        print("🔄 [KAIROS] Pruning memory...")
        recent_content = read_last_n_chars(memory_file, 2000)
        
        # Simple milestone record
        with open(topic_file, "a", encoding="utf-8") as f:
            f.write(f"\n- {datetime.now().strftime('%Y-%m-%d')}: Activity logged and pruned.\n")

        with open(memory_file, "w", encoding="utf-8") as f:
            f.write("# Memory (Pruned)\n" + recent_content[-1000:])
