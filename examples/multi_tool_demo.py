"""从三个工具中选择一个执行。"""

import json

from autoeng_agent.llm.ollama import chat
from autoeng_agent.tools.registry import REGISTRY, dispatch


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
    question = input("请输入一道电流、功率或电阻计算题：").strip()
    if question:
        print("模型回答", ask(question))
