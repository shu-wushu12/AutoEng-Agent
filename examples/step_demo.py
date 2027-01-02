"""离线演示两组 RC 的步骤隔离。使用理论值，不调用 MCP 或生成报告。"""

from autoeng_agent.core.step_run import StepRun
from autoeng_agent.plan import Plan, PlanStep
from autoeng_agent.rc import rc_cutoff_hz
from autoeng_agent.workflow import RC


def main():
    plan = Plan([
        PlanStep("rc_a", RC, {"resistance_ohm": 1000, "capacitance_farad": 1e-6}),
        PlanStep("rc_b", RC, {"resistance_ohm": 2000, "capacitance_farad": 1e-6}),
    ])
    run = StepRun(plan)

    def show():
        states = [f"{s.step_id}={run.record(s.step_id).status}" for s in plan.steps]
        print(*states, "就绪", [s.step_id for s in run.ready_steps()], "结果", run.results())

    show()
    for step in plan.steps:
        run.start(step.step_id)
        show()
        hz = rc_cutoff_hz(**step.arguments)
        run.succeed(step.step_id, {"theory_hz": round(hz, 3)})
        show()


if __name__ == "__main__":
    main()
