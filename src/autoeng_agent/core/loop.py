"""单个用户任务中的多轮模型推理与工具调用。"""

import json
import logging
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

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


def execute_tool(function, *, registry=None):
    """把可预期的输入错误变成反馈，保留成功结果的原格式。"""
    try:
        return dispatch(function, registry=registry)
    except (ToolNotFoundError, ToolArgumentError) as exc:
        return {"error": str(exc)}


def run_agent(question, max_rounds=None, max_retries=None, *, settings=None, datasheet_index=None,
              cache=None):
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
    registry = REGISTRY
    chat_options = {}
    task = None
    simulation = "仿真" in question or "spice" in question.lower()
    if simulation:
        from autoeng_agent.tools.simulation import AmplifierTask, RCTask, parse_experiment
        from autoeng_agent.tools.datasheet import render

        goal = parse_experiment(question)
        if isinstance(goal, str):
            return goal
        cache = Path(cache) if cache is not None else Path.cwd() / ".autoeng-cache"
        if isinstance(goal, tuple):
            task = RCTask(goal, cache)
        else:
            if datasheet_index is None:
                if not (cache / "lm358.pdf").is_file():
                    return "缺少本地 TI 数据手册 lm358.pdf，请按 Day 4 准备，未执行仿真。"
                try:
                    from autoeng_agent.datasheet import build_cards, parse_pdf
                    from autoeng_agent.faiss_index import FaissIndex
                    cards = build_cards(parse_pdf(cache / "lm358.pdf"))
                    datasheet_index = FaissIndex(cards, cache / "lm358-pdf.idx", settings=settings)
                except ImportError:
                    return '需要 PDF 和向量检索依赖，请安装项目 dev 依赖。'
                except (ValueError, OSError):
                    return "无法读取数据手册或索引，请检查 SLOS068AB 文件和缓存。"
            task = AmplifierTask(goal, datasheet_index, cache)
        registry = task.registry
        messages[0]["content"] = task.prompt
        chat_options["reasoning_effort"] = "none"
    elif datasheet_index is not None:
        from autoeng_agent.tools.datasheet import datasheet_registry, parse_query, render
        from autoeng_agent.tools.bandwidth import BandwidthTask, PROMPT, parse_goal

        if "闭环带宽" in question or ("放大" in question and "带宽" in question) or (
            "同相" in question and "带宽" in question
        ):
            goal = parse_goal(question)
            if isinstance(goal, str):
                return goal
            task = BandwidthTask(goal, datasheet_index)
            registry = task.registry
            messages[0]["content"] = PROMPT
        else:
            query = parse_query(question)
            if isinstance(query, str):
                return query
            registry = datasheet_registry(question, datasheet_index)
            messages[0]["content"] = (
                "你负责查阅 TI 手册。必须调用一次 lookup_datasheet，按原题选择型号和参数。"
                "典型值用 typ，最大值用 max，最小值用 min。不要自行提供数值。"
                "若收到 error，按提示修正工具参数。"
            )
        chat_options["reasoning_effort"] = "none"
    tools = [schema for schema, _, _ in registry.values()]
    retries_used = 0
    previous_failed = False

    for step in range(1, max_rounds + 1):
        # 新列表保留这一轮请求的历史快照，便于测试和排查问题。
        logger.debug("第 %d/%d 轮，消息数=%d", step, max_rounds, len(messages))
        reply = chat(messages.copy(), tools=tools, settings=settings, **chat_options)
        calls = reply.get("tool_calls")
        if calls is not None and not isinstance(calls, list):
            raise ModelResponseError("tool_calls 必须是列表")
        if not calls:
            if task is not None:
                if step == max_rounds or retries_used >= max_retries:
                    if simulation:
                        return f"仿真任务未完成，仍需调用 {task.needed}。未生成报告。"
                    return "模型未完成查表和带宽估算，无法提供核验结果。"
                retries_used += 1
                previous_failed = False
                if simulation:
                    needed = task.needed
                else:
                    needed = "lookup_datasheet" if task.evidence is None else "estimate_bandwidth"
                messages.append({"role": "system", "content": f"任务尚未完成。请调用 {needed}，不要直接回答。"})
                continue
            if datasheet_index is not None:
                return "模型未调用查表工具，未取得可核验证据。"
            answer = reply.get("content")
            if not isinstance(answer, str) or not answer.strip():
                raise ModelResponseError("模型未返回正文或工具请求")
            logger.info("收到助手回复，轮数=%d，重试次数=%d", step, retries_used)
            return answer

        # 通用计算要留一轮生成回答。查表和带宽估算可直接渲染终止结果。
        if step == max_rounds and datasheet_index is None and not simulation:
            raise MaxRoundsExceededError(f"达到 {max_rounds} 轮上限，模型仍在请求工具")

        # 失败后的下一批工具请求算一次重试。追问和普通连续调用不计入。
        if previous_failed:
            if retries_used >= max_retries:
                raise RetryLimitExceededError(f"工具重试已达上限（{max_retries} 次）")
            retries_used += 1
            logger.info("开始工具重试 %d/%d", retries_used, max_retries)
        previous_failed = False
        # 执行前检查整批请求，避免只执行一半才发现无法关联结果。
        call_ids = set()
        for call in calls:
            if not isinstance(call, dict) or not isinstance(call.get("id"), str) or not call["id"]:
                raise ModelResponseError("工具请求缺少有效 ID")
            if call["id"] in call_ids:
                raise ModelResponseError("同一轮工具请求 ID 重复，无法关联结果")
            call_ids.add(call["id"])
            function = call.get("function")
            if not isinstance(function, dict) or "name" not in function or "arguments" not in function:
                raise ModelResponseError("工具请求缺少函数名称或参数")
        if task is None and datasheet_index is not None and len(calls) != 1:
            return "单参数查表只接受一次工具请求，请重新提问。"
        messages.append(history_reply(reply))
        for call in calls:
            function = call["function"]
            if task is not None and len(calls) > 1:
                result = {"error": "本轮未执行。请每轮只请求一个工具。"}
            else:
                result = execute_tool(function, registry=registry)
            # 未注册的工具名也可能包含用户数据，不写入日志。
            name = function["name"]
            label = name if isinstance(name, str) and name in registry else "未注册工具"
            if "error" in result:
                previous_failed = True
                if simulation:
                    logger.warning("第 %d 轮，工具 %s 未完成，已反馈原因", step, label)
                else:
                    logger.warning("第 %d 轮，工具 %s 请求被拒绝", step, label)
            elif "simulation" in result:
                outcome = result["simulation"]
                logger.info("第 %d 轮，工具 %s 状态 %s", step, label, outcome["status"])
                return outcome["answer"]
            else:
                logger.info("第 %d 轮，工具 %s 执行成功", step, label)
                if not simulation and task is not None and "bandwidth" in result:
                    return task.answer(result["bandwidth"])
                if "datasheet" in result and (
                    task is None or result["datasheet"]["status"] != "verified"
                ):
                    return render(result["datasheet"])
            messages.append({
                "role": "tool",
                "tool_call_id": call["id"],
                "content": json.dumps(result, allow_nan=False),
            })
    raise MaxRoundsExceededError(f"达到 {max_rounds} 轮上限，未取得完整工具结果")
