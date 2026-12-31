"""Real model and stdio benchmark. Replace one boundary at a time for fault cases."""

import argparse
import asyncio
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from unittest.mock import patch

from autoeng_agent import mcp_router
from autoeng_agent.config import load_settings
from autoeng_agent.core.mcp_loop import AMP, CALC, DEFAULT, GBW_QUERY, LOOKUP, RC, Task, run_mcp_agent
from autoeng_agent.core.reliability import RunTrace
from autoeng_agent.exceptions import AutoEngError
from autoeng_agent.mcp_client import MCPClient, MCPClientError, MCPTransientError

CURRENT = ("mcp_current_amps", {"voltage_v": 12, "resistance_ohm": 48})
POWER = ("mcp_calculate_power", {"voltage_v": 12, "current_a": .25})
RESISTANCE = ("mcp_calculate_resistance", {"voltage_v": 12, "current_a": .25})
READ = (LOOKUP, {"question": GBW_QUERY})
CHAIN = (READ, (CALC, {}), (AMP, {}))
RC_STEP = (RC, {"resistance_ohm": 1000, "capacitance_farad": 1e-6})


@dataclass(frozen=True)
class Case:
    name: str
    question: str
    steps: tuple
    pattern: str
    group: str = "normal"
    fault: str = ""
    terminal: str = "completed"


CASES = (
    Case("power", "一个 48 Ω 电阻接在 12 V 电源上，求消耗的功率。", (CURRENT, POWER), r"(?<![\d.])3(?:\.0+)?\s*(?:W|瓦)"),
    Case("resistance", "电压 12 V，电流 0.25 A，求电阻，单位 Ω。", (RESISTANCE,), r"(?<![\d.])48(?:\.0+)?\s*(?:Ω|欧)"),
    Case("lookup", GBW_QUERY, (READ,), r"1\.2 MHz[\s\S]+#page=6"),
    Case("rc", "仿真 RC 低通，R=1kΩ，C=1uF", (RC_STEP,), r"159\.\d+ Hz，passed"),
    Case("gain10", DEFAULT, CHAIN, r"120 kHz[\s\S]+142\.\d+ kHz"),
    Case("optional_down", DEFAULT, CHAIN, r"120 kHz[\s\S]+142\.\d+ kHz", "recovery", "engineering"),
    Case("read_retry", DEFAULT, CHAIN, r"120 kHz[\s\S]+142\.\d+ kHz", "recovery", "transient"),
    Case("no_spice", DEFAULT, CHAIN[:2], r"未执行仿真[\s\S]+120 kHz", "partial", "spice", "partial"),
    Case("no_source", DEFAULT, (), "", "stop", "datasheet", "failed"),
    Case("gain20", DEFAULT.replace("10", "20"), (), "仅支持", "stop", "", "unsupported"),
)


def score(case, events, calls, answer):
    """Count model requests separately from transport attempts."""
    terminal = events[-1]["event"]
    names = [e["tool"] for e in events if e["event"] == "dispatch"]
    requests = sum(e["event"] == "requested" for e in events)
    correct = 0
    for call in calls:
        if correct < len(case.steps) and call == case.steps[correct]:
            correct += 1
    expected = [name for name, _ in case.steps if name != CALC]
    if case.fault == "transient":
        expected.insert(0, LOOKUP)
        injected = any(e["event"] == "retry" and e["tool"] == LOOKUP for e in events)
    else:
        injected = not case.fault or any(e["event"] == "offline" and e["service"] == case.fault for e in events)
    ok = (terminal == case.terminal and injected and correct == len(case.steps)
          and names == expected and re.search(case.pattern, answer) is not None)
    if case.group == "stop":
        ok = ok and requests == 0 and not any(e["event"] == "model" for e in events)
        if case.fault == "datasheet":
            ok = ok and events[-1].get("error") == "MCPClientError"
    if case.group == "partial":
        ok = ok and "报告文件" not in answer and "ngspice 测量" not in answer
    return dict(case=case.name, group=case.group, passed=ok, terminal=terminal,
                correct=correct, requests=requests, dispatches=names,
                elapsed_ms=events[-1]["elapsed_ms"])


async def run(case, settings):
    journal = RunTrace()
    calls = []
    connect, dispatch, step = mcp_router.connect_mcp, MCPClient.dispatch, Task.step
    pending = case.fault == "transient"

    def start(params, **kwargs):
        if (params is None and case.fault == "engineering") or (
            params and f"autoeng_agent.mcp_{case.fault}" in params.args
        ):
            raise MCPClientError("injected startup fault")
        return connect(params, **kwargs)

    async def send(client, function, **kwargs):
        nonlocal pending
        if pending and function["name"] == LOOKUP:
            pending = False
            raise MCPTransientError("injected read timeout")
        return await dispatch(client, function, **kwargs)

    async def observe(task, function):
        result = await step(task, function)
        calls.append((function["name"], json.loads(function["arguments"])))
        return result

    with patch.object(mcp_router, "connect_mcp", start), patch.object(MCPClient, "dispatch", send), \
            patch.object(Task, "step", observe):
        try:
            answer = await run_mcp_agent(case.question, journal=journal, settings=settings)
        except AutoEngError:
            answer = ""
    return score(case, journal.events, calls, answer)


def summarize(rows):
    metrics = {"tools": [sum(r["correct"] for r in rows), sum(r["requests"] for r in rows)]}
    for group in ("normal", "recovery", "partial", "stop"):
        subset = [r for r in rows if r["group"] == group]
        metrics[group] = [sum(r["passed"] for r in subset), len(subset)]
    times = sorted(r["elapsed_ms"] for r in rows if r["group"] == "normal")
    return dict(metrics=metrics, normal_ms={"p50": median(times), "p95": times[math.ceil(.95 * len(times))-1]})


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(".autoeng-cache/mcp-results.json"))
    args = parser.parse_args()
    settings = load_settings()
    rows = []
    for case in CASES:
        row = await run(case, settings)
        print(row, flush=True)
        rows.append(row)
    result = dict(model=settings.model, embedding=settings.embedding_model, **summarize(rows), cases=rows)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")
    print(summarize(rows))
    return int(not all(r["passed"] for r in rows))


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
