"""Day 8.5：同类产物隔离、状态转换和依赖传播。"""

import pytest

from autoeng_agent.core.step_run import StepRun, StepStatus
from autoeng_agent.plan import Plan, PlanStep, plan_question
from autoeng_agent.workflow import DEFAULT, RC


def rc(key, *parents):
    return PlanStep(key, RC, {"resistance_ohm": 1000, "capacitance_farad": 1e-6}, depends_on=parents)


def ready(run):
    return [s.step_id for s in run.ready_steps()]


def test_duplicate_tool_and_independent_runs():
    plan = Plan([rc("a"), rc("b")])
    run = StepRun(plan)
    run.start("b")
    assert run.record("b").status == StepStatus.RUNNING
    assert ready(run) == ["a"] and not run.results()
    run.succeed("b", {"files": {"csv": "b.csv"}})
    assert ready(run) == ["a"] and set(run.results()) == {"b"}
    run.start("a")
    run.succeed("a", {"files": {"csv": "a.csv"}})
    assert run.results()["b"]["files"]["csv"] == "b.csv"
    assert run.results()["a"]["files"]["csv"] == "a.csv"
    assert ready(run) == [] and ready(StepRun(plan)) == ["a", "b"]


def test_nested_results_are_snapshots():
    run = StepRun(Plan([rc("a")]))
    data = {"files": {"csv": "a.csv"}}
    run.start("a")
    run.succeed("a", data)
    data["files"].clear()
    run.results()["a"]["files"].clear()
    run.record("a").result.clear()
    assert run.record("a").result == {"files": {"csv": "a.csv"}}


@pytest.mark.parametrize("op", ["start", "restore"])
def test_cannot_bypass_dependency(op):
    run = StepRun(Plan([rc("b", "a"), rc("a")]))
    with pytest.raises(ValueError, match="依赖"):
        if op == "restore":
            run.restore("b", {})
        else:
            run.start("b")
    assert ready(run) == ["a"]


@pytest.mark.parametrize("terminal", ["succeed", "fail", "skip", "restore"])
def test_terminal_states_are_final(terminal):
    run = StepRun(Plan([rc("a")]))
    if terminal in ("succeed", "fail"):
        run.start("a")
    getattr(run, terminal)("a", "value")
    before = run.record("a")
    for action in (run.start, run.succeed, run.fail, run.skip, run.restore):
        with pytest.raises(ValueError):
            action("a", *([] if action == run.start else ["again"]))
    assert run.record("a") == before and not ready(run)


def test_only_running_can_finish_with_result():
    run = StepRun(Plan([rc("a")]))
    with pytest.raises(ValueError):
        run.start("unknown")
    with pytest.raises(ValueError):
        run.succeed("a", {})
    run.start("a")
    with pytest.raises(ValueError):
        run.start("a")
    with pytest.raises(ValueError):
        run.succeed("a", None)
    run.succeed("a", 0)
    assert run.results() == {"a": 0}


def test_failure_skips_data_dependents():
    run = StepRun(plan_question(DEFAULT).plan)
    run.start("lookup_01")
    run.fail("lookup_01", "insufficient")
    assert run.record("lookup_01").status == StepStatus.FAILED
    assert run.record("estimate_01").status == StepStatus.SKIPPED
    assert run.record("simulate_01").status == StepStatus.SKIPPED
    assert not run.results() and not ready(run)


def test_skip_control_dependents_only():
    run = StepRun(Plan([rc("a"), rc("b", "a"), rc("c", "b"), rc("d")]))
    run.skip("a", "offline")
    assert ready(run) == ["d"]
    assert run.record("c").reason == "blocked_by:b"
    assert not run.results()


def test_restore_in_order():
    run = StepRun(plan_question(DEFAULT).plan)
    run.restore("lookup_01", {"value": "1.2"})
    run.restore("estimate_01", {"bandwidth_hz": 120000})
    assert run.record("lookup_01").reason == "restored"
    assert ready(run) == ["simulate_01"]
    assert run.plan.resolve_inputs("simulate_01", run.results())["estimate"]["bandwidth_hz"] == 120000
