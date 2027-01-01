"""离线模拟一次不支持的请求，写入独立练习库，再重新连接查询。"""

from pathlib import Path

from autoeng_agent.core.reliability import RunTrace
from autoeng_agent.database import initialize_database, open_database


def main():
    path = Path(".autoeng-cache/day71.sqlite3")
    initialize_database(path)
    trace = RunTrace()
    trace.emit("started")
    trace.emit("unsupported")

    with open_database(path) as db:
        db.execute(
            "INSERT INTO runs (run_id, started_utc, status) VALUES (?, ?, ?)",
            (trace.run_id, trace.events[0]["utc"], "running"),
        )
        db.executemany("""
            INSERT INTO run_events (run_id, seq, utc, elapsed_ms, event)
            VALUES (:run_id, :seq, :utc, :elapsed_ms, :event)
        """, trace.events)
        db.execute("UPDATE runs SET status = ? WHERE run_id = ?",
                   (trace.events[-1]["event"], trace.run_id))

    print("练习库", path.resolve())
    print("模拟运行", trace.run_id)
    with open_database(path) as db:
        rows = db.execute("""
            SELECT e.seq, e.event, r.status, r.report_relpath
            FROM runs AS r JOIN run_events AS e ON r.run_id = e.run_id
            WHERE r.run_id = ? ORDER BY e.seq
        """, (trace.run_id,))
        print("序号  事件  运行最终状态  报告")
        for row in rows:
            print(*row)


if __name__ == "__main__":
    main()
