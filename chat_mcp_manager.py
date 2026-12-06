import json
import os
import asyncio
import contextlib

import i18n
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

class MCPRuntimeManager:
    def __init__(self, config_path="mcp_config.json"):
        self.config_path = config_path
        self.sessions = {}
        self.dynamic_tools = []
        self.tool_to_server = {}
        self._exit_stack = contextlib.AsyncExitStack()

    async def load_and_connect(self, server_filter=None, include_background=False):
        """Read server info from the config file and attempt to connect.

        Args:
            server_filter: Set of server names to connect. None means all.
            include_background: Whether to also connect servers with the ``background`` flag.
        """
        if not os.path.exists(self.config_path):
            print(i18n.localize(f"⚠️ MCP 설정 파일이 없습니다: {self.config_path}", f"⚠️ MCP config file not found: {self.config_path}"))
            return

        with open(self.config_path, "r", encoding="utf-8") as f:
            config = json.load(f)

        # Handle both mcp_servers and mcpServers for compatibility
        servers_config = config.get("mcp_servers") or config.get("mcpServers", {})

        for name, cfg in servers_config.items():
            if server_filter is not None and name not in server_filter:
                continue
            if cfg.get("background") and not include_background:
                continue
            try:
                server_params = StdioServerParameters(
                    command=cfg["command"],
                    args=cfg.get("args", []),
                    env={**os.environ, **cfg.get("env", {})}
                )

                # 1. Connect transport and session
                read_stream, write_stream = await self._exit_stack.enter_async_context(
                    stdio_client(server_params)
                )
                
                session = await self._exit_stack.enter_async_context(
                    ClientSession(read_stream, write_stream)
                )
                await session.initialize()
                self.sessions[name] = session

                # 2. Fetch tool list (safe call)
                try:
                    tools_result = await session.list_tools()
                except Exception as e:
                    if hasattr(session, "listTools"):
                        tools_result = await session.listTools()
                    else:
                        raise e

                # Normalize tools_result response structure
                tools_list = []
                if hasattr(tools_result, "tools"):
                    tools_list = tools_result.tools
                elif isinstance(tools_result, dict):
                    tools_list = tools_result.get("tools", [])
                elif isinstance(tools_result, list):
                    tools_list = tools_result

                for tool in tools_list:
                    # Fully support both object (.attr) and dict (['attr']) access via getattr
                    if isinstance(tool, dict):
                        t_name = tool.get("name")
                        t_desc = tool.get("description", "")
                        t_schema = (
                            tool.get("inputSchema")
                            or tool.get("input_schema")
                            or {}
                        )
                    else:
                        t_name = getattr(tool, "name", None)
                        t_desc = getattr(tool, "description", "")
                        t_schema = (
                            getattr(tool, "inputSchema", None)
                            or getattr(tool, "input_schema", None)
                            or {}
                        )

                    # Handle Pydantic model conversion (when inputSchema is an object, not a dict)
                    if hasattr(t_schema, "model_dump"):
                        t_schema = t_schema.model_dump()
                    elif hasattr(t_schema, "dict"):
                        t_schema = t_schema.dict()

                    formatted = {
                        "type": "function",
                        "function": {
                            "name": t_name,
                            "description": t_desc,
                            "parameters": t_schema
                        }
                    }
                    self.dynamic_tools.append(formatted)
                    self.tool_to_server[t_name] = name
                
                print(i18n.localize(f"✅ MCP 서버 연결 성공: {name} ({len(tools_list)} tools)", f"✅ MCP server connected: {name} ({len(tools_list)} tools)"))

            except Exception as e:
                print(i18n.localize(f"❌ MCP 서버 연결 실패 [{name}]: {e}", f"❌ MCP server connection failed [{name}]: {e}"))

    def register_tool_map(self, tool_map: dict):
        for tool in self.dynamic_tools:
            function = tool.get("function") or {}
            name = function.get("name")
            if not name or name in tool_map:
                continue
            tool_map[name] = self._make_tool_caller(name)

    def _make_tool_caller(self, tool_name: str):
        async def _call(**kwargs):
            return await self.call_mcp_tool(tool_name, kwargs)

        _call.__name__ = tool_name
        return _call

    async def call_mcp_tool(self, tool_name: str, arguments: dict):
        """Execute the MCP tool requested by the LLM in the corresponding server session."""
        server_name = self.tool_to_server.get(tool_name)
        session = self.sessions.get(server_name)
        
        if not session:
            return f"Error: MCP session for tool '{tool_name}' not found."

        try:
            if hasattr(session, "call_tool"):
                result = await session.call_tool(tool_name, arguments)
            elif hasattr(session, "callTool"):
                result = await session.callTool(tool_name, arguments)
            else:
                raise AttributeError("MCP session has no tool calling method.")

            # Strengthen defensive logic for extracting result text
            contents = getattr(result, "content", []) if not isinstance(result, dict) else result.get("content", [])
            
            output_texts = []
            for item in contents:
                if hasattr(item, "text"):
                    output_texts.append(item.text)
                elif isinstance(item, dict) and "text" in item:
                    output_texts.append(item["text"])
                elif isinstance(item, str):
                    output_texts.append(item)
                else:
                    item_type = getattr(item, "type", None)
                    if isinstance(item, dict):
                        item_type = item.get("type", item_type)
                    output_texts.append(
                        f"[{item_type or 'non-text'} content omitted]"
                    )

            return "\n".join(output_texts)
            
        except Exception as e:
            return f"Error executing tool {tool_name}: {str(e)}"

    async def shutdown(self):
        try:
            print("MCP Manager shutting down...")
            await self._exit_stack.aclose() 
        except RuntimeError as e:
            if "Attempted to exit cancel scope" in str(e):
                print(i18n.localize("비동기 스코프 충돌 무시 (정상 중단 중 발생)", "Ignoring async scope conflict (occurs during normal shutdown)"))
            else:
                raise e