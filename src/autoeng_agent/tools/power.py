"""直流功率计算工具及其参数说明。"""

from .validation import require_finite


def calculate_power(voltage_v, current_a):
    """返回带符号的直流功率，单位为瓦特。"""
    require_finite(voltage_v, "电压")
    require_finite(current_a, "电流")
    power = voltage_v * current_a
    require_finite(power, "功率结果")
    return power


POWER_TOOL = {
    "type": "function",
    "function": {
        "name": "calculate_power",
        "description": "根据电压（V）和电流（A）计算直流功率（W）",
        "parameters": {
            "type": "object",
            "properties": {
                "voltage_v": {"type": "number"},
                "current_a": {"type": "number"},
            },
            "required": ["voltage_v", "current_a"],
            "additionalProperties": False,
        },
    },
}
