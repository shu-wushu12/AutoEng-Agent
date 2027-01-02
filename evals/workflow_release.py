"""Workflow 回归。默认只用内存与临时 SQLite，--live 增加真实双 RC 和故障注入。"""

import argparse
import asyncio
import json
import math
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from autoeng_agent import rc_batch
from autoeng_agent.core.scheduler import schedule
from autoeng_agent.core.step_run import StepRun
from autoeng_agent.exceptions import AgentError, ToolExecutionError
from autoeng_agent.mcp_client import MCPClient, MCPTransientError
from autoeng_agent.plan import Plan, PlanStep, plan_question
from autoeng_agent.rc_checkpoint import BatchCheckpoint
from autoeng_agent.workflow import DEFAULT, RC


def check(name, passed, **metrics):
    return dict(case=name, passed=bool(passed), **metrics)


async def offline(cache):
    plan = rc_batch.comparison_plan()
    rows = []
    amp = Plan.from_json(plan_question(DEFAULT).plan.to_json())
    rows.append(check("plan", amp.graph.layers == (("lookup_01",), ("estimate_01",), ("simulate_01",))
                      and plan.graph.layers == (("rc_a", "rc_b"), ("compare",))))
    run = StepRun(plan_question("仿真 RC 低通，R=1kΩ，C=1uF").plan)

    async def single(step, inputs):
        return step.arguments["resistance_ohm"]

    await schedule(run, single)
    rows.append(check("single", run.results() == {"simulate_01": 1000}))

    a, b, _ = plan.steps
    run = StepRun(Plan([a, b, PlanStep("child", RC, b.arguments, depends_on=("rc_b",))]))
    release = asyncio.Event()
    order = []

    async def stagger(step, inputs):
        if step.step_id == "rc_a":
            await release.wait()
        if step.step_id == "child":
            release.set()
        order.append(step.step_id)
        return 1

    await schedule(run, stagger, max_concurrency=2, workflow_timeout=3)
    rows.append(check("refill", order == ["rc_b", "child", "rc_a"], order=order))
    for mode in ("branch_failure", "step_timeout", "workflow_timeout"):
        run = StepRun(plan)

        async def fault(step, inputs):
            if step.step_id == "rc_a":
                if mode == "branch_failure":
                    raise ToolExecutionError("injected")
                await asyncio.Future()
            return 1

        await schedule(run, fault, step_timeout=0.05 if mode == "step_timeout" else None,
                       workflow_timeout=0.1 if mode == "workflow_timeout" else 3)
        reason = "ToolExecutionError" if mode == "branch_failure" else mode
        expected = {} if mode == "workflow_timeout" else {"rc_b": 1}
        rows.append(check(mode, run.results() == expected and run.record("rc_a").reason == reason
                          and run.record("compare").status == "skipped", outcome=run.outcome))

    store = BatchCheckpoint(cache, plan)
    store.claim("rc_a", "a"*32)
    try:
        with patch.object(rc_batch, "_measure", side_effect=AssertionError("离线禁止分发")):
            await rc_batch.run_comparison(cache, resume=store.batch)
    except AgentError as exc:
        blocked = "spice_unknown" in str(exc)
    else:
        blocked = False
    rows.append(check("unknown_blocked", blocked))
    return rows


def valid(run):
    data = run.results()
    if run.outcome != "completed":
        return False
    a, b = data["rc_a"], data["rc_b"]
    return (a["status"] == b["status"] == "passed"
            and a["files"]["markdown"] != b["files"]["markdown"]
            and math.isclose(a["interpolated_hz"], 159.155, rel_tol=0.001)
            and math.isclose(b["interpolated_hz"], 79.577, rel_tol=0.001)
            and math.isclose(data["compare"]["ratio"], 2, rel_tol=0.001))


async def live(cache, repeats):
    rows = []
    dispatch = MCPClient.dispatch
    calls = []

    async def count(client, fn, **kwargs):
        calls.append(fn["name"])
        return await dispatch(client, fn, **kwargs)

    with patch.object(MCPClient, "dispatch", count):
        samples = {1: [], 2: []}
        for i in range(repeats):
            for jobs in ((1, 2) if i % 2 == 0 else (2, 1)):
                calls.clear()
                start = perf_counter()
                run = await rc_batch.run_comparison(cache, max_concurrency=jobs)
                elapsed = round((perf_counter() - start) * 1000)
                samples[jobs].append(elapsed)
                rows.append(check(f"jobs_{jobs}_{i+1}", valid(run) and calls == [RC, RC],
                                  elapsed_ms=elapsed, dispatches=len(calls)))

        measure = rc_batch._measure

        async def interrupt(folder, step, store):
            if step.step_id == "rc_b":
                raise TimeoutError("before claim")
            return await measure(folder, step, store)

        ids = []
        calls.clear()
        with patch.object(rc_batch, "_measure", interrupt):
            first = await rc_batch.run_comparison(cache, checkpoint=True, on_batch=ids.append)
        counts = [len(calls)]
        second = await rc_batch.run_comparison(cache, resume=ids[0])
        counts.append(len(calls))
        third = await rc_batch.run_comparison(cache, resume=ids[0])
        counts.append(len(calls))
        rows.append(check("resume", first.outcome == "partial" and valid(second) and valid(third)
                          and second.results() == third.results() and counts == [1, 2, 2]
                          and second.record("rc_a").reason == "restored", cumulative_dispatches=counts))

        async def lost(client, fn, **kwargs):
            data = await count(client, fn, **kwargs)
            if len(calls) == 2:
                raise MCPTransientError("injected after real reply")
            return data

        calls.clear()
        with patch.object(MCPClient, "dispatch", lost):
            partial = await rc_batch.run_comparison(cache, checkpoint=True, on_batch=ids.append)
        try:
            await rc_batch.run_comparison(cache, resume=ids[-1])
        except AgentError as exc:
            blocked = "spice_unknown" in str(exc)
        else:
            blocked = False
        rows.append(check("lost_reply", partial.outcome == "partial" and blocked and calls == [RC, RC],
                          dispatches=len(calls)))
    return rows, {str(j): median(times) for j, times in samples.items()}


async def evaluate(real=False, repeats=3):
    with TemporaryDirectory() as folder:
        cache = Path(folder)
        rows = await offline(cache)
        timings = {}
        if real:
            extra, timings = await live(cache, repeats)
            rows.extend(extra)
    return dict(live=real, passed=sum(r["passed"] for r in rows), total=len(rows),
                median_ms=timings, cases=rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if args.repeats < 1:
        parser.error("重复次数必须为正整数")
    result = asyncio.run(evaluate(args.live, args.repeats))
    text = json.dumps(result, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf8")
    print(text)
    return int(result["passed"] != result["total"])


if __name__ == "__main__":
    raise SystemExit(main())
