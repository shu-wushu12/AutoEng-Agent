import sqlite3

import pytest

from autoeng_agent.database import initialize_database, open_database
from autoeng_agent.repository import ConversationRepository
from examples import session_demo


@pytest.fixture
def path(tmp_path):
    file = tmp_path / "history.sqlite3"
    initialize_database(file)
    return file


def test_interleaved_messages_survive_reopen(path):
    with open_database(path) as db:
        repo = ConversationRepository(db)
        a, b = repo.create_session(), repo.create_session()
        first = repo.create_task(a.session_id)
        second = repo.create_task(a.session_id)
        other = repo.create_task(b.session_id)
        question = repo.add_message(first.task_id, "user", "What's 12 V / 48 Ω?")
        private = repo.add_message(other.task_id, "user", "另一个会话")
        followup = repo.add_message(second.task_id, "user", "再求功率")
        answer = repo.add_message(first.task_id, "assistant", "0.25 A")
    initialize_database(path)
    with open_database(path) as db:
        repo = ConversationRepository(db)
        assert repo.get_session(a.session_id) == a
        assert repo.get_session("missing") is None
        assert repo.list_tasks(a.session_id) == [first, second]
        assert repo.list_messages(a.session_id) == [question, followup, answer]
        assert repo.list_messages(b.session_id) == [private]
        assert repo.list_messages("missing") == []


@pytest.mark.parametrize("role,content", [
    ("tool", "raw"), ("system", "prompt"), ("user", " \t\n"), ("assistant", None)
])
def test_visible_text_only(path, role, content):
    with open_database(path) as db:
        repo = ConversationRepository(db)
        session = repo.create_session()
        task = repo.create_task(session.session_id)
        with pytest.raises(ValueError):
            repo.add_message(task.task_id, role, content)
        assert repo.list_messages(session.session_id) == []


def test_outer_transaction_owns_commit(path):
    with pytest.raises(sqlite3.IntegrityError):
        with open_database(path) as db:
            repo = ConversationRepository(db)
            session = repo.create_session()
            task = repo.create_task(session.session_id)
            repo.add_message(task.task_id, "user", "测试")
            repo.add_message("missing", "assistant", "无归属")
    with open_database(path) as db:
        repo = ConversationRepository(db)
        assert repo.get_session(session.session_id) is None
        assert repo.list_tasks(session.session_id) == []
        assert db.execute("SELECT count(*) FROM messages").fetchone() == (0,)


def test_task_and_message_constraints(path):
    with open_database(path) as db:
        repo = ConversationRepository(db)
        with pytest.raises(sqlite3.IntegrityError):
            repo.create_task("missing")
        task = repo.create_task(repo.create_session().session_id)
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("""
                INSERT INTO messages (task_id, role, content, created_utc)
                VALUES (?, 'tool', 'raw', ?)
            """, (task.task_id, task.created_utc))


def test_multiple_runs_cannot_be_reassigned(path):
    with open_database(path) as db:
        repo = ConversationRepository(db)
        task = repo.create_task(repo.create_session().session_id)
        other = repo.create_task(repo.create_session().session_id)
        db.executemany("INSERT INTO runs (run_id, started_utc, status) VALUES (?, ?, ?)",
                       [("b", "2026-01-02", "completed"), ("a", "2026-01-01", "failed")])
        with pytest.raises(sqlite3.IntegrityError):
            repo.link_run("missing", "a")
        for key in ("b", "a"):
            repo.link_run(task.task_id, key)
        with pytest.raises(ValueError):
            repo.link_run(other.task_id, "a")
        with pytest.raises(ValueError):
            repo.link_run(other.task_id, "missing")
        assert repo.list_run_ids(task.task_id) == ["a", "b"]
        assert repo.list_run_ids(other.task_id) == []


def test_demo(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    session_demo.main()
    output = capsys.readouterr().out
    assert "首个任务的运行数 2" in output
    assert "4 assistant 功率为 3 W。" in output
    assert not list(tmp_path.iterdir())
