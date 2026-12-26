"""直流功率计算工具及其参数说明。"""

import math


def calculate_power(voltage_v, current_a):
    """返回带符号的直流功率，单位为瓦特。"""
    for value in (voltage_v, current_a):
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("电压和电流必须是有限数字")
    return voltage_v * current_a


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


if __name__ == "__main__":
    print(calculate_power(voltage_v=12, current_a=2), "W")
