import asyncio
import json
import sqlite3
from unittest.mock import patch

import pytest

from autoeng_agent.core.mcp_loop import DEFAULT, run_mcp_agent
from autoeng_agent.core.reliability import RunTrace
from autoeng_agent.database import _initialize_conversations, initialize_database, open_database
from autoeng_agent.history import history, main
from autoeng_agent.repository import ConversationRepository
from autoeng_agent.trace_store import record_trace


def test_schema_one_preserves_conversation_and_run(tmp_path):
    path = tmp_path / "history.sqlite3"
    with open_database(path) as db:
        _initialize_conversations(db)
        db.execute("PRAGMA user_version = 1")
        repo = ConversationRepository(db)
        session = repo.create_session()
        task = repo.create_task(session.session_id)
        msg = repo.add_message(task.task_id, "user", "测试")
        db.execute("INSERT INTO runs VALUES ('old', 'utc', 'running', NULL, ?)", (task.task_id,))
        db.execute("INSERT INTO run_events VALUES ('old', 1, 'utc', 0, 'started')")
    initialize_database(path)
    with open_database(path) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (5,)
        assert ConversationRepository(db).list_messages(session.session_id) == [msg]
        assert history(db)[0]["task_id"] == task.task_id
        assert history(db, run_id="old")["events"][0]["tool"] is None


def test_filtered_metadata_and_statistics(tmp_path, capsys):
    path = tmp_path / "history.sqlite3"
    journal = RunTrace(tmp_path)

    async def run():
        async with record_trace(path, journal):
            journal.emit("started")
            journal.emit("requested", turn=1, tool="mcp_current_amps", arguments="private")
            journal.emit("dispatch", service="engineering", tool="mcp_current_amps", attempt=1)
            journal.emit("retry", service="private", tool="private", attempt="private", error="private")
            journal.emit("failed", error="MCPClientError", details="private")

    asyncio.run(run())
    assert journal.sqlite_saved
    assert b"private" not in path.read_bytes()
    main(["--cache", str(tmp_path), "--run-id", journal.run_id])
    detail = json.loads(capsys.readouterr().out)
    assert detail["elapsed_ms"] == journal.events[-1]["elapsed_ms"]
    events = detail["events"]
    assert events[1]["turn"] == 1 and events[1]["tool"] == "mcp_current_amps"
    assert events[2]["service"] == "engineering" and events[2]["attempt"] == 1
    assert events[3]["tool"] == events[3]["error_type"] == "unknown"
    assert events[3]["attempt"] is None
    with open_database(path) as db:
        assert history(db, status="completed") == []
        assert history(db, status="failed")[0]["run_id"] == journal.run_id
        assert history(db, stats=True) == [dict(status="failed", runs=1, measured=1,
                                                 error_type="MCPClientError", avg_ms=detail["elapsed_ms"])]
        assert db.execute("SELECT COUNT(*) FROM messages").fetchone() == (0,)


def test_terminal_write_rolls_back_and_preserves_jsonl(tmp_path, caplog):
    path = tmp_path / "history.sqlite3"
    initialize_database(path)
    with open_database(path) as db:
        db.execute("""CREATE TRIGGER reject_update BEFORE UPDATE ON runs
                       BEGIN SELECT RAISE(ABORT, 'private'); END""")
    journal = RunTrace(tmp_path)
    answer = asyncio.run(run_mcp_agent(DEFAULT.replace("10", "20"), cache=tmp_path,
                                       journal=journal, sqlite=True))
    assert "仅支持" in answer and not journal.sqlite_saved
    assert "写入失败" in caplog.text and "private" not in caplog.text
    assert json.loads(journal.path.read_text(encoding="utf8").splitlines()[-1])["event"] == "unsupported"
    with open_database(path) as db:
        row = history(db)[0]
        assert row["status"] == "running" and row["last_seq"] == 1
        assert row["elapsed_ms"] is None and history(db, stats=True)[0]["measured"] == 0


def test_locked_database_preserves_original_error(tmp_path, caplog):
    path = tmp_path / "history.sqlite3"
    initialize_database(path)
    with open_database(path) as db, patch("autoeng_agent.core.mcp_loop._execute",
                                           side_effect=RuntimeError("original")) as execute:
        db.execute("INSERT INTO sessions VALUES ('locked', 'utc')")
        with pytest.raises(RuntimeError, match="original"):
            asyncio.run(run_mcp_agent(DEFAULT, cache=tmp_path, sqlite=True))
        execute.assert_awaited_once()
    assert "OperationalError" in caplog.text


def test_default_and_read_only_query_create_no_database(tmp_path):
    asyncio.run(run_mcp_agent(DEFAULT.replace("10", "20"), cache=tmp_path))
    with pytest.raises(SystemExit, match="未找到"):
        main(["--cache", str(tmp_path)])
    assert not (tmp_path / "history.sqlite3").exists()


def test_jsonl_failure_does_not_stop_sqlite(tmp_path):
    blocked = tmp_path / "blocked"
    blocked.write_text("occupied")
    journal = RunTrace(blocked)
    asyncio.run(run_mcp_agent(DEFAULT.replace("10", "20"), cache=tmp_path,
                              sqlite=True, journal=journal))
    assert journal.path is None and journal.sqlite_saved
    with open_database(tmp_path / "history.sqlite3") as db:
        assert history(db)[0]["status"] == "unsupported"


def test_running_visible_before_end(tmp_path):
    path = tmp_path / "history.sqlite3"
    journal = RunTrace()

    async def run():
        async with record_trace(path, journal):
            journal.emit("started")
            async with asyncio.timeout(3):
                while True:
                    await asyncio.sleep(.02)
                    if path.is_file():
                        with open_database(path) as db:
                            if db.execute("PRAGMA user_version").fetchone()[0] == 5 and history(db):
                                assert history(db)[0]["status"] == "running"
                                break
            journal.emit("insufficient")

    asyncio.run(run())
    with open_database(path) as db:
        assert history(db)[0]["status"] == "insufficient"
