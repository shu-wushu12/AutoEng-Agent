"""理想电压源、无额外负载的一阶 RC 低通核验。"""

import math
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from .spice import MeasurementError, run_ngspice


@dataclass(frozen=True)
class RCVerification:
    theoretical_fc_hz: float
    simulated_fc_hz: float
    relative_error_percent: float
    tolerance_percent: float

    @property
    def verified(self) -> bool:
        return self.relative_error_percent <= self.tolerance_percent


def _number(value: float, name: str) -> float:
    # 只允许原生数字进入模板，排除 bool、文本和非有限值。
    if type(value) not in (int, float):
        raise ValueError(f"{name} 必须是数字")
    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} 超出浮点范围") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} 必须是有限数")
    return result


def build_rc_netlist(
    resistance_ohm: float,
    capacitance_farad: float,
    *,
    start_hz: float = 0.1,
    stop_hz: float = 100_000,
    points_per_decade: int = 100,
    export_ac: bool = False,
) -> str:
    """生成固定拓扑的网表。只插入验证过的数字，不写入理论截止频率。"""
    r = _number(resistance_ohm, "电阻")
    c = _number(capacitance_farad, "电容")
    start = _number(start_hz, "起始频率")
    stop = _number(stop_hz, "终止频率")
    if r <= 0 or c <= 0:
        raise ValueError("电阻和电容必须为正")
    if not 0 < start < stop:
        raise ValueError("扫频范围必须满足 0 < start_hz < stop_hz")
    if type(points_per_decade) is not int or not 1 <= points_per_decade <= 1000:
        raise ValueError("每十倍频程的点数必须为 1 到 1000 的整数")

    # 只在需要完整曲线时写文件。文件名固定，避免把外部路径插入控制命令。
    export = """set wr_singlescale
set numdgt=15
wrdata ac.dat h
""" if export_ac else ""
    # 对这个理想空载拓扑，直流增益恰好为 1。避免起始频率过高导致参考偏差。
    return f"""Unloaded RC low-pass
.param r_lp={r} c_lp={c}
V1 in 0 DC 0 AC 1
R1 in out {{r_lp}}
C1 out 0 {{c_lp}}
.ac dec {points_per_decade} {start} {stop}
.control
run
let h = v(out)/v(in)
let gain = mag(h)
let target = 1 / sqrt(2)
meas ac fc when gain=$&target fall=1
{export}quit
.endc
.end
"""


def rc_cutoff_hz(resistance_ohm: float, capacitance_farad: float) -> float:
    """理想空载一阶 RC 的理论截止频率。"""
    r = _number(resistance_ohm, "电阻")
    c = _number(capacitance_farad, "电容")
    if r <= 0 or c <= 0:
        raise ValueError("电阻和电容必须为正")
    tau = r * c
    if not math.isfinite(tau) or tau == 0:
        raise ValueError("RC 时间常数超出计算范围")
    theory = (1 / (2 * math.pi)) / tau
    if not math.isfinite(theory) or theory <= 0:
        raise ValueError("理论截止频率超出计算范围")
    return theory


def verify_rc_lowpass(
    resistance_ohm: float,
    capacitance_farad: float,
    *,
    tolerance_percent: float = 0.1,
    start_hz: float = 0.1,
    stop_hz: float = 100_000,
    points_per_decade: int = 100,
    executable: str | Path | None = None,
    timeout: float = 15,
) -> RCVerification:
    """运行一次扫频。未测到有效交点抛异常，测得但超差返回 verified=False。"""
    tolerance = _number(tolerance_percent, "容差百分数")
    if tolerance < 0:
        raise ValueError("容差百分数不能为负")
    netlist = build_rc_netlist(
        resistance_ohm, capacitance_farad,
        start_hz=start_hz, stop_hz=stop_hz, points_per_decade=points_per_decade,
    )
    theory = rc_cutoff_hz(resistance_ohm, capacitance_farad)

    with TemporaryDirectory(prefix="autoeng-rc-") as directory:
        path = Path(directory) / "lowpass.cir"
        path.write_text(netlist, encoding="ascii")
        simulation = run_ngspice(path, executable=executable, timeout=timeout)

    measured = simulation.cutoff_frequency_hz
    if not start_hz <= measured <= stop_hz:
        raise MeasurementError("测得的截止频率在扫频范围外")
    error = abs(measured - theory) / theory * 100
    if not math.isfinite(error):
        raise MeasurementError("相对误差超出计算范围")
    return RCVerification(theory, measured, error, tolerance)
