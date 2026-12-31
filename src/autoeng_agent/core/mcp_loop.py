"""异步 MCP Agent。模型请求动作，宿主保存本次任务的证据、单位和依赖关系。"""

import asyncio
import json
import math
from dataclasses import replace
from pathlib import Path

from ..config import load_settings
from ..exceptions import (
    AgentError, MaxRoundsExceededError, ModelResponseError, RetryLimitExceededError,
    ToolArgumentError, ToolExecutionError,
)
from ..llm.ollama import chat
from ..mcp_client import MCPClientError
from ..mcp_router import connect_services
from ..rc import rc_cutoff_hz
from ..tools.bandwidth import CALC, SCHEMA, Goal, checked_estimate
from ..tools.datasheet import parse_query, render
from ..tools.simulation import parse_experiment
from .loop import history_reply
from .reliability import Policy, RunTrace

LOOKUP = "mcp_lookup_datasheet"
AMP = "mcp_simulate_lm358b_amplifier"
RC = "mcp_simulate_rc_lowpass"
GBW_QUERY = "LM358B 在 25°C 的典型 GBW 是多少 MHz？"
DEFAULT = "请查阅 LM358B 官方数据手册，估算增益为 10 的同相放大器闭环带宽，再使用 SPICE 验证，并分析理论与仿真的偏差。"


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


