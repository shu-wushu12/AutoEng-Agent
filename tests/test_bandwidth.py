import json
from unittest.mock import Mock, patch

import pytest

from autoeng_agent.core.loop import run_agent
from autoeng_agent.exceptions import MaxRoundsExceededError, RetryLimitExceededError, ToolExecutionError
from autoeng_agent.tools.bandwidth import BandwidthTask, Goal, parse_goal, to_hz
from autoeng_agent.tools.registry import dispatch


Q = "使用 LM358B 设计一个同相放大电路，要求闭环增益为 10，请查询数据手册并估算闭环带宽，给出计算过程和数据来源。"


def request(name, **args):
    return {"role": "assistant", "tool_calls": [{
        "id": name + "-1", "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }]}


LOOKUP = request("lookup_datasheet", part="LM358B", symbol="GBW", limit="typ")
CALC = request("estimate_bandwidth")


@pytest.fixture
def index():
    row = dict(part="LM358B", symbol="GBW", parameter="增益带宽积", unit="MHz",
               typ="1.2", temperature="TA = 25°C", condition="", source="local",
               page=6, section="5.5", row=31, bbox=[1, 2, 3, 4],
               document="SLOS068AB", sha256="a" * 64, defaults="TA = 25°C", notes="")
    chunk = {"text": "典型增益带宽积", "metadata": row}
    fake = Mock(cards=[dict(part="LM358B", source="local", chunks=[chunk])])
    fake.search.return_value = [dict(chunk, part="LM358B", source="local")]
    return fake


@pytest.mark.parametrize("unit, value", [("Hz", "1200000"), ("kHz", "1200"), ("MHz", "1.2")])
def test_convert(unit, value):
    assert to_hz(value, unit) == 1_200_000


@pytest.mark.parametrize("unit, value", [("mV", "1"), ("MHz", "±1"), ("Hz", "0"), ("Hz", "nan")])
def test_invalid_frequency(unit, value):
    with pytest.raises(ValueError):
        to_hz(value, unit)


@pytest.mark.parametrize("change", ["增益为 0", "增益为 0.5", "增益为 20 dB", "增益为 10 和 20",
                                    "增益为 10，85°C", "增益为 10，保证最小带宽", "增益未知"])
def test_reject_unsupported_conditions(index, change):
    with patch("autoeng_agent.core.loop.chat") as chat:
        run_agent(Q.replace("增益为 10", change), datasheet_index=index)
        chat.assert_not_called()
    index.search.assert_not_called()


def test_gain_and_topology():
    assert parse_goal(Q) == Goal("LM358B", 10)
    assert isinstance(parse_goal(Q.replace("同相", "反相")), str)
    assert isinstance(parse_goal(Q.replace("LM358B", "LM358 和 LM358B")), str)


def test_two_rounds_and_receipt(index):
    with patch("autoeng_agent.core.loop.chat", side_effect=[LOOKUP, CALC]) as chat:
        answer = run_agent(Q, datasheet_index=index, max_rounds=2)
    assert "120 kHz" in answer and "1200000 / 10" in answer
    assert "典型" in answer and "SLOS068AB" in answer and "#page=6" in answer
    receipt = chat.call_args.args[0][-1]
    assert receipt["role"] == "tool" and receipt["tool_call_id"] == "lookup_datasheet-1"
    data = json.loads(receipt["content"])["datasheet"]
    assert data["status"] == "verified" and "value" not in data
    assert len(chat.call_args.kwargs["tools"]) == 2
    index.search.assert_called_once()


@pytest.mark.parametrize("bad", [
    CALC, request("lookup_datasheet", part="LM358", symbol="GBW", limit="typ"),
    {"role": "assistant", "tool_calls": LOOKUP["tool_calls"] + CALC["tool_calls"]},
])
def test_repair_dependency_or_wrong_part(index, bad):
    with patch("autoeng_agent.core.loop.chat", side_effect=[bad, LOOKUP, CALC]) as chat:
        assert "120 kHz" in run_agent(Q, datasheet_index=index)
    assert "error" in json.loads(chat.call_args_list[1].args[0][-1]["content"])
    index.search.assert_called_once()


def test_no_rewriting_or_repeated_lookup(index):
    forged = request("estimate_bandwidth", gbw=999, gain=1)
    with patch("autoeng_agent.core.loop.chat", side_effect=[LOOKUP, forged, LOOKUP, CALC]):
        assert "120 kHz" in run_agent(Q, datasheet_index=index)
    index.search.assert_called_once()


def test_no_evidence_no_calculation(index):
    index.search.return_value = []
    with patch("autoeng_agent.core.loop.chat", return_value=LOOKUP) as chat:
        assert "资料不足" in run_agent(Q, datasheet_index=index)
        chat.assert_called_once()


def test_reject_model_arithmetic_and_retry(index):
    with patch("autoeng_agent.core.loop.chat", side_effect=[LOOKUP, {"content": "109 kHz"}, CALC]):
        assert "120 kHz" in run_agent(Q, datasheet_index=index)


def test_isolated_snapshot_and_new_task(index):
    task = BandwidthTask(Goal("LM358B", 10), index)
    dispatch(LOOKUP["tool_calls"][0]["function"], registry=task.registry)
    index.cards[0]["chunks"][0]["metadata"]["typ"] = "999"
    assert task.estimate()["bandwidth_hz"] == 120000
    with patch("autoeng_agent.core.loop.chat", return_value=CALC):
        with pytest.raises(RetryLimitExceededError):
            run_agent(Q, datasheet_index=index, max_retries=0)


def test_round_limit_after_lookup(index):
    with patch("autoeng_agent.core.loop.chat", return_value=LOOKUP):
        with pytest.raises(MaxRoundsExceededError):
            run_agent(Q, datasheet_index=index, max_rounds=1)


@pytest.mark.parametrize("target, wrong", [("estimate_hz", 109090.9), ("to_hz", 1200)])
def test_independent_check_catches_wrong_formula_or_scale(index, target, wrong):
    with (
        patch("autoeng_agent.core.loop.chat", side_effect=[LOOKUP, CALC]),
        patch("autoeng_agent.tools.bandwidth." + target, return_value=wrong),
    ):
        with pytest.raises(ToolExecutionError) as error:
            run_agent(Q, datasheet_index=index)
    assert "回代核验失败" in str(error.value.__cause__)
