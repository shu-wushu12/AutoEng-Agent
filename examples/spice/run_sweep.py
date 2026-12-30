"""在任意工作目录运行同目录的 RC 网表。"""

from pathlib import Path

from autoeng_agent.spice import SimulationError, run_ngspice


def main() -> None:
    netlist = Path(__file__).with_name("rc_sweep.cir")
    try:
        result = run_ngspice(netlist)
    except SimulationError as exc:
        raise SystemExit(str(exc)) from exc
    print(result.stdout.rstrip())
    if result.stderr.strip():
        print(result.stderr.rstrip())
    print(f"截止频率 {result.cutoff_frequency_hz:g} Hz")


if __name__ == "__main__":
    main()