class Task:
    def __init__(self, question, goal, router, cache):
        self.router, self.cache, self.goal = router, cache, goal
        self.evidence = self.estimate = None
        self.status = "completed"
        self.query = question
        self.tools = []
        self.prompt = "每轮只请求一个工具。必须使用工具，遇到 error 按反馈修正，不能编造测量值。"
        if isinstance(goal, Goal):
            self.query = GBW_QUERY
            self.tools = [router.select("datasheet", LOOKUP), SCHEMA]
            self.prompt += (f"先调用 {LOOKUP}，question 逐字传入「{self.query}」。"
                            f"然后 {CALC}({{}})。")
            if "spice" in router.offline:
                self.prompt += "仿真服务不可用，完成理论估算即可。"
            else:
                self.tools.append(router.select("spice", AMP))
                self.prompt += f"最后 {AMP}({{}})。"
        elif isinstance(goal, tuple):
            self.tools = [router.select("spice", RC)]
            self.prompt += f"电阻 {goal[0]} Ω，电容 {goal[1]} F。"
        elif goal == "datasheet":
            self.tools = [router.select("datasheet", LOOKUP)]
            self.prompt += "question 逐字复制用户原题。"
        else:
            self.tools = [s for n, s in router.schemas.items() if router.routes[n][0] == "engineering"]
            if not self.tools:
                raise MCPClientError("engineering 不可用，无法完成直流计算")
            self.prompt += "先计算依赖量，使用完整精度。完成后用中文简答并标单位。"

    def partial(self, reason):
        self.status = "partial"
        return (f"部分完成。{reason}\n{render(self.evidence)}\n"
                f"理论带宽 {self.estimate['bandwidth_hz']/1000:g} kHz，未获得可核验的仿真结果。")

    @property
    def needed(self):
        if self.goal == "dc":
            return None
        if isinstance(self.goal, tuple):
            return RC
        if self.evidence is None:
            return LOOKUP
        return CALC if self.estimate is None else AMP

    async def step(self, function):
        """返回给下一轮的工具回执，以及可选的最终答案。"""
        name = function["name"]
        if self.needed and name != self.needed:
            raise ToolArgumentError(f"前置条件未满足或重复请求，请调用 {self.needed}")
        if name not in [t["function"]["name"] for t in self.tools]:
            raise ToolArgumentError("本任务没有该工具")
        if self.goal == "dc":
            return await self.router.dispatch(function), None
        try:
            if not isinstance(function["arguments"], str):
                raise TypeError
            args = json.loads(function["arguments"])
        except (ValueError, TypeError) as exc:
            raise ToolArgumentError("请传 JSON 对象字符串") from exc

        if name == LOOKUP:
            if args != {"question": self.query}:
                raise ToolArgumentError(f"请逐字传入 question={self.query}")
            evidence = (await self.router.dispatch(function))["datasheet"]
            if evidence["status"] != "verified" or self.goal == "datasheet":
                if evidence["status"] != "verified":
                    self.status = "insufficient"
                return evidence, render(evidence)
            ref = evidence["citation"]
            if (ref["document"] != "SLOS068AB" or ref["page"] != 6 or ref["section"] != "5.5"
                    or evidence["condition"] or evidence["default_temperature"]):
                raise AgentError("查表来源或工况不符合本次带宽估算")
            self.evidence = evidence
            return {"status": "verified", "part": evidence["part"], "symbol": evidence["symbol"],
                    "next": CALC}, None

        if name == RC:
            r, c = self.goal
            if (args != {"resistance_ohm": r, "capacitance_farad": c}
                    or any(isinstance(v, bool) for v in args.values())):
                raise ToolArgumentError(f"保持原题电阻 {r} Ω、电容 {c} F")
            data = await self.router.dispatch(function)
            verify_rc(data, r, c)
            return data, (f"RC 截止频率 {data['interpolated_hz']:.8g} Hz，{data['status']}。"
                          f"\n报告文件 {report_path(data, self.cache, self.router.journal.run_id)}")

        if args != {}:
            raise ToolArgumentError(f"{name} 只接收空对象 {{}}")
        if name == CALC:
            try:
                self.estimate = checked_estimate(self.goal, self.evidence)
            except ValueError as exc:
                raise AgentError("GBW 证据或单位不符合要求，未执行仿真") from exc
            if "spice" in self.router.offline:
                return self.estimate, self.partial("SPICE 离线，未执行仿真。")
            return {**self.estimate, "next": AMP}, None

        ref = self.evidence["citation"]
        handoff = {**self.estimate, **{k: ref[k] for k in ("sha256", "page", "row")}}
        try:
            data = await self.router.dispatch(function, meta={"autoeng/estimate": handoff})
        except (MCPClientError, ToolExecutionError) as exc:
            if isinstance(exc, ToolExecutionError) and "evidence:" in str(exc):
                raise AgentError("SPICE 拒绝了查表证据，请核对参数表版本") from exc
            return {}, self.partial("SPICE 调用失败，报告状态未确认，未自动重放。")
        verify_amp(data, self.estimate)
        path = report_path(data, self.cache, self.router.journal.run_id)
        return data, (
            f"{render(self.evidence)}\n"
            f"理论带宽 {self.estimate['gbw_hz']:.12g} Hz / 10 = {self.estimate['bandwidth_hz']/1000:g} kHz。\n"
            f"ngspice 测量 {data['ngspice_hz']/1000:.3f} kHz，Python 插值 "
            f"{data['interpolated_hz']/1000:.6f} kHz，偏差 {data['deviation_percent']:+.2f}%。\n"
            "单主极点估算忽略了更复杂的频率响应及负载影响。该偏差不能判定实物合格。\n"
            f"报告文件 {path}"
        )


