"""通过 python -m autoeng_agent 启动一次工程问答。"""

import logging

from . import load_settings, run_agent
from .exceptions import AutoEngError


def main():
    try:
        settings = load_settings()
    except ValueError as exc:
        raise SystemExit(f"配置错误：{exc}") from exc
    logging.basicConfig(
        level=settings.log_level,
        format="%(levelname)s %(name)s | %(message)s",
    )
    question = input("工程问题：").strip()
    if question:
        try:
            print("助手回答", run_agent(question, settings=settings))
        except AutoEngError as exc:
            logging.getLogger(__name__).error("任务失败，异常类型=%s", type(exc).__name__)
            raise SystemExit(f"任务停止：{exc}") from exc


if __name__ == "__main__":
    main()
