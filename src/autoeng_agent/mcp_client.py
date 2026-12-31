"""一个可信 stdio 服务对应一个客户端，工具表只在当前会话中有效。"""

import asyncio
import json
import math
import re
import sys
from contextlib import AsyncExitStack, asynccontextmanager
from copy import deepcopy

from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client

from .exceptions import AutoEngError, ToolArgumentError, ToolExecutionError, ToolNotFoundError
from .tools.registry import REGISTRY


class MCPClientError(AutoEngError):
    """连接、协议或工具发现失败。"""


class MCPTransientError(MCPClientError):
    """协议请求超时或传输中断，无法确定服务端是否已执行。"""


def openai_tool(tool: types.Tool, prefix: str) -> dict:
    """构造 Chat Completions 的 tools 条目，保留完整输入约束。"""
    name = prefix + tool.name
    if not tool.name or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", name):
        raise MCPClientError(f"工具名称无法用于 Function Calling：{name}")
    if tool.inputSchema.get("type") != "object":
        raise MCPClientError(f"{name} 的输入必须是对象")
    return {"type": "function", "function": {
        "name": name,
        "description": tool.description or "",
        "parameters": deepcopy(tool.inputSchema),
    }}


@asynccontextmanager
async def request(operation, timeout):
    """只限制一次协议操作的等待时间，不拦截外部任务取消。"""
    try:
        async with asyncio.timeout(timeout):
            yield
    except TimeoutError as exc:
        raise MCPTransientError(f"{operation} 超时") from exc
    except ConnectionError as exc:
        raise MCPTransientError(f"{operation} 连接中断") from exc
    except MCPClientError:
        raise
    except Exception as exc:
        raise MCPClientError(f"{operation} 失败：{type(exc).__name__}") from exc


class MCPClient:
    def __init__(self, session, prefix, timeout):
        self._session = session
        self._prefix = prefix
        self._timeout = timeout
        self._registry = {}

    def _connected(self):
        if self._session is None:
            raise MCPClientError("MCP 会话已关闭")
        return self._session

    @property
    def tools(self):
        """返回快照，调用方修改 Schema 不会污染注册表。"""
        self._connected()
        return [deepcopy(schema) for _, schema in self._registry.values()]

    async def refresh(self):
        """遍历所有页。发现重名或分页异常时不发布半张表。"""
        session = self._connected()
        pending = {}
        seen = set()
        params = None
        async with request("工具发现", self._timeout):
            while True:
                page = await session.list_tools(params=params)
                for tool in page.tools:
                    schema = openai_tool(tool, self._prefix)
                    alias = schema["function"]["name"]
                    if alias in pending or alias in REGISTRY:
                        raise MCPClientError(f"工具名称冲突：{alias}")
                    pending[alias] = (tool.name, schema)
                cursor = page.nextCursor
                if cursor is None:
                    break
                if cursor in seen:
                    raise MCPClientError("工具发现返回重复游标")
                seen.add(cursor)
                params = types.PaginatedRequestParams(cursor=cursor)
        self._registry = pending

    async def dispatch(self, function: dict, *, meta=None) -> dict:
        """接收 tool_calls[i]['function']，只允许调用当前会话已注册的工具。"""
        session = self._connected()
        alias = function.get("name") if isinstance(function, dict) else None
        if not isinstance(alias, str) or alias not in self._registry:
            raise ToolNotFoundError("未注册的 MCP 工具")
        raw = function.get("arguments")
        try:
            if not isinstance(raw, str):
                raise TypeError
            args = json.loads(raw)
            json.dumps(args, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ToolArgumentError("arguments 必须是有效的 JSON 字符串，数值必须有限") from exc
        if not isinstance(args, dict):
            raise ToolArgumentError("工具参数必须是 JSON 对象")

        name, _ = self._registry[alias]
        async with request(f"调用 {alias}", self._timeout):
            # 仅宿主可以设置 MCP 请求元数据，不能从模型的 function 中取值。
            options = {} if meta is None else {"meta": meta}
            result = await session.call_tool(name, arguments=args, **options)
        text = "\n".join(block.text for block in result.content if block.type == "text")
        if result.isError:
            raise ToolExecutionError(text or f"{alias} 执行失败")
        if result.structuredContent is not None:
            return result.structuredContent
        if text:
            return {"text": text}
        raise ToolExecutionError("工具未返回可用的结构化或文本结果")


@asynccontextmanager
async def connect_mcp(params=None, *, prefix="mcp_", timeout=15):
    """由宿主指定可信启动参数，按会话、子进程的顺序释放资源。"""
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("超时秒数必须为有限正数")
    if params is None:
        params = StdioServerParameters(
            command=sys.executable, args=["-X", "utf8", "-m", "autoeng_agent.mcp_server"]
        )
    stack = AsyncExitStack()
    try:
        # SDK 的两个上下文必须在同一个任务中进入并退出。
        try:
            streams = await stack.enter_async_context(stdio_client(params))
            session = await stack.enter_async_context(ClientSession(*streams))
        except Exception as exc:
            raise MCPClientError("无法启动 MCP 服务或建立会话") from exc
        async with request("MCP 初始化", timeout):
            info = await session.initialize()
        if info.capabilities.tools is None:
            raise MCPClientError("服务没有声明工具能力")
        client = MCPClient(session, prefix, timeout)
        await client.refresh()
        try:
            yield client
        finally:
            client._session = None
            client._registry.clear()
    finally:
        await stack.aclose()
