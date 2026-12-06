"""
chat_tool_map.py
================
LLM Tool Map Definition
Maps function names to their corresponding callable implementations.
"""

from shared_env import *
from chat_agent_tools import *
from stock_information.order_planner import execute_planned_order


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
    "search_gmail": google_tool.search_messages,
    "search_naver_emails": naver_email_tool.inquire_naver_emails,
    # "send_email": google_tool.send_email,
    # "get_upcoming_events": google_tool.get_upcoming_events,
    # "create_calendar_event": google_tool.create_event,
    "calendar_control": calendar_control,
    "get_weather": get_weather.get_weather,
    "get_weekly_weather": get_weather.get_weekly_weather,
    **get_ingredient_services_function_map(),
    "get_stock_summary": get_stock_summary,
    "get_place_info": place_explorer.get_place_info,
    # KIS Domestic Stock Trading MCP Tools
    "inquire_domestic_stock_balance": kis_real_client.inquire_stock_balance,
    "get_domestic_stock_price": kis_real_client.inquire_stock_price,
    "get_domestic_stock_daily_chart": kis_real_client.inquire_daily_itemchartprice,
    "get_domestic_stock_news_title": kis_real_client.inquire_stock_news_title,
    "inquire_domestic_stock_psbl_order": kis_real_client.inquire_psbl_order,
    "inquire_domestic_stock_daily_ccld": kis_real_client.inquire_daily_ccld,
    "order_domestic_stock_cash": kis_real_client.order_cash,
    "execute_planned_stock_order": execute_planned_order,
    "get_foreign_institution_total": kis_real_client.get_foreign_institution_total,
    "inquire_financial_ratio": kis_real_client.inquire_financial_ratio,
    "inquire_balance_sheet": kis_real_client.inquire_balance_sheet,
    "inquire_income_statement": kis_real_client.inquire_income_statement,
    "inquire_dividend_info": kis_real_client.inquire_dividend_info,
    # "create_subscriber_video_from_prompts": comfy_video_generator.create_subscriber_video_from_prompts
}
