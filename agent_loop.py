"""单个用户任务中的多轮模型推理与工具调用。"""

import json
from copy import deepcopy

from local_chat import chat
from multi_tool_demo import REGISTRY, dispatch


def history_reply(reply):
    """Ollama 要求历史工具请求的 arguments 也能解析为 JSON 对象。"""
    saved = deepcopy(reply)
    for call in saved["tool_calls"]:
        function = call["function"]
        try:
            args = json.loads(function["arguments"])
            json.dumps(args, allow_nan=False)
        except (TypeError, ValueError):
            args = None
        if not isinstance(args, dict):
            # 只修复历史消息的格式。真实执行仍用原始参数，并反馈错误。
            function["arguments"] = "{}"
    return saved


def execute_tool(function):
    """把可预期的输入错误变成反馈，保留成功结果的原格式。"""
    try:
        result = dispatch(function)
        json.dumps(result, allow_nan=False)  # 检查浮点溢出
        return result
    except json.JSONDecodeError:
        reason = "arguments 必须是合法的 JSON 对象"
    except TypeError:
        reason = "请检查参数名和类型，按工具说明提供全部必填参数，不要多传"
    except OverflowError:
        reason = "数值超出计算范围，请核对单位和数量级"
    except ValueError as exc:
        reason = str(exc)
    return {"error": reason}


def run_agent(question, max_rounds=5, max_retries=2):
    """每轮调用一次模型，返回最终回答或追问。"""
    if type(max_rounds) is not int or max_rounds < 1:
        raise ValueError("max_rounds 必须是正整数")
    if type(max_retries) is not int or max_retries < 0:
        raise ValueError("max_retries 必须是非负整数")

    messages = [
        {"role": "system", "content": (
            "你是电子工程助手。每项计算都使用对应工具，缺少已知条件时向用户追问。"
            "如果后一步依赖前一步，先只请求第一步，收到结果后用原始数值继续调用工具。"
            "不要重复已完成的计算。全部完成后用中文简答，标明单位。"
            "工具返回 error 表示计算失败。对照原题，只修正有依据的错误参数。"
            "如果原题缺少数据或条件无效，说明原因并追问，不能编造数值或声称计算成功。"
        )},
        {"role": "user", "content": question},
    ]
    tools = [schema for schema, _, _ in REGISTRY.values()]
    retries_used = 0
    previous_failed = False

    for step in range(1, max_rounds + 1):
        # 新列表保留这一轮请求的历史快照，便于测试和排查问题。
        reply = chat(messages.copy(), tools=tools)
        calls = reply.get("tool_calls") or []
        if not calls:
            answer = reply.get("content")
            if not isinstance(answer, str) or not answer.strip():
                raise RuntimeError("模型未返回正文或工具请求")
            return answer

        # 最后一轮已无法把新结果交回模型，停止执行。
        if step == max_rounds:
            raise RuntimeError(f"达到 {max_rounds} 轮上限，模型仍在请求工具")

        # 失败后的下一批工具请求算一次重试。追问和普通连续调用不计入。
        if previous_failed:
            if retries_used >= max_retries:
                raise RuntimeError(f"工具重试已达上限（{max_retries} 次）")
            retries_used += 1
        previous_failed = False
        messages.append(history_reply(reply))
        for call in calls:
            function = call["function"]
            result = execute_tool(function)
            if "error" in result:
                previous_failed = True
            print(f"第 {step} 轮", function["name"], function["arguments"], "→", result)
            messages.append({
                "role": "tool",
                "tool_call_id": call["id"],
                "content": json.dumps(result, allow_nan=False),
            })


if __name__ == "__main__":
    question = input("工程问题：").strip()
    if question:
        print("助手回答", run_agent(question))
