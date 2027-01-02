"""Day 8.7：用事件控制完成顺序，不以墙钟耗时判定并发。"""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock

import pytest

from autoeng_agent import rc_batch
from autoeng_agent.core.scheduler import schedule
from autoeng_agent.core.step_run import StepRun
from autoeng_agent.exceptions import AgentError, ToolExecutionError
from autoeng_agent.plan import Plan, PlanStep
from autoeng_agent.workflow import RC


def rc(key, *parents):
    return PlanStep(key, RC, {"resistance_ohm": 1000, "capacitance_farad": 1e-6},
                    depends_on=parents)


async def bounded(coro):
    async with asyncio.timeout(5):
        return await coro


@pytest.mark.parametrize("limit", [0, -1, True, 1.5, None])
def test_invalid_limit(limit):
    run = StepRun(rc_batch.comparison_plan())
    execute = AsyncMock()
    with pytest.raises(ValueError, match="正整数"):
        asyncio.run(schedule(run, execute, max_concurrency=limit))
    execute.assert_not_awaited()


@pytest.mark.parametrize("limit", [1, 2, 3])
def test_capacity(limit):
    run = StepRun(Plan(rc(f"rc{i}") for i in range(8)))
    active = set()
    peak = 0
    full = asyncio.Event()

    async def execute(step, inputs):
        nonlocal peak
        active.add(step.step_id)
        peak = max(peak, len(active))
        if len(active) == limit:
            full.set()
        await full.wait()
        await asyncio.sleep(0)
        active.remove(step.step_id)
        return step.step_id

    assert asyncio.run(bounded(schedule(run, execute, max_concurrency=limit))) == "completed"
    assert peak == limit and not active and len(run.results()) == 8


def test_newly_ready_child_does_not_wait_for_unrelated_slow_root():
    run = StepRun(Plan([rc("slow"), rc("fast"), rc("child", "fast")]))
    release = asyncio.Event()

    async def execute(step, inputs):
        if step.step_id == "slow":
            await release.wait()
        elif step.step_id == "child":
            assert run.record("slow").status == "running"
            assert run.record("fast").status == "succeeded"
            release.set()
        return step.step_id

    assert asyncio.run(bounded(schedule(run, execute, max_concurrency=2))) == "completed"


def test_reverse_finish_preserves_input_roles():
    run = StepRun(rc_batch.comparison_plan())
    release = asyncio.Event()

    async def execute(step, inputs):
        if step.step_id == "rc_a":
            await release.wait()
            return 160
        if step.step_id == "rc_b":
            release.set()
            return 80
        assert inputs == {"left": 160, "right": 80}
        return inputs["left"] / inputs["right"]

    asyncio.run(bounded(schedule(run, execute, max_concurrency=2)))
    assert run.results()["compare"] == 2


def test_business_error_leaves_sibling_running():
    run = StepRun(rc_batch.comparison_plan())
    release = asyncio.Event()

    async def execute(step, inputs):
        if step.step_id == "rc_a":
            release.set()
            raise ToolExecutionError("lost")
        await release.wait()
        return 80

    assert asyncio.run(bounded(schedule(run, execute, max_concurrency=2))) == "partial"
    assert run.results() == {"rc_b": 80}
    assert run.record("compare").status == "skipped"


@pytest.mark.parametrize("cause", ["cancel", "bug", "child_cancel"])
def test_cleanup_before_propagation(cause):
    run = StepRun(Plan([rc("a"), rc("b"), rc("waiting")]))
    both = asyncio.Event()
    entered, closed = set(), set()

    async def execute(step, inputs):
        entered.add(step.step_id)
        if len(entered) == 2:
            both.set()
        try:
            await both.wait()
            if step.step_id == "a" and cause == "bug":
                raise RuntimeError("bug")
            if step.step_id == "a" and cause == "child_cancel":
                raise asyncio.CancelledError
            await asyncio.Future()
        finally:
            await asyncio.sleep(0)
            closed.add(step.step_id)

    async def exercise():
        task = asyncio.create_task(schedule(run, execute, max_concurrency=2))
        await both.wait()
        if cause == "cancel":
            with pytest.raises(AgentError, match="运行中"):
                await schedule(run, execute, max_concurrency=2)
            task.cancel()
        with pytest.raises(RuntimeError if cause == "bug" else asyncio.CancelledError):
            await task
        assert entered == closed == {"a", "b"}
        assert run.record("waiting").status == "pending"
        assert all(run.record(key).status == "failed" for key in entered)
        assert asyncio.all_tasks() == {asyncio.current_task()}

    asyncio.run(bounded(exercise()))


def test_cli_jobs_and_resource_ownership(tmp_path, monkeypatch, capsys):
    owners = set()
    closed = set()
    ready = asyncio.Event()

    @asynccontextmanager
    async def connect(*args, **kwargs):
        owner = asyncio.current_task()
        owners.add(owner)
        if len(owners) == 2:
            ready.set()
        try:
            await asyncio.wait_for(ready.wait(), 3)
            yield Mock(tools=[])  # 模拟服务未提供所需工具
        finally:
            assert owner is asyncio.current_task()
            closed.add(owner)

    monkeypatch.setattr(rc_batch, "connect_mcp", connect)
    with pytest.raises(SystemExit) as stopped:
        rc_batch.main(["--run", "--trace", "--jobs", "2", "--cache", str(tmp_path)])
    assert stopped.value.code == 1 and owners == closed and len(owners) == 2
    assert "并发上限 2" in capsys.readouterr().out


@pytest.mark.parametrize("jobs", ["0", "3", "-1"])
def test_cli_invalid_jobs(jobs):
    with pytest.raises(SystemExit) as stopped:
        rc_batch.main(["--run", "--jobs", jobs])
    assert stopped.value.code == 2
