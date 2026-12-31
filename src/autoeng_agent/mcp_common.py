"""本地 MCP 服务共用的参数边界。"""

from mcp.server.fastmcp import FastMCP


class EngineeringServer(FastMCP):
    """保持原工具的严格参数边界。FastMCP 1.x 默认忽略额外字段。"""

    async def list_tools(self):
        tools = await super().list_tools()
        for tool in tools:
            tool.inputSchema["additionalProperties"] = False
        return tools

    async def call_tool(self, name, arguments):
        for tool in await self.list_tools():
            if tool.name == name and arguments.keys() - tool.inputSchema["properties"].keys():
                raise ValueError("请只传入工具声明的参数")
        return await super().call_tool(name, arguments)
