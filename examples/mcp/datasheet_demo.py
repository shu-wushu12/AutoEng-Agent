"""Day 6.5：由宿主传递原题，使用 MCP 查表。"""

import argparse
import asyncio
import json
from pathlib import Path

from autoeng_agent.config import load_settings
from autoeng_agent.exceptions import AutoEngError
from autoeng_agent.llm.ollama import chat
from autoeng_agent.mcp_client import connect_mcp
from autoeng_agent.mcp_router import datasheet_parameters as parameters
from autoeng_agent.tools.datasheet import TOOL_NAME, parse_query, render

CACHE = Path(__file__).resolve().parents[2] / ".autoeng-cache"
QUESTIONS = [
    "LM358B 在 25°C 的典型 GBW 是多少 MHz？",
    "LM358A 的最大输入失调电压是多少 mV？",
    "LM358B 在 60°C 的最大输入失调电压是多少？",
    "LM358B 的 GBW 是多少？",
]


async def choose(question, tools):
    messages = [{"role": "system", "content": "只调用一次数据手册工具。question 必须逐字复制用户原题，保留标点和空格。"},
                {"role": "user", "content": question}]
    reply = await asyncio.to_thread(chat, messages, tools=tools, reasoning_effort="none")
    calls = reply.get("tool_calls")
    if not isinstance(calls, list) or len(calls) != 1 or not isinstance(calls[0], dict):
        raise AutoEngError("需要一次查表请求")
    fn = calls[0].get("function")
    if not isinstance(fn, dict) or not isinstance(fn.get("name"), str) or not isinstance(fn.get("arguments"), str):
        raise AutoEngError("查表请求格式无效")
    if json.loads(fn["arguments"]) != {"question": question}:
        raise AutoEngError("模型修改了原题，已停止查表")
    return fn


async def run(cache, questions, compare=False, model=False):
    local_index = None
    if compare:
        from autoeng_agent.mcp_datasheet import load_index
        from autoeng_agent.tools.datasheet import datasheet_registry

        local_index = await asyncio.to_thread(load_index, cache)
    async with connect_mcp(parameters(cache), timeout=load_settings().timeout) as client:
        tool, = client.tools
        name = tool["function"]["name"]
        print("已发现", name)
        for question in questions:
            print("\n问题", question)
            if model:
                function = await choose(question, client.tools)
                print("模型请求", function["name"])
            else:
                function = {"name": name, "arguments": json.dumps({"question": question}, ensure_ascii=False)}
            reply = await client.dispatch(function)
            result = reply["datasheet"]
            print(result["status"], render(result))
            if compare:
                query = parse_query(question)
                handler = datasheet_registry(question, local_index)[TOOL_NAME][1]
                args = ("", "", "") if isinstance(query, str) else (query.part, query.symbol, query.limit)
                local = await asyncio.to_thread(handler, *args)
                if local != result:
                    raise AutoEngError("本地与 MCP 查表结果不一致")
                print("本地与 MCP 全字段一致")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=CACHE)
    parser.add_argument("--model", action="store_true", help="由 Ollama 生成请求并检查原题没有被改写")
    parser.add_argument("--compare", action="store_true", help="独立运行原有本地查表并比较完整结果")
    parser.add_argument("questions", nargs="*")
    args = parser.parse_args()
    try:
        asyncio.run(run(args.cache, args.questions or QUESTIONS, args.compare, args.model))
    except (AutoEngError, OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc
