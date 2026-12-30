"""运行一次 AC 扫频，导出复数响应和波特图。"""

from pathlib import Path

from autoeng_agent.bode import plot_bode, sweep_rc


def main():
    sweep = sweep_rc(1000, 1e-6)
    output = Path(".autoeng-cache/day55")
    output.mkdir(parents=True, exist_ok=True)
    sweep.save_csv(output / "rc.csv")
    plot_bode(sweep).savefig(output / "bode.png", dpi=150)

    print(f"{sweep.frequency_hz.size} 个频点，输出目录 {output.resolve()}")
    print(f"理论值   {sweep.theoretical_hz:.9f} Hz")
    for name, hz in [("ngspice", sweep.ngspice_hz), ("Python ", sweep.interpolated_hz)]:
        error = abs(hz / sweep.theoretical_hz - 1) * 100
        print(f"{name}  {hz:.9f} Hz  相对误差 {error:.6f}%")


if __name__ == "__main__":
    main()
