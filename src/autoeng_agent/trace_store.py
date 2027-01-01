"""按序提交 SQLite 轨迹。数据库故障只停用本次记录，不触发工具重试。"""

import asyncio
import logging
import sqlite3
from contextlib import asynccontextmanager

from .database import initialize_database, open_database
from .checkpoints import commit_stage
from .exceptions import AgentError

TERMINAL = {"completed", "partial", "insufficient", "unsupported", "failed", "timed_out", "cancelled"}
EVENTS = TERMINAL | {"started", "lookup_done", "estimate_done", "spice_unknown", "restored",
                     "connecting", "ready", "offline", "model", "requested",
                     "dispatch", "received", "call_error", "retry", "feedback"}
TOOLS = {"mcp_current_amps", "mcp_calculate_power", "mcp_calculate_resistance",
         "mcp_lookup_datasheet", "estimate_bandwidth", "mcp_simulate_rc_lowpass",
         "mcp_simulate_lm358b_amplifier"}
SERVICES = {"engineering", "datasheet", "spice"}
ERRORS = {"AgentError", "MaxRoundsExceededError", "RetryLimitExceededError", "ModelResponseError",
          "ModelConnectionError", "MCPClientError", "MCPTransientError", "ToolExecutionError",
          "ToolArgumentError", "ToolNotFoundError", "TimeoutError", "ValueError", "OSError",
          "RuntimeError", "FileNotFoundError", "TypeError", "KeyError"}
LOCK_TIMEOUT = 0.25


def _label(value, allowed):
    if value is None:
        return None
    return value if isinstance(value, str) and value in allowed else "unknown"


def _count(value):
    return value if type(value) is int and value > 0 else None


def _write(path, row, verified, measurement, task_id, project, action, checkpoint):
    """连接、SQL 和关闭都在同一工作线程内进行。"""
    key, event = row["run_id"], row["event"]
    if event == "started":
        initialize_database(path, timeout=LOCK_TIMEOUT)
    with open_database(path, timeout=LOCK_TIMEOUT) as db:
        if event == "started":
            db.execute("INSERT INTO runs (run_id, started_utc, status, task_id) VALUES (?, ?, 'running', ?)",
                       (key, row["utc"], task_id))
            if project:
                db.execute("""
                    INSERT INTO project_runs (run_id, project_id, revision, action) VALUES (?, ?, ?, ?)
                """, (key, project.project_id, project.revision, action))
        db.execute("""
            INSERT INTO run_events (run_id, seq, utc, elapsed_ms, event, turn, service, tool,
                                    attempt, error_type)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (key, row["seq"], row["utc"], row["elapsed_ms"], _label(event, EVENTS),
              _count(row.get("turn")), _label(row.get("service"), SERVICES), _label(row.get("tool"), TOOLS),
              _count(row.get("attempt")), _label(row.get("error"), ERRORS)))
        if checkpoint:
            if event == "completed" and not (verified and measurement):
                raise ValueError("缺少已核验测量")
            commit_stage(db, checkpoint, project, row)
        if event in TERMINAL:
            report = f"reports/{key}/report.md" if verified and event == "completed" else None
            cursor = db.execute("""
                UPDATE runs SET status = ?, report_relpath = ?
                WHERE run_id = ? AND status = 'running'
            """, (event, report, key))
            if cursor.rowcount != 1:
                raise ValueError("运行状态不一致")
            if report and project and action == "verify" and measurement is not None:
                db.execute("""
                    UPDATE project_runs SET ngspice_hz=?, interpolated_hz=?, report_digest=? WHERE run_id=?
                """, (*measurement, key))


async def _consume(path, queue, task_id, project, action, checkpoint):
    try:
        while (item := await queue.get()) is not None:
            if isinstance(item, asyncio.Future):
                item.set_result(None)
                continue
            await asyncio.to_thread(_write, path, *item, task_id, project, action, checkpoint)
    except (sqlite3.Error, OSError, ValueError, OverflowError) as exc:
        logging.getLogger(__name__).warning(
            "SQLite 轨迹写入失败（%s），本次历史可能不完整，继续保留内存记录", type(exc).__name__
        )
        return False
    return True


@asynccontextmanager
async def record_trace(path, journal, task_id=None):
    queue = asyncio.Queue()
    writer = asyncio.create_task(_consume(path, queue, task_id, journal.project, journal.project_action,
                                          journal.checkpoint))

    async def flush():
        # 等待前序事件提交或写线程提前退出。asyncio.wait 不会将外部取消传给写入方。
        marker = asyncio.get_running_loop().create_future()
        queue.put_nowait(marker)
        await asyncio.wait((marker, writer), return_when=asyncio.FIRST_COMPLETED)
        if not marker.done():
            writer.result()  # 并发登记冲突等业务异常原样返回给调用者。
            raise AgentError("检查点未提交或已被接续，停止执行，不发送仿真")

    journal.flush = flush
    journal.event_sink = queue.put_nowait
    try:
        yield
    finally:
        journal.event_sink = None
        journal.flush = None
        queue.put_nowait(None)
        journal.sqlite_saved = await asyncio.shield(writer)
