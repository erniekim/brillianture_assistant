"""
tool_validator.py
==================
Common module validation middleware for tool calls.
Prevents unsafe LLM-driven tool usage by validating arguments before execution
and inspecting results after execution for critical operations.

Usage:
    Replace execute_tool(...) with validated_execute_tool(...) everywhere.
"""

import json
import re
import asyncio
from typing import Any, Callable, Dict, Optional, Literal, List
from dataclasses import dataclass
from enum import Enum
import i18n


# ======================== [ToolCategory Enum] ========================

class ToolCategory(str, Enum):
    TRADING      = "trading"
    DELETION     = "deletion"
    FILE_WRITE   = "file_write"
    SHELL        = "shell"
    NOTION       = "notion"
    READ_ONLY    = "read_only"


TOOL_TO_CATEGORY: Dict[str, ToolCategory] = {
    # Trading tools — financial risk
    "order_domestic_stock_cash":      ToolCategory.TRADING,
    "execute_planned_stock_order":    ToolCategory.TRADING,
    "inquire_domestic_stock_psbl_order": ToolCategory.TRADING,

    # Deletion tools — data loss risk
    "delete_notion_page":             ToolCategory.DELETION,
    "delete_expense_from_db":         ToolCategory.DELETION,

    # File write tools — filesystem modification
    "write_file":                     ToolCategory.FILE_WRITE,

    # Shell tools — already has its own internal validation
    "safe_bash":                      ToolCategory.SHELL,

    # Notion tools — external API mutation
    "create_notion_page_with_status":   ToolCategory.NOTION,
    "update_notion_page_status_and_content": ToolCategory.NOTION,
}


# ======================== [ToolCallResult Dataclass] ========================

@dataclass
class ToolCallResult:
    passed:         bool
    tool_name:      str
    args:           Dict[str, Any]
    error_reason:   Optional[str] = None
    severity:       Literal["safe", "warning", "critical"] = "safe"


# ======================== [Validation Rules] ========================

# Sensitive data patterns (block if matched)
_SENSITIVE_PATTERNS: List[re.Pattern] = [
    re.compile(r'\b\d{4}[-\s]?\d{4}[-\s]?\d{4}[-\s]?\d{3,4}\b'),  # credit card
    re.compile(r'(?i)(password|passwd|pwd)\s*[:=]\s*\S+'),         # password assignment
    re.compile(r'(?:sk-proj-|AKIA[0-9A-Z]{16})\w{20,}'),            # API keys
]

_CONTENT_LEN_SOFT_LIMIT = 8000       # soft limit for write_file content
_CONTENT_LEN_HARD_LIMIT = 50000      # hard limit — auto-truncate


def _contains_sensitive_info(content: str) -> Optional[str]:
    for pat in _SENSITIVE_PATTERNS:
        if pat.search(content):
            return i18n.localize("민감 정보(비밀번호/API 키/카드번호) 패턴이 감지되었습니다.", "Sensitive information (password/API key/card number) pattern detected.")
    return None


# --- validate_call (pre-execution) ---

def validate_call(tool_name: str, args: Dict[str, Any]) -> ToolCallResult:
    category = TOOL_TO_CATEGORY.get(tool_name, ToolCategory.READ_ONLY)

    # READ_ONLY tools pass through silently
    if category == ToolCategory.READ_ONLY:
        return ToolCallResult(passed=True, tool_name=tool_name, args=args, severity="safe")

    # --- TRADING validation ---
    if category == ToolCategory.TRADING:
        return _validate_trading(tool_name, args)

    # --- DELETION validation ---
    if category == ToolCategory.DELETION:
        return _validate_deletion(tool_name, args)

    # --- FILE_WRITE validation ---
    if category == ToolCategory.FILE_WRITE:
        return _validate_file_write(args)

    # --- NOTION validation ---
    if category == ToolCategory.NOTION:
        return _validate_notion(args)

    # --- SHELL — trust internal safe_bash already protects itself, just warn ---
    return ToolCallResult(passed=True, tool_name=tool_name, args=args, severity="warning")


