"""向模型提供两个工具，每道题最多执行一次工具调用。"""

import json

from local_chat import chat
from power_demo import POWER_TOOL, calculate_power
from tool_demo import TOOL as CURRENT_TOOL, current_amps
from resistance_demo import RESISTANCE_TOOL, calculate_resistance


# 由工具说明中的名字建立索引。函数对象只在 Python 端使用。
REGISTRY = {
    CURRENT_TOOL["function"]["name"]: (CURRENT_TOOL, current_amps, "current_a"),
    POWER_TOOL["function"]["name"]: (POWER_TOOL, calculate_power, "power_w"),
    RESISTANCE_TOOL["function"]["name"]: (RESISTANCE_TOOL,calculate_resistance,"resistance_ohm"),
}


def dispatch(function):
    """根据模型请求查找本地函数，返回带单位字段的结果。"""
    name = function["name"]
    if name not in REGISTRY:
        raise ValueError(f"未知工具 {name}")
    _, handler, result_key = REGISTRY[name]
    args = json.loads(function["arguments"])
    if not isinstance(args, dict):
        raise ValueError("工具参数必须是 JSON 对象")
    value = handler(**args)
    return {result_key: value}


def ask(question):
    messages = [
        {"role": "system", "content": "计算时选一个合适的工具。缺少输入时请追问，不要猜测。用中文简答并标注单位。"},
        {"role": "user", "content": question},
    ]
    tools = [schema for schema, _, _ in REGISTRY.values()]
    reply = chat(messages, tools=tools)
    calls = reply.get("tool_calls") or []
    if not calls:
        return reply["content"]
    if len(calls) > 1:
        raise ValueError("本示例一次只处理一个工具调用")

    call = calls[0]
    print("模型请求", call["function"])
    result = dispatch(call["function"])
    print("Python 结果", result)
    messages.append(reply)
    messages.append({
        "role": "tool",
        "tool_call_id": call["id"],
        "content": json.dumps(result, allow_nan=False),
    })
    answer = chat(messages)
    return answer["content"]


if __name__ == "__main__":
    question = input("请输入一道电流或功率计算题：").strip()
    if question:
        print("模型回答", ask(question))
