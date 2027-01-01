"""只读查询本地运行摘要、单次轨迹与状态统计，无需启动模型或 MCP。"""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from .database import SCHEMA_VERSION
from .trace_store import TERMINAL

# 取最后一条事件。未收到终态时不能把已记录的部分耗时当作总耗时。
SUMMARY = """
    SELECT r.run_id, r.started_utc, r.status, r.report_relpath, r.task_id,
           CASE WHEN e.event = r.status THEN e.elapsed_ms END AS elapsed_ms,
           e.error_type, e.seq AS last_seq
    FROM runs AS r LEFT JOIN run_events AS e
    ON e.run_id = r.run_id AND e.seq = (
        SELECT MAX(seq) FROM run_events WHERE run_id = r.run_id
    )
"""


def history(db, *, run_id=None, status=None, limit=10, stats=False):
    cursor = db.cursor()
    cursor.row_factory = sqlite3.Row
    if run_id is not None:
        row = cursor.execute(SUMMARY + " WHERE r.run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise ValueError("未找到运行 ID")
        events = cursor.execute("""
            SELECT seq, utc, elapsed_ms, event, turn, service, tool, attempt, error_type
            FROM run_events WHERE run_id = ? ORDER BY seq
        """, (run_id,))
        return {**dict(row), "events": [dict(event) for event in events]}
    if stats:
        rows = cursor.execute(f"""
            SELECT status, error_type, COUNT(*) AS runs, COUNT(elapsed_ms) AS measured,
                   ROUND(AVG(elapsed_ms), 1) AS avg_ms
            FROM ({SUMMARY}) GROUP BY status, error_type ORDER BY status, error_type
        """)
    else:
        where = " WHERE r.status = ?" if status else ""
        rows = cursor.execute(SUMMARY + where + " ORDER BY r.started_utc DESC, r.run_id LIMIT ?",
                          (status, limit) if status else (limit,))
    return [dict(row) for row in rows]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(".autoeng-cache"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--run-id")
    mode.add_argument("--status", choices=sorted(TERMINAL | {"running"}))
    mode.add_argument("--stats", action="store_true")
    parser.add_argument("--limit", type=int, default=10, help="最近运行列表条数，默认 10")
    args = parser.parse_args(argv)
    if args.limit <= 0:
        parser.error("--limit 必须为正整数")
    path = (args.cache / "history.sqlite3").resolve()
    if not path.is_file():
        raise SystemExit("未找到历史库，请先使用 mcp_agent --sqlite 记录运行")
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, autocommit=False)) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] not in (2, 3, 4, SCHEMA_VERSION):
                raise SystemExit("历史库结构版本不匹配")
            result = history(db, run_id=args.run_id, status=args.status, stats=args.stats, limit=args.limit)
    except (sqlite3.Error, ValueError, OverflowError) as exc:
        raise SystemExit(f"历史查询失败：{exc}") from exc
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
