"""本地 LM358B 同相放大器项目。设计变更追加修订，运行始终归属启动时的修订。"""

import argparse
import hashlib
import json
import math
import re
import sqlite3
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .database import initialize_database, open_database
from .tools.bandwidth import estimate_hz, to_hz


@dataclass(frozen=True)
class Design:
    gain: float = 10
    rail_v: float = 2.5
    load_ohm: float = 10000
    rg_ohm: float = 1000

    def __post_init__(self):
        if (any(type(x) not in (int, float) or not math.isfinite(x) or x <= 0
                for x in (self.gain, self.rail_v, self.load_ohm, self.rg_ohm))
                or self.gain <= 1 or not 0 < self.rf_ohm < math.inf):
            raise ValueError("同相增益须大于 1，电源幅值和电阻须为有限正数")

    @property
    def rf_ohm(self):
        return (self.gain - 1) * self.rg_ohm


@dataclass(frozen=True)
class Evidence:
    pdf_sha256: str
    source_row: int
    gbw_hz: float


@dataclass(frozen=True)
class Revision:
    project_id: str
    revision: int
    name: str
    design: Design
    evidence: Evidence | None


def verified_gbw_row(cache):
    """核对已有表与本地 PDF 的重新提取结果。没有资料时只保存设计约束。"""
    pdf, table = cache / "lm358.pdf", cache / "lm358.rows.json"
    if not pdf.is_file() or not table.is_file():
        return None
    try:
        from .datasheet import parse_pdf
        from pdfplumber.utils.exceptions import PdfminerException
    except ImportError:
        return None
    try:
        rows = json.loads(table.read_text(encoding="utf8"))
        matches = [r for r in rows if r["part"] == "LM358B" and r["symbol"] == "GBW"]
        if len(matches) != 1:
            return None
        row = matches[0]
        if (row["document"] != "SLOS068AB" or row["page"] != 6 or row["section"] != "5.5"
                or row["temperature"] != "TA = 25°C" or row["condition"] or row["unit"] != "MHz"
                or row not in parse_pdf(pdf)):
            return None
        to_hz(row["typ"], row["unit"])
        return row
    except (PdfminerException, OSError, KeyError, TypeError, ValueError, IndexError):
        return None


def read_evidence(cache):
    row = verified_gbw_row(cache)
    if row is not None:
        return Evidence(row["sha256"], row["row"], to_hz(row["typ"], row["unit"]))


def load_revision(db, project_id, revision=None):
    row = db.execute("""
        SELECT p.name, r.revision, r.gain, r.rail_v, r.load_ohm, r.rg_ohm,
               r.pdf_sha256, r.source_row, r.gbw_hz
        FROM projects p JOIN project_revisions r USING(project_id)
        WHERE p.project_id = ? AND (? IS NULL OR r.revision = ?)
        ORDER BY r.revision DESC LIMIT 1
    """, (project_id, revision, revision)).fetchone()
    if row is None:
        raise ValueError("找不到项目或指定修订版")
    return Revision(project_id, row[1], row[0], Design(*row[2:6]), Evidence(*row[6:]) if row[6] else None)


