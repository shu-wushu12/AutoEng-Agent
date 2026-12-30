"""Day 5.7：在仓库根目录运行 python -m examples.spice.lm358b_gain。"""

import json
from pathlib import Path

import numpy as np

from autoeng_agent.amplifier import GAIN, Amplifier, measure_gain10, plot_amplifier
from autoeng_agent.tools.bandwidth import estimate_hz, to_hz

CACHE = Path(__file__).resolve().parents[2] / ".autoeng-cache"
TABLE = CACHE / "lm358.rows.json"
ARCHIVE = TABLE.parent / "day56/slom472.zip"
OUTPUT = CACHE / "day57"


def gbw_row(path: Path = TABLE) -> dict:
    rows = json.loads(path.read_text(encoding="utf-8"))
    matches = [r for r in rows if r["part"] == "LM358B" and r["symbol"] == "GBW"
               and r["temperature"] == "TA = 25°C" and r["unit"] == "MHz"
               and r["document"] == "SLOS068AB" and r["page"] == 6 and not r["condition"]]
    if len(matches) != 1:
        raise ValueError("不能唯一核实 SLOS068AB 第 6 页 LM358B 25°C 的典型 GBW")
    return matches[0]


def measure(*, external_load=True, dense=False, executable=None) -> Amplifier:
    row = gbw_row()
    estimate = estimate_hz(to_hz(row["typ"], row["unit"]), GAIN)
    return measure_gain10(ARCHIVE, estimate, external_load=external_load, dense=dense, executable=executable)


def main():
    row = gbw_row()
    print(f"{row['document']} §{row['section']} p.{row['page']} row {row['row']} "
          f"LM358B GBW typ {row['typ']} {row['unit']}")
    primary = measure()
    print("Vin, V-, Vout (V)")
    print(np.column_stack((primary.inputs, primary.inverting, primary.outputs)))
    print(f"DC gain {primary.dc_gain:.7f}")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for label, result in [("gain10", primary), ("dense", measure(dense=True)),
                          ("feedback_only", measure(external_load=False))]:
        s = result.sweep
        s.save_csv(OUTPUT / f"{label}.csv", unwrap=True)
        print(f"{label}: {s.passband_gain:.7f} V/V, estimate {s.theoretical_hz:g} Hz, "
              f"ngspice {s.ngspice_hz:g} Hz, Python {s.interpolated_hz:.3f} Hz, "
              f"deviation {result.deviation_percent:+.3f}%")
    plot_amplifier(primary).savefig(OUTPUT / "lm358b.png", dpi=150)


if __name__ == "__main__":
    main()
