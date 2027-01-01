"""Day 7.2 在临时库里练习 CRUD。每个写入步骤的事务由调用方管理。"""

import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

from autoeng_agent.core.reliability import RunTrace
from autoeng_agent.database import initialize_database, open_database


def insert_event(db, event):
    db.execute("""
        INSERT INTO run_events (run_id, seq, utc, elapsed_ms, event)
        VALUES (:run_id, :seq, :utc, :elapsed_ms, :event)
    """, event)


def create_run(db, started):
    db.execute(
        "INSERT INTO runs (run_id, started_utc, status) VALUES (?, ?, 'running')",
        (started["run_id"], started["utc"]),
    )
    insert_event(db, started)


def read_status(db, run_id):
    cursor = db.cursor()
    cursor.execute("SELECT status FROM runs WHERE run_id = ?", (run_id,))
    row = cursor.fetchone()
    return None if row is None else row[0]


def read_events(db, run_id):
    cursor = db.execute(
        "SELECT seq, event FROM run_events WHERE run_id = ? ORDER BY seq",
        (run_id,),
    )
    return cursor.fetchall()


def mark_unsupported(db, event):
    """仅演示宿主拒绝不支持的工况这一条分支。"""
    if event["event"] != "unsupported":
        raise ValueError("需要 unsupported 事件")
    cursor = db.execute(
        "UPDATE runs SET status = 'unsupported' WHERE run_id = ? AND status = 'running'",
        (event["run_id"],),
    )
    if cursor.rowcount == 1:
        insert_event(db, event)
    return cursor.rowcount


def delete_run(db, run_id):
    events = db.execute("DELETE FROM run_events WHERE run_id = ?", (run_id,))
    runs = db.execute("DELETE FROM runs WHERE run_id = ?", (run_id,))
    return events.rowcount, runs.rowcount


def main():
    trace = RunTrace()
    trace.emit("started")
    trace.emit("unsupported")
    started, rejected = trace.events
    key = trace.run_id

    with TemporaryDirectory() as directory:
        path = Path(directory) / "day72.sqlite3"
        initialize_database(path)
        with open_database(path) as db:
            create_run(db, started)
            db.commit()
            print("创建后", read_status(db, key), read_events(db, key))

            mark_unsupported(db, rejected)
            print("提交前", read_status(db, key), read_events(db, key))
            db.rollback()
            print("回滚后", read_status(db, key), read_events(db, key))

            print("重新更新行数", mark_unsupported(db, rejected))
            print("重复更新行数", mark_unsupported(db, rejected))
            # 正常离开 with 时提交第二次更新。

        try:
            with open_database(path) as db:
                print("重连后", read_status(db, key), read_events(db, key))
                db.execute("DELETE FROM runs WHERE run_id = ?", (key,))
        except sqlite3.IntegrityError as exc:
            if exc.sqlite_errorcode != sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY:
                raise
            print("直接删除运行被外键拒绝", exc.sqlite_errorname)
        else:
            raise AssertionError("有子事件时不应允许直接删除运行")

        with open_database(path) as db:
            print("依次删除的事件数、运行数", delete_run(db, key))
        with open_database(path) as db:
            print("删除后", read_status(db, key), read_events(db, key))


if __name__ == "__main__":
    main()
