"""同一种底层异常发生在不同位置时，Agent 的处理方式应当不同。"""

from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import pytest

from autoeng_agent import run_agent
from autoeng_agent.exceptions import (
    AutoEngError, ModelConnectionError, ModelResponseError,
    ToolArgumentError, ToolExecutionError,
)
from autoeng_agent.llm.ollama import chat
from autoeng_agent.tools.power import calculate_power
from autoeng_agent.tools.registry import REGISTRY, dispatch


def test_missing_argument_preserves_cause():
    with pytest.raises(ToolArgumentError, match="current_a") as caught:
        dispatch({"name": "calculate_power", "arguments": '{"voltage_v":12}'})
    assert isinstance(caught.value.__cause__, TypeError)


@pytest.mark.parametrize("bug", [TypeError("内部类型错误"), ValueError("内部值错误")])
def test_bug_stops_without_retry(monkeypatch, bug):
    def broken_power(voltage_v, current_a):
        raise bug

    schema, _, key = REGISTRY["calculate_power"]
    monkeypatch.setitem(REGISTRY, "calculate_power", (schema, broken_power, key))
    function = {"name": "calculate_power", "arguments": '{"voltage_v":12,"current_a":2}'}
    reply = {"role": "assistant", "tool_calls": [{"id": "p", "function": function}]}
    with patch("autoeng_agent.core.loop.chat", return_value=reply) as model:
        with pytest.raises(ToolExecutionError) as caught:
            run_agent("求功率")
    model.assert_called_once()
    assert caught.value.__cause__ is bug
    assert isinstance(caught.value, AutoEngError)


@pytest.mark.parametrize("value", [1e308, 10**400])
def test_out_of_range(value):
    with pytest.raises(ToolArgumentError):
        calculate_power(value, 10)


@pytest.mark.parametrize("error, expected", [
    (TimeoutError(), ModelConnectionError),
    (URLError("offline"), ModelConnectionError),
    (HTTPError("http://localhost", 400, "invalid", {}, None), ModelResponseError),
])
def test_model_service_error(error, expected):
    with patch("autoeng_agent.llm.ollama.build_opener") as opener:
        opener.return_value.open.side_effect = error
        with pytest.raises(expected) as caught:
            chat([])
    assert caught.value.__cause__ is error


@pytest.mark.parametrize("body", [b"not json", b'{"choices":[]}', b'{"choices":[{"message":null}]}'])
def test_bad_model_response(body):
    with patch("autoeng_agent.llm.ollama.build_opener") as opener:
        opener.return_value.open.return_value = BytesIO(body)
        with pytest.raises(ModelResponseError):
            chat([])


@pytest.mark.parametrize("calls", ["invalid", [{}], [{"id": "a"}]])
def test_bad_tool_envelope(calls):
    with patch("autoeng_agent.core.loop.chat", return_value={"tool_calls": calls}):
        with pytest.raises(ModelResponseError):
            run_agent("求功率")
