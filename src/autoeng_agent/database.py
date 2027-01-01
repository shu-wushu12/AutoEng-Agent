"""显式初始化本地 SQLite 数据库，按 user_version 在事务内升级。"""

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

SCHEMA_VERSION = 5


@contextmanager
def open_database(path: Path, *, timeout: float = 5.0):
    """每次打开一个连接，正常退出提交，异常退出回滚，最后关闭。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, autocommit=True, timeout=timeout)) as db:
        # SQLite 的外键开关按连接生效，必须在开启事务前设置。
        db.execute("PRAGMA foreign_keys = ON")
        db.autocommit = False
        with db:
            yield db


def initialize_database(path: Path, *, timeout: float = 5.0) -> None:
    """0 为新文件或两表库，1 增加会话，2 增加轨迹字段，3 增加工程项目，4 增加检查点，5 增加请求映射。"""
    with open_database(path, timeout=timeout) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == SCHEMA_VERSION:
            return
        if version not in (0, 1, 2, 3, 4):
            raise ValueError(f"不支持的数据库版本 {version}")
        if version == 0:
            _initialize_conversations(db)
        if version < 2:
            for column in ("turn INTEGER", "service TEXT", "tool TEXT", "attempt INTEGER", "error_type TEXT"):
                db.execute(f"ALTER TABLE run_events ADD COLUMN {column}")
        if version < 3:
            _add_projects(db)
        if version < 4:
            _add_checkpoints(db)
        db.execute("""
            CREATE TABLE verification_requests (
                request_id TEXT PRIMARY KEY NOT NULL CHECK(length(request_id) BETWEEN 1 AND 64),
                run_id TEXT NOT NULL UNIQUE REFERENCES checkpoints(run_id)
            )
        """)
        if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise ValueError("旧数据库存在无归属的记录，已停止升级")
        db.execute("PRAGMA user_version = 5")


def _add_checkpoints(db):
    db.execute("""
        CREATE TABLE checkpoints (
            run_id TEXT PRIMARY KEY NOT NULL REFERENCES project_runs(run_id),
            parent_id TEXT UNIQUE REFERENCES checkpoints(run_id),
            stage TEXT NOT NULL CHECK(stage IN
                ('ready','lookup_done','estimate_done','spice_unknown','verified')),
            updated_utc TEXT NOT NULL,
            CHECK(parent_id IS NULL OR parent_id != run_id)
        )
    """)


def _initialize_conversations(db: sqlite3.Connection) -> None:
    tables = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'"
    )}
    if tables:
        runs = [row[1] for row in db.execute("PRAGMA table_info(runs)")]
        events = [row[1] for row in db.execute("PRAGMA table_info(run_events)")]
        if (tables != {"runs", "run_events"}
                or runs != ["run_id", "started_utc", "status", "report_relpath"]
                or events != ["run_id", "seq", "utc", "elapsed_ms", "event"]):
            raise ValueError("无法识别旧数据库结构")
    _create_run_tables(db)
    _add_conversations(db)


def _create_run_tables(db: sqlite3.Connection) -> None:
    db.execute("""
        CREATE TABLE IF NOT EXISTS runs (
            run_id TEXT PRIMARY KEY NOT NULL,
            started_utc TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN (
                'running', 'completed', 'partial', 'failed', 'cancelled',
                'timed_out', 'insufficient', 'unsupported'
            )),
            report_relpath TEXT CHECK (
                report_relpath = 'reports/' || run_id || '/report.md'
            )
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS run_events (
            run_id TEXT NOT NULL REFERENCES runs(run_id),
            seq INTEGER NOT NULL CHECK (typeof(seq) = 'integer' AND seq > 0),
            utc TEXT NOT NULL,
            elapsed_ms INTEGER NOT NULL CHECK (
                typeof(elapsed_ms) = 'integer' AND elapsed_ms >= 0
            ),
            event TEXT NOT NULL,
            PRIMARY KEY (run_id, seq)
        )
    """)
    db.execute("""
        CREATE INDEX IF NOT EXISTS runs_status_started
        ON runs(status, started_utc DESC)
    """)


def _add_conversations(db: sqlite3.Connection) -> None:
    db.execute("""
        CREATE TABLE sessions (
            session_id TEXT PRIMARY KEY NOT NULL,
            created_utc TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE tasks (
            task_id TEXT PRIMARY KEY NOT NULL,
            session_id TEXT NOT NULL REFERENCES sessions(session_id),
            created_utc TEXT NOT NULL
        )
    """)
    db.execute("CREATE INDEX tasks_session ON tasks(session_id, created_utc)")
    db.execute("""
        CREATE TABLE messages (
            message_id INTEGER PRIMARY KEY,
            task_id TEXT NOT NULL REFERENCES tasks(task_id),
            role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
            content TEXT NOT NULL CHECK (length(trim(content)) > 0),
            created_utc TEXT NOT NULL
        )
    """)
    db.execute("CREATE INDEX messages_task ON messages(task_id, message_id)")
    # 旧记录无法推断所属任务，保留 NULL。新旧入口均可独立写入 runs。
    db.execute("ALTER TABLE runs ADD COLUMN task_id TEXT REFERENCES tasks(task_id)")
    db.execute("CREATE INDEX runs_task ON runs(task_id, started_utc)")


def _add_projects(db):
    db.execute("""
        CREATE TABLE projects (
            project_id TEXT PRIMARY KEY NOT NULL,
            name TEXT NOT NULL CHECK(length(trim(name)) > 0),
            kind TEXT NOT NULL CHECK(kind = 'LM358B_non_inverting_25C')
        )
    """)
    db.execute("""
        CREATE TABLE project_revisions (
            project_id TEXT NOT NULL REFERENCES projects(project_id),
            revision INTEGER NOT NULL CHECK(revision > 0),
            created_utc TEXT NOT NULL,
            gain REAL NOT NULL CHECK(gain > 1),
            rail_v REAL NOT NULL CHECK(rail_v > 0),
            load_ohm REAL NOT NULL CHECK(load_ohm > 0),
            rg_ohm REAL NOT NULL CHECK(rg_ohm > 0),
            pdf_sha256 TEXT, source_row INTEGER, gbw_hz REAL,
            CHECK ((pdf_sha256 IS NULL AND source_row IS NULL AND gbw_hz IS NULL)
                OR (pdf_sha256 IS NOT NULL AND source_row IS NOT NULL AND gbw_hz IS NOT NULL
                    AND length(pdf_sha256)=64 AND source_row>0 AND gbw_hz>0)),
            PRIMARY KEY (project_id, revision)
        )
    """)
    db.execute("""
        CREATE TABLE project_runs (
            run_id TEXT PRIMARY KEY NOT NULL REFERENCES runs(run_id),
            project_id TEXT NOT NULL,
            revision INTEGER NOT NULL,
            action TEXT NOT NULL CHECK(action IN ('view','verify')),
            ngspice_hz REAL, interpolated_hz REAL, report_digest TEXT,
            FOREIGN KEY(project_id, revision) REFERENCES project_revisions(project_id, revision)
        )
    """)
    db.execute("CREATE INDEX project_history ON project_runs(project_id, revision)")
