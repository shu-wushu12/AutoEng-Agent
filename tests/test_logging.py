import logging
from unittest.mock import patch

import pytest

from autoeng_agent import run_agent
from autoeng_agent.__main__ import main
from autoeng_agent.exceptions import ModelConnectionError


def test_recovery_logs_only_metadata(caplog):
    def reply(name):
        function = {"name": name, "arguments": '{"voltage_v": 12345, "current_a": 2}'}
        return {"tool_calls": [{"id": "private-id", "function": function}]}

    caplog.set_level(logging.DEBUG, logger="autoeng_agent")
    with patch("autoeng_agent.core.loop.chat") as model:
        model.side_effect = [
            reply("private-tool"), reply("calculate_power"), {"content": "private-answer"},
        ]
        assert run_agent("private-question") == "private-answer"

    assert ("autoeng_agent.core.loop", logging.WARNING,
            "第 1 轮，工具 未注册工具 请求被拒绝") in caplog.record_tuples
    assert "开始工具重试 1/2" in caplog.text
    assert "calculate_power 执行成功" in caplog.text
    assert "消息数=6" in caplog.text
    for sensitive in ("private-", "voltage_v", "12345", "24690"):
        assert sensitive not in caplog.text
    settings = [call.kwargs["settings"] for call in model.call_args_list]
    assert settings[0] is settings[1] is settings[2]


def test_warning_filters_progress(caplog):
    caplog.set_level(logging.WARNING, logger="autoeng_agent")
    with patch("autoeng_agent.core.loop.chat", return_value={"content": "ok"}):
        run_agent("test")
    assert not [r for r in caplog.records if r.name.startswith("autoeng_agent")]


def test_cli_logging_level(monkeypatch, caplog):
    monkeypatch.setenv("AUTOENG_LOG_LEVEL", "debug")
    monkeypatch.setattr("builtins.input", lambda prompt: "private-question")
    with patch("autoeng_agent.__main__.logging.basicConfig") as configure:
        with patch("autoeng_agent.__main__.run_agent", side_effect=ModelConnectionError("offline")):
            with pytest.raises(SystemExit, match="任务停止"):
                main()
    assert configure.call_args.kwargs["level"] == "DEBUG"
    assert any(r.levelno == logging.ERROR and "ModelConnectionError" in r.message
               for r in caplog.records)
    assert "private-question" not in caplog.text
