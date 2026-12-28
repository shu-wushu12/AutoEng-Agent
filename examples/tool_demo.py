import json

from autoeng_agent.llm.ollama import chat
from autoeng_agent.tools.current import CURRENT_TOOL, current_amps


def main():
    question = "请调用工具计算 12 V 加在 2200 Ω 电阻上的电流，用 mA 回答。/no_think"
    messages = [
        {"role": "system", "content": "收到工具结果后，写出从 A 到 mA 的换算等式。必须标注单位。"},
        {"role": "user", "content": question},
    ]
    reply = chat(messages, tools=[CURRENT_TOOL])
    calls = reply.get("tool_calls") or []
    if len(calls) != 1:
        raise RuntimeError("预期一次工具调用，实际收到 " + str(len(calls)) + " 次")

    call = calls[0]
    function = call["function"]
    print("模型请求", function)
    if function["name"] != "current_amps":
        raise ValueError("未知工具")
    args = json.loads(function["arguments"])
    amps = current_amps(**args)
    print("Python 计算结果", amps, "A")

    # 保留原始请求，用相同的 ID 关联工具返回值。
    messages.append(reply)
    messages.append({
        "role": "tool",
        "tool_call_id": call["id"],
        "content": json.dumps({"current_a": amps}),
    })
    answer = chat(messages)
    print("模型回答", answer["content"])


if __name__ == "__main__":
    main()
