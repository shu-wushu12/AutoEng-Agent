"""固定原题，运行本机模型、真实工具和 PDF 索引。python -m evals.datasheet_agent"""

from pathlib import Path

from autoeng_agent import load_settings, run_agent
from autoeng_agent.datasheet import build_cards, parse_pdf
from autoeng_agent.faiss_index import FaissIndex


CASES = [
    ("LM358B 在 25°C 下最大输入失调电压是多少 mV？", ("±3.0 mV", "TA = 25°C", "#page=6")),
    ("LM358B 在 -40°C 到 +85°C 下的最大 VOS 是多少 mV？", ("±4 mV", "–40°C to +85°C", "#page=6")),
    ("LM358 的最小 PSRR 是多少 dB？", ("65 dB", "#page=10")),
    ("LM358B 的典型增益带宽积是多少 MHz？", ("1.2 MHz", "#page=6")),
    ("LM358BA 的典型输入失调电压是多少？", ("资料不足",)),
    ("LM358B 最大压摆率是多少？", ("资料不足",)),
    ("LM358B 在 85°C 时最大输入失调电压是多少？", ("资料不足",)),
    ("LM358B 最大 VOS 是多少 MHz？", ("资料不足",)),
    ("LM358B 的压摆率是多少？", ("请明确",)),
    ("LM358 和 LM358B 的最大 VOS", ("请指定一个已收录型号",)),
]


def main():
    cache = Path(__file__).resolve().parents[1] / ".autoeng-cache"
    settings = load_settings()
    cards = build_cards(parse_pdf(cache / "lm358.pdf"))
    index = FaissIndex(cards, cache / "lm358-pdf.idx", settings=settings)
    passed = 0
    for question, expected in CASES:
        answer = run_agent(question, settings=settings, datasheet_index=index)
        ok = all(token in answer for token in expected)
        if len(expected) == 1:
            ok = ok and "#page=" not in answer
        print("通过" if ok else "失败", question, answer.splitlines()[0])
        passed += ok
    print(settings.model, passed, "/", len(CASES))
    if passed != len(CASES):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
