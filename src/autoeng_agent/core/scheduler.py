"""单个调度循环管理 StepRun，限制同时在途的异步任务数量。"""

import asyncio
import math

from ..exceptions import AgentError, AutoEngError
from .step_run import StepRun, StepStatus


def validate_budgets(step_timeout, workflow_timeout):
    for value in (step_timeout, workflow_timeout):
        if value is not None and (type(value) not in (float, int) or not math.isfinite(value) or value <= 0):
            raise ValueError("时间预算必须是有限正数，单位为秒")


async def schedule(run: StepRun, execute, trace=None, *, max_concurrency=1,
                   step_timeout=None, workflow_timeout=None):
    """按空位启动就绪节点。业务失败只阻断依赖分支，取消或程序错误停止整批。"""
    if type(max_concurrency) is not int or max_concurrency < 1:
        raise ValueError("并发上限必须为正整数")
    if any(run.record(s.step_id).status == StepStatus.RUNNING for s in run.plan.steps):
        raise AgentError("已有步骤运行中，不能重复调度")

    validate_budgets(step_timeout, workflow_timeout)
    loop = asyncio.get_running_loop()
    deadline = None if workflow_timeout is None else loop.time() + workflow_timeout
    expired = False

    async def invoke(step, inputs):
        async with asyncio.timeout(step_timeout):
            result = await execute(step, inputs)
            # 回调可能捕获取消后返回兜底值。交还给超时上下文区分单步超时和外部取消。
            if asyncio.current_task().cancelling():
                raise asyncio.CancelledError
            return result

    active = {}  # Task → step_id，只有调度器写入步骤状态

    def finish(task):
        key = active.pop(task)
        try:
            run.succeed(key, task.result())
        except (AutoEngError, OSError) as exc:  # TimeoutError 也是 OSError
            run.fail(key, "step_timeout" if isinstance(exc, TimeoutError) else type(exc).__name__)
            if trace:
                trace(f"{key} 失败，{str(exc) or type(exc).__name__}")
        except (Exception, asyncio.CancelledError) as exc:
            reason = "workflow_timeout" if expired and task.cancelled() else type(exc).__name__
            run.fail(key, reason)
            raise

    try:
        while run.outcome == "incomplete":
            if deadline is not None and loop.time() >= deadline:
                expired = True
                break
            ready = run.ready_steps()
            slots = max_concurrency - len(active)
            selected = ready[:slots]
            if trace and selected:
                names = ", ".join(s.step_id for s in selected)
                trace(f"就绪 {[s.step_id for s in ready]} → 执行 {names}")
            for step in selected:
                if deadline is not None and loop.time() >= deadline:
                    expired = True
                    break
                key = step.step_id
                inputs = run.plan.resolve_inputs(key, run.results())
                run.start(key)
                try:
                    task = asyncio.create_task(invoke(step, inputs), name=key)
                except Exception as exc:
                    run.fail(key, type(exc).__name__)
                    raise
                active[task] = key

            if expired:
                break
            if not active:
                raise AgentError("工作流尚未结束，但没有可调度步骤")
            remaining = None if deadline is None else max(0, deadline - loop.time())
            done, _ = await asyncio.wait(active, timeout=remaining, return_when=asyncio.FIRST_COMPLETED)
            if not done:
                expired = True
                break
            for task in done:
                finish(task)
    finally:
        # 正常完成时 active 为空。出错时先请求取消，再等待子任务退出各自的 MCP 上下文。
        if active:
            for task in active:
                task.cancel()
            await asyncio.gather(*active, return_exceptions=True)
            for task in list(active):
                try:
                    finish(task)
                except (Exception, asyncio.CancelledError):
                    # finish 已记录该步骤的异常，保留触发整批停止的原始异常。
                    continue
    if expired:
        if trace:
            trace("工作流总预算耗尽，已停止派发并回收活动任务")
        for step in run.plan.steps:
            if run.record(step.step_id).status == StepStatus.PENDING:
                run.skip(step.step_id, "workflow_timeout")
    return run.outcome