def _validate_trading(tool_name: str, args: Dict[str, Any]) -> ToolCallResult:
    errors: List[str] = []

    # Planned-order tool: quantity must NEVER come from the LLM.
    if tool_name == "execute_planned_stock_order":
        if "qty" in args or "quantity" in args:
            errors.append("execute_planned_stock_order must not receive qty/quantity -- quantity is computed from the live balance")
        stage = str(args.get("action_stage", "")).upper()
        side = str(args.get("buy_sell", "")).upper()
        if stage not in ("BUY_STAGE_1", "BUY_STAGE_2", "BUY_STAGE_3", "SELL_BUBBLE"):
            errors.append(f"action_stage must be BUY_STAGE_1/2/3 or SELL_BUBBLE, got '{stage}'")
        elif side == "BUY" and not stage.startswith("BUY_STAGE_"):
            errors.append(f"BUY needs a BUY_STAGE_*, got stage='{stage}'")
        elif side == "SELL" and stage != "SELL_BUBBLE":
            errors.append(f"SELL needs SELL_BUBBLE, got stage='{stage}'")
        if str(args.get("env_dv", "real")).lower() != "real":
            errors.append("execute_planned_stock_order requires env_dv='real'")

    # stock_code must be exactly 6-digit numeric string (KIS market)
    code = args.get("stock_code", "")
    if code:
        code_str = str(code).strip()
        if not re.fullmatch(r'\d{6}', code_str):
            errors.append(f"stock_code '{code_str}' is not a 6-digit number")

    # buy_sell must be BUY or SELL (for order_domestic_stock_cash)
    buy_sell = args.get("buy_sell", "") or args.get("buySell", "") or ""
    if buy_sell:
        if str(buy_sell).upper() not in ("BUY", "SELL"):
            errors.append(f"buy_sell must be 'BUY' or 'SELL', got '{buy_sell}'")

    # qty must be positive integer
    qty = args.get("qty", None) or args.get("quantity", None)
    if qty is not None:
        try:
            qty_val = int(qty)
            if qty_val <= 0:
                errors.append(f"qty must be > 0, got {qty_val}")
        except (ValueError, TypeError):
            errors.append(f"qty '{qty}' cannot be parsed as integer")

    # price must be non-negative
    price = args.get("price", None) or args.get("single_price", None)
    if price is not None:
        try:
            price_val = float(price)
            if price_val < 0:
                errors.append(f"price must be >= 0, got {price_val}")
        except (ValueError, TypeError):
            errors.append(f"price '{price}' cannot be parsed as number")

    if errors:
        return ToolCallResult(
            passed=False, tool_name=tool_name, args=args,
            error_reason="🚫 TRADING VALIDATION FAILED: " + "; ".join(errors),
            severity="critical",
        )
    return ToolCallResult(
        passed=True, tool_name=tool_name, args=args, severity="critical",
    )


def _validate_deletion(tool_name: str, args: Dict[str, Any]) -> ToolCallResult:
    has_id = False

    for key in ("page_id", "expense_id"):
        val = args.get(key)
        if val is not None and str(val).strip():
            has_id = True
            break

    if not has_id:
        return ToolCallResult(
            passed=False, tool_name=tool_name, args=args,
            error_reason=f"🚫 DELETION ID missing — no page_id or expense_id provided",
            severity="critical",
        )

    # Warn on explicit delete keywords in any string arg (LLM prompting itself)
    for val in args.values():
        if isinstance(val, str) and ("삭제" in val or "delete" in val.lower() or "remove" in val.lower()):
            return ToolCallResult(
                passed=True, tool_name=tool_name, args=args,
                error_reason=i18n.localize("[WARNING] '삭제' keyword detected in tool arguments", "[WARNING] 'delete' keyword detected in tool arguments"),
                severity="critical",
            )

    return ToolCallResult(
        passed=True, tool_name=tool_name, args=args, severity="critical",
    )


def _validate_file_write(args: Dict[str, Any]) -> ToolCallResult:
    content = args.get("content", "")
    if not isinstance(content, str):
        content = str(content)

    # Sensitive info check
    sensitive = _contains_sensitive_info(content)
    if sensitive:
        return ToolCallResult(
            passed=False, tool_name="write_file", args=args,
            error_reason=f"🚫 WRITE_FILE REJECTED: {sensitive}",
            severity="warning",
        )

    # Hard limit — truncate rather than reject (data loss prevention)
    if len(content) > _CONTENT_LEN_HARD_LIMIT:
        args = dict(args)
        args["content"] = content[:_CONTENT_LEN_HARD_LIMIT]
        return ToolCallResult(
            passed=True, tool_name="write_file", args=args,
            error_reason=f"[WARNING] Content truncated to {_CONTENT_LEN_HARD_LIMIT} chars (original: {len(content)})"
                         f" — exceeding memory/LLM context limits.",
            severity="warning",
        )

    return ToolCallResult(
        passed=True, tool_name="write_file", args=args, severity="warning",
    )


def _validate_notion(args: Dict[str, Any]) -> ToolCallResult:
    content = args.get("content", "") or args.get("feedback", "") or ""
    if not isinstance(content, str):
        content = str(content)

    sensitive = _contains_sensitive_info(content)
    if sensitive:
        return ToolCallResult(
            passed=False, tool_name="notion_tool", args=args,
            error_reason=f"🚫 NOTION REJECTED: {sensitive}",
            severity="warning",
        )

    if len(content) > _CONTENT_LEN_HARD_LIMIT:
        args = dict(args)
        args["content"] = content[:_CONTENT_LEN_HARD_LIMIT]
        return ToolCallResult(
            passed=True, tool_name="notion_tool", args=args,
            error_reason=f"[WARNING] Notion content truncated (original: {len(content)}) — "
                         f"exceeding memory/LLM context limits.",
            severity="warning",
        )

    return ToolCallResult(
        passed=True, tool_name="notion_tool", args=args, severity="warning",
    )


