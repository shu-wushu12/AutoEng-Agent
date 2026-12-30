import json
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
import pytest

from autoeng_agent import run_agent
from autoeng_agent.amplifier import Amplifier
from autoeng_agent.bode import BodeSweep
from autoeng_agent.exceptions import RetryLimitExceededError
from autoeng_agent.spice import MeasurementError, SimulationError, run_batch
from autoeng_agent.tools.simulation import AMP, RC, parse_experiment

LM_Q = "请仿真验证 LM358B 同相放大器增益为 10 的闭环带宽，生成工程报告。"
RC_Q = "仿真 RC 低通，R=1kΩ，C=1uF"


def call(name, **kwargs):
    return {"role": "assistant", "tool_calls": [{
        "id": name, "type": "function",
        "function": {"name": name, "arguments": json.dumps(kwargs)},
    }]}


LOOKUP = call("lookup_datasheet", part="LM358B", symbol="GBW", limit="typ")
CALC = call("estimate_bandwidth")
SIM = call(AMP)
RC_CALL = call(RC, resistance_ohm=1000, capacitance_farad=1e-6)


@pytest.fixture
def index(tmp_path):
    (tmp_path / "day56").mkdir()
    (tmp_path / "day56/slom472.zip").touch()
    row = dict(part="LM358B", symbol="GBW", parameter="增益带宽积", unit="MHz",
               typ="1.2", temperature="TA = 25°C", condition="", source="local",
               page=6, section="5.5", row=31, bbox=[], document="SLOS068AB",
               sha256="a"*64, defaults="25°C", notes="")
    chunk = {"text": "GBW", "metadata": row}
    index = Mock(cards=[dict(part="LM358B", source="local", chunks=[chunk])])
    index.search.return_value = [dict(chunk, part="LM358B", source="local")]
    return index


def sweep(gain, theory, fc):
    f = np.array([1., fc, 10*fc])
    return BodeSweep(f, gain/(1+1j*f/fc), theory, fc, gain)


@pytest.fixture
def amp():
    result = Amplifier(sweep(10, 120000, 142248), np.array([-.01, .01, 0]),
                       np.array([-.0974, .1026, .0026]), np.zeros(3))
    with patch("autoeng_agent.amplifier.measure_gain10", return_value=result) as simulate:
        yield simulate


def test_three_round_report(tmp_path, index, amp):
    with patch("autoeng_agent.core.loop.chat", side_effect=[LOOKUP, CALC, SIM]) as chat:
        answer = run_agent(LM_Q, cache=tmp_path, datasheet_index=index, max_rounds=3)
    names = {s["function"]["name"] for s in chat.call_args.kwargs["tools"]}
    assert names == {"lookup_datasheet", "estimate_bandwidth", AMP}
    receipt = chat.call_args.args[0][-1]
    assert receipt["tool_call_id"] == "estimate_bandwidth"
    assert json.loads(receipt["content"])["bandwidth"]["bandwidth_hz"] == 120000
    amp.assert_called_once_with(tmp_path / "day56/slom472.zip", 120000)
    assert all(s in answer for s in ("SLOS068AB", "120 kHz", "142.248", "+18.54%"))
    report, = tmp_path.glob("reports/*/report.md")
    assert "142.248" in report.read_text(encoding="utf-8")
    assert report.with_name("bode.png").is_file() and report.with_name("sweep.csv").is_file()


@pytest.mark.parametrize("bad", [
    SIM, CALC, call(AMP, executable="untrusted"), call(AMP, netlist="arbitrary.cir"),
    call("lookup_datasheet", part="LM358", symbol="GBW", limit="typ"),
    {"role": "assistant", "tool_calls": LOOKUP["tool_calls"] + CALC["tool_calls"]},
])
def test_recover_bad_first_step(bad, tmp_path, index, amp):
    with patch("autoeng_agent.core.loop.chat", side_effect=[bad, LOOKUP, CALC, SIM]) as chat:
        run_agent(LM_Q, cache=tmp_path, datasheet_index=index)
    assert "error" in json.loads(chat.call_args_list[1].args[0][-1]["content"])
    index.search.assert_called_once()
    amp.assert_called_once()


