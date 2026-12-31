"""离线 Mock 覆盖边界条件，最后用真实 FastMCP 子进程验证往返。"""

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from mcp import StdioServerParameters, types

from autoeng_agent import mcp_client as module
from autoeng_agent.exceptions import ToolArgumentError, ToolExecutionError, ToolNotFoundError
from autoeng_agent.mcp_client import MCPClient, MCPClientError, connect_mcp, openai_tool
from autoeng_agent.tools.registry import REGISTRY


def tool(name):
    return types.Tool(name=name, description="测试", inputSchema={
        "type": "object", "properties": {"x": {"type": "number", "exclusiveMinimum": 0}},
        "required": ["x"], "additionalProperties": False,
    })


def page(*names, cursor=None):
    return types.ListToolsResult(tools=[tool(n) for n in names], nextCursor=cursor)


def test_schema_is_detached():
    original = tool("scale")
    schema = openai_tool(original, "remote_")
    assert schema == {"type": "function", "function": {
        "name": "remote_scale", "description": "测试", "parameters": original.inputSchema,
    }}
    schema["function"]["parameters"]["required"].clear()
    assert original.inputSchema["required"] == ["x"]


@pytest.mark.parametrize("name", ["", "a.b", "a" * 61])
def test_invalid_alias(name):
    with pytest.raises(MCPClientError):
        openai_tool(tool(name), "mcp_")


def test_pagination_refresh_and_dispatch():
    async def exercise():
        session = AsyncMock()
        session.list_tools.side_effect = [
            page("first", cursor="next"), page("second"), page("third")
        ]
        client = MCPClient(session, "lab_", 2)
        await client.refresh()
        assert session.list_tools.await_args.kwargs["params"].cursor == "next"
        assert [s["function"]["name"] for s in client.tools] == ["lab_first", "lab_second"]
        client.tools[1]["function"]["parameters"].clear()
        assert client.tools[1]["function"]["parameters"]["required"] == ["x"]

        session.call_tool.return_value = types.CallToolResult(
            content=[types.TextContent(type="text", text="ok")])
        call = {"name": "lab_second", "arguments": '{"x":2}'}
        assert await client.dispatch(call) == {"text": "ok"}
        session.call_tool.assert_awaited_once_with("second", arguments={"x": 2})
        await client.refresh()
        with pytest.raises(ToolNotFoundError):
            await client.dispatch(call)
        assert session.call_tool.await_count == 1
    asyncio.run(exercise())


@pytest.mark.parametrize("bad_pages", [
    [page("dup", cursor="n"), page("dup")],
    [page("new", cursor="n"), page("other", cursor="n")],
    [page("current_amps")],
    [page("new", cursor="n"), OSError("disconnected")],
])
def test_failed_refresh_keeps_previous_snapshot(bad_pages):
    async def exercise():
        session = AsyncMock()
        session.list_tools.side_effect = [page("previous"), *bad_pages]
        client = MCPClient(session, "", 2)
        await client.refresh()
        before = client.tools
        with pytest.raises(MCPClientError):
            await client.refresh()
        assert client.tools == before
    asyncio.run(exercise())


@pytest.mark.parametrize("raw", ["{", "[]", "null", {}, '{"x":NaN}', '{"x":1e999}'])
def test_invalid_input_never_sent(raw):
    async def exercise():
        session = AsyncMock()
        session.list_tools.return_value = page("scale")
        client = MCPClient(session, "mcp_", 2)
        await client.refresh()
        with pytest.raises(ToolArgumentError):
            await client.dispatch({"name": "mcp_scale", "arguments": raw})
        session.call_tool.assert_not_awaited()
    asyncio.run(exercise())


def test_timeout_and_cancellation():
    async def exercise():
        session = AsyncMock()
        session.list_tools.return_value = page("scale")
        client = MCPClient(session, "mcp_", 2)
        await client.refresh()
        call = {"name": "mcp_scale", "arguments": "{}"}

        async def wait_forever(*args, **kwargs):
            await asyncio.Event().wait()

        session.call_tool.side_effect = wait_forever
        client._timeout = 0.02
        with pytest.raises(MCPClientError, match="超时"):
            await client.dispatch(call)
        session.call_tool.side_effect = asyncio.CancelledError
        with pytest.raises(asyncio.CancelledError):
            await client.dispatch(call)
        assert session.call_tool.await_count == 2
    asyncio.run(exercise())


@pytest.mark.parametrize("failure", ["init", "capability", "list"])
def test_startup_failure_closes_both_contexts(monkeypatch, failure):
    events = []
    session = AsyncMock()
    session.initialize.return_value = SimpleNamespace(
        capabilities=SimpleNamespace(tools=None if failure == "capability" else object()))
    if failure == "init":
        session.initialize.side_effect = OSError()
    session.list_tools.side_effect = OSError()

    @asynccontextmanager
    async def resource(label, value):
        try:
            yield value
        finally:
            events.append(label)

    monkeypatch.setattr(module, "stdio_client", Mock(return_value=resource("process", (1, 2))))
    monkeypatch.setattr(module, "ClientSession", Mock(return_value=resource("session", session)))

    async def exercise():
        with pytest.raises(MCPClientError):
            async with connect_mcp():
                pytest.fail("初始化失败不能进入业务代码")
    asyncio.run(exercise())
    assert events == ["session", "process"]


def test_real_server():
    async def exercise():
        original = REGISTRY.copy()
        async with connect_mcp() as client:
            schemas = {t["function"]["name"]: t for t in client.tools}
            assert set(schemas) == {f"mcp_{name}" for name in REGISTRY}
            schema = schemas["mcp_current_amps"]
            name = schema["function"]["name"]
            assert name == "mcp_current_amps"
            assert schema["function"]["parameters"]["additionalProperties"] is False

            def call(r):
                return {"name": name, "arguments": json.dumps({"voltage_v": 12, "resistance_ohm": r})}

            with pytest.raises(ToolExecutionError, match="resistance_ohm"):
                await client.dispatch(call(0))
            assert (await client.dispatch(call(2200)))["current_a"] == pytest.approx(12 / 2200)
        with pytest.raises(MCPClientError, match="关闭"):
            await client.dispatch(call(100))
        assert REGISTRY == original
    asyncio.run(exercise())


def test_missing_program(tmp_path):
    async def exercise():
        params = StdioServerParameters(command=str(tmp_path / "missing"), args=[])
        with pytest.raises(MCPClientError, match="启动"):
            async with connect_mcp(params):
                pytest.fail("服务不存在")
    asyncio.run(exercise())
