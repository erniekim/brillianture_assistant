import json
import inspect
import asyncio
from typing import Any, Dict, List, Tuple, Optional, Callable
import i18n


def parse_llm_response(response_obj: Any) -> Dict[str, Any]:
    """
    LLM 응답 객체(Dict, Dataclass, Pydantic 모델 등)를 단일 표준 구조로 정규화합니다.
    
    Returns:
        {
            "content": str,
            "thinking": str,
            "tool_calls": [
                {"name": str, "args": dict, "raw": Any}
            ]
        }
    """
    if not response_obj:
        return {"content": "", "thinking": "", "tool_calls": []}

    # 1. Extract message
    if isinstance(response_obj, dict):
        msg = response_obj.get("message") or response_obj
    else:
        msg = getattr(response_obj, "message", response_obj)

    # 2. Extract content / thinking
    if isinstance(msg, dict):
        content = msg.get("content") or ""
        thinking = msg.get("thinking") or ""
        raw_tool_calls = msg.get("tool_calls") or []
    else:
        content = getattr(msg, "content", "") or ""
        thinking = getattr(msg, "thinking", "") or ""
        raw_tool_calls = getattr(msg, "tool_calls", []) or []

    # 3. Normalize tool_calls
    normalized_tool_calls = []
    for tc in raw_tool_calls:
        if not tc:
            continue

        f_name = ""
        f_args = {}

        # Inspect object structure (handle hasattr / dict mix)
        if hasattr(tc, "function"):
            func = getattr(tc, "function")
            f_name = getattr(func, "name", "") if hasattr(func, "name") else func.get("name", "")
            f_args = getattr(func, "arguments", {}) if hasattr(func, "arguments") else func.get("arguments", {})
        elif isinstance(tc, dict):
            func = tc.get("function", {})
            if isinstance(func, dict):
                f_name = func.get("name", "")
                f_args = func.get("arguments", {})
            else:
                f_name = getattr(func, "name", "")
                f_args = getattr(func, "arguments", {})

        # Normalize argument types (str -> dict)
        if isinstance(f_args, str):
            try:
                f_args = json.loads(f_args)
            except Exception:
                f_args = {}
        elif not isinstance(f_args, dict):
            f_args = {}

        if f_name:
            normalized_tool_calls.append({
                "name": f_name,
                "args": f_args,
                "raw": tc
            })

    return {
        "content": content,
        "thinking": thinking,
        "tool_calls": normalized_tool_calls
    }


async def execute_tool(
    t_name: str, 
    t_args: Dict[str, Any], 
    tool_map: Dict[str, Callable]
) -> str:
    """
    단일 툴을 안전하게 실행하고 문자열 결과로 반환합니다.
    """
    if t_name not in tool_map:
        return f"Error: Tool '{t_name}' not found."

    target_func = tool_map[t_name]

    # Signature check and parameter filtering
    sig = inspect.signature(target_func)
    valid_params = sig.parameters.keys()
    has_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())

    filtered_args = t_args if has_kwargs else {k: v for k, v in t_args.items() if k in valid_params}

    try:
        if asyncio.iscoroutinefunction(target_func):
            result = await target_func(**filtered_args)
        else:
            result = target_func(**filtered_args)

        # Safe handling of return value types
        if result is None:
            return i18n.localize("✅ 작업이 완료되었습니다. (반환값 없음)", "✅ Task completed. (no return value)")
        elif isinstance(result, dict):
            return str(result.get("content") or result.get("output") or result)
        else:
            return str(result)

    except Exception as e:
        return f"Error executing tool '{t_name}': {str(e)}"