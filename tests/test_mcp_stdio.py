"""使用真实 stdio 和两个独立进程，测试无需 Ollama 或网络。"""

import asyncio
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def test_stdio_current(tmp_path):
    asyncio.run(exercise(tmp_path))


async def exercise(directory):
    # 从仓库以外启动，确认 Server 可以从已安装的包加载。
    params = StdioServerParameters(
        command=sys.executable,
        args=["-X", "utf8", "-m", "autoeng_agent.mcp_server"],
        cwd=directory,
    )
    async with asyncio.timeout(30):
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            info = await session.initialize()
            assert info.protocolVersion == "2025-11-25"
            assert info.serverInfo.name == "AutoEng Engineering"
            assert info.capabilities.tools is not None

            tools = {t.name: t for t in (await session.list_tools()).tools}
            assert set(tools) == {"current_amps", "calculate_power", "calculate_resistance"}
            for name, output in [("calculate_power", "power_w"), ("calculate_resistance", "resistance_ohm")]:
                schema = tools[name].inputSchema
                assert set(schema["required"]) == {"voltage_v", "current_a"}
                assert schema["additionalProperties"] is False
                for field in ("voltage_v", "current_a"):
                    prop = schema["properties"][field]
                    assert prop["type"] == "number"
                    if name == "calculate_resistance":
                        assert prop["not"] == {"const": 0}
                    else:
                        assert "not" not in prop
                assert tools[name].outputSchema["required"] == [output]
                assert tools[name].outputSchema["properties"][output]["type"] == "number"
            assert tools["calculate_resistance"].outputSchema["properties"]["resistance_ohm"]["exclusiveMinimum"] == 0
            tool = tools["current_amps"]
            schema = tool.inputSchema
            assert set(schema["required"]) == {"voltage_v", "resistance_ohm"}
            assert schema["additionalProperties"] is False
            assert schema["properties"]["resistance_ohm"]["exclusiveMinimum"] == 0
            assert tool.outputSchema["properties"]["current_a"]["type"] == "number"

            normal = {"voltage_v": 12, "resistance_ohm": 2200}
            result = await session.call_tool(tool.name, normal)
            assert not result.isError
            assert result.structuredContent["current_a"] == pytest.approx(12 / 2200)

            for invalid in [
                {"voltage_v": 12},
                dict(normal, resistance_ohm=0),
                dict(normal, resistance_ohm=-1),
                dict(normal, voltage_v=True),
                dict(normal, voltage_v="12"),
                dict(normal, extra=1),
            ]:
                error = await session.call_tool(tool.name, invalid)
                assert error.isError and error.structuredContent is None, invalid

            # 同一会话在工具报错后仍然可用。
            result = await session.call_tool(tool.name, {"voltage_v": 5, "resistance_ohm": 1000})
            assert not result.isError and result.structuredContent == {"current_a": 0.005}
