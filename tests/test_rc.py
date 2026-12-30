import os
from unittest.mock import patch

import pytest

from autoeng_agent.rc import verify_rc_lowpass
from autoeng_agent.spice import MeasurementError, SimulationError, SimulationResult


@pytest.mark.parametrize(
    "r,c,expected,measured",
    [
        (1000, 1e-6, 159.154943, 159.158),
        (2000, 1e-6, 79.577472, 79.5782),
        (1000, 2e-6, 79.577472, 79.5782),
        (1000, 100e-9, 1591.549431, 1591.58),
        (1600, 100e-9, 994.718394, 994.741),
        (10000, 100e-9, 159.154943, 159.158),
    ],
)
def test_rc_cases(r, c, expected, measured):
    def simulate(path, *, executable, timeout):
        text = path.read_text(encoding="ascii")
        assert f".param r_lp={float(r)} c_lp={float(c)}" in text
        assert "R1 in out {r_lp}" in text and "C1 out 0 {c_lp}" in text
        assert ".ac dec 200 1.0 10000.0" in text
        assert "meas ac fc when gain=$&target fall=1" in text
        assert str(expected) not in text
        assert executable == "test-spice" and timeout == 3
        return SimulationResult(measured, "", "")

    with patch("autoeng_agent.rc.run_ngspice", side_effect=simulate) as run:
        result = verify_rc_lowpass(
            r, c, start_hz=1, stop_hz=10000, points_per_decade=200,
            executable="test-spice", timeout=3,
        )
    assert not run.call_args.args[0].parent.exists()
    assert result.theoretical_fc_hz == pytest.approx(expected)
    assert result.simulated_fc_hz == measured
    assert result.verified


@pytest.mark.parametrize("measured", [99, 101])
def test_error_percent_and_inclusive_limit(measured):
    with patch("autoeng_agent.rc.run_ngspice", return_value=SimulationResult(measured, "", "")):
        result = verify_rc_lowpass(1, 0.0015915494309189536, tolerance_percent=1)
        assert result.theoretical_fc_hz == pytest.approx(100)
        assert result.relative_error_percent == pytest.approx(1)
        assert result.verified
        assert not verify_rc_lowpass(1, 0.0015915494309189536, tolerance_percent=0.99).verified


@pytest.mark.parametrize("error", [SimulationError, MeasurementError])
def test_cleanup_on_error(error):
    with patch("autoeng_agent.rc.run_ngspice", side_effect=error("failed")) as run:
        with pytest.raises(error, match="failed"):
            verify_rc_lowpass(1000, 1e-6)
    assert not run.call_args.args[0].parent.exists()


@pytest.mark.parametrize("r,c", [
    (0, 1), (-1, 1), (1, 0), (1, -1), (True, 1), ("1k\n.end", 1),
    (float("nan"), 1), (1, float("inf")), (1e300, 1e300), (1e-300, 1e-300),
])
def test_invalid_components(r, c):
    with patch("autoeng_agent.rc.run_ngspice") as run:
        with pytest.raises(ValueError):
            verify_rc_lowpass(r, c)
        run.assert_not_called()


@pytest.mark.parametrize("options", [
    {"start_hz": 0}, {"stop_hz": 0.1}, {"start_hz": 1e6}, {"stop_hz": float("inf")},
    {"points_per_decade": 0}, {"points_per_decade": True}, {"points_per_decade": 1.5},
    {"points_per_decade": 1001}, {"tolerance_percent": -1}, {"tolerance_percent": float("nan")},
])
def test_invalid_options(options):
    with patch("autoeng_agent.rc.run_ngspice") as run:
        with pytest.raises(ValueError):
            verify_rc_lowpass(1000, 1e-6, **options)
        run.assert_not_called()


def test_outside_sweep():
    with patch("autoeng_agent.rc.run_ngspice", return_value=SimulationResult(159, "", "")):
        with pytest.raises(MeasurementError, match="范围外"):
            verify_rc_lowpass(1000, 1e-6, stop_hz=10)


# clean_settings 在每个测试前清空 AUTOENG_*，仅实机用例显式传入收集时的路径。
NGSPICE = os.getenv("AUTOENG_NGSPICE")


@pytest.mark.skipif(not NGSPICE, reason="设置 AUTOENG_NGSPICE 后实测")
@pytest.mark.parametrize("r,c,expected", [(1000, 1e-6, 159.155), (1600, 100e-9, 994.718)])
def test_real_ngspice(r, c, expected):
    result = verify_rc_lowpass(r, c, executable=NGSPICE)
    assert result.simulated_fc_hz == pytest.approx(expected, rel=0.001)
    assert result.verified


@pytest.mark.skipif(not NGSPICE, reason="设置 AUTOENG_NGSPICE 后实测")
def test_real_missing_crossing():
    with pytest.raises(MeasurementError):
        verify_rc_lowpass(1000, 1e-6, start_hz=1, stop_hz=10, executable=NGSPICE)
