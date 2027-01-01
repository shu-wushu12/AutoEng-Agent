"""在临时库保存两轮模拟对话，关闭连接后按会话读取。"""

from pathlib import Path
from tempfile import TemporaryDirectory

from autoeng_agent.core.reliability import RunTrace
from autoeng_agent.database import initialize_database, open_database
from autoeng_agent.repository import ConversationRepository


def main():
    with TemporaryDirectory() as directory:
        path = Path(directory) / "day73.sqlite3"
        initialize_database(path)
        with open_database(path) as db:
            repo = ConversationRepository(db)
            session = repo.create_session()
            first = repo.create_task(session.session_id)
            repo.add_message(first.task_id, "user", "12 V、48 Ω，求电流。")
            # 只构造示例摘要。真实轨迹接入留到 Day 7.4。
            for status in ("timed_out", "completed"):
                trace = RunTrace()
                trace.emit("started")
                db.execute(
                    "INSERT INTO runs (run_id, started_utc, status) VALUES (?, ?, ?)",
                    (trace.run_id, trace.events[0]["utc"], status),
                )
                repo.link_run(first.task_id, trace.run_id)
            repo.add_message(first.task_id, "assistant", f"电流为 {12 / 48:g} A。")

            second = repo.create_task(session.session_id)
            repo.add_message(second.task_id, "user", "同一工况下功率是多少？")
            repo.add_message(second.task_id, "assistant", f"功率为 {12 ** 2 / 48:g} W。")

        with open_database(path) as db:
            repo = ConversationRepository(db)
            tasks = repo.list_tasks(session.session_id)
            print("模拟会话的任务数", len(tasks))
            print("首个任务的运行数", len(repo.list_run_ids(tasks[0].task_id)))
            for message in repo.list_messages(session.session_id):
                print(message.message_id, message.role, message.content)


if __name__ == "__main__":
    main()
