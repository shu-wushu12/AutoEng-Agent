"""欧姆定律电流计算及工具说明。"""

from autoeng_agent.exceptions import ToolArgumentError
from .validation import require_finite


def current_amps(voltage_v, resistance_ohm):
    """理想电阻的电流，单位为安培。"""
    require_finite(voltage_v, "电压")
    require_finite(resistance_ohm, "电阻")
    if resistance_ohm <= 0:
        raise ToolArgumentError("电阻必须大于零")
    current = voltage_v / resistance_ohm
    require_finite(current, "电流结果")
    return current


# 这份说明会发给模型，函数实现留在本机。
CURRENT_TOOL = {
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
