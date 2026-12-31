"""TI LM358B 同相增益 10 的固定电路及扫频分析。"""

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from matplotlib.figure import Figure

from autoeng_agent.bode import BodeSweep, read_ac
from autoeng_agent.spice import MeasurementError, parse_cutoff, run_batch
from autoeng_agent.ti_model import MEMBER, read_model

GAIN = 1 + 9000 / 1000


@dataclass(frozen=True)
class Amplifier:
    sweep: BodeSweep
    inputs: np.ndarray
    outputs: np.ndarray
    inverting: np.ndarray

    @property
    def dc_gain(self):
        return (self.outputs[1] - self.outputs[0]) / (self.inputs[1] - self.inputs[0])

    @property
    def deviation_percent(self):
        return 100 * (self.sweep.interpolated_hz / self.sweep.theoretical_hz - 1)


def check_bias(stdout: str, stderr: str) -> dict:
    if re.search(r"(?im)^\s*(?:error|warning|fatal)\b|stepping failed", stderr + "\n" + stdout):
        raise MeasurementError(f"请先检查模型收敛及仿真诊断\n{stderr}\n{stdout}")
    dc = {}
    for key in ("v(vcc)", "v(vee)", "v(inp)", "v(inv)", "v(out)", "i(vpos)", "i(vneg)"):
        tokens = re.findall(rf"(?im)^{re.escape(key)}[ \t]*=[ \t]*(\S+)[ \t]*\r?$", stdout)
        try:
            values = np.asarray(tokens, dtype=float)
        except ValueError as exc:
            raise MeasurementError(f"无法读取 {key}") from exc
        if len(values) != 3 or not np.isfinite(values).all():
            raise MeasurementError(f"需要三个有效工作点 {key}")
        dc[key] = values
    for key, target in (("v(vcc)", 2.5), ("v(vee)", -2.5), ("v(inp)", [-0.01, 0.01, 0])):
        if not np.allclose(dc[key], target, rtol=0, atol=1e-8):
            raise MeasurementError(f"供电或偏置错误 {key}")
    if np.any(np.abs(dc["v(inv)"] - dc["v(inp)"]) > 0.003):
        raise MeasurementError("输入差分电压异常")
    if np.any(np.abs(dc["v(out)"] - GAIN * dc["v(inp)"]) > 0.031):
        raise MeasurementError("疑似反馈连接或输出偏置错误")
    if np.any(dc["i(vpos)"] >= 0) or np.any(dc["i(vneg)"] <= 0):
        raise MeasurementError("供电支路方向异常")
    return dc


def gbw_row(path: Path) -> dict:
    rows = json.loads(path.read_text(encoding="utf-8"))
    matches = [r for r in rows if r["part"] == "LM358B" and r["symbol"] == "GBW"
               and r["temperature"] == "TA = 25°C" and r["unit"] == "MHz"
               and r["document"] == "SLOS068AB" and r["page"] == 6 and not r["condition"]]
    if len(matches) != 1:
        raise ValueError("不能唯一核实 SLOS068AB 第 6 页 LM358B 25°C 的典型 GBW")
    return matches[0]


def measure_gain10(
    archive: Path, estimate: float, *, external_load=True, dense=False, executable=None, timeout=15,
) -> Amplifier:
    text = Path(__file__).with_name("lm358b_gain.cir").read_text(encoding="ascii")
    if not external_load:
        text = text.replace("RL out 0 10k\n", "")
    if dense:
        text = text.replace("ac dec 200 ", "ac dec 1000 ")
    with TemporaryDirectory(prefix="autoeng-gain-") as folder:
        net = Path(folder) / "gain.cir"
        net.write_text(text, encoding="ascii")
        net.with_name(Path(MEMBER).name).write_bytes(read_model(archive))
        proc = run_batch(net, executable=executable, pspice=True, timeout=timeout)
        dc = check_bias(proc.stdout, proc.stderr)
        f, h = read_ac(net.with_name("ac.dat"))
    if len(f) != (7001 if dense else 1401) or not np.allclose(f[[0, -1]], [1, 1e7]):
        raise MeasurementError("扫频范围或数据行数不符")
    gain = np.abs(h)
    if not np.allclose(gain[f <= 100], gain[0], rtol=0.001):
        raise MeasurementError("1 至 100 Hz 增益不平坦，不能用首点作为通带参考")
    sweep = BodeSweep(f, h, estimate, parse_cutoff(proc.stdout), float(gain[0]))
    result = Amplifier(sweep, dc["v(inp)"], dc["v(out)"], dc["v(inv)"])
    if not (math.isclose(result.dc_gain, GAIN, rel_tol=0.01)
            and math.isclose(gain[0], result.dc_gain, rel_tol=0.001)):
        raise MeasurementError("直流增益或通带增益异常")
    if not math.isclose(sweep.interpolated_hz, sweep.ngspice_hz, rel_tol=1e-4):
        raise MeasurementError("Python 与 ngspice 交点不一致")
    return result


def plot_amplifier(result: Amplifier) -> Figure:
    s = result.sweep
    f = s.frequency_hz
    fc = s.interpolated_hz
    reference = GAIN / (1 + 1j * f / s.theoretical_hz)
    threshold = 20 * np.log10(s.passband_gain / np.sqrt(2))
    angle = np.interp(fc, f, s.unwrapped_phase_deg)
    fig = Figure(figsize=(10, 7), layout="constrained", facecolor="#f8fafc")
    top, bottom = fig.subplots(2, 1, sharex=True)
    fig.suptitle("LM358B    /    Non-inverting amplifier    ·    Gain 10", weight="bold",
                 color="#183653", fontsize=16)
    top.set_title("±2.5 V     |     25 °C     |     Rf 9 kΩ     |     Rg 1 kΩ     |     RL 10 kΩ",
                  fontsize=10, color="#48627a")
    for ax, y, model, label, point in [
        (top, s.gain_db, 20 * np.log10(abs(reference)), "Gain (dB)", threshold),
        (bottom, s.unwrapped_phase_deg, np.angle(reference, deg=True), "Phase (deg)", angle),
    ]:
        ax.semilogx(f, model, "--", color="#637996", label="Single-pole estimate")
        ax.semilogx(f, y, color="#007a76", linewidth=2.2, label="TI macro-model")
        ax.axvline(s.theoretical_hz, color="#637996", linestyle=":", linewidth=1.3)
        ax.axvline(fc, color="#c74e15", linestyle="--", linewidth=1.2)
        ax.plot(fc, point, "o", color="#c74e15")
        ax.set_ylabel(label)
        ax.set_xlim(1, f[-1])
        ax.grid(color="#dce4ed")
        ax.spines[["top", "right"]].set_visible(False)
    top.axhline(threshold, color="#c74e15", linestyle=":", linewidth=1)
    top.legend(loc="lower left", frameon=False)
    top.annotate(f"Estimate   {s.theoretical_hz/1e3:g} kHz\nSweep   {fc/1e3:.3f} kHz"
                 f"   /   {threshold:.3f} dB", (fc, threshold), xytext=(-22, -24),
                 textcoords="offset points", ha="right", va="top", color="#943509")
    bottom.annotate(f"{angle:.2f}° at cutoff", (fc, angle), xytext=(-20, -12),
                    textcoords="offset points", ha="right", color="#943509")
    bottom.set_xlabel("Frequency (Hz)")
    return fig
