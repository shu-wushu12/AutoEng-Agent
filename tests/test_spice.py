import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from autoeng_agent.spice import (
    MeasurementError,
    SimulationError,
    parse_cutoff,
    run_batch,
    run_ngspice,
)


@pytest.fixture
def circuit(tmp_path):
    path = tmp_path / "rc sweep.cir"
    path.write_text("Test\n.end\n", encoding="ascii")
    return path


@pytest.fixture
def which():
    with patch("autoeng_agent.spice.shutil.which", return_value="my simulator") as lookup:
        yield lookup


@pytest.fixture
def runner(which):
    with patch("autoeng_agent.spice.subprocess.run") as mock_run:
        yield mock_run


def test_run_sweep(circuit, runner, which, monkeypatch):
    monkeypatch.setenv("AUTOENG_NGSPICE", "my simulator")
    output = "target = 0.707\r\nfc   =  1.59158e+02\r\n"
    runner.return_value = subprocess.CompletedProcess([], 0, output, "Warning: example")
    result = run_ngspice(circuit, timeout=3)
    which.assert_called_once_with("my simulator")
    assert result.cutoff_frequency_hz == pytest.approx(159.158)
    assert result.stdout == output
    assert "Warning" in result.stderr
    args, kwargs = runner.call_args
    assert args[0] == [str(Path("my simulator").resolve()), "-n", "-b", str(circuit.resolve())]
    assert kwargs["cwd"] == circuit.resolve().parent
    assert kwargs["timeout"] == 3
    assert kwargs["capture_output"] and kwargs["text"]
    assert not kwargs.get("shell")


def test_divider_needs_no_fc(circuit, runner):
    runner.return_value = subprocess.CompletedProcess([], 0, "v(out) = 2.5", "")
    assert "2.5" in run_batch(circuit).stdout
    with pytest.raises(MeasurementError, match="0 条"):
        run_ngspice(circuit)


@pytest.mark.parametrize(
    "output",
    ["", "other_fc = 2", "fc=1\nfc=2", "fc=159Hz", "fc=NaN",
     "fc=1e999", "fc=0", "fc=-1", "fc=\n2"],
)
def test_invalid_measurement(output):
    with pytest.raises(MeasurementError):
        parse_cutoff(output)


@pytest.mark.parametrize("stdout", ["", "fc = 159.158"])
def test_failed_measurement_with_zero_exit_code(circuit, runner, stdout):
    error = "Error: measure fc when(WHEN) : out of interval"
    runner.return_value = subprocess.CompletedProcess([], 0, stdout, error)
    with pytest.raises(MeasurementError, match="out of interval"):
        run_ngspice(circuit)


def test_nonzero_exit_has_priority(circuit, runner):
    runner.return_value = subprocess.CompletedProcess([], 1, "fc = 159", "bad netlist")
    with pytest.raises(SimulationError, match="bad netlist"):
        run_ngspice(circuit)


def test_missing_netlist(tmp_path, runner):
    with pytest.raises(SimulationError, match="网表"):
        run_ngspice(tmp_path / "missing.cir")
    runner.assert_not_called()


def test_missing_executable(circuit, runner, which, monkeypatch):
    monkeypatch.setenv("AUTOENG_NGSPICE", "env-program")
    which.return_value = None
    with pytest.raises(SimulationError, match="missing-program"):
        run_ngspice(circuit, executable="missing-program")
    which.assert_called_once_with("missing-program")
    runner.assert_not_called()


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf")])
def test_timeout_limit(circuit, runner, timeout):
    with pytest.raises(ValueError):
        run_ngspice(circuit, timeout=timeout)
    runner.assert_not_called()


def test_timeout(circuit, runner):
    runner.side_effect = subprocess.TimeoutExpired("ngspice", 1)
    with pytest.raises(SimulationError, match="超时"):
        run_ngspice(circuit, timeout=1)


def test_start_failure(circuit, runner):
    runner.side_effect = PermissionError("denied")
    with pytest.raises(SimulationError, match="denied"):
        run_ngspice(circuit)
