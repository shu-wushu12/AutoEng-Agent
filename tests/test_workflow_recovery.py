"""Day 8.8：超时、清理、领取与可恢复的双 RC 批次。"""

import asyncio
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from anyio import BrokenResourceError

from autoeng_agent import rc_batch
from autoeng_agent.core.scheduler import schedule
from autoeng_agent.core.step_run import StepRun
from autoeng_agent.exceptions import AgentError
from autoeng_agent.mcp_client import MCPTransientError
from autoeng_agent.rc_checkpoint import BatchCheckpoint
from autoeng_agent.workflow import RC


@pytest.mark.parametrize("option", ["step_timeout", "workflow_timeout"])
@pytest.mark.parametrize("value", [True, 0, -1, float("inf"), float("nan")])
def test_invalid_budget(option, value):
    execute = AsyncMock()
    with pytest.raises(ValueError):
        asyncio.run(schedule(StepRun(rc_batch.comparison_plan()), execute, **{option: value}))
    execute.assert_not_awaited()


def test_step_timeout_continues_independent_branch():
    run = StepRun(rc_batch.comparison_plan())
    calls = []

    async def execute(step, inputs):
        calls.append(step.step_id)
        if step.step_id == "rc_a":
            await asyncio.Future()
        return 80

    assert asyncio.run(schedule(run, execute, step_timeout=0.03)) == "partial"
    assert calls == ["rc_a", "rc_b"]
    assert run.record("rc_a").reason == "step_timeout"
    assert run.record("compare").status == "skipped"


@pytest.mark.parametrize("jobs", [1, 2])
def test_workflow_timeout_drains_started_steps(jobs):
    run = StepRun(rc_batch.comparison_plan())
    closed = []

    async def execute(step, inputs):
        try:
            await asyncio.Future()
        finally:
            await asyncio.sleep(0)
            closed.append(step.step_id)

    assert asyncio.run(schedule(run, execute, max_concurrency=jobs, workflow_timeout=0.05)) == "failed"
    assert sorted(closed) == ["rc_a", "rc_b"][:jobs]
    assert run.record("rc_b").status == ("skipped" if jobs == 1 else "failed")
    assert all(run.record(k).reason == "workflow_timeout" for k in ("rc_a", "rc_b"))


def test_workflow_keeps_completed_result():
    run = StepRun(rc_batch.comparison_plan())

    async def execute(step, inputs):
        if step.step_id == "rc_a":
            return 160
        await asyncio.Future()

    assert asyncio.run(schedule(run, execute, max_concurrency=2, workflow_timeout=0.08)) == "partial"
    assert run.results() == {"rc_a": 160}
    assert run.record("rc_b").reason == "workflow_timeout"


def test_cancelled_sdk_cleanup_preserves_deadline(tmp_path, monkeypatch):
    @asynccontextmanager
    async def connect(*args, **kwargs):
        try:
            await asyncio.Future()
            yield
        finally:
            raise ExceptionGroup("pipe", [BrokenResourceError()])

    monkeypatch.setattr(rc_batch, "connect_mcp", connect)
    run = asyncio.run(rc_batch.run_comparison(tmp_path, step_timeout=0.03, max_concurrency=2))
    assert run.record("rc_a").reason == "step_timeout"
    assert run.record("rc_b").reason == "step_timeout"


def test_only_connect_retried_and_ambiguous_claim_blocks_replay(tmp_path, monkeypatch):
    ids, opens = [], []
    send = AsyncMock(side_effect=MCPTransientError("lost"))
    client = Mock(tools=[{"function": {"name": RC}}], dispatch=send)

    @asynccontextmanager
    async def connect(*args, **kwargs):
        opens.append(1)
        if len(opens) == 1:
            raise MCPTransientError("startup")
        yield client

    monkeypatch.setattr(rc_batch, "connect_mcp", connect)
    result = asyncio.run(rc_batch.run_comparison(tmp_path, checkpoint=True, on_batch=ids.append))
    assert result.outcome == "failed"
    with pytest.raises(AgentError, match="spice_unknown"):
        asyncio.run(rc_batch.run_comparison(tmp_path, resume=ids[0]))
    assert len(opens) == 3 and send.await_count == 2