def save_revision(db, item):
    d, e = item.design, item.evidence
    db.execute("""
        INSERT INTO project_revisions
        (project_id, revision, created_utc, gain, rail_v, load_ohm, rg_ohm, pdf_sha256, source_row, gbw_hz)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (item.project_id, item.revision, datetime.now(timezone.utc).isoformat(),
          d.gain, d.rail_v, d.load_ohm, d.rg_ohm, e.pdf_sha256 if e else None,
          e.source_row if e else None, e.gbw_hz if e else None))


def create_project(cache, name, design=Design()):
    name = name.strip()
    if not name or len(name) > 100 or not name.isprintable():
        raise ValueError("项目名须为 1 到 100 个可打印字符")
    item = Revision(uuid4().hex, 1, name, design, read_evidence(cache))
    path = cache / "history.sqlite3"
    initialize_database(path)
    with open_database(path) as db:
        db.execute("INSERT INTO projects VALUES (?, ?, 'LM358B_non_inverting_25C')", (item.project_id, name))
        save_revision(db, item)
    return item


def revise(cache, project_id, base, **changes):
    if not (cache / "history.sqlite3").is_file():
        raise ValueError("项目库不存在")
    evidence = read_evidence(cache)
    with open_database(cache / "history.sqlite3") as db:
        old = load_revision(db, project_id)
        if base != old.revision:
            raise ValueError("项目已有新修订，请先查看最新版本")
        design = replace(old.design, **changes)
        if design == old.design and evidence == old.evidence:
            raise ValueError("设计和证据均未改变")
        item = Revision(project_id, base + 1, old.name, design, evidence)
        save_revision(db, item)
    return item


def report_digest(cache, run_id):
    if not re.fullmatch("[0-9a-f]{32}", run_id):
        raise ValueError("无效的运行 ID")
    folder = cache / "reports" / run_id
    digest = hashlib.sha256()
    for name in ("report.md", "sweep.csv", "bode.png"):
        file = folder / name
        if file.resolve() != file.absolute() or not file.is_file() or not file.stat().st_size:
            raise ValueError("报告文件不完整或路径异常")
        with file.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()


def verified_measurement(cache, key, measured, interpolated, digest, relpath):
    """文件摘要不覆盖数据库中的数值。读取时也执行交点一致性检查。"""
    if (relpath != f"reports/{key}/report.md"
            or not all(type(hz) in (int, float) and math.isfinite(hz) and hz > 0
                       for hz in (measured, interpolated))
            or not math.isclose(measured, interpolated, rel_tol=1e-4)):
        return False
    try:
        return report_digest(cache, key) == digest
    except (OSError, ValueError):
        return False


def inspect_project(cache, project_id, revision=None):
    path = cache / "history.sqlite3"
    if not path.is_file():
        raise ValueError("项目库不存在")
    with open_database(path) as db:
        latest = load_revision(db, project_id)
        item = latest if revision is None else load_revision(db, project_id, revision)
        result = db.execute("""
            SELECT p.run_id, p.ngspice_hz, p.interpolated_hz, p.report_digest, r.report_relpath
            FROM project_runs p JOIN runs r USING(run_id)
            WHERE p.project_id=? AND p.revision=? AND p.action='verify'
              AND r.status='completed' AND p.report_digest IS NOT NULL
            ORDER BY r.started_utc DESC, p.run_id LIMIT 1
        """, (project_id, item.revision)).fetchone()
    d, e = item.design, item.evidence
    valid = e is not None and read_evidence(cache) == e
    label = "当前" if item == latest else "历史，仅适用于此版本"
    lines = [f"{item.name} · {project_id} · v{item.revision}（{label}）",
             f"LM358B 同相，25°C，目标增益 {d.gain:g}，±{d.rail_v:g} V，外接 {d.load_ohm:g} Ω",
             f"Rg {d.rg_ohm:g} Ω，按目标推导 Rf {d.rf_ohm:g} Ω"]
    if valid:
        lines += [f"SLOS068AB §5.5 第 6 页第 {e.source_row} 行，典型 GBW {e.gbw_hz/1e6:g} MHz，PDF SHA-256 {e.pdf_sha256}",
                  f"单主极点理论估算 {estimate_hz(e.gbw_hz, d.gain)/1000:g} kHz"]
    else:
        lines.append("手册证据缺失或已变化，请核对 PDF 和参数表，再更新修订。")
    if d != Design():
        lines.append("当前 SPICE 仅支持增益 10、±2.5 V、外接 10 kΩ、Rg 1 kΩ 的固定工况。")
    if result is None:
        lines.append("此版本暂无已核验仿真，不能沿用其他版本的报告。")
    else:
        key, measured, interpolated, digest, relpath = result
        intact = verified_measurement(cache, *result)
        if valid and intact and d == Design():
            lines.append(f"TI SLOM472C，ngspice {measured/1000:g} kHz，插值 {interpolated/1000:.6f} kHz，报告 {relpath}")
        else:
            lines.append(f"运行 {key} 的证据或报告未通过复核，暂不采纳。")
    return item, valid, "\n".join(lines)


def revision_log(db, project_id):
    """每版单独统计已有测量数量，不把查看、拒绝或失败计成仿真。"""
    load_revision(db, project_id)
    return db.execute("""
        SELECT r.revision, r.created_utc, r.gain, r.rail_v, r.load_ohm, r.rg_ohm,
               COUNT(p.report_digest)
        FROM project_revisions r LEFT JOIN project_runs p USING(project_id, revision)
        WHERE r.project_id = ? GROUP BY r.revision ORDER BY r.revision DESC
    """, (project_id,)).fetchall()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(".autoeng-cache"))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    commands.add_parser("log").add_argument("project_id")
    create = commands.add_parser("create")
    create.add_argument("name")
    edit = commands.add_parser("revise")
    edit.add_argument("project_id")
    edit.add_argument("--base", type=int, required=True)
    for cmd in (create, edit):
        for option in ("gain", "rail-v", "load-ohm", "rg-ohm"):
            cmd.add_argument("--" + option, type=float)
    show = commands.add_parser("show")
    show.add_argument("project_id")
    show.add_argument("--revision", type=int)
    args = parser.parse_args(argv)
    cache = args.cache.resolve()
    path = cache / "history.sqlite3"
    try:
        if args.command in ("create", "revise"):
            changes = {k: v for k, v in vars(args).items() if k in Design.__annotations__ and v is not None}
            if args.command == "create":
                item = create_project(cache, args.name, Design(**changes))
            else:
                item = revise(cache, args.project_id, args.base, **changes)
            print(f"项目 ID {item.project_id} v{item.revision}")
            if not item.evidence:
                print("仅保存设计，尚无可核验的手册证据")
        elif args.command == "show":
            print(inspect_project(cache, args.project_id, args.revision)[2])
        elif not path.is_file():
            print("暂无本地项目库")
        elif args.command == "log":
            with open_database(path) as db:
                for n, utc, gain, rail, load, rg, count in revision_log(db, args.project_id):
                    print(f"v{n} {utc} 增益 {gain:g} ±{rail:g} V 负载 {load:g} Ω Rg {rg:g} Ω 已存测量 {count}")
        else:
            with open_database(path) as db:
                for key, name, rev in db.execute("""
                    SELECT project_id, name, MAX(revision) FROM projects
                    JOIN project_revisions USING(project_id) GROUP BY project_id ORDER BY name
                """):
                    print(key, name, f"v{rev}")
    except (ValueError, sqlite3.Error, OSError) as exc:
        raise SystemExit(f"项目操作失败：{exc}") from exc


if __name__ == "__main__":
    main()
