"""Day 7.5 实机回归。每轮启动独立 Python 进程，使用临时库和真实本地模型。"""

import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from autoeng_agent.database import open_database
from autoeng_agent.history import history
from autoeng_agent.repository import ConversationRepository
from autoeng_agent.sessions import new_session
from autoeng_agent.tools.session_dc import CURRENT, POWER


def main():
    with TemporaryDirectory() as directory:
        path = Path(directory) / "history.sqlite3"
        a, b = new_session(path), new_session(path)
        followup = "刚才那个电路的功率是多少？"
        cases = [
            (a, "12 V、48 Ω，求电流。", "completed", "0.25 A", [CURRENT]),
            (b, followup, "insufficient", "请明确", []),
            (a, followup, "completed", "3 W", [CURRENT, POWER]),
            (a, "电阻改为 24 Ω，功率呢？", "completed", "6 W", [CURRENT, POWER]),
        ]
        for number, (sid, question, status, expected, tools) in enumerate(cases, 1):
            subprocess.run([sys.executable, "-X", "utf8", "-m", "autoeng_agent.mcp_agent",
                            question, "--cache", directory, "--session", sid], check=True)
            with open_database(path) as db:
                repo = ConversationRepository(db)
                task = repo.list_tasks(sid)[-1]
                run_id, = repo.list_run_ids(task.task_id)
                record = history(db, run_id=run_id)
                events = record["events"]
                actual = [e["tool"] for e in events if e["event"] == "dispatch"]
                question_row, answer_row = repo.list_messages(sid)[-2:]
                if (record["status"] != status or actual != tools
                        or question_row.content != question or expected not in answer_row.content
                        or question_row.task_id != task.task_id or answer_row.task_id != task.task_id):
                    raise SystemExit(f"场景 {number} 的状态、工具顺序或问答不符合预期")
                print(f"场景 {number} 通过，纠错 {sum(e['event'] == 'feedback' for e in events)} 次", flush=True)


if __name__ == "__main__":
    main()
