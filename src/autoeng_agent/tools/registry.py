"""工程工具注册与动态分发。"""

import json
from inspect import signature

from autoeng_agent.exceptions import ToolArgumentError, ToolExecutionError, ToolNotFoundError
from .power import POWER_TOOL, calculate_power
from .current import CURRENT_TOOL, current_amps
from .resistance import RESISTANCE_TOOL, calculate_resistance


# 由工具说明中的名字建立索引。函数对象只在 Python 端使用。
REGISTRY = {
    CURRENT_TOOL["function"]["name"]: (CURRENT_TOOL, current_amps, "current_a"),
    POWER_TOOL["function"]["name"]: (POWER_TOOL, calculate_power, "power_w"),
    RESISTANCE_TOOL["function"]["name"]: (
        RESISTANCE_TOOL, calculate_resistance, "resistance_ohm"
    ),
}


def dispatch(function, *, registry=None):
    """根据模型请求查找本地函数，返回带单位字段的结果。"""
    if registry is None:
        registry = REGISTRY
    name = function["name"]
    if not isinstance(name, str) or name not in registry:
        raise ToolNotFoundError(f"未知工具 {name}")
    _, handler, result_key = registry[name]
    try:
        args = json.loads(function["arguments"])
    except (ValueError, TypeError) as exc:
        raise ToolArgumentError("arguments 必须是合法的 JSON 对象") from exc
    if not isinstance(args, dict):
        raise ToolArgumentError("工具参数必须是 JSON 对象")

    # 先检查调用方式，避免把函数体里的 TypeError 当作缺参。
    params = signature(handler)
    try:
        params.bind(**args)
    except TypeError as exc:
        if not params.parameters:
            raise ToolArgumentError(f"{name} 不接收外部参数，请传空对象 {{}}") from exc
        raise ToolArgumentError(f"请核对必填参数 {', '.join(params.parameters)}，不要多传") from exc

    try:
        value = handler(**args)
    except ToolArgumentError:
        raise
    except Exception as exc:
        raise ToolExecutionError(f"工具 {name} 执行失败") from exc
    return {result_key: value}
