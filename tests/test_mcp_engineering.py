"""本地 dispatch 与真实 stdio 服务使用同一份输入，另用手算值核验。"""

import asyncio
import json
from unittest.mock import patch

import pytest

from autoeng_agent.exceptions import ToolArgumentError, ToolExecutionError
from autoeng_agent.mcp_client import connect_mcp
from autoeng_agent.tools.registry import REGISTRY, dispatch
from examples.mcp.engineering_demo import main


@pytest.mark.parametrize("name,args,key,expected", [
    ("current_amps", {"voltage_v": 12, "resistance_ohm": 48}, "current_a", 0.25),
    ("current_amps", {"voltage_v": -5, "resistance_ohm": 1000}, "current_a", -0.005),
    ("calculate_power", {"voltage_v": 12, "current_a": 0.25}, "power_w", 3),
    ("calculate_power", {"voltage_v": 12, "current_a": -0.25}, "power_w", -3),
    ("calculate_power", {"voltage_v": 5, "current_a": 0}, "power_w", 0),
    ("calculate_resistance", {"voltage_v": 12, "current_a": 0.25}, "resistance_ohm", 48),
    ("calculate_resistance", {"voltage_v": -5, "current_a": -0.002}, "resistance_ohm", 2500),
    ("calculate_resistance", {"voltage_v": 1, "current_a": 3}, "resistance_ohm", 1 / 3),
])
def test_local_and_stdio(name, args, key, expected):
    async def exercise():
        function = {"name": name, "arguments": json.dumps(args)}
        local = dispatch(function)
        async with connect_mcp() as client:
            remote = await client.dispatch({**function, "name": "mcp_" + name})
        assert set(local) == set(remote) == {key}
        assert local[key] == pytest.approx(expected, rel=1e-12, abs=1e-15)
        assert remote[key] == pytest.approx(local[key], rel=1e-12, abs=1e-15)
    asyncio.run(exercise())


@pytest.mark.parametrize("name,invalid", [
    ("current_amps", [{"voltage_v": 5, "resistance_ohm": 0}]),
    ("calculate_power", [
        {"voltage_v": 5, "current_a": True},
        {"voltage_v": 5, "current_a": "2"},
        {"voltage_v": 5},
        {"voltage_v": 5, "current_a": 2, "extra": 0},
        {"voltage_v": 1e300, "current_a": 1e300},
    ]),
    ("calculate_resistance", [
        {"voltage_v": 0, "current_a": 1},
        {"voltage_v": 12, "current_a": 0},
        {"voltage_v": 12, "current_a": -0.25},
        {"voltage_v": -12, "current_a": 0.25},
        {"voltage_v": 1e300, "current_a": 1e-300},
    ]),
])
def test_both_reject(name, invalid):
    async def exercise():
        async with connect_mcp() as client:
            for args in invalid:
                function = {"name": name, "arguments": json.dumps(args)}
                with pytest.raises(ToolArgumentError):
                    dispatch(function)
                with pytest.raises(ToolExecutionError):
                    await client.dispatch({**function, "name": "mcp_" + name})
    asyncio.run(exercise())


def test_model_must_choose_from_all_tools(capsys):
    requests = []

    def fake_chat(messages, *, tools, reasoning_effort):
        assert {t["function"]["name"] for t in tools} == {"mcp_" + n for n in REGISTRY}
        requests.append(messages[-1]["content"])
        # 故意永远选功率工具。即使参数相同，求电阻的题也必须判错。
        return {"tool_calls": [{"function": {
            "name": "mcp_calculate_power", "arguments": '{"voltage_v":12,"current_a":0.25}'
        }}]}

    with patch("examples.mcp.engineering_demo.chat", side_effect=fake_chat):
        assert not asyncio.run(main(True))
    assert len(requests) == 3
    assert "合计 1/3" in capsys.readouterr().out