def test_claim_is_exclusive_and_missing_row_is_not_ready(tmp_path):
    plan = rc_batch.comparison_plan()
    first = BatchCheckpoint(tmp_path, plan)
    second = BatchCheckpoint(tmp_path, plan, first.batch)
    assert first.verified() == second.verified() == {}
    first.claim("rc_a", "a"*32)
    with pytest.raises(AgentError, match="领取"):
        second.claim("rc_a", "b"*32)
    with sqlite3.connect(first.path) as db:
        db.execute("DELETE FROM rc_steps WHERE step='rc_a'")
    with pytest.raises(AgentError, match="不完整"):
        second.verified()


@pytest.mark.parametrize("options", [["--checkpoint"], ["--resume", "bad"],
                                     ["--step-timeout", "nan"], ["--workflow-timeout", "0"]])
def test_invalid_cli_before_io(tmp_path, options):
    with pytest.raises(SystemExit) as exc:
        rc_batch.main(["--cache", str(tmp_path), *options])
    assert exc.value.code == 2 and not list(tmp_path.iterdir())


def test_real_resume_only_missing_then_verify_integrity(tmp_path, monkeypatch, configured_ngspice):
    original = rc_batch._measure
    ids, sent = [], []
    interrupt = True

    async def measure(cache, step, store):
        nonlocal interrupt
        if step.step_id == "rc_b" and interrupt:
            interrupt = False
            raise TimeoutError
        sent.append(step.step_id)
        return await original(cache, step, store)

    monkeypatch.setattr(rc_batch, "_measure", measure)
    first = asyncio.run(rc_batch.run_comparison(tmp_path, checkpoint=True, on_batch=ids.append))
    assert first.outcome == "partial"
    second = asyncio.run(rc_batch.run_comparison(tmp_path, resume=ids[0], on_batch=ids.append))
    assert second.record("rc_a").reason == "restored"
    assert second.outcome == "completed"
    third = asyncio.run(rc_batch.run_comparison(tmp_path, resume=ids[0]))
    assert third.results() == second.results()
    csv = Path(second.results()["rc_a"]["files"]["csv"])
    original_bytes = csv.read_bytes()
    csv.write_bytes(original_bytes + b"modified")
    with pytest.raises(AgentError, match="核验失败"):
        asyncio.run(rc_batch.run_comparison(tmp_path, resume=ids[0]))
    csv.write_bytes(original_bytes)
    with sqlite3.connect(tmp_path / "rc_batches.sqlite3") as db:
        db.execute("UPDATE rc_steps SET payload='{}' WHERE step='rc_a'")
    with pytest.raises(AgentError, match="核验失败"):
        asyncio.run(rc_batch.run_comparison(tmp_path, resume=ids[0]))
    assert sent == ["rc_a", "rc_b"]


def test_external_cancel_after_claim_is_not_timeout(tmp_path, monkeypatch):
    entered = asyncio.Event()
    ids = []

    async def dispatch(*args, **kwargs):
        entered.set()
        await asyncio.Future()

    @asynccontextmanager
    async def connect(*args, **kwargs):
        yield Mock(tools=[{"function": {"name": RC}}], dispatch=dispatch)

    async def exercise():
        task = asyncio.create_task(rc_batch.run_comparison(tmp_path, checkpoint=True, on_batch=ids.append))
        await asyncio.wait_for(entered.wait(), 3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        with pytest.raises(AgentError, match="spice_unknown"):
            await rc_batch.run_comparison(tmp_path, resume=ids[0])

    monkeypatch.setattr(rc_batch, "connect_mcp", connect)
    asyncio.run(exercise())


def test_total_deadline_not_reset_after_first_step():
    run = StepRun(rc_batch.comparison_plan())
    calls = []

    async def execute(step, inputs):
        calls.append(step.step_id)
        await asyncio.sleep(0.08)
        return 1

    asyncio.run(schedule(run, execute, workflow_timeout=0.13))
    assert "compare" not in calls
    assert run.outcome != "completed"
