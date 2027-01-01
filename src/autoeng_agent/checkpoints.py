"""查看 LM358B 项目验证检查点。只读，绝不根据报告目录推测工具执行成功。"""

import argparse
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .exceptions import AgentError
from .projects import Design, load_revision


@dataclass(frozen=True)
class Checkpoint:
    parent_id: str | None = None
    stage: str = "ready"
    pause_after: str | None = None
    request_id: str | None = None


TRANSITIONS = {
    "lookup_done": "ready",
    "estimate_done": "lookup_done",
    "spice_unknown": "estimate_done",
    "verified": "spice_unknown",
}

SUMMARY = """
    SELECT c.run_id, c.parent_id, c.stage, c.updated_utc, p.project_id, p.revision,
           r.status, child.run_id AS resumed_by, r.report_relpath
    FROM checkpoints c JOIN project_runs p ON p.run_id=c.run_id
    JOIN runs r ON r.run_id=c.run_id LEFT JOIN checkpoints child ON child.parent_id=c.run_id
"""


def _source(db, run_id):
    cursor = db.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(SUMMARY + " WHERE c.run_id=?", (run_id,)).fetchone()
    if row is None:
        raise ValueError("找不到检查点，旧轨迹不能用于恢复")
    if row["resumed_by"]:
        raise ValueError(f"此检查点已被接续，请查看 {row['resumed_by']}")
    if row["stage"] == "spice_unknown":
        raise ValueError("仿真可能已经发出，结果未确认，禁止重放。请核对原运行的报告和轨迹")
    if row["stage"] == "verified" or row["status"] == "completed":
        raise ValueError("验证已完成，请查看原报告")
    if row["stage"] not in ("ready", "lookup_done", "estimate_done"):
        raise ValueError("未知检查点，拒绝恢复")
    return row


def resume_source(path, run_id):
    if not path.is_file():
        raise ValueError("找不到检查点库")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='checkpoints'").fetchone():
            raise ValueError("当前库没有检查点")
        row = _source(db, run_id)
        return row["project_id"], row["revision"], Checkpoint(run_id, row["stage"])


def commit_stage(db, checkpoint, project, row):
    """由轨迹写线程在同一写事务中调用，旧运行被接续后不能再前进。"""
    event, key = row["event"], row["run_id"]
    if event == "started":
        if project.design != Design() or not project.evidence or load_revision(db, project.project_id) != project:
            raise ValueError("项目已改变")
        if checkpoint.parent_id:
            source = _source(db, checkpoint.parent_id)
            if (source["project_id"], source["revision"], source["stage"]) != (
                    project.project_id, project.revision, checkpoint.stage):
                raise ValueError("恢复期间检查点发生变化")
        db.execute("INSERT INTO checkpoints VALUES (?, ?, ?, ?)",
                   (key, checkpoint.parent_id, checkpoint.stage, row["utc"]))
        if checkpoint.parent_id:
            # 普通检查点没有请求映射。接续时沿用原请求，不接受调用方替换 ID。
            db.execute("UPDATE verification_requests SET run_id=? WHERE run_id=?",
                       (key, checkpoint.parent_id))
        elif checkpoint.request_id is not None:
            claim = db.execute("""
                INSERT INTO verification_requests(request_id, run_id) VALUES (?, ?)
                ON CONFLICT(request_id) DO NOTHING
            """, (checkpoint.request_id, key))
            if claim.rowcount != 1:
                # 让整个 started 事务回滚，避免留下没有执行权的运行。
                raise AgentError("请求 ID 已被并发登记，未执行仿真，请沿用原请求 ID 查询结果")
        return
    stage = "verified" if event == "completed" else event
    if stage not in TRANSITIONS:
        return
    if stage == "spice_unknown" and load_revision(db, project.project_id) != project:
        raise ValueError("项目已改变，停止发送仿真")
    cursor = db.execute("""
        UPDATE checkpoints SET stage=?, updated_utc=?
        WHERE run_id=? AND stage=? AND NOT EXISTS (SELECT 1 FROM checkpoints WHERE parent_id=?)
    """, (stage, row["utc"], key, TRANSITIONS[stage], key))
    if cursor.rowcount != 1:
        raise ValueError("检查点顺序错误或已被其他运行接续")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(".autoeng-cache"))
    parser.add_argument("--run-id")
    args = parser.parse_args(argv)
    path = (args.cache / "history.sqlite3").resolve()
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            if args.run_id:
                rows = db.execute(SUMMARY + " WHERE c.run_id=?", (args.run_id,))
            else:
                rows = db.execute(SUMMARY + " ORDER BY c.updated_utc DESC LIMIT 20")
            print(json.dumps([dict(r) for r in rows], ensure_ascii=False, indent=2))
    except sqlite3.Error as exc:
        raise SystemExit("无法读取检查点，请检查缓存路径和数据库版本") from exc


if __name__ == "__main__":
    main()
