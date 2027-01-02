"""双 RC 批次检查点。与工程项目数据库分开，只有 ready 允许领取。"""

import hashlib
import json
import re
import sqlite3
from contextlib import closing, contextmanager
from uuid import uuid4

from .core.executor import report_path, verify_rc
from .exceptions import AgentError
from .projects import report_digest
from .workflow import RC


class BatchCheckpoint:
    def __init__(self, cache, plan, resume=None):
        self.cache = cache
        self.path = cache / "rc_batches.sqlite3"
        self.batch = uuid4().hex if resume is None else resume
        self.plan = plan
        self.spec = plan.to_json()
        if resume is not None:
            if not re.fullmatch("[0-9a-f]{32}", resume) or not self.path.is_file():
                raise AgentError("找不到 RC 批次")
            return
        cache.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS rc_steps (
                batch TEXT, step TEXT, plan TEXT NOT NULL, stage TEXT NOT NULL,
                report_id TEXT UNIQUE, payload TEXT, digest TEXT, PRIMARY KEY(batch, step))""")
            db.executemany("INSERT INTO rc_steps(batch,step,plan,stage) VALUES (?,?,?,'ready')",
                           [(self.batch, s.step_id, self.spec) for s in plan.steps if s.tool == RC])

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
            yield db

    def claim(self, key, report_id):
        # 条件更新与提交必须早于 dispatch，即使两个进程同时恢复也只有一个能发送。
        with self.transaction() as db:
            changed = db.execute("""UPDATE rc_steps SET stage='spice_unknown', report_id=?
                WHERE batch=? AND step=? AND plan=? AND stage='ready' AND report_id IS NULL""",
                                 (report_id, self.batch, key, self.spec))
            if changed.rowcount != 1:
                raise AgentError("该步骤已被领取或状态异常，禁止重放")

    def _digest(self, key, report_id, payload):
        files = report_digest(self.cache, report_id)
        values = [self.batch, key, self.spec, report_id, payload, files]
        return hashlib.sha256(json.dumps(values).encode()).hexdigest()

    def save(self, key, report_id, data):
        payload = json.dumps(data, allow_nan=False)
        digest = self._digest(key, report_id, payload)
        with self.transaction() as db:
            changed = db.execute("""UPDATE rc_steps SET stage='verified', payload=?, digest=?
                WHERE batch=? AND step=? AND plan=? AND stage='spice_unknown' AND report_id=?""",
                                 (payload, digest, self.batch, key, self.spec, report_id))
            if changed.rowcount != 1:
                raise AgentError("无法确认该步骤的领取记录")

    def verified(self):
        with self.transaction() as db:
            rows = db.execute("SELECT step,plan,stage,report_id,payload,digest FROM rc_steps WHERE batch=?",
                              (self.batch,)).fetchall()
        if {row[0] for row in rows} != {s.step_id for s in self.plan.steps if s.tool == RC}:
            raise AgentError("RC 批次不存在或步骤不完整")
        results = {}
        for key, spec, stage, report_id, payload, digest in rows:
            if spec != self.spec:
                raise AgentError("批次计划已经变化")
            if stage == "ready" and report_id is None and payload is None and digest is None:
                continue
            if stage != "verified":
                raise AgentError(f"{key} 状态 {stage}，报告 ID {report_id}，禁止重放，请人工核对")
            try:
                if digest != self._digest(key, report_id, payload):
                    raise ValueError("摘要不符")
                data = json.loads(payload)
                args = self.plan.by_id[key].arguments
                verify_rc(data, args["resistance_ohm"], args["capacitance_farad"])
                report_path(data, self.cache, report_id)
            except (AgentError, KeyError, OSError, TypeError, ValueError) as exc:
                raise AgentError(f"{key} 已保存测量或报告核验失败，禁止重放") from exc
            results[key] = data
        return results
