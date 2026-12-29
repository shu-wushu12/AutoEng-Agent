"""真实 PDF 与 Ollama 集成实验。python -m evals.pdf_retrieval"""

from pathlib import Path

from autoeng_agent.datasheet import build_cards, parse_pdf
from autoeng_agent.faiss_index import FaissIndex


def main():
    cache = Path(__file__).resolve().parents[1] / ".autoeng-cache"
    index = FaissIndex(build_cards(parse_pdf(cache / "lm358.pdf")), cache / "lm358-pdf.idx")
    cases = [
        ("在 25°C 下最大输入失调电压是多少？", "VOS", "max"),
        ("的典型增益带宽积是多少？", "GBW", "typ"),
        ("的典型压摆率是多少？", "SR", "typ"),
        ("的电源抑制比典型值是多少？", "PSRR", "typ"),
    ]
    counts = [0, 0]
    for part, page, expected in [
        ("LM358", 10, ["7", "0.7", "0.3", "100"]),
        ("LM358A", 10, ["3", "0.7", "0.3", "100"]),
        ("LM358B", 6, ["±3.0", "1.2", "0.5", "±2"]),
        ("LM358BA", 6, ["±2.0", "1.2", "0.5", "±2"]),
    ]:
        for (suffix, symbol, field), value in zip(cases, expected, strict=True):
            hits = index.search(part + " " + suffix, k=2)
            positions = []
            for i, hit in enumerate(hits, 1):
                row = hit["metadata"]
                if (row["part"] == part and row["page"] == page and row["symbol"] == symbol
                        and row["temperature"] == "TA = 25°C" and row[field] == value):
                    positions.append(i)
            counts[0] += 1 in positions
            counts[1] += bool(positions)
            if 1 not in positions:
                print(part, symbol, "目标排名", positions or "未命中")
    print("Top-1", counts[0], "/16，Top-2", counts[1], "/16")


if __name__ == "__main__":
    main()
