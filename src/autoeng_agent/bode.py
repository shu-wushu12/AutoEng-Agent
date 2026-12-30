"""交流扫频数据、截止频率插值与一阶空载 RC 波特图。"""

import math
import re
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from .rc import build_rc_netlist, rc_cutoff_hz
from .spice import MeasurementError, run_ngspice

TARGET = 1 / math.sqrt(2)


def interpolate_cutoff(frequency_hz, gain) -> float:
    """在原始 Hz 和线性幅值上寻找首次下降到 1/√2 的交点。"""
    f = np.asarray(frequency_hz, dtype=float)
    g = np.asarray(gain, dtype=float)
    if f.ndim != 1 or g.shape != f.shape or f.size < 2:
        raise MeasurementError("频率与增益必须是一维等长数组，至少两个点")
    if not np.isfinite(f).all() or np.any(f <= 0) or np.any(np.diff(f) <= 0):
        raise MeasurementError("频率必须有限、为正且严格递增")
    if not np.isfinite(g).all() or np.any(g < 0):
        raise MeasurementError("幅值必须有限且非负")
    crossings = np.flatnonzero((g[:-1] >= TARGET) & (g[1:] <= TARGET) & (g[:-1] > g[1:]))
    if not crossings.size:
        raise MeasurementError("没有扫到半功率下降交点")
    i = crossings[0]
    fraction = (TARGET - g[i]) / (g[i + 1] - g[i])
    return float(f[i] + fraction * (f[i + 1] - f[i]))


@dataclass(frozen=True)
class BodeSweep:
    frequency_hz: np.ndarray
    transfer: np.ndarray
    theoretical_hz: float
    ngspice_hz: float
    passband_gain: float = 1.0

    @property
    def gain_db(self) -> np.ndarray:
        return 20 * np.log10(np.abs(self.transfer))

    @property
    def phase_deg(self) -> np.ndarray:
        return np.angle(self.transfer, deg=True)

    @property
    def unwrapped_phase_deg(self) -> np.ndarray:
        return np.rad2deg(np.unwrap(np.angle(self.transfer)))

    @property
    def interpolated_hz(self) -> float:
        if not math.isfinite(self.passband_gain) or self.passband_gain <= 0:
            raise MeasurementError("通带参考增益必须是有限正数")
        return interpolate_cutoff(self.frequency_hz, np.abs(self.transfer) / self.passband_gain)

    def save_csv(self, path: Path, *, unwrap: bool = False) -> None:
        phase = self.unwrapped_phase_deg if unwrap else self.phase_deg
        data = np.column_stack((self.frequency_hz, self.transfer.real, self.transfer.imag,
                                np.abs(self.transfer), self.gain_db, phase))
        np.savetxt(path, data, delimiter=",", comments="",
                   header="frequency_hz,h_real,h_imag,gain,gain_db,phase_deg")


def read_ac(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """读取 wrdata 导出的频率、实部、虚部三列数据。"""
    try:
        data = np.loadtxt(path, ndmin=2, comments=None)
    except (ValueError, OSError) as exc:
        raise MeasurementError(f"无法读取 AC 数据文件 {path.name}") from exc
    if data.shape[1] != 3 or data.shape[0] < 2 or not np.isfinite(data).all():
        raise MeasurementError("AC 文件应包含至少两行、三列有限数值")
    f, real, imag = data.T
    h = real + 1j * imag
    if np.any(f <= 0) or np.any(np.diff(f) <= 0) or np.any(np.abs(h) == 0):
        raise MeasurementError("需要递增的正频率和非零交流响应")
    return f, h


def sweep_rc(
    resistance_ohm: float, capacitance_farad: float, *,
    start_hz: float = 0.1, stop_hz: float = 100_000, points_per_decade: int = 100,
    executable: str | Path | None = None, timeout: float = 15,
) -> BodeSweep:
    theory = rc_cutoff_hz(resistance_ohm, capacitance_farad)
    netlist = build_rc_netlist(
        resistance_ohm, capacitance_farad, start_hz=start_hz, stop_hz=stop_hz,
        points_per_decade=points_per_decade, export_ac=True,
    )
    with TemporaryDirectory(prefix="autoeng-ac-") as folder:
        path = Path(folder) / "lowpass.cir"
        path.write_text(netlist, encoding="ascii")
        result = run_ngspice(path, executable=executable, timeout=timeout)
        f, h = read_ac(path.with_name("ac.dat"))
    rows = re.search(r"No\. of Data Rows\s*:\s*(\d+)", result.stdout)
    if rows and int(rows[1]) != f.size:
        raise MeasurementError("AC 数据行数与 ngspice 报告不一致")
    if not f[0] <= result.cutoff_frequency_hz <= f[-1]:
        raise MeasurementError("ngspice 测量值超出导出频率范围")
    return BodeSweep(f, h, theory, result.cutoff_frequency_hz)


def plot_bode(sweep: BodeSweep):
    """返回 Figure，便于无图形桌面的环境保存 PNG。"""
    from matplotlib.figure import Figure

    f = sweep.frequency_hz
    fc = sweep.interpolated_hz
    ideal = 1 / (1 + 1j * f / sweep.theoretical_hz)
    fig = Figure(figsize=(10, 7), layout="constrained", facecolor="#f8fafc")
    top, bottom = fig.subplots(2, 1, sharex=True)
    fig.suptitle("RC low-pass   /   Bode response", fontsize=17, weight="bold", color="#17324a")
    for ax, actual, reference, label, level in [
        (top, sweep.gain_db, 20 * np.log10(np.abs(ideal)), "Gain (dB)", 20 * math.log10(TARGET)),
        (bottom, sweep.phase_deg, np.angle(ideal, deg=True), "Phase (deg)", -45),
    ]:
        ax.semilogx(f, reference, color="#173d62", linewidth=2, label="Theory")
        ax.semilogx(f, actual, "o", markevery=max(1, len(f) // 48), markersize=4,
                    markerfacecolor="white", markeredgecolor="#008579", label="ngspice samples")
        ax.axvline(fc, color="#bf541d", linestyle="--", linewidth=1.2)
        ax.axhline(level, color="#bf541d", linestyle=":", linewidth=1)
        ax.set_ylabel(label)
        ax.grid(True, which="major", color="#dbe3ec")
        ax.grid(True, which="minor", axis="x", color="#eff2f5")
        ax.spines[["top", "right"]].set_visible(False)
        ax.set_xlim(f[0], f[-1])
    top.legend(loc="lower left", frameon=False)
    top.annotate(f"{fc:.3f} Hz\n-3.0103 dB", (fc, 20 * math.log10(TARGET)),
                 xytext=(-12, -12), textcoords="offset points", ha="right", va="top", color="#a44113")
    bottom.set_yticks([-90, -75, -60, -45, -30, -15, 0])
    bottom.set_xlabel("Frequency (Hz)")
    return fig