def test_no_evidence(tmp_path, index, amp):
    index.search.return_value = []
    with patch("autoeng_agent.core.loop.chat", return_value=LOOKUP):
        assert "资料不足" in run_agent(LM_Q, cache=tmp_path, datasheet_index=index)
    amp.assert_not_called()


def test_missing_archive_and_premature_answer(tmp_path, index, amp):
    (tmp_path / "day56/slom472.zip").unlink()
    with patch("autoeng_agent.core.loop.chat", side_effect=[LOOKUP, CALC, {"content": "999 kHz"}, SIM]):
        answer = run_agent(LM_Q, cache=tmp_path, datasheet_index=index)
    assert "999" not in answer and "未执行仿真" in answer and "120 kHz" in answer
    amp.assert_not_called()


@pytest.mark.parametrize("error", [MeasurementError("bad op"), SimulationError("仿真超时")])
def test_failed_simulation_no_fabrication(error, tmp_path, index, amp):
    amp.side_effect = error
    with patch("autoeng_agent.core.loop.chat", side_effect=[LOOKUP, CALC, SIM]):
        answer = run_agent(LM_Q, cache=tmp_path, datasheet_index=index)
    assert "未取得完整仿真报告" in answer and "142" not in answer
    assert not (tmp_path / "reports").exists()


@pytest.mark.parametrize("question", [
    LM_Q.replace("10", "20"), LM_Q.replace("同相", "反相"), LM_Q + "5V单电源",
    LM_Q.replace("10", "1，0"), RC_Q.replace("1k", "1 和 2k"), RC_Q.replace("1u", "1 2u"),
    RC_Q + "带负载", "仿真 RC 低通，R=-1kΩ，C=1uF", "仿真 RC 低通，R=2kΩ",
])
def test_unsupported_question(question):
    with patch("autoeng_agent.core.loop.chat") as chat:
        assert run_agent(question)
        chat.assert_not_called()


def test_rc_repair_and_expand(tmp_path):
    assert parse_experiment("仿真 RC 低通，R=100Ω，C=1nF") == (100, 1e-9)
    fixed = call(RC, resistance_ohm=100, capacitance_farad=1e-9)
    with patch("autoeng_agent.core.loop.chat", side_effect=[RC_CALL, fixed, fixed]) as chat, patch(
        "autoeng_agent.bode.sweep_rc", side_effect=[
            MeasurementError("out of interval"), sweep(1, 1591549, 1591580)]
    ) as simulate:
        answer = run_agent("仿真 RC 低通，R=100Ω，C=1nF", cache=tmp_path)
    feedback = json.loads(chat.call_args.args[0][-1]["content"])
    assert "通过" in answer and "扩大" in feedback["error"]
    assert [c.kwargs["stop_hz"] for c in simulate.call_args_list] == [100000, 1e9]


def test_retries_bounded(tmp_path):
    bad = call(RC, resistance_ohm=True, capacitance_farad=1e-6)
    with patch("autoeng_agent.core.loop.chat", return_value=bad), pytest.raises(RetryLimitExceededError):
        run_agent(RC_Q, cache=tmp_path, max_retries=1)


def test_local_executable_priority(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.prefix", str(tmp_path))
    (tmp_path / "ngspice.txt").write_text("local-spice", encoding="utf8")
    path = tmp_path / "rc.cir"
    path.touch()
    with patch("autoeng_agent.spice.shutil.which", return_value=None) as lookup:
        for env, explicit, expected in [(None, None, "local-spice"), ("env", None, "env"),
                                        ("env", "explicit", "explicit")]:
            if env:
                monkeypatch.setenv("AUTOENG_NGSPICE", env)
            with pytest.raises(SimulationError):
                run_batch(path, executable=explicit)
            lookup.assert_called_with(expected)


def test_packaged_netlist_matches_lesson():
    import autoeng_agent.amplifier as module
    packaged = Path(module.__file__).with_name("lm358b_gain.cir")
    assert packaged.read_text() == Path("examples/spice/lm358b_gain.cir").read_text()
