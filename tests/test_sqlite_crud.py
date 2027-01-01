import sqlite3

import pytest

from autoeng_agent.core.reliability import RunTrace
from autoeng_agent.database import initialize_database, open_database
from examples import sqlite_crud as crud


@pytest.fixture
def sample(tmp_path):
    path = tmp_path / "day72.sqlite3"
    initialize_database(path)
    trace = RunTrace()
    trace.emit("started")
    trace.emit("unsupported")
    with open_database(path) as db:
        crud.create_run(db, trace.events[0])
    return path, trace.run_id, trace.events[1]


def test_commit_and_conditional_update(sample):
    path, key, event = sample
    with open_database(path) as db:
        assert crud.mark_unsupported(db, event) == 1
        assert crud.mark_unsupported(db, event) == 0
    with open_database(path) as db:
        assert crud.read_status(db, key) == "unsupported"
        assert crud.read_events(db, key) == [(1, "started"), (2, "unsupported")]


def test_manual_rollback_stops_at_last_commit(sample):
    path, key, event = sample
    with open_database(path) as db:
        crud.create_run(db, dict(event, run_id="other", event="started", seq=1))
        db.commit()
        crud.mark_unsupported(db, event)
        assert crud.read_status(db, key) == "unsupported"
        db.rollback()
    with open_database(path) as db:
        assert crud.read_status(db, "other") == "running"
        assert crud.read_status(db, key) == "running"
        assert crud.read_events(db, key) == [(1, "started")]


def test_event_conflict_rolls_back_status(sample):
    path, key, event = sample
    with pytest.raises(sqlite3.IntegrityError):
        with open_database(path) as db:
            crud.mark_unsupported(db, dict(event, seq=1))
    with open_database(path) as db:
        assert crud.read_status(db, key) == "running"
        assert crud.read_events(db, key) == [(1, "started")]


def test_wrong_event_rejected(sample):
    path, key, event = sample
    with open_database(path) as db:
        with pytest.raises(ValueError):
            crud.mark_unsupported(db, dict(event, event="failed"))
        assert crud.read_status(db, key) == "running"


def test_parent_delete_blocked(sample):
    path, key, _ = sample
    with pytest.raises(sqlite3.IntegrityError) as error:
        with open_database(path) as db:
            db.execute("DELETE FROM runs WHERE run_id = ?", (key,))
    assert error.value.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY
    with open_database(path) as db:
        assert crud.read_status(db, key) == "running"
        assert crud.read_events(db, key) == [(1, "started")]


def test_delete_only_selected_run(sample):
    path, key, event = sample
    with open_database(path) as db:
        crud.create_run(db, dict(event, run_id="other", event="started", seq=1))
        crud.mark_unsupported(db, event)
        assert crud.delete_run(db, key) == (2, 1)
        assert crud.delete_run(db, key) == (0, 0)
    with open_database(path) as db:
        assert crud.read_status(db, key) is None
        assert crud.read_events(db, key) == []
        assert crud.read_events(db, "other") == [(1, "started")]
        assert crud.read_status(db, "other") == "running"


def test_quoted_missing_id_is_a_single_value(sample):
    path, key, event = sample
    missing = "doesn't exist"
    with open_database(path) as db:
        assert crud.read_status(db, missing) is None
        assert crud.read_events(db, missing) == []
        assert crud.mark_unsupported(db, dict(event, run_id=missing)) == 0
        assert crud.delete_run(db, missing) == (0, 0)
        assert crud.read_status(db, key) == "running"


def test_demo_runs_in_isolation(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    crud.main()
    output = capsys.readouterr().out
    assert "SQLITE_CONSTRAINT_FOREIGNKEY" in output
    assert "删除后 None []" in output
    assert not list(tmp_path.iterdir())
