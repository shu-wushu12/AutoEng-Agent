import sqlite3

import pytest

from autoeng_agent.database import _create_run_tables, initialize_database, open_database


@pytest.fixture
def path(tmp_path):
    file = tmp_path / "cache" / "test.sqlite3"
    initialize_database(file)
    return file


UTC = "2026-01-01T00:00:00+00:00"
RUN = "INSERT INTO runs (run_id, started_utc, status) VALUES (?, ?, ?)"
EVENT = "INSERT INTO run_events (run_id, seq, utc, elapsed_ms, event) VALUES (?, ?, ?, ?, ?)"


def test_upgrade_preserves_legacy_report_and_events(tmp_path):
    file = tmp_path / "legacy.sqlite3"
    with open_database(file) as db:
        _create_run_tables(db)
        db.execute(RUN, ("old", UTC, "completed"))
        db.execute("UPDATE runs SET report_relpath = 'reports/old/report.md'")
        db.execute(EVENT, ("old", 1, UTC, 0, "started"))
    initialize_database(file)
    initialize_database(file)
    with open_database(file) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (5,)
        assert db.execute("SELECT * FROM runs").fetchall() == [
            ("old", UTC, "completed", "reports/old/report.md", None)
        ]
        assert db.execute("SELECT * FROM run_events").fetchall() == [
            ("old", 1, UTC, 0, "started", None, None, None, None, None)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_failed_migration_rolls_back_ddl(tmp_path):
    file = tmp_path / "conflict.sqlite3"
    with open_database(file) as db:
        _create_run_tables(db)
        db.execute(RUN, ("old", UTC, "running"))
        db.execute("CREATE INDEX runs_task ON runs(status)")
    with pytest.raises(sqlite3.OperationalError, match="runs_task"):
        initialize_database(file)
    with open_database(file) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (0,)
        assert db.execute("SELECT * FROM runs").fetchone() == ("old", UTC, "running", None)
        assert db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall() == [
            ("run_events",), ("runs",)
        ]


@pytest.mark.parametrize("version", [0, 6])
def test_unknown_database_untouched(tmp_path, version):
    file = tmp_path / "unknown.sqlite3"
    with open_database(file) as db:
        db.execute("CREATE TABLE unrelated (x TEXT)")
        if version == 6:
            db.execute("PRAGMA user_version = 6")
    with pytest.raises(ValueError):
        initialize_database(file)
    with open_database(file) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (version,)
        assert db.execute("SELECT name FROM sqlite_master").fetchall() == [("unrelated",)]


def test_reopen_after_initialization(path):
    with open_database(path) as db:
        db.execute(RUN, ("a", UTC, "running"))
        db.execute(EVENT, ("a", 1, UTC, 0, "started"))
        db.execute("UPDATE runs SET status = ? WHERE run_id = ?", ("partial", "a"))
    initialize_database(path)
    with open_database(path) as db:
        assert db.execute("""
            SELECT status, event, report_relpath FROM runs JOIN run_events USING (run_id)
        """).fetchall() == [("partial", "started", None)]
        assert "runs_status_started" in {row[1] for row in db.execute("PRAGMA index_list(runs)")}


def test_foreign_key_on_each_connection(path):
    for _ in range(2):
        with open_database(path) as db, pytest.raises(sqlite3.IntegrityError):
            db.execute(EVENT, ("missing", 1, UTC, 0, "started"))


def test_sequence_is_local_to_run(path):
    with open_database(path) as db:
        for key in ("a", "b"):
            db.execute(RUN, (key, UTC, "running"))
            db.execute(EVENT, (key, 1, UTC, 0, "started"))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(EVENT, ("a", 1, UTC, 1, "model"))


def test_duplicate_run_rolls_back_whole_transaction(path):
    with pytest.raises(sqlite3.IntegrityError):
        with open_database(path) as db:
            db.execute(RUN, ("a", UTC, "running"))
            db.execute(EVENT, ("a", 1, UTC, 0, "started"))
            db.execute(RUN, ("a", UTC, "completed"))
    with open_database(path) as db:
        for query in ("SELECT * FROM runs", "SELECT * FROM run_events"):
            assert db.execute(query).fetchall() == []


@pytest.mark.parametrize("seq,ms", [(0, 0), (1.5, 0), (1, -1), (1, "bad")])
def test_invalid_event(path, seq, ms):
    with open_database(path) as db:
        db.execute(RUN, ("a", UTC, "running"))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(EVENT, ("a", seq, UTC, ms, "started"))


def test_status_and_report(path):
    with open_database(path) as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(RUN, ("a", UTC, "started"))
        db.execute(RUN, ("a", UTC, "completed"))
        query = "UPDATE runs SET report_relpath = ? WHERE run_id = ?"
        db.execute(query, ("reports/a/report.md", "a"))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(query, ("reports/b/report.md", "a"))
