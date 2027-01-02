"""从源码根目录运行 python -m autoeng_agent.mcp_agent --trace。"""

import argparse
import asyncio
import sqlite3
from pathlib import Path

from .core.mcp_loop import DEFAULT, run_mcp_agent, validate_plan_request
from .core.reliability import Policy, RunTrace
from .exceptions import AutoEngError
from .sessions import DEFAULT_BUDGET, new_session


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question", nargs="?")
    parser.add_argument("--cache", type=Path, default=Path.cwd() / ".autoeng-cache")
    parser.add_argument("--run-plan", action="store_true", help="直接执行内置仿真计划，跳过聊天模型，会生成报告")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--jsonl", action="store_true", help="在缓存的 traces 目录记录结构化事件")
    parser.add_argument("--sqlite", action="store_true", help="将运行轨迹写入缓存目录的 history.sqlite3")
    parser.add_argument("--project", metavar="ID", help="指定工程项目，问题须为「查看项目」或「验证项目」，含 SQLite 轨迹")
    parser.add_argument("--checkpoint", action="store_true", help="为固定工况的验证项目启用持久化检查点")
    parser.add_argument("--request-id", help="固定工况验证的幂等键，重试沿用，主动重测换新，自动开启检查点")
    parser.add_argument("--pause-after", choices=("lookup", "estimate"), help="提交指定检查点后暂停（自动启用检查点）")
    parser.add_argument("--resume", metavar="RUN_ID", help="从指定检查点继续，可能发出一次真实仿真")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--new-session", action="store_true", help="新建会话，明文保存问题和最终答复，含 SQLite 轨迹")
    mode.add_argument("--session", metavar="ID", help="恢复会话并继续明文保存问答")
    parser.add_argument("--history-tokens", type=int, default=DEFAULT_BUDGET,
                        help="历史消息估算预算，默认 1024，0 禁用历史读取")
    parser.add_argument("--task-timeout", type=float, default=Policy.task_timeout)
    parser.add_argument("--read-retries", type=int, default=Policy.read_retries)
    args = parser.parse_args(argv)
    if args.run_plan:
        try:
            validate_plan_request(args.question, args.project, args.resume)
        except ValueError as exc:
            parser.error(str(exc))
    if args.request_id is not None and (args.new_session or args.session is not None or args.resume is not None
                                        or not args.project or (args.question or "").strip() != "验证项目"):
        parser.error("--request-id 仅用于独立验证项目，不能与恢复或会话混用")
    if args.history_tokens < 0:
        parser.error("历史预算必须为非负整数")
    if args.project is not None and (args.question or "").strip() not in ("查看项目", "验证项目"):
        parser.error("项目模式请明确输入「查看项目」或「验证项目」")
    if (args.new_session or args.session is not None) and not (args.question or "").strip():
        parser.error("使用会话时请明确输入问题")
    if args.resume is not None and (args.question is not None or args.new_session or args.session is not None
                                    or args.project is not None or args.checkpoint or args.pause_after):
        parser.error("--resume 不与新问题、项目、会话或暂停参数混用")
    if (args.checkpoint or args.pause_after) and (
            not args.project or (args.question or "").strip() != "验证项目"):
        parser.error("请配合 --project ID 和「验证项目」启用检查点")
    if args.question is None and args.resume is None:
        args.question = DEFAULT
    journal = RunTrace(args.cache / "traces" if args.jsonl else None)
    if args.request_id is None and (args.resume or args.checkpoint or args.pause_after):
        print(f"本次运行 ID {journal.run_id}", flush=True)
    try:
        policy = Policy(task_timeout=args.task_timeout, read_retries=args.read_retries)
        if args.new_session:
            args.session = new_session(args.cache / "history.sqlite3")
        if args.session is not None:
            print(f"会话 ID {args.session}（本地明文保存问答）", flush=True)
        print(asyncio.run(run_mcp_agent(args.question, cache=args.cache, trace=print if args.trace else None,
                                        policy=policy, journal=journal, sqlite=args.sqlite, run_plan=args.run_plan,
                                        session_id=args.session, history_tokens=args.history_tokens,
                                        project_id=args.project, checkpoint=args.checkpoint,
                                        pause_after=args.pause_after, resume=args.resume, request_id=args.request_id)))
        if journal.events and journal.events[-1]["event"] == "partial":
            raise SystemExit(2)
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except (AutoEngError, ValueError, OSError, sqlite3.Error) as exc:
        raise SystemExit(f"任务停止：{exc}") from exc
    finally:
        if journal.sqlite_saved:
            print(f"SQLite 运行 ID {journal.run_id}")
        if journal.path and journal.events:
            print(f"执行轨迹 {journal.path}")


if __name__ == "__main__":
    main()
