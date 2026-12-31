"""Day 6.3：默认重放固定请求，加 --model 让 Ollama 选择工具。"""

import argparse
import asyncio
import json

from autoeng_agent.exceptions import AutoEngError
from autoeng_agent.llm.ollama import chat
from autoeng_agent.mcp_client import connect_mcp


async def main(use_model):
    async with connect_mcp() as client:
        tools = client.tools
        print("已发现", json.dumps(tools, ensure_ascii=False, indent=2))
        if use_model:
            messages = [{"role": "user", "content": "请调用工具计算 12 V 加在 2200 Ω 电阻上的电流。"}]
            reply = await asyncio.to_thread(chat, messages, tools=tools, reasoning_effort="none")
            calls = reply.get("tool_calls") or []
            if len(calls) != 1:
                raise AutoEngError("本次实验需要模型返回恰好一个工具请求")
            function = calls[0]["function"]
        else:
            tool = next(t for t in tools if t["function"]["name"] == "mcp_current_amps")
            function = {"name": tool["function"]["name"],
                        "arguments": json.dumps({"voltage_v": 12, "resistance_ohm": 2200})}
        print("工具请求", function)
        result = await client.dispatch(function)
        print("服务返回", result)
        if "current_a" not in result:
            raise AutoEngError("本题应求电流，请核对模型选择的工具")
        print(f"电流 {result['current_a'] * 1000:.4f} mA")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", action="store_true", help="使用本地 Ollama 生成工具请求")
    try:
        asyncio.run(main(parser.parse_args().model))
    except AutoEngError as exc:
        raise SystemExit(str(exc)) from exc