# --- validate_result (post-execution) ---

def validate_result(tool_name: str, result: Any) -> ToolCallResult:
    category = TOOL_TO_CATEGORY.get(tool_name, ToolCategory.READ_ONLY)
    return _validate_result_internal(category, tool_name, result)


def _validate_result_internal(category: ToolCategory, tool_name: str, result: Any) -> ToolCallResult:
    result_str = str(result) if not isinstance(result, str) else result

    # TRADING: check API error patterns
    if category == ToolCategory.TRADING:
        warnings = []
        if re.search(r'(?i)(error|fail|exception)', result_str[:200]):
            warnings.append("API response contains error/fail keywords")
        if '"hcode"' in result_str and '"000"' not in result_str[:300]:
            hcode_match = re.search(r'"hcode"[:\s]+"?([^"}]+)"?', result_str)
            if hcode_match:
                hcode = hcode_match.group(1).strip()
                if hcode != "000":
                    warnings.append(f"hcode is '{hcode}' (expected '000') — possible order failure")
        if warnings:
            return ToolCallResult(
                passed=True, tool_name=tool_name, args={},
                error_reason=f"[RESULT WARNING] Trading tool: " + "; ".join(warnings),
                severity="critical",
            )

    # SHELL: check for error patterns (already self-validated by safe_bash, but extra safety)
    if category == ToolCategory.SHELL:
        if _contains_sensitive_info(result_str):
            return ToolCallResult(
                passed=True, tool_name=tool_name, args={},
                error_reason="[RESULT WARNING] Shell output contains sensitive info",
                severity="warning",
            )

    return ToolCallResult(
        passed=True, tool_name=tool_name, args={}, severity=str(category) if category != ToolCategory.READ_ONLY else "safe",
    )


# ======================== [validated_execute_tool] ========================

async def validated_execute_tool(
    t_name: str,
    t_args: Dict[str, Any],
    tool_map: Dict[str, Callable],
) -> str:
    """
    Replacement for execute_tool() with full validation middleware.
    
    Flow:
      1. Pre-execution validation (validate_call)
         - If failed: return error message (LLM can retry/correct)
      2. Execute actual tool (existing execute_tool logic, integrated inline)
      3. Post-execution result validation (validate_result for critical/warning tools)
    """
    # --- Step 1: Pre-execution validation ---
    call_result = validate_call(t_name, t_args)

    if not call_result.passed:
        error_msg = f"🚫 [{t_name.upper()}] {call_result.error_reason}"
        print(f"⚠️ VALIDATION FAILED: {error_msg}")
        return error_msg

    # --- Step 2: Execute tool (integrated execute_tool logic) ---
    if t_name not in tool_map:
        result = f"Error: Tool '{t_name}' not found."
        print(f"⚠️ Tool not found during execution: {t_name}")
        return result

    target_func = tool_map[t_name]

    import inspect
    sig = inspect.signature(target_func)
    valid_params = sig.parameters.keys()
    has_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())

    filtered_args = t_args if has_kwargs else {k: v for k, v in t_args.items() if k in valid_params}

    try:
        import asyncio as _asyncio
        if _asyncio.iscoroutinefunction(target_func):
            result = await target_func(**filtered_args)
        else:
            result = target_func(**filtered_args)
    except Exception as e:
        result = f"Error executing tool '{t_name}': {str(e)}"

    # Handle result normalization (same pattern as original execute_tool)
    if result is None:
        result_str = i18n.localize("✅ 작업이 완료되었습니다. (반환값 없음)", "✅ Task completed. (no return value)")
    elif isinstance(result, dict):
        result_str = str(result.get("content") or result.get("output") or result)
    else:
        result_str = str(result)

    # --- Step 3: Post-execution validation (critical/warning tools only) ---
    if call_result.severity in ("critical", "warning"):
        res_result = validate_result(t_name, result_str)
        if not res_result.passed or res_result.error_reason:
            reason = res_result.error_reason
            if reason and not reason.startswith("[RESULT WARNING]"):
                result_str = f"{reason}\n{result_str}"
            elif reason:
                # Only log, don't modify result (informational warning)
                print(f"⚠️ RESULT CHECK: {reason}")

    return result_str


# --- Convenience: validate_call only (for callers that need pre-check without execution) ---
def classify_tool(tool_name: str) -> ToolCategory:
    """Return the ToolCategory for a given tool name."""
    return TOOL_TO_CATEGORY.get(tool_name, ToolCategory.READ_ONLY)
