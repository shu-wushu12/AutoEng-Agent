"""用同一个接口核验多组 RC 电路。"""

from autoeng_agent.rc import verify_rc_lowpass
from autoeng_agent.spice import MeasurementError, SimulationError


def main() -> None:
    cases = [(1000, 1e-6), (2000, 1e-6), (1000, 2e-6),
             (1000, 100e-9), (1600, 100e-9), (10000, 100e-9)]
    print("R(ohm)  C(F)      theory(Hz)   simulation(Hz)  error(%)   limit(%)  status")
    failed = False
    for r, c in cases:
        try:
            result = verify_rc_lowpass(r, c)
        except MeasurementError as exc:
            raise SystemExit(f"R={r} C={c} 测量失败 {exc}") from exc
        except SimulationError as exc:
            raise SystemExit(f"R={r} C={c} 仿真失败 {exc}") from exc
        print(
            f"{r:6}  {c:<8g}  {result.theoretical_fc_hz:11.6f}  "
            f"{result.simulated_fc_hz:14.6f}  {result.relative_error_percent:8.6f}  "
            f"{result.tolerance_percent:8g}  {'PASS' if result.verified else 'FAIL'}"
        )
        failed |= not result.verified
    if failed:
        raise SystemExit("存在超差结果")


if __name__ == "__main__":
    main()
