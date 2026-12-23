"""演示一次工具调用。模型提出请求，Python 执行计算，再把结果交回模型。"""

import json
import math

from local_chat import chat


def current_amps(voltage_v, resistance_ohm):
    """理想电阻的电流，单位为安培。"""
    for value in (voltage_v, resistance_ohm):
        if type(value) not in (float, int) or not math.isfinite(value):
            raise ValueError("电压和电阻必须是有限数字")
    if resistance_ohm <= 0:
        raise ValueError("电阻必须大于零")
    return voltage_v / resistance_ohm


# 这份说明会发给模型，函数实现留在本机。
TOOL = {
    "type": "function",
    "function": {
        "name": "current_amps",
        "description": "根据电压（V）和电阻（Ω）计算电流（A）",
        "parameters": {
            "type": "object",
            "properties": {
                "voltage_v": {"type": "number"},
                "resistance_ohm": {"type": "number", "exclusiveMinimum": 0},
            },
            "required": ["voltage_v", "resistance_ohm"],
            "additionalProperties": False,
        },
    },
}


def main():
    question = "请调用工具计算 12 V 加在 2200 Ω 电阻上的电流，用 mA 回答。/no_think"
    messages = [
        {"role": "system", "content": "收到工具结果后，写出从 A 到 mA 的换算等式。必须标注单位。"},
        {"role": "user", "content": question},
    ]
    reply = chat(messages, tools=[TOOL])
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
