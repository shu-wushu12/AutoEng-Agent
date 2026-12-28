"""单个用户任务中的多轮模型推理与工具调用。"""

import json
import logging
from copy import deepcopy
from dataclasses import replace

from autoeng_agent.config import load_settings
from autoeng_agent.exceptions import (
    MaxRoundsExceededError, ModelResponseError, RetryLimitExceededError,
    ToolArgumentError, ToolNotFoundError,
)
from autoeng_agent.llm.ollama import chat
from autoeng_agent.tools.registry import REGISTRY, dispatch

logger = logging.getLogger(__name__)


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
        return dispatch(function)
    except (ToolNotFoundError, ToolArgumentError) as exc:
        return {"error": str(exc)}


def run_agent(question, max_rounds=None, max_retries=None, *, settings=None):
    """每轮调用一次模型，返回最终回答或追问。"""
    overrides = {}
    if max_rounds is not None:
        overrides["max_rounds"] = max_rounds
    if max_retries is not None:
        overrides["max_retries"] = max_retries
    if settings is None:
        settings = load_settings(**overrides)
    elif overrides:
        settings = replace(settings, **overrides)
    max_rounds = settings.max_rounds
    max_retries = settings.max_retries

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
        logger.debug("第 %d/%d 轮，消息数=%d", step, max_rounds, len(messages))
        reply = chat(messages.copy(), tools=tools, settings=settings)
        calls = reply.get("tool_calls")
        if calls is not None and not isinstance(calls, list):
            raise ModelResponseError("tool_calls 必须是列表")
        if not calls:
            answer = reply.get("content")
            if not isinstance(answer, str) or not answer.strip():
                raise ModelResponseError("模型未返回正文或工具请求")
            logger.info("收到助手回复，轮数=%d，重试次数=%d", step, retries_used)
            return answer

        # 最后一轮已无法把新结果交回模型，停止执行。
        if step == max_rounds:
            raise MaxRoundsExceededError(f"达到 {max_rounds} 轮上限，模型仍在请求工具")

        # 失败后的下一批工具请求算一次重试。追问和普通连续调用不计入。
        if previous_failed:
            if retries_used >= max_retries:
                raise RetryLimitExceededError(f"工具重试已达上限（{max_retries} 次）")
            retries_used += 1
            logger.info("开始工具重试 %d/%d", retries_used, max_retries)
        previous_failed = False
        # 执行前检查整批请求，避免只执行一半才发现无法关联结果。
        for call in calls:
            if not isinstance(call, dict) or not isinstance(call.get("id"), str) or not call["id"]:
                raise ModelResponseError("工具请求缺少有效 ID")
            function = call.get("function")
            if not isinstance(function, dict) or "name" not in function or "arguments" not in function:
                raise ModelResponseError("工具请求缺少函数名称或参数")
        messages.append(history_reply(reply))
        for call in calls:
            function = call["function"]
            result = execute_tool(function)
            # 未注册的工具名也可能包含用户数据，不写入日志。
            name = function["name"]
            label = name if isinstance(name, str) and name in REGISTRY else "未注册工具"
            if "error" in result:
                previous_failed = True
                logger.warning("第 %d 轮，工具 %s 请求被拒绝", step, label)
            else:
                logger.info("第 %d 轮，工具 %s 执行成功", step, label)
            messages.append({
                "role": "tool",
                "tool_call_id": call["id"],
                "content": json.dumps(result, allow_nan=False),
            })
