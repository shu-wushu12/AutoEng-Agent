"""调度两组内置 RC 仿真，在两份报告都通过核验后比较截止频率。"""

import argparse
import asyncio
import json
import sqlite3
import time
from pathlib import Path

from anyio import BrokenResourceError, ClosedResourceError

from .core.executor import execute_rc
from .core.scheduler import schedule, validate_budgets
from .core.step_run import StepRun
from .exceptions import AgentError
from .mcp_client import MCPTransientError, connect_mcp
from .rc_checkpoint import BatchCheckpoint
from .mcp_router import Router, spice_parameters
from .plan import COMPARE_RC, Plan, PlanStep
from .workflow import RC


def comparison_plan():
    return Plan([
        PlanStep("rc_a", RC, {"resistance_ohm": 1000, "capacitance_farad": 1e-6}),
        PlanStep("rc_b", RC, {"resistance_ohm": 2000, "capacitance_farad": 1e-6}),
        PlanStep("compare", COMPARE_RC, sources={"left": "rc_a", "right": "rc_b"}),
    ])


async def _write(operation, *args):
    """线程中的事务不会随协程取消而停止。退出前等待提交或回滚。"""
    task = asyncio.create_task(asyncio.to_thread(operation, *args))
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.gather(task, return_exceptions=True)
        raise


async def _measure(cache, step, checkpoint=None):
    router = Router()
    report_id = router.journal.run_id
    params = spice_parameters(cache)
    params.args.extend(["--report-id", report_id])
    args = dict(step.arguments)
    function = {"name": RC, "arguments": json.dumps(args, allow_nan=False)}
    connected = False
    for attempt in range(2):
        try:
            async with connect_mcp(params, timeout=45) as client:
                connected = True
                router.register("spice", client)
                router.select("spice", RC)
                if checkpoint:
                    await _write(checkpoint.claim, step.step_id, report_id)
                try:
                    data, _ = await execute_rc(router, cache, function, args["resistance_ohm"],
                                               args["capacitance_farad"])
                except (KeyError, TypeError, ValueError) as exc:
                    raise AgentError("RC 回执格式异常") from exc
                if checkpoint:
                    await _write(checkpoint.save, step.step_id, report_id, data)
                return data
        except ExceptionGroup as exc:
            # SDK 取消初始化时，stdio 读取协程可能在管道关闭后才收到回复。
            _, other = exc.split((BrokenResourceError, ClosedResourceError))
            if other is not None:
                raise
            if asyncio.current_task().cancelling():
                raise asyncio.CancelledError from exc
            raise AgentError(f"MCP 管道关闭，报告 ID {report_id}") from exc
        except MCPTransientError as exc:
            if connected:
                raise AgentError(f"仿真回执不确定，禁止重放，报告 ID {report_id}") from exc
            if attempt:
                raise
            await asyncio.sleep(0.2)  # 只重试一次连接，仍计入同一个步骤预算


async def run_comparison(cache, trace=None, *, max_concurrency=1, step_timeout=60,
                         workflow_timeout=300, checkpoint=False, resume=None, on_batch=None):
    validate_budgets(step_timeout, workflow_timeout)
    run = StepRun(comparison_plan())
    store = None
    if checkpoint or resume is not None:
        store = await asyncio.to_thread(BatchCheckpoint, cache, run.plan, resume)
        if on_batch:
            on_batch(store.batch)
        if resume is not None:
            saved = await asyncio.to_thread(store.verified)
            for key, result in saved.items():
                run.restore(key, result)

    async def execute(step, inputs):
        if step.tool == RC:
            if store:
                return await _measure(cache, step, store)
            return await _measure(cache, step)
        if step.tool == COMPARE_RC:
            left = inputs["left"]["interpolated_hz"]
            right = inputs["right"]["interpolated_hz"]
            return {"ratio": left / right}
        raise AgentError("不支持的批量步骤")

    await schedule(run, execute, trace, max_concurrency=max_concurrency,
                   step_timeout=step_timeout, workflow_timeout=workflow_timeout)
    return run


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(".autoeng-cache"))
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--jobs", "-j", type=int, choices=(1, 2), default=1,
                        help="同时执行的步骤数上限，默认 1，双 RC 可设为 2")
    parser.add_argument("--step-timeout", type=float, default=60, help="每个步骤的秒数预算，默认 60")
    parser.add_argument("--workflow-timeout", type=float, default=300, help="整个调度循环的秒数预算，默认 300")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--checkpoint", action="store_true", help="新建可恢复的双 RC 批次")
    mode.add_argument("--resume", metavar="ID", help="核对检查点，仅补跑未分发的步骤")
    parser.add_argument("--run", action="store_true", help="启动 ngspice 并生成两份报告，默认只预览")
    args = parser.parse_args(argv)
    if (args.checkpoint or args.resume is not None) and not args.run:
        parser.error("检查点或恢复需要显式 --run")
    try:
        validate_budgets(args.step_timeout, args.workflow_timeout)
    except ValueError as exc:
        parser.error(str(exc))
    if not args.run:
        print("仅预览，未执行")
        print(comparison_plan().to_json())
        return
    started = time.perf_counter()

    def show_batch(batch):
        print(f"RC 批次 ID {batch}", flush=True)

    try:
        run = asyncio.run(run_comparison(
            args.cache.resolve(), print if args.trace else None, max_concurrency=args.jobs,
            step_timeout=args.step_timeout, workflow_timeout=args.workflow_timeout,
            checkpoint=args.checkpoint, resume=args.resume, on_batch=show_batch,
        ))
    except (AgentError, sqlite3.Error, OSError, ValueError) as exc:
        raise SystemExit(f"批次停止，{exc}") from exc
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    if args.trace:
        print(f"并发上限 {args.jobs}，批次耗时 {time.perf_counter() - started:.3f} 秒")
    for step in run.plan.steps:
        row = run.record(step.step_id)
        print(step.step_id, row.status, row.reason)
        if row.result is None:
            if step.tool == RC and row.status == "failed":
                print("  未获得可核验结果，请先核对分发记录和报告，勿盲目重放。")
            continue
        if step.tool == RC:
            print(f"  {row.result['interpolated_hz']:.8g} Hz，{row.result['status']}")
            print("  报告", row.result["files"]["markdown"])
        else:
            print(f"  截止频率比 A/B = {row.result['ratio']:.6g}")
    print("工作流", run.outcome)
    if run.outcome != "completed":
        raise SystemExit(2 if run.outcome == "partial" else 1)


if __name__ == "__main__":
    main()
