"""Day 8.6：顺序调度、依赖隔离与真实双 RC 报告。"""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from autoeng_agent import rc_batch
from autoeng_agent.core.scheduler import schedule
from autoeng_agent.core.step_run import StepRun
from autoeng_agent.exceptions import AgentError, ToolExecutionError
from autoeng_agent.plan import COMPARE_RC, Plan, PlanStep, plan_question
from autoeng_agent.workflow import DEFAULT, RC


def test_reversed_declaration_and_named_inputs():
    plan = Plan.from_json(rc_batch.comparison_plan().to_json())
    run = StepRun(Plan(reversed(plan.steps)))
    calls = []

    async def execute(step, inputs):
        calls.append(step.step_id)
        assert run.record(step.step_id).status == "running"
        if step.tool == COMPARE_RC:
            assert inputs == {"left": "rc_a", "right": "rc_b"}
        else:
            assert not inputs
        return step.step_id

    assert asyncio.run(schedule(run, execute)) == "completed"
    assert asyncio.run(schedule(run, execute)) == "completed"
    assert calls == ["rc_b", "rc_a", "compare"]


def test_control_dependency_is_not_input():
    a, b, _ = rc_batch.comparison_plan().steps
    after = PlanStep("after", RC, a.arguments, depends_on=(a.step_id, b.step_id))
    run = StepRun(Plan([after, b, a]))
    calls = []

    async def execute(step, inputs):
        assert not inputs
        calls.append(step.step_id)
        return 0

    asyncio.run(schedule(run, execute))
    assert calls == ["rc_b", "rc_a", "after"]


@pytest.mark.parametrize("bad", ["duplicate", "amplifier"])
def test_comparison_sources(bad):
    a, b, _ = rc_batch.comparison_plan().steps
    amp = plan_question(DEFAULT).plan.steps
    right = "rc_a" if bad == "duplicate" else "simulate_01"
    compare = PlanStep("compare", COMPARE_RC, sources={"left": "rc_a", "right": right})
    with pytest.raises(ValueError, match="比较"):
        Plan([a, b, *amp, compare])


@pytest.mark.parametrize("broken, outcome", [
    ({"rc_a"}, "partial"), ({"rc_b"}, "partial"), ({"rc_a", "rc_b"}, "failed")
])
def test_continue_independent_branch(monkeypatch, tmp_path, broken, outcome):
    calls = []

    async def measure(cache, step):
        calls.append(step.step_id)
        if step.step_id in broken:
            raise ToolExecutionError("lost reply")
        return {"interpolated_hz": 80}

    monkeypatch.setattr(rc_batch, "_measure", measure)
    run = asyncio.run(rc_batch.run_comparison(tmp_path))
    assert run.outcome == outcome
    assert run.record("compare").status == "skipped"
    assert set(run.results()) == {"rc_a", "rc_b"} - broken
    assert calls == ["rc_a", "rc_b"]


@pytest.mark.parametrize("exc", [asyncio.CancelledError, RuntimeError])
def test_stop_on_cancel_or_bug(exc):
    run = StepRun(rc_batch.comparison_plan())
    execute = AsyncMock(side_effect=exc())
    with pytest.raises(exc):
        asyncio.run(schedule(run, execute))
    execute.assert_awaited_once()
    assert run.record("rc_a").status == "failed"
    assert run.record("rc_b").status == "pending"
    assert run.outcome == "incomplete"


def test_existing_running_step_blocks_second_driver():
    run = StepRun(rc_batch.comparison_plan())
    run.start("rc_a")
    run.start("rc_b")
    assert not run.ready_steps() and run.outcome == "incomplete"
    execute = AsyncMock()
    with pytest.raises(AgentError, match="运行中"):
        asyncio.run(schedule(run, execute))
    execute.assert_not_awaited()


def test_resume_from_verified_step():
    run = StepRun(rc_batch.comparison_plan())
    run.restore("rc_a", {"hz": 160})
    execute = AsyncMock(side_effect=[{"hz": 80}, {"ratio": 2}])
    assert asyncio.run(schedule(run, execute)) == "completed"
    assert execute.await_count == 2
    assert execute.await_args.args[1] == {"left": {"hz": 160}, "right": {"hz": 80}}


def test_preview_is_offline(tmp_path, capsys):
    rc_batch.main(["--cache", str(tmp_path)])
    assert "compare_rc_cutoffs" in capsys.readouterr().out
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("errors, code", [(1, 2), (2, 1)])
def test_cli_failure_exit(tmp_path, monkeypatch, capsys, errors, code):
    responses = [TimeoutError()] * errors + [
        {"files": {"markdown": "ok.md"}, "status": "passed", "interpolated_hz": 80}]
    monkeypatch.setattr(rc_batch, "_measure", AsyncMock(side_effect=responses))
    with pytest.raises(SystemExit) as stopped:
        rc_batch.main(["--cache", str(tmp_path), "--run", "--trace"])
    assert stopped.value.code == code
    output = capsys.readouterr().out
    assert "compare skipped" in output and "A/B" not in output


@pytest.mark.parametrize("jobs", [1, 2])
def test_two_real_rc_reports(tmp_path, jobs, configured_ngspice):
    run = asyncio.run(rc_batch.run_comparison(tmp_path, max_concurrency=jobs))
    assert run.outcome == "completed"
    results = run.results()
    assert results["compare"]["ratio"] == pytest.approx(2, rel=0.001)
    directories = set()
    for key, hz in [("rc_a", 159.155), ("rc_b", 79.577)]:
        assert results[key]["interpolated_hz"] == pytest.approx(hz, rel=0.001)
        files = results[key]["files"]
        root = Path(files["markdown"]).parent
        assert root.parent == tmp_path.resolve() / "reports"
        assert all(Path(f).parent == root and Path(f).stat().st_size for f in files.values())
        directories.add(root)
    assert len(directories) == 2
