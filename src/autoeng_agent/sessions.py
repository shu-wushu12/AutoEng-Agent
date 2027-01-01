"""显式保存的本地会话。默认列出会话 ID，查看文本或清除时必须指定 ID。"""

import argparse
import sqlite3
from pathlib import Path

from .database import initialize_database, open_database
from .repository import ConversationRepository

DEFAULT_BUDGET = 1024
MAX_PAIRS = 8


def new_session(path: Path) -> str:
    initialize_database(path)
    with open_database(path) as db:
        return ConversationRepository(db).create_session().session_id


def select_history(pairs, budget):
    """输入按新到旧排列。UTF-8 字节数加每条消息 12 的格式余量，近似估计历史开销。"""
    if type(budget) is not int or budget < 0:
        raise ValueError("历史预算必须是非负整数")
    if budget == 0:
        return []
    selected = []
    for question, answer in pairs:
        cost = len(question.encode()) + len(answer.encode()) + 24
        if cost > budget:
            break
        budget -= cost
        selected.append((question, answer))
    return selected[::-1]


def begin_turn(path, session_id, budget):
    if not path.is_file():
        raise ValueError("会话库不存在，请先使用 --new-session")
    initialize_database(path)
    with open_database(path) as db:
        repo = ConversationRepository(db)
        if repo.get_session(session_id) is None:
            raise ValueError("会话不存在，请检查 ID 和缓存目录")
        pairs = select_history(repo.recent_pairs(session_id, MAX_PAIRS), budget)
        return repo.create_task(session_id), pairs


def save_pair(path, task_id, question, answer):
    with open_database(path) as db:
        repo = ConversationRepository(db)
        repo.add_message(task_id, "user", question)
        repo.add_message(task_id, "assistant", answer)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(".autoeng-cache"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--show", metavar="ID")
    mode.add_argument("--clear", metavar="ID", help="清除指定会话及消息，保留运行历史、文件和报告")
    args = parser.parse_args(argv)
    path = args.cache / "history.sqlite3"
    if not path.is_file():
        raise SystemExit("会话库不存在")
    try:
        with open_database(path) as db:
            repo = ConversationRepository(db)
            if args.clear is not None:
                repo.clear_session(args.clear)
            elif args.show is not None:
                if repo.get_session(args.show) is None:
                    raise ValueError("会话不存在")
                for message in repo.list_messages(args.show):
                    print(message.role, message.content)
            else:
                for key, utc in db.execute("SELECT session_id, created_utc FROM sessions ORDER BY rowid DESC"):
                    print(key, utc)
    except (sqlite3.Error, ValueError, OSError) as exc:
        raise SystemExit(f"会话操作失败：{exc}") from exc
    if args.clear is not None:
        print("会话已清除，运行历史和文件保留")


if __name__ == "__main__":
    main()
