import os
from unittest.mock import patch

import numpy as np
import pytest

from autoeng_agent.bode import BodeSweep, interpolate_cutoff, plot_bode, read_ac, sweep_rc
from autoeng_agent.rc import build_rc_netlist
from autoeng_agent.spice import MeasurementError, SimulationResult


def test_export_is_optional():
    assert "wrdata" not in build_rc_netlist(1000, 1e-6)
    assert "wrdata ac.dat h" in build_rc_netlist(1000, 1e-6, export_ac=True)


@pytest.mark.parametrize("gain,expected", [
    ([0.8, 0.6], 10 + 10 * (0.8 - 2**-0.5) / 0.2),
    ([1 / np.sqrt(2), 0.5], 10),
    ([1, 1 / np.sqrt(2)], 20),
    ([0.9, 0.5, 0.9, 0.5], 10 + 10 * (0.9 - 2**-0.5) / 0.4),
])
def test_first_falling_crossing(gain, expected):
    f = np.arange(1, len(gain) + 1) * 10
    assert interpolate_cutoff(f, gain) == pytest.approx(expected)


@pytest.mark.parametrize("f,g", [
    ([1], [1]), ([1, 2], [1]), ([0, 2], [1, 0.5]), ([2, 1], [1, 0.5]),
    ([1, 1], [1, 0.5]), ([1, np.inf], [1, 0.5]), ([1, 2], [np.nan, 0.5]),
    ([1, 2], [1, -1]), ([1, 2], [1, 0.9]), ([1, 2], [0.5, 1]),
])
def test_invalid_sweep(f, g):
    with pytest.raises(MeasurementError):
        interpolate_cutoff(f, g)


@pytest.mark.parametrize("text", [
    "1 2\n2 3", "1 1 0\n2 0 0", "1 1 0\n1 2 0", "1 1 0\n2 nan 0", "bad data",
])
def test_invalid_file(tmp_path, text):
    path = tmp_path / "ac.dat"
    path.write_text(text, encoding="ascii")
    with pytest.raises(MeasurementError):
        read_ac(path)


def test_complex_response_csv_and_plot(tmp_path):
    path = tmp_path / "ac.dat"
    path.write_text("1 1 0\n10 0.5 -0.5\n100 0 -0.1\n", encoding="ascii")
    f, h = read_ac(path)
    sweep = BodeSweep(f, h, 10, 10)
    np.testing.assert_allclose(sweep.phase_deg, [0, -45, -90])
    np.testing.assert_allclose(sweep.gain_db, [0, -3.01029996, -20])
    assert sweep.interpolated_hz == pytest.approx(10)
    sweep.save_csv(tmp_path / "rc.csv")
    data = np.loadtxt(tmp_path / "rc.csv", skiprows=1, delimiter=",")
    assert data.shape == (3, 6)
    np.testing.assert_allclose(data[:, 1] + 1j * data[:, 2], h)
    figure = plot_bode(sweep)
    assert [ax.get_xscale() for ax in figure.axes] == ["log", "log"]
    figure.savefig(tmp_path / "test.png")
    assert (tmp_path / "test.png").stat().st_size > 0


@pytest.mark.parametrize("rows", [2, 3])
def test_read_before_cleanup(rows):
    def simulate(path, **kwargs):
        path.with_name("ac.dat").write_text("100 0.8 0\n200 0.6 0\n", encoding="ascii")
        return SimulationResult(150, f"No. of Data Rows : {rows}", "")

    with patch("autoeng_agent.bode.run_ngspice", side_effect=simulate) as run:
        if rows == 2:
            sweep = sweep_rc(1000, 1e-6)
            assert sweep.interpolated_hz == pytest.approx(146.446609)
            assert sweep.ngspice_hz == 150
        else:
            with pytest.raises(MeasurementError, match="行数"):
                sweep_rc(1000, 1e-6)
    assert not run.call_args.args[0].parent.exists()


NGSPICE = os.getenv("AUTOENG_NGSPICE")


@pytest.mark.skipif(not NGSPICE, reason="设置 AUTOENG_NGSPICE 后实测")
@pytest.mark.parametrize("r,c", [(1000, 1e-6), (1600, 100e-9)])
def test_real_frequency_response(r, c):
    sweep = sweep_rc(r, c, executable=NGSPICE)
    assert len(sweep.frequency_hz) == 601
    ideal = 1 / (1 + 2j * np.pi * sweep.frequency_hz * r * c)
    np.testing.assert_allclose(sweep.transfer, ideal, rtol=1e-6)
    assert sweep.interpolated_hz == pytest.approx(sweep.theoretical_hz, rel=1e-4)
    assert sweep.interpolated_hz == pytest.approx(sweep.ngspice_hz, rel=1e-5)
