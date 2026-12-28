import json
from unittest.mock import patch

import pytest

from autoeng_agent.exceptions import MaxRoundsExceededError, RetryLimitExceededError
from autoeng_agent.core.loop import execute_tool, run_agent
from autoeng_agent.tools.registry import dispatch


def request(call_id, resistance):
    args = {"voltage_v": 12, "resistance_ohm": resistance}
    return {
        "role": "assistant",
        "tool_calls": [{
            "id": call_id,
            "type": "function",
            "function": {"name": "current_amps", "arguments": json.dumps(args)},
        }],
    }


def test_fix_resistance():
    with patch("autoeng_agent.core.loop.chat") as chat:
        chat.side_effect = [
            request("bad", 0),
            request("fixed", 2200),
            {"role": "assistant", "content": "约 5.45 mA"},
        ]
        answer = run_agent("12 V、2200 Ω，求电流", max_rounds=3, max_retries=1)

    assert answer == "约 5.45 mA"
    assert chat.call_count == 3
    error = chat.call_args_list[1].args[0][-1]
    assert error["role"] == "tool"
    assert error["tool_call_id"] == "bad"
    assert "电阻必须大于零" in json.loads(error["content"])["error"]
    success = chat.call_args_list[2].args[0][-1]
    assert success["tool_call_id"] == "fixed"
    assert json.loads(success["content"]) == pytest.approx({"current_a": 12 / 2200})


def test_ask_for_clarification_without_retry():
    with patch("autoeng_agent.core.loop.chat") as chat:
        chat.side_effect = [
            request("bad", 0),
            {"role": "assistant", "content": "请核对电阻值。"},
        ]
        assert run_agent("12 V、0 Ω", max_retries=0) == "请核对电阻值。"
        assert chat.call_count == 2


def test_malformed_json_is_repaired_only_in_history():
    bad = request("broken", 2200)
    bad["tool_calls"][0]["function"]["arguments"] = "{"
    with patch("autoeng_agent.core.loop.chat") as chat:
        chat.side_effect = [bad, request("fixed", 2200), {"content": "5.45 mA"}]
        run_agent("12 V、2200 Ω")
    history = chat.call_args_list[1].args[0]
    assert bad["tool_calls"][0]["function"]["arguments"] == "{"
    assert history[2]["tool_calls"][0]["function"]["arguments"] == "{}"
    assert history[3]["tool_call_id"] == "broken"
    assert "JSON" in json.loads(history[3]["content"])["error"]


def test_retry_budget_is_shared_across_task():
    with patch("autoeng_agent.core.loop.chat") as chat, patch("autoeng_agent.core.loop.dispatch", wraps=dispatch) as run:
        chat.side_effect = [
            request("bad", 0), request("fixed", 2200),
            request("another", -1), request("blocked", 10),
        ]
        with pytest.raises(RetryLimitExceededError, match="重试已达上限"):
            run_agent("两次独立错误", max_retries=1)
        assert run.call_count == 3


@pytest.mark.parametrize("limit", [0, 1, 2])
def test_retry_limit(limit):
    with patch("autoeng_agent.core.loop.chat") as chat, patch("autoeng_agent.core.loop.dispatch", wraps=dispatch) as run:
        chat.side_effect = [request(str(i), 0) for i in range(limit + 2)]
        with pytest.raises(RetryLimitExceededError, match="重试已达上限"):
            run_agent("重复错误", max_retries=limit)
        assert run.call_count == 1 + limit
        assert chat.call_count == 2 + limit


def test_round_limit_wins():
    with patch("autoeng_agent.core.loop.chat") as chat, patch("autoeng_agent.core.loop.dispatch", wraps=dispatch) as run:
        chat.side_effect = [request("bad", 0), request("fixed", 2200)]
        with pytest.raises(MaxRoundsExceededError, match="轮上限"):
            run_agent("12 V、2200 Ω", max_rounds=2, max_retries=2)
        assert run.call_count == 1


def test_mixed_batch_keeps_both_results():
    batch = request("bad", 0)
    batch["tool_calls"].extend(request("ok", 6)["tool_calls"])
    with patch("autoeng_agent.core.loop.chat") as chat:
        chat.side_effect = [batch, request("retry", 0), request("again", 0)]
        with pytest.raises(RetryLimitExceededError, match="重试已达上限"):
            run_agent("两次计算", max_retries=1)
    results = chat.call_args_list[1].args[0][-2:]
    assert [msg["tool_call_id"] for msg in results] == ["bad", "ok"]
    assert "error" in json.loads(results[0]["content"])
    assert json.loads(results[1]["content"]) == {"current_a": 2}


@pytest.mark.parametrize("name, arguments, hint", [
    ("unknown", "{}", "未知工具"),
    ("current_amps", "{", "JSON"),
    ("current_amps", "[]", "JSON 对象"),
    ("current_amps", '{"voltage_v": 12}', "必填参数"),
    ("current_amps", '{"voltage_v": "12", "resistance_ohm": 2}', "有限数字"),
])
def test_invalid_request_feedback(name, arguments, hint):
    result = execute_tool({"name": name, "arguments": arguments})
    assert hint in result["error"]


def test_unexpected_failure_is_not_retried():
    with patch("autoeng_agent.core.loop.chat", return_value=request("a", 6)) as chat:
        with patch("autoeng_agent.core.loop.dispatch", side_effect=RuntimeError("内部故障")):
            with pytest.raises(RuntimeError, match="内部故障"):
                run_agent("测试")
        chat.assert_called_once()


@pytest.mark.parametrize("limit", [True, -1, 0.5])
def test_invalid_retry_limit(limit):
    with pytest.raises(ValueError, match="非负整数"):
        run_agent("测试", max_retries=limit)
