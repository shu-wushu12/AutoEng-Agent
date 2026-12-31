from unittest.mock import patch

import pytest

from examples.mcp.protocol_demo import exchange, main


def test_discovery():
    reply = exchange(1, "tools/list", {})
    tool, = reply["result"]["tools"]
    assert reply["id"] == 1 and tool["name"] == "current_amps"
    assert tool["inputSchema"]["properties"]["resistance_ohm"]["exclusiveMinimum"] == 0


def test_demo(capsys):
    main()
    output = capsys.readouterr().out
    assert "电流 5.4545 mA" in output
    assert "工具错误 电阻必须大于零" in output


def test_protocol_error_is_distinct():
    reply = exchange(8, "tools/call", {"name": "calculate_power", "arguments": {}})
    assert reply["error"]["code"] == -32602 and "result" not in reply


def test_mismatched_reply():
    with patch("examples.mcp.protocol_demo.server_reply", return_value={"id": 99}):
        with pytest.raises(ValueError, match="ID"):
            exchange(1, "tools/list", {})
