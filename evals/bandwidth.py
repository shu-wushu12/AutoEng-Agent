"""使用本地模型和真实 PDF。记录成功分发的顺序，不替换工具实现。"""

from pathlib import Path
from unittest.mock import patch

from autoeng_agent import load_settings, run_agent
from autoeng_agent.core.loop import execute_tool
from autoeng_agent.datasheet import build_cards, parse_pdf
from autoeng_agent.faiss_index import FaissIndex


CASES = [
    ("使用 LM358B 设计一个同相放大电路，要求闭环增益为 10，请查询数据手册并估算闭环带宽，给出计算过程和数据来源。", 120, 6),
    ("LM358B 同相放大器增益为 20 倍，估算闭环带宽。", 60, 6),
    ("LM358 同相放大器闭环增益为 10，估算小信号带宽。", 70, 10),
    ("LM358B 同相放大器增益为 2.5，估算闭环带宽。", 480, 6),
    ("LM358B 同相放大器增益为 20 dB，估算闭环带宽。", None, None),
    ("LM358B 反相放大器增益为 10，估算闭环带宽。", None, None),
]


def main():
    cache = Path(__file__).resolve().parents[1] / ".autoeng-cache"
    settings = load_settings()
    cards = build_cards(parse_pdf(cache / "lm358.pdf"))
    index = FaissIndex(cards, cache / "lm358-pdf.idx", settings=settings)
    passed = 0
    for question, khz, page in CASES:
        steps = []

        def trace(function, **kwargs):
            result = execute_tool(function, **kwargs)
            if "error" not in result:
                steps.append(function["name"])
            return result

        with patch("autoeng_agent.core.loop.execute_tool", trace):
            answer = run_agent(question, settings=settings, datasheet_index=index)
        if khz is None:
            ok = not steps and "kHz" not in answer
        else:
            ok = (steps == ["lookup_datasheet", "estimate_bandwidth"]
                  and f"约 {khz} kHz" in answer and f"#page={page}" in answer)
        print("通过" if ok else "失败", steps, answer.splitlines()[0])
        passed += ok
    print(passed, "/", len(CASES))
    if passed != len(CASES):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
