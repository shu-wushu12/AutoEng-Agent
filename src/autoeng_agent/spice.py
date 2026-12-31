"""在本地运行已审阅的 ngspice 网表。控制块能执行命令，此接口不提供沙箱。"""

import math
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .exceptions import AutoEngError


class SimulationError(AutoEngError):
    """网表或仿真器运行失败。"""


class SimulationTimeout(SimulationError):
    """ngspice 子进程超过运行时限。"""


class MeasurementError(SimulationError):
    """进程结束，但未获得可信的截止频率。"""


@dataclass(frozen=True)
class SimulationResult:
    cutoff_frequency_hz: float
    stdout: str
    stderr: str


def run_batch(
    netlist: str | Path, *, executable: str | Path | None = None, timeout: float = 15,
    pspice: bool = False,
) -> subprocess.CompletedProcess[str]:
    """运行受信任的批处理网表，允许相对路径引用同目录的文件。"""
    path = Path(netlist).resolve()
    if not path.is_file():
        raise SimulationError(f"找不到网表文件 {path}")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout 必须是有限正数，单位为秒")

    program = executable or os.getenv("AUTOENG_NGSPICE")
    # 只从当前虚拟环境读取本机配置，不依赖启动位置或上次 PowerShell 会话。
    local = Path(sys.prefix) / "ngspice.txt"
    if not program and sys.prefix != sys.base_prefix and local.is_file():
        program = local.read_text(encoding="utf-8-sig").strip()
    if not program:
        program = "ngspice_con.exe" if os.name == "nt" else "ngspice"
    binary = shutil.which(str(program))
    if not binary:
        raise SimulationError(f"找不到可执行程序 {program}，请设置 AUTOENG_NGSPICE")

    # .include 在读取网表时解析，兼容模式必须在启动时开启。
    compatibility = ["-D", "ngbehavior=ps"] if pspice else []
    try:
        process = subprocess.run(
            [str(Path(binary).resolve()), "-n", *compatibility, "-b", str(path)],
            cwd=path.parent,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise SimulationTimeout(f"{path.name} 仿真超时，限制为 {timeout} 秒") from exc
    except OSError as exc:
        raise SimulationError(f"无法启动 ngspice：{exc}") from exc

    if process.returncode != 0:
        detail = process.stderr.strip() or process.stdout.strip()
        raise SimulationError(f"ngspice 退出码 {process.returncode}\n{detail}")
    return process


def parse_cutoff(stdout: str) -> float:
    """只接受一行完整的 fc 赋值，避免误读标题、其他测量或重复结果。"""
    values = re.findall(r"^[ \t]*fc[ \t]*=([^\r\n]*)", stdout, re.MULTILINE | re.I)
    if len(values) != 1:
        raise MeasurementError(f"预期唯一的 fc 测量结果，实际找到 {len(values)} 条")
    value = values[0].strip()
    if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", value):
        raise MeasurementError(f"无法解析 fc 数值 {value!r}")
    hz = float(value)
    if not math.isfinite(hz) or hz <= 0:
        raise MeasurementError("截止频率必须是有限正数")
    return hz


def run_ngspice(
    netlist: str | Path, *, executable: str | Path | None = None, timeout: float = 15
) -> SimulationResult:
    """执行约定输出 fc（Hz）的网表，并检查仿真诊断和测量值。"""
    process = run_batch(netlist, executable=executable, timeout=timeout)
    diagnostics = process.stderr + "\n" + process.stdout
    if re.search(r"^\s*(?:fatal|error)\b", diagnostics, re.MULTILINE | re.I):
        raise MeasurementError(f"ngspice 报告错误\n{diagnostics.strip()}")
    try:
        hz = parse_cutoff(process.stdout)
    except MeasurementError as exc:
        if process.stderr.strip():
            raise MeasurementError(f"{exc}\n{process.stderr.strip()}") from exc
        raise
    return SimulationResult(hz, process.stdout, process.stderr)
