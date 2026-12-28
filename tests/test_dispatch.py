import json

import pytest

from autoeng_agent.exceptions import ToolArgumentError, ToolNotFoundError
from autoeng_agent.tools.registry import dispatch


def test_dispatch_power():
    # 模拟 tool_calls[0]["function"]，arguments 是 JSON 字符串。
    function = {
        "name": "calculate_power",
        "arguments": '{"voltage_v": 12, "current_a": 2}',
    }
    result = dispatch(function)
    assert result == {"power_w": 24}


def test_dispatch_current():
    result = dispatch({
        "name": "current_amps",
        "arguments": '{"resistance_ohm": 1000, "voltage_v": 5}',
    })
    assert result == pytest.approx({"current_a": 0.005})


def test_dispatch_resistance():
    result = dispatch({
        "name": "calculate_resistance",
        "arguments": '{"voltage_v": 12, "current_a": 2}',
    })
    assert result == {"resistance_ohm": 6}


def test_dispatch_rejects_unknown_tool():
    with pytest.raises(ToolNotFoundError, match="未知工具"):
        dispatch({"name": "unknown", "arguments": "{}"})


def test_dispatch_rejects_malformed_json():
    with pytest.raises(ToolArgumentError):
        dispatch({"name": "calculate_power", "arguments": '{"voltage_v": 12'})


def test_dispatch_rejects_json_array():
    with pytest.raises(ToolArgumentError, match="JSON 对象"):
        dispatch({"name": "calculate_power", "arguments": "[12, 2]"})


@pytest.mark.parametrize("args", [
    {"voltage_v": 12},
    {"voltage_v": 12, "current_a": 2, "unit": "W"},
], ids=["missing-current", "extra-unit"])
def test_dispatch_rejects_wrong_parameters(args):
    with pytest.raises(ToolArgumentError):
        dispatch({"name": "calculate_power", "arguments": json.dumps(args)})

def test_dispatch_zero_current():
    with pytest.raises(ToolArgumentError, match="不能为零"):
        dispatch({
            "name": "calculate_resistance",
            "arguments": '{"voltage_v": 12, "current_a": 0}',
        })