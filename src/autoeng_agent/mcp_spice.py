"""固定拓扑的 SPICE 服务。调用者不能传程序路径、网表、控制命令或输出目录。"""

import argparse
import asyncio
import math
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal
from zipfile import BadZipFile

from mcp.server.fastmcp import Context
from pydantic import BaseModel, ConfigDict, Field

from .amplifier import GAIN, gbw_row, measure_gain10
from .bode import sweep_rc
from .mcp_common import EngineeringServer
from .rc import rc_cutoff_hz
from .spice import MeasurementError, SimulationError, SimulationTimeout
from .spice_reports import amplifier_report, rc_report
from .tools.bandwidth import estimate_hz, to_hz
from .tools.simulation import AMP, RC


class ReportFiles(BaseModel):
    markdown: str
    csv: str
    png: str


class Measurement(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    theoretical_hz: float = Field(gt=0)
    ngspice_hz: float = Field(gt=0)
    interpolated_hz: float = Field(gt=0)
    deviation_percent: float
    start_hz: float
    stop_hz: float
    points: int
    files: ReportFiles


class RCResult(Measurement):
    status: Literal["passed", "out_of_tolerance"]
    resistance_ohm: float
    capacitance_farad: float
    tolerance_percent: float


class AmplifierResult(Measurement):
    status: Literal["measured"]
    dc_gain: float
    offset_output_v: float
    passband_gain: float
    gbw_hz: float
    source: str
    evidence_checked: bool


def measurements(sweep, report):
    return dict(theoretical_hz=sweep.theoretical_hz, ngspice_hz=sweep.ngspice_hz,
                interpolated_hz=sweep.interpolated_hz,
                deviation_percent=100 * (sweep.interpolated_hz / sweep.theoretical_hz - 1),
                start_hz=sweep.frequency_hz[0], stop_hz=sweep.frequency_hz[-1],
                points=len(sweep.frequency_hz), files=report["files"])


def run_rc(cache, timeout, r, c, report_id=None):
    theory = rc_cutoff_hz(r, c)
    # 一次请求只启动一次仿真。越界时预选 Day 5.8 的扩展频段。
    start, stop = (0.1, 1e5) if 0.1 < theory < 1e5 else (1e-4, 1e9)
    if not start < theory < stop:
        raise ValueError("截止频率超出可测范围 (0.0001 Hz, 1 GHz)")
    sweep = sweep_rc(r, c, start_hz=start, stop_hz=stop, timeout=timeout)
    report = rc_report(cache, r, c, sweep, start, stop, theory, report_id)
    data = measurements(sweep, report)
    passed = abs(data["deviation_percent"]) <= 0.1
    return RCResult(**data, resistance_ohm=r, capacitance_farad=c, tolerance_percent=0.1,
                    status="passed" if passed else "out_of_tolerance")


class EvidenceMismatch(MeasurementError):
    """RAG 与本地参数表版本或计算不一致。"""


def run_amplifier(cache, timeout, handoff=None, report_id=None):
    table = cache / "lm358.rows.json"
    archive = cache / "day56/slom472.zip"
    if not table.is_file() or not archive.is_file():
        raise ValueError("需要本地 lm358.rows.json 和 day56/slom472.zip")
    try:
        row = gbw_row(table)
        gbw = to_hz(row["typ"], row["unit"])
        theory = estimate_hz(gbw, GAIN)
        if handoff is not None:
            # 跨服务请求必须与独立保存的手册版本、表格行和计算值一致。
            expected = {"sha256": row["sha256"], "page": row["page"], "row": row["row"],
                        "gbw_hz": gbw, "bandwidth_hz": theory, "noise_gain": GAIN}
            if expected != handoff:
                raise EvidenceMismatch("查表证据与本地参数表不一致，请重新生成 lm358.rows.json")
            theory = handoff["bandwidth_hz"]
        amp = measure_gain10(archive, theory, timeout=timeout)
    except (BadZipFile, KeyError, ValueError, TypeError) as exc:
        raise ValueError("请检查 SLOS068AB 参数表和 TI SLOM472 模型版本") from exc
    source = "TI SLOS068AB §5.5 第 6 页 https://www.ti.com/lit/ds/symlink/lm358.pdf#page=6"
    reference = (f"{source}\n\nLM358B 25°C，典型 GBW = {gbw/1e6:g} MHz。"
                 f"单主极点估算 GBW / {GAIN:g} 约 {theory/1000:g} kHz。")
    if handoff is not None:
        reference += (f"\n\n已核对查表证据与本地参数表。表格行 {row['row']}，"
                      f"PDF SHA-256 `{row['sha256']}`。")
    report = amplifier_report(cache, amp, reference, report_id)
    return AmplifierResult(**measurements(amp.sweep, report), status="measured",
                           dc_gain=amp.dc_gain, offset_output_v=amp.outputs[-1],
                           passband_gain=amp.sweep.passband_gain, gbw_hz=gbw, source=source,
                           evidence_checked=handoff is not None)


def create_server(cache: Path, timeout=15, report_id=None):
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("ngspice 超时必须是有限正数")
    server = EngineeringServer("AutoEng SPICE", log_level="WARNING")
    busy = Lock()

    def execute(job, *args):
        # 锁由工作线程持有。即使客户端取消等待，也不会同时启动另一轮绘图。
        if not busy.acquire(blocking=False):
            raise RuntimeError("busy: 仿真服务正在处理其他任务")
        try:
            return job(cache, timeout, *args, report_id)
        except SimulationTimeout as exc:
            raise RuntimeError("timeout: ngspice 运行超时") from exc
        except EvidenceMismatch as exc:
            raise RuntimeError(f"evidence: {exc}") from exc
        except MeasurementError as exc:
            raise RuntimeError("measurement: 请检查工作点、扫频范围或交点一致性") from exc
        except SimulationError as exc:
            raise RuntimeError("simulation: 请检查 ngspice 安装、配置和执行状态") from exc
        except OSError as exc:
            raise RuntimeError("storage: 请检查模型、临时目录与报告目录权限") from exc
        finally:
            busy.release()

    @server.tool(name=RC)
    async def lowpass(
        resistance_ohm: Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False, description="电阻 Ω")],
        capacitance_farad: Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False, description="电容 F")],
    ) -> RCResult:
        """仿真一阶空载 RC 低通，返回截止频率、0.1% 容差核验和报告路径。"""
        return await asyncio.to_thread(execute, run_rc, resistance_ohm, capacitance_farad)

    @server.tool(name=AMP)
    async def gain10(ctx: Context) -> AmplifierResult:
        """仿真 LM358B 同相增益 10，±2.5 V、25°C、外接 10 kΩ。返回带宽、偏差和报告。"""
        meta = ctx.request_context.meta
        handoff = meta.model_dump().get("autoeng/estimate") if meta else None
        return await asyncio.to_thread(execute, run_amplifier, handoff)

    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path.cwd() / ".autoeng-cache")
    parser.add_argument("--timeout", type=float, default=15, help="ngspice 进程超时秒数")
    parser.add_argument("--report-id")
    args = parser.parse_args()
    create_server(args.cache.resolve(), args.timeout, args.report_id).run(transport="stdio")
