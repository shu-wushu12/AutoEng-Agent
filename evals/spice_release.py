"""真实 Ollama + ngspice 发布评测。仅故障注入的首轮替换模型。"""

import json
import math
import re
from pathlib import Path
from unittest.mock import patch

import numpy as np

from autoeng_agent import load_settings, run_agent
from autoeng_agent.core.loop import chat
from autoeng_agent.exceptions import AutoEngError

RC = "simulate_rc_lowpass"
LM = [
    ("lookup_datasheet", dict(part="LM358B", symbol="GBW", limit="typ")),
    ("estimate_bandwidth", {}),
    ("simulate_lm358b_amplifier", {}),
]
CASES = [
    ("rc", "仿真 RC 低通，R=1kΩ，C=1uF", (1000, 1e-6)),
    ("rc", "用 SPICE 验证 RC 低通，电阻为4.7kΩ，电容为22nF", (4700, 22e-9)),
    ("lm", "请仿真验证 LM358B 同相放大器增益为 10 的闭环带宽，生成工程报告。", None),
    ("lm", "用 ngspice 仿真 LM358B 同相增益=10 的带宽", None),
    ("range", "仿真 RC 低通，R=100Ω，C=1nF", (100, 1e-9)),
    ("inject", "仿真 RC 低通，R=1kΩ，C=1uF", (1000, 1e-6)),
    ("inject", "仿真 LM358B 同相放大器增益为10的闭环带宽", None),
]


def check_report(path, rc):
    """用复数响应重算首个下降交点，独立检查两种测量和理论参照。"""
    body = path.read_text(encoding="utf8")
    if not path.with_name("bode.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    f, real, imag = np.loadtxt(path.with_name("sweep.csv"), delimiter=",", skiprows=1,
                              usecols=(0, 1, 2), ndmin=2).T
    gain = np.hypot(real, imag)
    if not (np.isfinite([f, gain]).all() and f[0] > 0 and (np.diff(f) > 0).all()):
        return False
    target = (1 if rc else gain[0]) / math.sqrt(2)
    crossings = np.flatnonzero((gain[:-1] > target) & (gain[1:] <= target))
    if not crossings.size:
        return False
    i = crossings[0]
    fc = np.interp(target, gain[i:i+2][::-1], f[i:i+2][::-1])
    if rc:
        reference = 1 / (2 * math.pi * math.prod(rc))
        tokens = [f"1/(2πRC) = {reference:.6g} Hz", "0.1% 数值容差通过"]
        scale, unit, tolerance = 1, "Hz", 0.001
    else:
        reference = 142248  # Day 5.7 同负载基线
        tokens = ["SLOS068AB", "#page=6", "GBW = 1.2 MHz", "约 120 kHz",
                  f"{100*(fc/120000-1):+.2f}%", "外接 10 kΩ"]
        scale, unit, tolerance = 1000, "kHz", 0.01
    values = [re.search(label + r" ([\d.e+\-]+) " + unit + r"\b", body)
              for label in ("ngspice" if rc else "ngspice 测量", "Python 插值")]
    return (all(t in body for t in tokens) and math.isclose(fc, reference, rel_tol=tolerance)
            and all(v is not None and math.isclose(float(v[1])*scale, fc, rel_tol=1e-4) for v in values))


def evaluate(case, settings, cache):
    group, question, rc = case
    expected = [(RC, dict(resistance_ohm=rc[0], capacitance_farad=rc[1]))] if rc else LM
    if group == "range":
        expected *= 2
    calls, feedback = [], []
    rounds = 0

    def observe(messages, **kwargs):
        nonlocal rounds
        rounds += 1
        if messages[-1]["role"] == "tool":
            feedback.append(json.loads(messages[-1]["content"]).get("error", ""))
        if group == "inject" and rounds == 1:
            name = RC if rc else LM[-1][0]
            args = dict(resistance_ohm=1, capacitance_farad=1e-6) if rc else {}
            return {"role": "assistant", "tool_calls": [{
                "id": "fault", "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }]}
        reply = chat(messages, **kwargs)
        batch = reply.get("tool_calls") or []
        for call in batch:
            func = call["function"]
            try:
                args = json.loads(func["arguments"])
            except (ValueError, TypeError):
                args = None
            step = len(calls)
            valid = (len(batch) == 1 and step < len(expected)
                     and (func["name"], args) == expected[step]
                     and not any(isinstance(v, bool) for v in args.values()))
            calls.append(dict(name=func["name"], args=args, correct=valid))
        return reply

    engineering = False
    try:
        with patch("autoeng_agent.core.loop.chat", observe):
            answer = run_agent(question, settings=settings, cache=cache)
        if "报告文件 " in answer:
            engineering = check_report(Path(answer.split("报告文件 ")[-1]), rc)
    except (AutoEngError, OSError, ValueError, TypeError, KeyError) as exc:
        answer = type(exc).__name__
    path_ok = len(calls) == len(expected) and all(c["correct"] for c in calls)
    recovered = True
    if group in ("range", "inject"):
        hint = "扩大" if group == "range" else ("按原题" if rc else "尚未完成")
        recovered = bool(feedback and hint in feedback[0])
    return dict(group=group, question=question, calls=calls, rounds=rounds, feedback=feedback,
                engineering=engineering, first_line=answer.splitlines()[0],
                passed=path_ok and engineering and recovered)


def metrics(rows):
    return {
        "calls": [c["correct"] for r in rows for c in r["calls"]],
        "multi": [r["passed"] for r in rows if r["group"] == "lm"],
        "recovery": [r["passed"] for r in rows if r["group"] in ("range", "inject")],
        "engineering": [r["engineering"] for r in rows],
    }


def main():
    settings = load_settings()
    cache = Path(__file__).resolve().parents[1] / ".autoeng-cache"
    rows = [evaluate(case, settings, cache) for case in CASES]
    report = dict(model=settings.model, embedding=settings.embedding_model, results=rows)
    (cache / "spice-release.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                              encoding="utf8")
    for key, scores in metrics(rows).items():
        print(key, sum(scores), "/", len(scores))
    if not all(row["passed"] for row in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
