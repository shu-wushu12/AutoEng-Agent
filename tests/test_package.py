"""验证新的包入口，不需要 Ollama。"""

import subprocess
import sys
from unittest.mock import patch

from autoeng_agent import Settings, run_agent
from autoeng_agent.__main__ import main


def test_public_api():
    with patch("autoeng_agent.core.loop.chat", return_value={"content": "请提供电压。"}):
        assert run_agent("已知电阻，求电流") == "请提供电压。"


def test_cli_reads_question(capsys):
    with patch("builtins.input", return_value="  求功率  "):
        with patch("autoeng_agent.__main__.run_agent", return_value="24 W") as run:
            main()
    run.assert_called_once_with("求功率", settings=Settings())
    assert "24 W" in capsys.readouterr().out


def test_package_runs_outside_repository(tmp_path):
    # -I 忽略当前目录和 PYTHONPATH，检查虚拟环境中的安装是否生效。
    result = subprocess.run(
        [sys.executable, "-I", "-m", "autoeng_agent"],
        cwd=tmp_path, input=b"\n", capture_output=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    assert "工程问题" in result.stdout.decode("utf-8")
