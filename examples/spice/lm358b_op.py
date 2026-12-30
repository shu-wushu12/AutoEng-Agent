"""只读取本地 TI 官方归档，在隔离的临时目录中运行已核对的模型。"""

import json
import math
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from autoeng_agent.ti_model import MEMBER, read_model
from autoeng_agent.spice import MeasurementError, run_batch

ARCHIVE = Path(".autoeng-cache/day56/slom472.zip")


def vos_reference(path: Path) -> str:
    """从 Day 4 本地表格中选取指定条件的行，仅用于对照。"""
    if not path.is_file():
        return "未生成 Day 4 表格，跳过 VOS 资料对照"
    rows = json.loads(path.read_text(encoding="utf-8"))
    matches = [r for r in rows if r["part"] == "LM358B" and r["symbol"] == "VOS"
               and r["temperature"] == "TA = 25°C" and r["unit"] == "mV"]
    if len(matches) != 1:
        raise ValueError("不能唯一确定 LM358B 25°C 的 VOS 资料")
    row = matches[0]
    return (f"{row['document']} §{row['section']} p.{row['page']} row {row['row']}  "
            f"LM358B VOS 25°C  typ {row['typ']} mV  max {row['max']} mV\n{row['defaults']}")


def check_op(stdout: str, stderr: str) -> list[dict[str, float]]:
    diagnostics = stderr + "\n" + stdout
    if re.search(r"(?im)^\s*(?:error|fatal|warning)\b|stepping failed", diagnostics):
        raise MeasurementError(f"工作点存在仿真诊断，请先排查\n{diagnostics}")
    rows = []
    for block in re.split(r"(?im)^No\. of Data Rows\s*:\s*1\s*$", stdout)[1:]:
        row = {}
        for key in ("v(vcc)", "v(vee)", "v(inp)", "v(out)", "v(out,inp)",
                    "i(vpos)", "i(vneg)", "i(vin)"):
            values = re.findall(rf"(?im)^{re.escape(key)}[ \t]*=[ \t]*(\S+)[ \t]*\r?$", block)
            if len(values) != 1:
                raise MeasurementError(f"工作点缺失或重复 {key}")
            try:
                value = float(values[0])
            except ValueError as exc:
                raise MeasurementError(f"无法解析 {key}") from exc
            if not math.isfinite(value):
                raise MeasurementError(f"非有限数值 {key}")
            row[key] = value
        rows.append(row)

    if len(rows) != 3:
        raise MeasurementError("需要三个完整的工作点")
    for row, bias in zip(rows, (0, -0.1, 0.1), strict=True):
        for key, expected in (("v(vcc)", 2.5), ("v(vee)", -2.5), ("v(inp)", bias)):
            if not math.isclose(row[key], expected, abs_tol=1e-8):
                raise MeasurementError(f"供电或偏置不符 {key}")
        offset = row["v(out)"] - row["v(inp)"]
        if abs(offset) > 0.003 or not math.isclose(offset, row["v(out,inp)"], abs_tol=1e-8):
            raise MeasurementError("跟随误差异常")
        # 仅作为这份模型与测试电路的回归检查，不代替器件规格验收。
        if not (0.0002 < -row["i(vpos)"] < 0.0004 and 0.0002 < row["i(vneg)"] < 0.0004):
            raise MeasurementError("电源支路电流异常")
        if abs(row["i(vin)"]) > 35e-9:
            raise MeasurementError("输入支路电流异常")
    return rows


def run_follower(archive: Path = ARCHIVE, *, executable=None):
    model = read_model(archive)
    with TemporaryDirectory(prefix="autoeng-lm358b-") as directory:
        netlist = Path(directory) / "lm358b_op.cir"
        netlist.write_bytes(Path(__file__).with_suffix(".cir").read_bytes())
        (netlist.parent / Path(MEMBER).name).write_bytes(model)
        process = run_batch(netlist, executable=executable, pspice=True)
    return check_op(process.stdout, process.stderr)


if __name__ == "__main__":
    if not ARCHIVE.is_file():
        raise SystemExit(f"请按 lm358b.md 将 TI SLOM472 下载到 {ARCHIVE}")
    print(vos_reference(ARCHIVE.parent.parent / "lm358.rows.json"))
    print(" Vin (V)   Vout (V)   error (mV)   V+ (V)  V- (V)   -Ipos (uA)  Ineg (uA)  Ivin (nA)")
    for row in run_follower():
        print(f"{row['v(inp)']:8.3f} {row['v(out)']:11.8f} {row['v(out,inp)']*1e3:10.6f}"
              f" {row['v(vcc)']:8.2f} {row['v(vee)']:7.2f} {-row['i(vpos)']*1e6:11.3f}"
              f" {row['i(vneg)']*1e6:10.3f} {row['i(vin)']*1e9:10.4f}")
