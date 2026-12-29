"""v0.2.0 发布回归。真实运行和注入的错误分开计分。"""

import json
from pathlib import Path
from unittest.mock import patch

from autoeng_agent import load_settings, run_agent
from autoeng_agent.core.loop import chat
from autoeng_agent.datasheet import build_cards, parse_pdf
from autoeng_agent.exceptions import AutoEngError
from autoeng_agent.faiss_index import FaissIndex


LOOKUP = ["lookup_datasheet"]
CHAIN = LOOKUP + ["estimate_bandwidth"]
# 期望字段来自手册及手算结果，与运行时的解析器和计算函数独立。
CASES = [
    ("lookup", "请问 LM358A 的输入偏移电压上限是多少毫伏？", LOOKUP, ["最大值 3 mV", "#page=10"]),
    ("lookup", "LM358BA 典型转换速率是多少 V/µs？", LOOKUP, ["典型值 0.5 V/µs", "#page=6"]),
    ("lookup", "LM358B 的 PSRR 上限是多少 µV/V？", LOOKUP, ["最大值 15 µV/V", "#page=6"]),
    ("lookup", "LM358 在 0℃ 至 70℃ 下的最大 VOS 是多少？", LOOKUP, ["最大值 9 mV", "0°C to 70°C", "#page=10"]),
    ("chain", "LM358BA 同相放大电路增益取 8，估算闭环带宽。", CHAIN, ["约 150 kHz", "1.2 MHz", "#page=6"]),
    ("chain", "LM358A 同相放大器增益为 4 倍，计算闭环带宽。", CHAIN, ["约 175 kHz", "0.7 MHz", "#page=10"]),
    ("chain", "估算 LM358B 同相放大器的带宽，闭环增益=16。", CHAIN, ["约 75 kHz", "1.2 MHz", "#page=6"]),
    ("missing", "LM358A 的增益带宽积下限是多少？", LOOKUP, ["资料不足"]),
    ("missing", "LM358B 的典型 PSRR 是多少 dB？", LOOKUP, ["资料不足"]),
    ("missing", "LM358BA 在 60°C 的最大输入失调电压是多少？", LOOKUP, ["资料不足"]),
    ("clarify", "LM358A 的电源抑制比是多少？", [], ["请明确"]),
    ("clarify", "LM358BA 同相放大器增益为 0.8，估算带宽。", [], ["大于或等于 1"]),
]


def grade(group, expected, tokens, calls, answer):
    path_ok = calls == expected
    answer_ok = all(token in answer for token in tokens)
    if group in ("missing", "clarify"):
        answer_ok = answer_ok and "#page=" not in answer
    return {"path_ok": path_ok, "answer_ok": answer_ok, "passed": path_ok and answer_ok}


def evaluate(case, settings, index, inject=False):
    group, question, expected, tokens = case
    calls = []
    rounds = 0

    def observe(*args, **kwargs):
        nonlocal rounds
        rounds += 1
        if inject and rounds == 1:
            return {"role": "assistant", "tool_calls": [{
                "id": "injected", "type": "function",
                "function": {"name": "estimate_bandwidth", "arguments": "{}"},
            }]}
        reply = chat(*args, **kwargs)
        for call in reply.get("tool_calls") or []:
            calls.append(call["function"]["name"])
        return reply

    with patch("autoeng_agent.core.loop.chat", observe):
        try:
            answer = run_agent(question, settings=settings, datasheet_index=index)
        except AutoEngError as exc:
            answer = type(exc).__name__
    # 注入用例必须经历至少一轮额外反馈，人工插入的请求不算模型选择。
    result = grade(group, expected, tokens, calls, answer)
    if inject:
        result["passed"] &= rounds >= 3
    return dict(group="recovery" if inject else group, question=question, calls=calls,
                rounds=rounds, first_line=answer.splitlines()[0], **result)


def main():
    cache = Path(__file__).resolve().parents[1] / ".autoeng-cache"
    settings = load_settings()
    cards = build_cards(parse_pdf(cache / "lm358.pdf"))
    index = FaissIndex(cards, cache / "lm358-pdf.idx", settings=settings)
    rows = [evaluate(case, settings, index) for case in CASES]
    rows.extend(evaluate(case, settings, index, inject=True) for case in CASES if case[0] == "chain")
    report = dict(model=settings.model, embedding=settings.embedding_model, results=rows)
    (cache / "release.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    for group in dict.fromkeys(row["group"] for row in rows):
        subset = [r for r in rows if r["group"] == group]
        print(group, sum(r["passed"] for r in subset), "/", len(subset))
    for row in rows:
        if not row["passed"]:
            print(row)
    if not all(r["passed"] for r in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
