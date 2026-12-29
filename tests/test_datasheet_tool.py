import json
from unittest.mock import Mock, patch

import pytest

from autoeng_agent.core.loop import run_agent
from autoeng_agent.exceptions import RetryLimitExceededError, ToolArgumentError, ToolExecutionError
from autoeng_agent.tools.datasheet import TOOL_NAME, Query, datasheet_registry, parse_query
from autoeng_agent.tools.registry import REGISTRY, dispatch


QUESTION = "LM358B 在 25°C 下最大输入失调电压是多少 mV？"
URL = "https://www.ti.com/lit/ds/symlink/lm358.pdf"


def call(**overrides):
    args = dict(part="LM358B", symbol="VOS", limit="max")
    args.update(overrides)
    return {"name": TOOL_NAME, "arguments": json.dumps(args)}


def reply(**overrides):
    return {"role": "assistant", "tool_calls": [
        {"type": "function", "id": "lookup-1", "function": call(**overrides)}
    ]}


@pytest.fixture
def index():
    row = dict(part="LM358B", symbol="VOS", parameter="输入失调电压", unit="mV",
               min=None, typ="±0.3", max="±3.0", temperature="TA = 25°C", condition="",
               source=URL, page=6, section="5.5", row=3, bbox=[1, 2, 3, 4],
               document="SLOS068AB", sha256="a" * 64, defaults="TA = 25°C", notes="")
    extended = dict(row, temperature="TA = –40°C to +85°C", typ=None, max="±4", row=4)
    chunks = [{"text": "温区", "metadata": extended}, {"text": "常温", "metadata": row}]
    fake = Mock(cards=[dict(part="LM358B", source=URL, chunks=chunks)])
    fake.search.return_value = [dict(c, part="LM358B", source=URL) for c in chunks]
    return fake


def test_parser_distinguishes_psrr_from_sr():
    assert parse_query("LM358 的最小 PSRR 是多少 dB？") == Query(
        "LM358", "PSRR", "min", "TA = 25°C", "dB", True
    )
    assert parse_query("lm358b 典型 sr 是多少 V/μs？").symbol == "SR"


@pytest.mark.parametrize("question", [
    "LM358B 的 VOS 是多少？", "LM358B 和 LM358 的最大 VOS",
    "LM358B 和 LM358X 最大 VOS", "LM358B 的 VOS 和 SR 最大值",
    "LM358B 的最小和最大 VOS", "LM358B 在 12 V 下最大 VOS",
    "LM358B 25°C 和 85°C 最大 VOS", "LM358B 最大供电电压",
])
def test_ambiguous_question_skips_model(question, index):
    with patch("autoeng_agent.core.loop.chat") as chat:
        assert run_agent(question, datasheet_index=index) == parse_query(question)
        chat.assert_not_called()
        index.search.assert_not_called()


def test_second_candidate_and_provenance(index):
    registry = datasheet_registry(QUESTION, index)
    result = dispatch(call(), registry=registry)["datasheet"]
    assert result["status"] == "verified"
    assert result["value"] == "±3.0" and result["unit"] == "mV"
    assert result["citation"]["row"] == 3 and result["citation"]["page"] == 6
    assert result["citation"]["source"] == URL
    assert not result["default_temperature"]
    assert TOOL_NAME not in REGISTRY
    index.search.assert_called_once_with(QUESTION, k=2)


def test_exact_range(index):
    registry = datasheet_registry("LM358B 在 -40℃ 至 +85℃ 的最大 VOS", index)
    result = dispatch(call(), registry=registry)["datasheet"]
    assert result["value"] == "±4" and result["citation"]["row"] == 4


@pytest.mark.parametrize("args", [
    {"part": "LM358"}, {"symbol": "SR"}, {"limit": "typ"}, {"limit": ["max"]},
    {"temperature": "25°C"}, {"source": "untrusted"}, {"question": "新问题"},
])
def test_invalid_arguments_blocked_before_search(args, index):
    with pytest.raises(ToolArgumentError):
        dispatch(call(**args), registry=datasheet_registry(QUESTION, index))
    index.search.assert_not_called()


@pytest.mark.parametrize("question, limit", [
    ("LM358B 在 85°C 的最大 VOS", "max"),
    ("LM358B 的最大 VOS 是多少 MHz", "max"),
    ("LM358B 的最小 VOS", "min"),
])
def test_no_substitution(question, limit, index):
    result = dispatch(call(limit=limit), registry=datasheet_registry(question, index))["datasheet"]
    assert result["status"] == "insufficient" and "value" not in result


def test_forged_candidate(index):
    hit = index.search.return_value[1]
    hit["metadata"] = dict(hit["metadata"], max="999")
    result = dispatch(call(), registry=datasheet_registry(QUESTION, index))["datasheet"]
    assert result["status"] == "insufficient"


def test_retry_then_render_without_rewriting(index):
    with patch("autoeng_agent.core.loop.chat", side_effect=[reply(limit="typ"), reply()]) as chat:
        answer = run_agent(QUESTION, datasheet_index=index, max_rounds=2)
    assert "±3.0 mV" in answer and "±4" not in answer and "#page=6" in answer
    assert chat.call_count == 2
    assert chat.call_args.kwargs["tools"][0]["function"]["name"] == TOOL_NAME
    feedback = chat.call_args.args[0][-1]
    assert feedback["role"] == "tool" and feedback["tool_call_id"] == "lookup-1"
    assert "limit=max" in json.loads(feedback["content"])["error"]
    index.search.assert_called_once()


def test_fake_model_answer_is_not_evidence(index):
    with patch("autoeng_agent.core.loop.chat", return_value={"content": "999 mV"}):
        assert "未取得" in run_agent(QUESTION, datasheet_index=index)


def test_retry_budget(index):
    with patch("autoeng_agent.core.loop.chat", return_value=reply(part="LM358")):
        with pytest.raises(RetryLimitExceededError):
            run_agent(QUESTION, datasheet_index=index, max_retries=0)


def test_index_fault_is_not_missing_data(index):
    index.search.side_effect = RuntimeError("offline")
    with pytest.raises(ToolExecutionError):
        dispatch(call(), registry=datasheet_registry(QUESTION, index))
