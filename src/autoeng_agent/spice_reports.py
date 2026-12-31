"""本地 Agent 和 MCP 共享报告格式。只有三份文件都成功后才发布目录。"""

import math
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .spice import MeasurementError


def save_report(cache, title, body, sweep, figure, report_id=None):
    root = (Path(cache) / "reports").resolve()
    root.mkdir(parents=True, exist_ok=True)
    if report_id is not None and not re.fullmatch("[0-9a-f]{32}", report_id):
        raise ValueError("报告 ID 必须为 32 位小写十六进制字符串")
    directory = root / (report_id or uuid4().hex)
    with TemporaryDirectory(dir=root, prefix=".building-") as tmp:
        staging = Path(tmp) / "report"
        staging.mkdir()
        sweep.save_csv(staging / "sweep.csv", unwrap=True)
        figure.savefig(staging / "bode.png", dpi=150)
        (staging / "report.md").write_text(
            f"# {title}\n\n{body}\n\n![波特图](bode.png)\n\n[扫频数据](sweep.csv)\n",
            encoding="utf-8",
        )
        staging.rename(directory)
    path = directory / "report.md"
    return {"status": "measured", "answer": f"{title}\n{body}\n报告文件 {path}",
            "files": {"markdown": str(path), "csv": str(directory / "sweep.csv"),
                      "png": str(directory / "bode.png")}}


def amplifier_report(cache, result, reference, report_id=None):
    from .amplifier import plot_amplifier

    s = result.sweep
    body = (
        f"## 数据手册与理论计算\n\n{reference}\n\n"
        "## TI 宏模型仿真\n\n"
        "SLOM472C，LIB Rev. B，±2.5 V，25°C。Rf 9 kΩ，Rg 1 kΩ，"
        "外接 10 kΩ，含反馈支路的等效负载约 5 kΩ。\n\n"
        f"直流增益 {result.dc_gain:.6f} V/V，零输入输出 {result.outputs[-1]*1000:+.3f} mV。"
        f"通带 {s.passband_gain:.6f} V/V，阈值 {s.passband_gain/math.sqrt(2):.6f} V/V。\n\n"
        f"ngspice 测量 {s.ngspice_hz/1000:.3f} kHz，Python 插值 "
        f"{s.interpolated_hz/1000:.6f} kHz，较理论估算偏差 {result.deviation_percent:+.2f}%。"
        "两种提取共享一次扫频。偏差可能与单极点近似和负载有关，不能据此判定实物合格。"
    )
    return save_report(cache, "LM358B 同相放大器带宽核验", body, s, plot_amplifier(result), report_id)


def rc_report(cache, r, c, s, start, stop, theory, report_id=None):
    from .bode import plot_bode

    error = abs(s.interpolated_hz / theory - 1) * 100
    if not math.isclose(s.interpolated_hz, s.ngspice_hz, rel_tol=1e-4):
        raise MeasurementError("交点不一致")
    body = (f"R = {r:g} Ω，C = {c:g} F，理想电压源、输出空载。"
            f"扫频 {start:g} 至 {stop:g} Hz，{len(s.frequency_hz)} 个点。\n\n"
            f"理论值 1/(2πRC) = {theory:.6g} Hz，ngspice {s.ngspice_hz:.6g} Hz，"
            f"Python 插值 {s.interpolated_hz:.8g} Hz。相对误差 {error:.6g}%，"
            f"按 0.1% 数值容差{'通过' if error <= 0.1 else '超差'}。")
    return save_report(cache, "RC 低通截止频率核验", body, s, plot_bode(s), report_id)
