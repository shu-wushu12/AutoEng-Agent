"""通过真实 Function Calling 使用本地 PDF 知识库。"""

import argparse
import logging
import sys
from pathlib import Path

from autoeng_agent import load_settings, run_agent
from autoeng_agent.datasheet import build_cards, parse_pdf
from autoeng_agent.exceptions import AutoEngError
from autoeng_agent.faiss_index import FaissIndex


def run():
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace", action="store_true", help="显示每轮模型调用及工具执行状态")
    parser.add_argument("--cache", type=Path, default=Path.cwd() / ".autoeng-cache",
                        help="包含 lm358.pdf 和本地索引的目录")
    args = parser.parse_args()
    if args.trace:
        logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
        logging.getLogger("autoeng_agent.core.loop").setLevel(logging.DEBUG)
    cache = args.cache
    settings = load_settings()
    cards = build_cards(parse_pdf(cache / "lm358.pdf"))
    index = FaissIndex(cards, cache / "lm358-pdf.idx", settings=settings)
    print("TI LM358 系列单参数查表或同相带宽估算。示例：LM358B 同相放大器增益为 10，估算闭环带宽。")
    while question := input("工程问题，回车退出 > ").strip():
        try:
            print(run_agent(question, settings=settings, datasheet_index=index, cache=cache))
        except AutoEngError as exc:
            print("本次查表失败", exc)


def main():
    try:
        run()
    except (OSError, ValueError, AutoEngError) as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    main()
