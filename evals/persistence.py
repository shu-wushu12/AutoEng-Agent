"""v0.5 SQLite microbenchmark and optional cross-process project verification."""

import argparse
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from autoeng_agent.database import open_database
from autoeng_agent.history import history
from autoeng_agent.projects import create_project, inspect_project, report_digest
from autoeng_agent.repository import ConversationRepository
from autoeng_agent.sessions import new_session, save_pair


def check(db):
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("SQLite 完整性或外键检查失败")


def benchmark(path, count):
    """Separate committed writes from reads on a warm connection. Synthetic data only."""
    sid = new_session(path)
    writes, reads = [], []
    for i in range(count):
        with open_database(path) as db:
            task = ConversationRepository(db).create_task(sid)
            db.execute("INSERT INTO runs VALUES (?, 'utc', 'completed', NULL, ?)", (str(i), task.task_id))
            db.execute("INSERT INTO run_events(run_id,seq,utc,elapsed_ms,event) VALUES (?,1,'utc',1,'completed')",
                       (str(i),))
        start = perf_counter_ns()
        save_pair(path, task.task_id, f"question {i}", "answer")
        writes.append(perf_counter_ns() - start)
    with open_database(path) as db:
        check(db)
        repo = ConversationRepository(db)
        for _ in range(count):
            start = perf_counter_ns()
            pairs = list(repo.recent_pairs(sid, 8))
            reads.append(perf_counter_ns() - start)
            if pairs != [(f"question {i}", "answer") for i in reversed(range(max(0, count-8), count))]:
                raise ValueError("会话顺序或消息配对错误")

    def stats(samples):
        return {"p50": round(median(samples)/1e6, 4),
                "p95": round(sorted(samples)[math.ceil(.95*count)-1]/1e6, 4)}
    return {"samples": count, "save_pair_ms": stats(writes), "recent_pairs_ms": stats(reads)}


def live(source, cache):
    """Copy only the four local inputs. Never open the user's history or mutate original reports."""
    for name in ("lm358.pdf", "lm358.rows.json", "lm358-pdf.idx", "day56/slom472.zip"):
        target = cache / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, target)
    project = create_project(cache, "release")
    path = cache / "history.sqlite3"
    request = ["验证项目", "--project", project.project_id, "--request-id", "release-test"]

    def run(*args, expected=0):
        result = subprocess.run([sys.executable, "-X", "utf8", "-m", "autoeng_agent.mcp_agent",
                                 "--cache", str(cache), *args], capture_output=True, encoding="utf8", timeout=360)
        if result.returncode != expected:
            raise RuntimeError(result.stderr or result.stdout)
        return result.stdout

    run(*request, "--pause-after", "estimate", expected=2)
    with open_database(path) as db:
        parent, stage = db.execute("SELECT run_id, stage FROM checkpoints").fetchone()
        if stage != "estimate_done" or history(db, run_id=parent)["status"] != "partial":
            raise ValueError("未在估算后暂停")
    run("--resume", parent)
    reply = run(*request)
    with open_database(path) as db:
        check(db)
        child, predecessor, stage, digest, hz = db.execute("""
            SELECT run_id,parent_id,stage,report_digest,ngspice_hz FROM verification_requests
            JOIN checkpoints USING(run_id) JOIN project_runs USING(run_id) WHERE request_id='release-test'
        """).fetchone()
        runs = db.execute("SELECT count(*) FROM runs").fetchone()[0]
        dispatches = db.execute("""SELECT run_id,service FROM run_events WHERE event='dispatch'
                                   ORDER BY rowid""").fetchall()
        record = history(db, run_id=child)
    _, valid, summary = inspect_project(cache, project.project_id)
    if (runs != 2 or predecessor != parent or stage != "verified" or record["status"] != "completed"
            or dispatches != [(parent, "datasheet"), (child, "spice")] or digest != report_digest(cache, child)
            or not valid or child not in summary or child not in reply or "复用" not in reply
            or not 142000 < hz < 143000):
        raise ValueError("运行归属、分发次数、报告核验或结果复用异常")
    return {"runs": runs, "dispatches": [item[1] for item in dispatches], "ngspice_hz": hz, "reused": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=200)
    parser.add_argument("--live-cache", type=Path, help="使用本机模型和仿真器，从此目录复制实验输入")
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("样本数必须为正数")
    with TemporaryDirectory() as directory:
        root = Path(directory)
        result = benchmark(root / "bench.sqlite3", args.samples)
        if args.live_cache:
            result["project"] = live(args.live_cache, root / "live")
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
