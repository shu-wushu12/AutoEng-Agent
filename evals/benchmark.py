"""使用相同问题和模型，对比无检索与本地型号检索。"""

import json
import re
from decimal import Decimal
from pathlib import Path

from autoeng_agent import load_settings
from autoeng_agent.llm.ollama import chat

ROOT = Path(__file__).resolve().parent
SYSTEM = (
    "回答 TI 运放产品页 Product details 中的参数问题。有资料时优先依据资料。"
    "按题目单位只输出一个十进制数，不写单位或解释。不确定时输出 UNKNOWN。"
)


def messages(question, card=None):
    prompt = question
    if card:
        prompt += "\n参考资料：\n" + card["text"]
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]


def score(answer, expected):
    value = answer.strip()
    if value.upper() == "UNKNOWN":
        return "unknown"
    if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", value):
        return "format"
    return "correct" if Decimal(value) == Decimal(str(expected)) else "wrong"


def run(mode):
    settings = load_settings()
    cases = json.loads((ROOT / "opamps.json").read_text(encoding="utf-8"))
    if mode == "cards":
        from autoeng_agent.rag import retrieve
        cards = json.loads((ROOT.parent / "knowledge/opamps.json").read_text(encoding="utf-8"))
    report = {"model": settings.model, "temperature": 0, "reasoning_effort": "none",
              "mode": mode, "results": []}
    rows = report["results"]
    for case in cases:
        question = case["question"]
        card = retrieve(question, cards) if mode == "cards" else None
        reply = chat(messages(question, card), settings=settings, reasoning_effort="none")
        answer = reply["content"].strip()
        status = score(answer, case["expected"])
        rows.append({**case, "answer": answer, "status": status,
                     "source": card["source"] if card else None})
        print(case["id"], status, answer[:60], flush=True)
    report["correct"] = sum(row["status"] == "correct" for row in rows)
    print(f"{mode}: {report['correct']}/{len(rows)}")
    (ROOT / f"{mode}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["baseline", "cards"])
    run(parser.parse_args().mode)
