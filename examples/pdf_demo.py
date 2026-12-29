"""TI LM358 数据手册实验。先提取表格，再按需启动本地检索。"""

import argparse
import json
from pathlib import Path

from autoeng_agent.datasheet import NAMES, build_cards, parse_pdf
from autoeng_agent.exceptions import ModelError


CACHE = Path(__file__).resolve().parents[1] / ".autoeng-cache"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path, default=CACHE / "lm358.pdf")
    parser.add_argument("--search", action="store_true", help="启用本地 Embedding 与 FAISS")
    parser.add_argument("--symbol", choices=NAMES, help="按参数过滤候选")
    parser.add_argument("--limit", choices=["min", "typ", "max"], help="只保留有该列数值的行")
    parser.add_argument("--at25", action="store_true", help="只看单列 25°C 的记录")
    args = parser.parse_args()
    rows = parse_pdf(args.pdf)
    CACHE.mkdir(exist_ok=True)
    output = CACHE / "lm358.rows.json"
    output.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    cards = build_cards(rows)
    print(len(cards), "种型号", len(rows), "条参数记录", output)
    if not args.search:
        for card in cards:
            for chunk in card["chunks"]:
                print("p.", chunk["metadata"]["page"], chunk["text"])
        return

    from autoeng_agent.faiss_index import FaissIndex

    index = FaissIndex(cards, CACHE / "lm358-pdf.idx")
    print("加载缓存" if index.cache_hit else "重建缓存", index.index.ntotal, "条", index.dimension, "维")
    print("仅展示候选资料。请核对条件，默认条件以行内例外为准。")
    while question := input("输入完整型号和问题，回车退出 > ").strip():
        hits = index.search(question, k=len(rows))
        shown = 0
        for hit in hits:
            m = hit["metadata"]
            if args.symbol and m["symbol"] != args.symbol:
                continue
            if args.limit and m[args.limit] is None:
                continue
            if args.at25 and m["temperature"] != "TA = 25°C":
                continue
            print(f"{hit['score']:.4f}", hit["text"])
            print("表头默认条件", m["defaults"])
            if m["notes"]:
                print("脚注", m["notes"])
            print(f"{m['document']} §{m['section']} 表格行 {m['row']} {m['source']}#page={m['page']}")
            shown += 1
            if shown == 2:
                break
        if not shown:
            print("没有匹配的候选，请核对型号和筛选条件。")


if __name__ == "__main__":
    try:
        main()
    except (ModelError, ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from exc
