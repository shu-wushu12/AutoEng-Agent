"""会话、任务与可见文本消息。调用方持有连接并决定事务边界。"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

Role = Literal["user", "assistant"]


@dataclass(frozen=True)
class Session:
    session_id: str
    created_utc: str


@dataclass(frozen=True)
class TaskRecord:
    task_id: str
    session_id: str
    created_utc: str


@dataclass(frozen=True)
class Message:
    message_id: int
    task_id: str
    role: Role
    content: str
    created_utc: str


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


class ConversationRepository:
    """只操作显式传入的记录，不读取 Agent 内部的 messages。"""

    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def create_session(self) -> Session:
        session = Session(uuid4().hex, _utc())
        self.db.execute(
            "INSERT INTO sessions (session_id, created_utc) VALUES (?, ?)",
            (session.session_id, session.created_utc),
        )
        return session

    def get_session(self, session_id: str) -> Session | None:
        row = self.db.execute(
            "SELECT session_id, created_utc FROM sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        return Session(*row) if row else None

    def create_task(self, session_id: str) -> TaskRecord:
        task = TaskRecord(uuid4().hex, session_id, _utc())
        self.db.execute(
            "INSERT INTO tasks (task_id, session_id, created_utc) VALUES (?, ?, ?)",
            (task.task_id, task.session_id, task.created_utc),
        )
        return task

    def list_tasks(self, session_id: str) -> list[TaskRecord]:
        rows = self.db.execute("""
            SELECT task_id, session_id, created_utc FROM tasks
            WHERE session_id = ? ORDER BY created_utc, rowid
        """, (session_id,))
        return [TaskRecord(*row) for row in rows]

    def add_message(self, task_id: str, role: Role, content: str) -> Message:
        if role not in ("user", "assistant"):
            raise ValueError("只保存 user 和 assistant 可见文本")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("消息必须是非空文本")
        created = _utc()
        cursor = self.db.execute("""
            INSERT INTO messages (task_id, role, content, created_utc)
            VALUES (?, ?, ?, ?)
        """, (task_id, role, content, created))
        return Message(cursor.lastrowid, task_id, role, content, created)

    def list_messages(self, session_id: str) -> list[Message]:
        rows = self.db.execute("""
            SELECT m.message_id, m.task_id, m.role, m.content, m.created_utc
            FROM messages AS m JOIN tasks AS t ON m.task_id = t.task_id
            WHERE t.session_id = ? ORDER BY m.message_id
        """, (session_id,))
        return [Message(*row) for row in rows]

    def recent_pairs(self, session_id: str, limit: int):
        """从最新任务回看，遇到未完成、残缺或多次运行的任务就停止。"""
        tasks = self.db.execute("""
            SELECT task_id FROM tasks WHERE session_id = ? ORDER BY rowid DESC LIMIT ?
        """, (session_id, limit))
        for (key,) in tasks:
            runs = self.db.execute("SELECT status FROM runs WHERE task_id = ? LIMIT 2", (key,))
            if runs.fetchall() != [("completed",)]:
                break
            pair = self.db.execute("""
                SELECT role, content FROM messages WHERE task_id = ? ORDER BY message_id LIMIT 3
            """, (key,)).fetchall()
            if [role for role, _ in pair] != ["user", "assistant"]:
                break
            yield pair[0][1], pair[1][1]

    def clear_session(self, session_id: str) -> None:
        """移除本会话的文本与任务，保留独立的运行、轨迹和报告。"""
        keys = "SELECT task_id FROM tasks WHERE session_id = ?"
        self.db.execute(f"UPDATE runs SET task_id = NULL WHERE task_id IN ({keys})", (session_id,))
        self.db.execute(f"DELETE FROM messages WHERE task_id IN ({keys})", (session_id,))
        self.db.execute("DELETE FROM tasks WHERE session_id = ?", (session_id,))
        if self.db.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,)).rowcount != 1:
            raise ValueError("会话不存在")

    def link_run(self, task_id: str, run_id: str) -> None:
        """已有归属不可覆盖，避免把另一任务的报告转给当前任务。"""
        cursor = self.db.execute("""
            UPDATE runs SET task_id = ? WHERE run_id = ? AND task_id IS NULL
        """, (task_id, run_id))
        if cursor.rowcount != 1:
            raise ValueError("运行不存在或已有任务归属")

    def list_run_ids(self, task_id: str) -> list[str]:
        rows = self.db.execute("""
            SELECT run_id FROM runs WHERE task_id = ? ORDER BY started_utc, run_id
        """, (task_id,))
        return [row[0] for row in rows]
