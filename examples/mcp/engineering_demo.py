"""Day 6.4：默认使用固定请求，--model 时将全部工具交给本地模型选择。"""

import argparse
import asyncio
import json
import math

from autoeng_agent.exceptions import AutoEngError, ModelResponseError
from autoeng_agent.llm.ollama import chat
from autoeng_agent.mcp_client import connect_mcp

# 题目、期望工具、输入、输出字段和手算值。模型只能看到题目和全部工具说明。
CASES = [
    ("12 V 加在 48 Ω 电阻上，求电流。", "current_amps",
     {"voltage_v": 12, "resistance_ohm": 48}, "current_a", 0.25),
    ("直流电压 12 V，电流 0.25 A，求功率。", "calculate_power",
     {"voltage_v": 12, "current_a": 0.25}, "power_w", 3),
    ("理想电阻两端电压 12 V，电流 0.25 A，求阻值。", "calculate_resistance",
     {"voltage_v": 12, "current_a": 0.25}, "resistance_ohm", 48),
]


async def choose(question, tools):
    messages = [{"role": "system", "content": "根据用户要求，只调用一个合适的工具，参数使用国际单位。"},
                {"role": "user", "content": question}]
    reply = await asyncio.to_thread(chat, messages, tools=tools, reasoning_effort="none")
    calls = reply.get("tool_calls")
    if not isinstance(calls, list) or len(calls) != 1 or not isinstance(calls[0], dict):
        raise ModelResponseError("需要恰好一次工具请求")
    function = calls[0].get("function")
    if not isinstance(function, dict):
        raise ModelResponseError("缺少 function 对象")
    return function


async def main(use_model):
    passed = 0
    async with connect_mcp() as client:
        tools = client.tools
        print("已发现", [t["function"]["name"] for t in tools])
        print("请求来源", "本地模型" if use_model else "固定测试数据")
        for question, name, args, key, expected in CASES:
            print(question)
            try:
                if use_model:
                    function = await choose(question, tools)
                else:
                    function = {"name": "mcp_" + name, "arguments": json.dumps(args)}
                print("请求", function)
                result = await client.dispatch(function)
                ok = (function["name"] == "mcp_" + name
                      and json.loads(function["arguments"]) == args
                      and set(result) == {key}
                      and math.isclose(result[key], expected, rel_tol=1e-12))
                passed += int(ok)
                print("通过" if ok else "未通过", result)
            except AutoEngError as exc:
                print("未通过", exc)
    print(f"合计 {passed}/{len(CASES)}")
    return passed == len(CASES)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", action="store_true", help="由 Ollama 选择工具和参数")
    try:
        if not asyncio.run(main(parser.parse_args().model)):
            raise SystemExit(1)
    except AutoEngError as exc:
        raise SystemExit(str(exc)) from exc
