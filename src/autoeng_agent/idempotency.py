"""按调用方给出的请求 ID 查找固定工况验证。唯一占用在 started 事务中完成。"""

import re

from .database import initialize_database, open_database
from .exceptions import AgentError
from .projects import load_revision, verified_measurement


def previous_result(cache, request_id, project, evidence_valid):
    """返回已核验的历史结果。只有未登记的请求才能返回 None。"""
    if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", request_id):
        raise ValueError("请求 ID 限 1 到 64 位英文字母、数字、点、下划线或短横线，以字母或数字开头")
    path = cache / "history.sqlite3"
    initialize_database(path)
    with open_database(path) as db:
        row = db.execute("""
            SELECT q.run_id, p.project_id, p.revision, c.stage, r.status,
                   p.ngspice_hz, p.interpolated_hz, p.report_digest, r.report_relpath
            FROM verification_requests q
            JOIN checkpoints c USING(run_id)
            JOIN project_runs p USING(run_id)
            JOIN runs r USING(run_id)
            WHERE q.request_id=?
        """, (request_id,)).fetchone()
        if row is None:
            return None
        key, project_id, revision, stage, status, measured, interpolated, digest, relpath = row
        if (project_id, revision) != (project.project_id, project.revision) or load_revision(db, project_id) != project:
            raise AgentError("请求 ID 已绑定其他项目或修订，拒绝复用")
    if stage == "spice_unknown":
        raise AgentError(f"运行 {key} 仿真结果未确认，禁止重放，请核对原轨迹和报告")
    if stage != "verified" or status != "completed":
        raise AgentError(f"请求已登记，运行 {key} 处于 {status}/{stage}，确认原进程停止后可检查 --resume {key}")
    if not evidence_valid:
        raise AgentError("手册证据复核失败，拒绝复用或重发")
    if not verified_measurement(cache, key, measured, interpolated, digest, relpath):
        raise AgentError(f"运行 {key} 的报告或测量未通过复核，拒绝复用或重发")
    return (f"复用已核验运行 {key}（项目 {project_id} v{revision}），未重新仿真。\n"
            f"ngspice {measured/1000:.3f} kHz，插值 {interpolated/1000:.6f} kHz，报告 {relpath}")
