"""执行内置单工况计划。模型请求和宿主自动推进共用相同的校验与分发路径。"""

import asyncio
import json
import math
from pathlib import Path

from ..exceptions import AgentError, ToolArgumentError, ToolExecutionError
from ..mcp_client import MCPClientError
from ..plan import GBW_QUERY, PlannedSimulation
from ..projects import Evidence, report_digest, verified_gbw_row
from ..rc import rc_cutoff_hz
from ..tools.bandwidth import CALC, SCHEMA, checked_estimate
from ..tools.datasheet import parse_query, render, verified_result
from ..workflow import AMP, LOOKUP, RC
from .step_run import StepRun, StepStatus


def report_path(data, cache, run_id):
    """只接受当前缓存下同一份报告的三个完整文件。"""
    root = (cache / "reports").resolve()
    path = Path(data["files"]["markdown"]).resolve()
    if path.parent != root / run_id:
        raise AgentError("报告不属于本次任务")
    for key, filename in [("markdown", "report.md"), ("csv", "sweep.csv"), ("png", "bode.png")]:
        file = Path(data["files"][key]).resolve()
        if file != path.parent / filename or not file.is_file() or not file.stat().st_size:
            raise AgentError("报告文件缺失或位置异常")
    return path


def verify_rc(data, r, c):
    """独立检查回包是否对应原题、同一交点与固定的 0.1% 容差。"""
    theory = rc_cutoff_hz(r, c)
    hz = data["interpolated_hz"]
    delta = 100 * (hz / theory - 1)
    expected = "passed" if abs(delta) <= 0.1 else "out_of_tolerance"
    if not (data["resistance_ohm"] == r and data["capacitance_farad"] == c
            and data["theoretical_hz"] == theory and data["tolerance_percent"] == 0.1
            and math.isfinite(hz) and hz > 0 and math.isclose(hz, data["ngspice_hz"], rel_tol=1e-4)
            and math.isclose(delta, data["deviation_percent"], abs_tol=1e-8)
            and data["status"] == expected):
        raise AgentError("RC 工况、交点或容差核验失败")


def verify_amp(data, estimate):
    hz = data["interpolated_hz"]
    theory = estimate["bandwidth_hz"]
    delta = 100 * (hz / theory - 1)
    if not (data["status"] == "measured" and data.get("evidence_checked") is True
            and data["gbw_hz"] == estimate["gbw_hz"]
            and data["theoretical_hz"] == theory and math.isfinite(hz) and hz > 0
            and math.isclose(hz, data["ngspice_hz"], rel_tol=1e-4)
            and math.isclose(delta, data["deviation_percent"], abs_tol=1e-8)):
        raise AgentError("跨服务带宽或交点核验失败，不采纳该报告")


async def execute_rc(router, cache, function, r, c):
    """单工况和批量调度共用测量、工况与报告归属检查。"""
    data = await router.dispatch(function)
    verify_rc(data, r, c)
    path = report_path(data, cache, router.journal.run_id)
    router.journal.report_verified = True
    return data, path


