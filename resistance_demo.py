import math


def calculate_resistance(voltage_v, current_a):
    for value in (voltage_v, current_a):
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("电压和电流必须是有限数字")

    if voltage_v == 0 or current_a == 0:
        raise ValueError("电压和电流都不能为零")

    if (voltage_v > 0) != (current_a > 0):
        raise ValueError("电压和电流必须同号，仅支持正阻值的理想电阻")

    resistance = voltage_v / current_a
    if not math.isfinite(resistance) or resistance <= 0:
        raise ValueError("电阻必须是有限的正数")

    return resistance

RESISTANCE_TOOL = {
    "type": "function",
    "function": {
        "name": "calculate_resistance",
        "description": (
            "根据电阻两端的电压 voltage_v（V）和流过电阻的电流 current_a（A），"
            "计算理想线性正电阻的阻值（Ω），公式 R = V / I。"
            "仅适用于按关联参考方向测量的纯电阻：电压和电流必须同号"
            "（同为正或同为负）、均非零且有限。不适用于负阻、电源、"
            "非线性元件或含电抗的交流网络。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "voltage_v": {
                    "type": "number",
                    "not": {"const": 0},
                    "description": "电阻两端的带符号电压，单位 V；必须与 current_a 同号且非零、有限。",
                },
                "current_a": {
                    "type": "number",
                    "not": {"const": 0},
                    "description": "流过电阻的带符号电流，单位 A；必须与 voltage_v 同号且非零、有限。",
                },
            },
            "required": ["voltage_v", "current_a"],
            "additionalProperties": False,
        },
    },
}