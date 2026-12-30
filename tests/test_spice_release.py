import math
from unittest.mock import patch

import pytest

from evals.spice_release import CASES, check_report, evaluate, metrics


@pytest.fixture
def report(tmp_path):
    fc = 1 / (2 * math.pi * 1e-3)
    path = tmp_path / "report.md"
    path.write_text("1/(2πRC) = 159.155 Hz，ngspice 159.155 Hz，Python 插值 159.155 Hz。"
                    "0.1% 数值容差通过", encoding="utf8")
    path.with_name("bode.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    path.with_name("sweep.csv").write_text(f"frequency_hz,h_real,h_imag\n1,1,0\n{fc},0.5,-0.5\n300,0.2,0")
    return path


@pytest.mark.parametrize("before,after", [
    ("ngspice", "Python 插值"), ("159.155 Hz", "159.155 kHz"),
    ("Python 插值 159.155", "Python 插值 160"), ("通过", "超差"),
])
def test_check_report(report, before, after):
    assert check_report(report, (1000, 1e-6))
    report.write_text(report.read_text(encoding="utf8").replace(before, after), encoding="utf8")
    assert not check_report(report, (1000, 1e-6))


def test_crossing_required(report):
    report.with_name("sweep.csv").write_text("f,r,i\n1,1,0\n100,0.9,0")
    assert not check_report(report, (1000, 1e-6))


def test_recovery_requires_feedback(report):
    def fake_agent(*args, **kwargs):
        from autoeng_agent.core.loop import chat
        chat([{"role": "user"}])
        chat([{"role": "user"}])
        return f"报告文件 {report}"

    reply = {"tool_calls": [{"function": {"name": "simulate_rc_lowpass",
              "arguments": '{"resistance_ohm":1000,"capacitance_farad":1e-6}'}}]}
    with patch("evals.spice_release.run_agent", fake_agent), patch("evals.spice_release.chat", return_value=reply):
        row = evaluate(CASES[-2], None, report.parent)
    assert metrics([row]) == dict(calls=[True], multi=[], recovery=[False], engineering=[True])
