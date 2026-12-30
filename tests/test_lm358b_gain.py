import json
import os
from unittest.mock import patch

import numpy as np
import pytest

from autoeng_agent.bode import BodeSweep
from autoeng_agent.spice import MeasurementError
from autoeng_agent.amplifier import check_bias, plot_amplifier
from examples.spice.lm358b_gain import ARCHIVE, TABLE, gbw_row, measure


def test_relative_cutoff_and_unwrap(tmp_path):
    # 增益为 10 时，截止点的绝对增益约为 7.07，不能沿用 RC 的绝对阈值。
    h = np.array([10, 10 / np.sqrt(2), 1, 0.1]) * np.exp(1j * np.deg2rad([0, -45, -175, 165]))
    sweep = BodeSweep(np.array([1, 100, 200, 300]), h, 120, 100, 10)
    assert sweep.interpolated_hz == pytest.approx(100)
    sweep.save_csv(tmp_path / "test.csv", unwrap=True)
    saved = np.loadtxt(tmp_path / "test.csv", delimiter=",", skiprows=1)
    np.testing.assert_allclose(saved[:, 5], [0, -45, -175, -195])


@pytest.mark.parametrize("gain", [0, -1, np.inf, np.nan])
def test_bad_reference(gain):
    with pytest.raises(MeasurementError):
        _ = BodeSweep(np.array([1, 2]), np.array([1, 0.5]), 1, 1, gain).interpolated_hz


ROW = dict(part="LM358B", symbol="GBW", temperature="TA = 25°C", unit="MHz",
           document="SLOS068AB", page=6, condition="", typ="1.2")


def test_evidence(tmp_path):
    table = tmp_path / "rows.json"
    table.write_text(json.dumps([ROW, dict(ROW, part="LM358BA")]))
    assert gbw_row(table)["typ"] == "1.2"
    table.write_text(json.dumps([ROW, ROW]))
    with pytest.raises(ValueError):
        gbw_row(table)


DC = "".join(
    f"v(vcc) = 2.5\nv(vee) = -2.5\nv(inp) = {x}\nv(inv) = {x}\n"
    f"v(out) = {x * 10 + 0.0026}\ni(vpos) = -0.0003\ni(vneg) = 0.0003\n"
    for x in (-0.01, 0.01, 0)
)


@pytest.mark.parametrize("stdout,stderr", [
    (DC, "Warning: source stepping failed"),
    (DC.replace("v(inv) = 0.01", "v(inv) = -0.01"), ""),
    (DC.replace("v(out) = 0.0026", "v(out) = 2.5"), ""),
    (DC.replace("v(vcc) = 2.5", "v(vcc) = 0"), ""),
])
def test_bad_bias(stdout, stderr):
    with pytest.raises(MeasurementError):
        check_bias(stdout, stderr)


def test_offline_measurement():
    from subprocess import CompletedProcess

    def simulate(net, **kwargs):
        assert kwargs["pspice"]
        assert "XU1 inp inv vcc vee out" in net.read_text()
        f = np.logspace(0, 7, 1401)
        h = 10 / (1 + 1j * f / 150000)
        np.savetxt(net.with_name("ac.dat"), np.column_stack((f, h.real, h.imag)))
        return CompletedProcess([], 0, DC + "fc = 150000\n", "")

    with patch("examples.spice.lm358b_gain.gbw_row", return_value=ROW), patch(
        "autoeng_agent.amplifier.read_model", return_value=b"mock"
    ), patch("autoeng_agent.amplifier.run_batch", side_effect=simulate):
        result = measure()
    assert result.sweep.theoretical_hz == 120000
    assert result.deviation_percent == pytest.approx(25, abs=0.01)
    assert [ax.get_xscale() for ax in plot_amplifier(result).axes] == ["log", "log"]


NGSPICE = os.getenv("AUTOENG_NGSPICE")


@pytest.mark.skipif(not NGSPICE or not ARCHIVE.is_file() or not TABLE.is_file(),
                    reason="需要 ngspice、TI 模型和 Day 4 表格")
def test_real_gain_and_bandwidth():
    main = measure(executable=NGSPICE)
    dense = measure(dense=True, executable=NGSPICE)
    light = measure(external_load=False, executable=NGSPICE)
    assert main.dc_gain == pytest.approx(10, rel=0.001)
    assert main.outputs[-1] == pytest.approx(0.002604, abs=5e-6)
    assert main.sweep.theoretical_hz == 120000
    assert main.sweep.interpolated_hz == pytest.approx(142248, rel=0.001)
    assert dense.sweep.interpolated_hz == pytest.approx(main.sweep.interpolated_hz, rel=1e-4)
    assert light.sweep.interpolated_hz == pytest.approx(151920, rel=0.001)
