"""从源码根目录运行 python -m autoeng_agent.mcp_agent --trace。"""

import argparse
import asyncio
from pathlib import Path

from .core.mcp_loop import DEFAULT, run_mcp_agent
from .core.reliability import Policy, RunTrace
from .exceptions import AutoEngError


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question", nargs="?", default=DEFAULT)
    parser.add_argument("--cache", type=Path, default=Path.cwd() / ".autoeng-cache")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--jsonl", action="store_true", help="在缓存的 traces 目录记录结构化事件")
    parser.add_argument("--task-timeout", type=float, default=Policy.task_timeout)
    parser.add_argument("--read-retries", type=int, default=Policy.read_retries)
    args = parser.parse_args(argv)
    journal = RunTrace(args.cache / "traces" if args.jsonl else None)
    try:
        policy = Policy(task_timeout=args.task_timeout, read_retries=args.read_retries)
        print(asyncio.run(run_mcp_agent(args.question, cache=args.cache, trace=print if args.trace else None,
                                        policy=policy, journal=journal)))
        if journal.events[-1]["event"] == "partial":
            raise SystemExit(2)
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except (AutoEngError, ValueError, OSError) as exc:
        raise SystemExit(f"任务停止：{exc}") from exc
    finally:
        if journal.path and journal.events:
            print(f"执行轨迹 {journal.path}")


if __name__ == "__main__":
    main()
