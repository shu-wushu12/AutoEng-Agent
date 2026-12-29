import json
from unittest.mock import patch

import pytest

from autoeng_agent.exceptions import MaxRoundsExceededError, ModelResponseError
from autoeng_agent.core.loop import run_agent
from autoeng_agent.tools.registry import REGISTRY


def tool_call(call_id, name, **args):
    """构造模型生成的一条工具请求。"""
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


def test_direct_answer():
    with patch("autoeng_agent.core.loop.chat") as mock_chat:
        mock_chat.return_value = {"role": "assistant", "content": "请提供电压。"}
        assert run_agent("电阻为 10 Ω，电流是多少？", max_rounds=1) == "请提供电压。"
        mock_chat.assert_called_once()


def test_current_then_power():
    current = tool_call("i", "current_amps", voltage_v=12, resistance_ohm=2200)
    power = tool_call("p", "calculate_power", voltage_v=12, current_a=12 / 2200)
    first = {"role": "assistant", "tool_calls": [current]}
    second = {"role": "assistant", "tool_calls": [power]}
    final = {"role": "assistant", "content": "5.45 mA，65.45 mW"}

    with patch("autoeng_agent.core.loop.chat") as mock_chat:
        mock_chat.side_effect = [first, second, final]
        answer = run_agent("12 V、2200 Ω，先求电流再求功率。", max_rounds=3)

    assert answer == final["content"]
    assert mock_chat.call_count == 3
    histories = [request.args[0] for request in mock_chat.call_args_list]
    assert [len(history) for history in histories] == [2, 4, 6]
    assert histories[1] == histories[2][:4]
    assert histories[1][2] == first
    assert histories[2][4] == second
    for request in mock_chat.call_args_list:
        assert {t["function"]["name"] for t in request.kwargs["tools"]} == set(REGISTRY)

    # 检查 Python 真正回传的数值，不能只检查 Mock 预设的最后一句话。
    i_result, p_result = histories[2][3], histories[2][5]
    assert i_result["role"] == p_result["role"] == "tool"
    assert i_result["tool_call_id"] == "i"
    assert p_result["tool_call_id"] == "p"
    assert json.loads(i_result["content"]) == pytest.approx({"current_a": 12 / 2200})
    assert json.loads(p_result["content"]) == pytest.approx({"power_w": 144 / 2200})


def test_two_independent_calls_in_one_round():
    calls = [
        tool_call("a", "calculate_power", voltage_v=5, current_a=2),
        tool_call("b", "calculate_resistance", voltage_v=5, current_a=2),
    ]
    with patch("autoeng_agent.core.loop.chat") as mock_chat:
        mock_chat.side_effect = [
            {"role": "assistant", "tool_calls": calls},
            {"role": "assistant", "content": "10 W，2.5 Ω"},
        ]
        run_agent("5 V、2 A，求功率和电阻。", max_rounds=2)
    history = mock_chat.call_args.args[0]
    assert [m["tool_call_id"] for m in history[3:]] == ["a", "b"]
    assert [json.loads(m["content"]) for m in history[3:]] == [
        {"power_w": 10}, {"resistance_ohm": 2.5},
    ]


def test_round_limit():
    repeat = tool_call("r", "current_amps", voltage_v=5, resistance_ohm=1000)
    with patch("autoeng_agent.core.loop.chat") as mock_chat, patch("autoeng_agent.core.loop.dispatch") as mock_dispatch:
        mock_chat.return_value = {"role": "assistant", "tool_calls": [repeat]}
        mock_dispatch.return_value = {"current_a": 0.005}
        with pytest.raises(MaxRoundsExceededError, match="达到 3 轮上限"):
            run_agent("重复请求", max_rounds=3)
    assert mock_chat.call_count == 3
    assert mock_dispatch.call_count == 2


def test_duplicate_call_ids_reject_entire_batch():
    call = tool_call("same", "calculate_power", voltage_v=5, current_a=2)
    with patch("autoeng_agent.core.loop.chat", return_value={"tool_calls": [call, call]}), patch(
        "autoeng_agent.core.loop.dispatch"
    ) as dispatch:
        with pytest.raises(ModelResponseError, match="ID 重复"):
            run_agent("计算两次")
        dispatch.assert_not_called()


def test_empty_reply():
    with patch("autoeng_agent.core.loop.chat", return_value={"role": "assistant", "content": " "}):
        with pytest.raises(ModelResponseError, match="未返回正文"):
            run_agent("测试空回复")


@pytest.mark.parametrize("limit", [0, -1, True, 1.5])
def test_invalid_limit(limit):
    with pytest.raises(ValueError, match="正整数"):
        run_agent("测试轮数", max_rounds=limit)
