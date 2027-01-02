"""Day 8.9 发布评测、错误退出码与超时边界。"""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from autoeng_agent import rc_batch
from autoeng_agent.core.scheduler import schedule
from autoeng_agent.core.step_run import StepRun
from autoeng_agent.plan import plan_question
from evals import workflow_release


def test_offline_release(tmp_path, monkeypatch):
    mock = AsyncMock(side_effect=AssertionError("离线评测不应调用 SPICE"))
    monkeypatch.setattr(rc_batch, "_measure", mock)
    output = tmp_path / "result.json"
    assert workflow_release.main(["--output", str(output)]) == 0
    data = json.loads(output.read_text("utf8"))
    assert data["passed"] == data["total"] == 7
    assert not data["live"] and not data["median_ms"]
    mock.assert_not_called()


def test_failure_exit(monkeypatch):
    monkeypatch.setattr(workflow_release, "evaluate", AsyncMock(return_value={"passed": 0, "total": 1}))
    assert workflow_release.main([]) == 1


@pytest.mark.parametrize("budget", ["workflow_timeout", "step_timeout"])
def test_suppressed_cancellation_cannot_publish_success(budget):
    run = StepRun(plan_question("仿真 RC 低通，R=1kΩ，C=1uF").plan)

    async def bad_callback(step, inputs):
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            return {"late": True}

    assert asyncio.run(schedule(run, bad_callback, **{budget: 0.05})) == "failed"
    assert not run.results()
    assert run.record("simulate_01").reason == budget
