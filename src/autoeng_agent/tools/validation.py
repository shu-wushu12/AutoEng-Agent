"""三个计算工具共用的数值边界。"""

import math

from autoeng_agent.exceptions import ToolArgumentError


def require_finite(value, label):
    try:
        valid = type(value) in (int, float) and math.isfinite(value)
    except OverflowError as exc:
        raise ToolArgumentError(f"{label}超出计算范围，请核对单位和数量级") from exc
    if not valid:
        raise ToolArgumentError(f"{label}必须是有限数字")
