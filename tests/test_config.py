import json
from dataclasses import FrozenInstanceError
from io import BytesIO
from unittest.mock import patch

import pytest

from autoeng_agent import Settings, load_settings, run_agent
from autoeng_agent.__main__ import main
from autoeng_agent.llm.ollama import chat


def test_defaults_are_immutable():
    settings = load_settings()
    assert settings.model == "qwen3.5:4b"
    assert settings.max_rounds == 5
    assert settings.max_retries == 2
    with pytest.raises(FrozenInstanceError):
        settings.max_rounds = 9


def test_priority(tmp_path, monkeypatch):
    config = tmp_path / "settings.toml"
    config.write_text("max_retries = 3\nport = 11500\n", encoding="utf-8")
    monkeypatch.setenv("AUTOENG_CONFIG", str(config))
    assert load_settings().max_retries == 3
    monkeypatch.setenv("AUTOENG_MAX_RETRIES", "1")
    assert load_settings().max_retries == 1
    settings = load_settings(max_retries=0)
    assert settings.max_retries == 0
    assert settings.port == 11500
    assert settings.max_rounds == 5


def test_explicit_limit_skips_invalid_lower_priority(monkeypatch):
    monkeypatch.setenv("AUTOENG_MAX_ROUNDS", "invalid")
    with patch("autoeng_agent.core.loop.chat", return_value={"content": "ok"}) as model:
        run_agent("test", max_rounds=1)
    assert model.call_args.kwargs["settings"].max_rounds == 1


def test_explicit_settings_are_independent(monkeypatch):
    monkeypatch.setenv("AUTOENG_MODEL", "other")
    original = Settings(model="offline", max_retries=3)
    with patch("autoeng_agent.core.loop.chat", return_value={"content": "ok"}) as model:
        run_agent("test", settings=original, max_retries=0)
    actual = model.call_args.kwargs["settings"]
    assert actual.model == "offline"
    assert actual.max_retries == 0
    assert original.max_retries == 3


@pytest.mark.parametrize("key, value", [
    ("MODEL", " "), ("PORT", "65536"), ("TIMEOUT", "0"),
    ("MAX_ROUNDS", "2.5"), ("MAX_RETRIES", "-1"), ("LOG_LEVEL", "loud"),
])
def test_invalid_env(monkeypatch, key, value):
    monkeypatch.setenv("AUTOENG_" + key, value)
    with pytest.raises(ValueError):
        load_settings()


@pytest.mark.parametrize("contents", ["max_round = 3", "port = true", "port = ["])
def test_invalid_file(monkeypatch, tmp_path, contents):
    path = tmp_path / "bad.toml"
    path.write_text(contents, encoding="utf-8")
    monkeypatch.setenv("AUTOENG_CONFIG", str(path))
    with pytest.raises(ValueError):
        load_settings()


def test_missing_file_stops_before_input(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTOENG_CONFIG", str(tmp_path / "missing.toml"))
    with pytest.raises(SystemExit, match="配置错误"):
        main()


def test_ollama_request_uses_environment(monkeypatch):
    monkeypatch.setenv("AUTOENG_MODEL", "demo:4b")
    monkeypatch.setenv("AUTOENG_PORT", "12000")
    monkeypatch.setenv("AUTOENG_TIMEOUT", "30")
    with patch("autoeng_agent.llm.ollama.build_opener") as opener:
        client = opener.return_value
        client.open.return_value = BytesIO(b'{"choices":[{"message":{"content":"ok"}}]}')
        chat([])
    request = client.open.call_args.args[0]
    assert request.full_url == "http://127.0.0.1:12000/v1/chat/completions"
    assert json.loads(request.data)["model"] == "demo:4b"
    assert client.open.call_args.kwargs["timeout"] == 30


def test_env_timeout(monkeypatch):
    monkeypatch.setenv("AUTOENG_TIMEOUT", "300")

    settings = load_settings()

    assert settings.timeout == 300
    assert type(settings.timeout) is int