class SimulationExecutor:
    def __init__(self, planned: PlannedSimulation, router, cache):
        self.goal, self.plan = planned.goal, planned.plan
        self.router, self.cache = router, cache
        self.steps = StepRun(self.plan)
        self.status = "completed"
        self.tools = self._select_tools()

    def _select_tools(self):
        """按拓扑顺序核对工具归属，恢复时不再要求查表服务在线。"""
        cp = self.router.journal.checkpoint
        tools = []
        for node in self.plan.graph.order:
            if node.tool == CALC:
                tools.append(SCHEMA)
            elif node.tool == LOOKUP and cp and cp.stage != "ready":
                continue
            elif node.tool == AMP and "spice" in self.router.offline:
                continue  # 允许返回理论估算
            else:
                tools.append(self.router.select(node.executor, node.tool))
        return tools

    def partial(self, reason, evidence, estimate):
        self.status = "partial"
        return (f"部分完成。{reason}\n{render(evidence)}\n"
                f"理论带宽 {estimate['bandwidth_hz']/1000:g} kHz，未获得可核验的仿真结果。")

    async def advance(self, event):
        journal = self.router.journal
        if journal.checkpoint:
            journal.emit(event)
            await journal.flush()
            if journal.checkpoint.pause_after == event:
                self.status = "partial"
                return f"已按要求暂停在 {event}，未发送仿真。恢复 ID {journal.run_id}"

    def check_project(self, evidence):
        estimate = checked_estimate(self.goal, evidence)
        project = self.router.journal.project
        if project:
            ref = evidence["citation"]
            if Evidence(ref["sha256"], ref["row"], estimate["gbw_hz"]) != project.evidence:
                raise AgentError("查表来源与项目修订不一致，未执行仿真")
        return estimate

    async def run(self, trace=None):
        """宿主逐步推进，遇到暂停、部分完成或最终报告时立即返回。"""
        for _ in self.plan.steps:
            current = self.planned_step()
            if current is None:
                break
            if trace:
                trace(f"计划步骤 {current.step_id} → {current.tool}")
            arguments = json.dumps(dict(current.arguments), ensure_ascii=False)
            _, answer = await self.step({"name": current.tool, "arguments": arguments})
            if answer is not None:
                return answer
        raise ToolArgumentError("没有就绪步骤，禁止重复调用")

    async def resume(self, stage, trace):
        if stage not in ("lookup_done", "estimate_done"):
            raise AgentError("此检查点不允许接续仿真")
        row = await asyncio.to_thread(verified_gbw_row, self.cache)
        if row is None:
            raise AgentError("无法从当前手册重建查表证据")
        evidence = verified_result(row, parse_query(GBW_QUERY))
        estimate = self.check_project(evidence)
        self.steps.restore(self.planned_step().step_id, evidence)
        if stage == "estimate_done":
            self.steps.restore(self.planned_step().step_id, estimate)
        self.router.journal.emit("restored")
        if trace:
            trace(f"恢复 {stage}，已重新核验本地手册")
        if stage == "estimate_done" and "spice" in self.router.offline:
            return self.offline(evidence, estimate)
        return await self.run(trace)

    def offline(self, evidence, estimate):
        self.steps.skip(self.planned_step().step_id, "spice_offline")
        return self.partial("SPICE 离线，未执行仿真。", evidence, estimate)

    def plan_results(self):
        return self.steps.results()

    def planned_step(self):
        ready = self.steps.ready_steps()
        return ready[0] if ready else None

    @property
    def needed(self):
        current = self.planned_step()
        return current.tool if current else None

    async def step(self, function):
        """返回给下一轮的工具回执，以及可选的最终答案。"""
        name = function["name"]
        current = self.planned_step()
        if current is None:
            raise ToolArgumentError("没有就绪步骤，禁止重复调用")
        if name != current.tool:
            raise ToolArgumentError(f"前置条件未满足或重复请求，请调用 {current.tool}")
        try:
            if not isinstance(function["arguments"], str):
                raise TypeError
            args = json.loads(function["arguments"])
        except (ValueError, TypeError) as exc:
            raise ToolArgumentError("请传 JSON 对象字符串") from exc

        # 拒绝越序或错误参数时尚未执行，模型可以修正请求。
        if args != current.arguments or (name == RC and any(isinstance(v, bool) for v in args.values())):
            if name == LOOKUP:
                raise ToolArgumentError(f"请逐字传入 question={GBW_QUERY}")
            if name == RC:
                raise ToolArgumentError(f"保持原题电阻 {self.goal[0]} Ω、电容 {self.goal[1]} F")
            raise ToolArgumentError(f"{name} 只接收空对象 {{}}")

        key = current.step_id
        inputs = self.plan.resolve_inputs(key, self.plan_results()) if current.sources else {}
        self.steps.start(key)
        try:
            return await self._execute_step(key, function, inputs)
        except (Exception, asyncio.CancelledError) as exc:
            # 已核验的产物不因随后检查点写入失败而变成未执行。
            if self.steps.record(key).status == StepStatus.RUNNING:
                self.steps.fail(key, type(exc).__name__)
            raise

    async def _execute_step(self, key, function, inputs):
        name = function["name"]
        if name == LOOKUP:
            evidence = (await self.router.dispatch(function))["datasheet"]
            if evidence["status"] != "verified":
                self.steps.fail(key, "insufficient")
                self.status = "insufficient"
                return evidence, render(evidence)
            ref = evidence["citation"]
            if (ref["document"] != "SLOS068AB" or ref["page"] != 6 or ref["section"] != "5.5"
                    or evidence["condition"] or evidence["default_temperature"]):
                raise AgentError("查表来源或工况不符合本次带宽估算")
            if self.router.journal.checkpoint:
                self.check_project(evidence)
            self.steps.succeed(key, evidence)
            return {"status": "verified", "part": evidence["part"], "symbol": evidence["symbol"],
                    "next": self.needed}, await self.advance("lookup_done")

        if name == RC:
            data, path = await execute_rc(self.router, self.cache, function, *self.goal)
            self.steps.succeed(key, data)
            return data, (f"RC 截止频率 {data['interpolated_hz']:.8g} Hz，{data['status']}。"
                          f"\n报告文件 {path}")

        evidence = inputs["evidence"]
        if name == CALC:
            try:
                estimate = self.check_project(evidence)
            except ValueError as exc:
                raise AgentError("GBW 证据或单位不符合要求，未执行仿真") from exc
            self.steps.succeed(key, estimate)
            paused = await self.advance("estimate_done")
            if paused:
                return estimate, paused
            if "spice" in self.router.offline:
                return estimate, self.offline(evidence, estimate)
            return {**estimate, "next": self.needed}, None

        if name != AMP:
            raise AgentError("未知仿真步骤")
        estimate = inputs["estimate"]
        ref = evidence["citation"]
        handoff = {**estimate, **{k: ref[k] for k in ("sha256", "page", "row")}}
        await self.advance("spice_unknown")
        try:
            data = await self.router.dispatch(function, meta={"autoeng/estimate": handoff})
        except (MCPClientError, ToolExecutionError) as exc:
            if isinstance(exc, ToolExecutionError) and "evidence:" in str(exc):
                raise AgentError("SPICE 拒绝了查表证据，请核对参数表版本") from exc
            self.steps.fail(key, "spice_unknown")
            return {}, self.partial("SPICE 调用失败，报告状态未确认，未自动重放。", evidence, estimate)
        verify_amp(data, estimate)
        path = report_path(data, self.cache, self.router.journal.run_id)
        if self.router.journal.project:
            digest = await asyncio.to_thread(report_digest, self.cache, self.router.journal.run_id)
            self.router.journal.project_result = (data["ngspice_hz"], data["interpolated_hz"], digest)
        self.steps.succeed(key, data)
        self.router.journal.report_verified = True
        return data, (
            f"{render(evidence)}\n"
            f"理论带宽 {estimate['gbw_hz']:.12g} Hz / 10 = {estimate['bandwidth_hz']/1000:g} kHz。\n"
            f"ngspice 测量 {data['ngspice_hz']/1000:.3f} kHz，Python 插值 "
            f"{data['interpolated_hz']/1000:.6f} kHz，偏差 {data['deviation_percent']:+.2f}%。\n"
            "单主极点估算忽略了更复杂的频率响应及负载影响。该偏差不能判定实物合格。\n"
            f"报告文件 {path}"
        )