async def agent_loop(question, task, settings, trace=None, *, deadline=None):
    messages = [{"role": "system", "content": task.prompt}, {"role": "user", "content": question}]
    retries = 0
    successful = False
    for turn in range(1, settings.max_rounds + 1):
        timeout = settings.timeout
        if deadline is not None:
            remaining = deadline.when() - asyncio.get_running_loop().time()
            timeout = min(timeout, max(1, math.ceil(remaining)))
        task.router.journal.emit("model", turn=turn, timeout_s=timeout)
        try:
            async with asyncio.timeout(timeout):
                reply = await asyncio.to_thread(chat, messages.copy(), tools=task.tools,
                                                settings=replace(settings, timeout=timeout),
                                                reasoning_effort="none")
        except TimeoutError as exc:
            raise AgentError("模型单轮等待超时") from exc
        calls = reply.get("tool_calls")
        if calls is not None and not isinstance(calls, list):
            raise ModelResponseError("tool_calls 必须是列表")
        if not calls:
            content = reply.get("content")
            if successful and task.needed is None and isinstance(content, str) and content.strip():
                return content
            error = f"请先调用 {task.needed or '工程计算工具'}，任务尚未完成"
            messages.append({"role": "system", "content": error})
        else:
            ids = set()
            for call in calls:
                if not isinstance(call, dict):
                    raise ModelResponseError("工具请求必须是对象")
                cid, fn = call.get("id"), call.get("function")
                if (not isinstance(cid, str) or not cid or cid in ids or not isinstance(fn, dict)
                        or not isinstance(fn.get("name"), str) or "arguments" not in fn):
                    raise ModelResponseError("工具 ID 缺失或重复，或函数格式错误")
                ids.add(cid)
            messages.append(history_reply(reply))
            error = None
            for call in calls:
                fn = call["function"]
                tool = fn["name"] if fn["name"] in task.router.routes or fn["name"] == CALC else "unknown"
                task.router.journal.emit("requested", turn=turn, tool=tool)
                try:
                    if len(calls) > 1:
                        raise ToolArgumentError("本轮全部未执行，每轮只请求一个工具")
                    if trace:
                        trace(f"第 {turn} 轮请求 → {fn['name']}")
                    receipt, answer = await task.step(fn)
                except (ToolArgumentError, ToolExecutionError) as exc:
                    # 仿真可能已产生文件，不能在执行失败后盲目重放。
                    if isinstance(exc, ToolExecutionError) and task.goal != "dc":
                        raise
                    error = str(exc)
                    receipt, answer = {"error": error}, None
                if answer is not None:
                    return answer
                messages.append({"role": "tool", "tool_call_id": call["id"],
                                 "content": json.dumps(receipt, ensure_ascii=False, allow_nan=False)})
            successful = error is None
        if error:
            task.router.journal.emit("feedback", turn=turn, corrections_used=retries)
            if trace:
                trace(f"第 {turn} 轮反馈 → {error}")
            if retries >= settings.max_retries:
                raise RetryLimitExceededError(f"已用完 {settings.max_retries} 次纠错机会")
            retries += 1
    raise MaxRoundsExceededError(f"达到 {settings.max_rounds} 轮上限，任务未完成")


async def _execute(question, cache, settings, trace, policy, journal, deadline):
    if "仿真" in question or "spice" in question.lower():
        goal = parse_experiment(question)
        if isinstance(goal, str):
            return goal, "unsupported"
    elif "lm" in question.lower() or "数据手册" in question:
        query = parse_query(question)
        if isinstance(query, str):
            return query, "unsupported"
        goal = "datasheet"
    else:
        goal = "dc"
    async with connect_services(cache, settings, degrade=True, policy=policy, journal=journal) as router:
        if trace:
            for service in sorted(router.offline):
                trace(f"{service} 离线")
            for name, (service, _) in router.routes.items():
                trace(f"{service} → {name}")
        task = Task(question, goal, router, cache)
        answer = await agent_loop(question, task, settings, trace, deadline=deadline)
        return answer, task.status


async def run_mcp_agent(question, *, cache=None, settings=None, trace=None, policy=None, journal=None):
    cache = Path(cache or ".autoeng-cache").resolve()
    settings = settings or load_settings()
    policy = policy or Policy()
    journal = journal or RunTrace()
    journal.emit("started", budget_s=policy.task_timeout)
    deadline = asyncio.timeout(policy.task_timeout)
    try:
        async with deadline:
            answer, status = await _execute(question, cache, settings, trace, policy, journal, deadline)
    except asyncio.CancelledError:
        journal.emit("cancelled")
        raise
    except Exception as exc:
        if deadline.expired():
            journal.emit("timed_out")
            raise AgentError("任务总时间预算耗尽，已停止等待") from exc
        journal.emit("failed", error=type(exc).__name__)
        raise
    journal.emit(status)
    return answer
