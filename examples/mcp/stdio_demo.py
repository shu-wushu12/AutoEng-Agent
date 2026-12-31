"""使用当前 Python 解释器启动独立的 MCP 服务，完成一次本地实验。"""

import asyncio
import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main():
    params = StdioServerParameters(
        command=sys.executable,
        args=["-X", "utf8", "-m", "autoeng_agent.mcp_server"],
    )
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            info = await session.initialize()
            print("初始化成功", info.serverInfo.name, info.protocolVersion)
            if info.capabilities.tools is None:
                raise RuntimeError("服务没有声明工具能力")

            listing = await session.list_tools()
            print("工具列表", [tool.name for tool in listing.tools])
            tool = next(t for t in listing.tools if t.name == "current_amps")
            print("输入 Schema", json.dumps(tool.inputSchema, ensure_ascii=False, indent=2))
            print("输出 Schema", json.dumps(tool.outputSchema, ensure_ascii=False, indent=2))

            for voltage, resistance in [(12, 2200), (12, 0), (5, 1000)]:
                args = {"voltage_v": voltage, "resistance_ohm": resistance}
                result = await session.call_tool(tool.name, arguments=args)
                print(f"{voltage} V / {resistance} Ω", "isError =", result.isError)
                if result.isError:
                    print(result.content[0].text)
                else:
                    amps = result.structuredContent["current_a"]
                    print(f"电流 {amps * 1000:.4f} mA")


if __name__ == "__main__":
    asyncio.run(main())
