from __future__ import annotations

import csv
import io
import json
import os
import pathlib
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from .db import Database
from .jobs import sync_all, sync_attendance, sync_reservations, sync_shifts, sync_user_groups
from .sources import CdpClient, RetryPolicy
from .plans import load_plan_file


STYLE = """
:root{font-family:Inter,Segoe UI,Arial,sans-serif;color:#182437;background:#f7f9fc;line-height:1.45;--nav:#0b172a;--nav2:#132541;--blue:#3667e8;--muted:#718096;--line:#e7ecf3;--surface:#fff}
*{box-sizing:border-box}body{margin:0;background:var(--bg)}.shell{display:grid;grid-template-columns:248px 1fr;min-height:100vh}
aside{background:var(--nav);color:#dbe7f8;padding:24px 16px;position:sticky;top:0;height:100vh}.brand{display:flex;align-items:center;gap:10px;padding:3px 10px 28px;font-size:19px;font-weight:750;letter-spacing:-.03em}.brand:before{content:"S";display:grid;place-items:center;width:30px;height:30px;border-radius:9px;background:#5b7cf2;color:#fff;font-size:15px}.sub{font-size:11px;color:#8295b3;margin:-20px 10px 28px}.nav-label{color:#6e83a5;text-transform:uppercase;letter-spacing:.12em;font-size:10px;margin:22px 12px 8px}nav a{display:flex;align-items:center;gap:10px;color:#aec0da;text-decoration:none;padding:10px 12px;border-radius:8px;margin:3px 0;font-size:13px}nav a:hover,nav a.active{background:var(--nav2);color:#fff}main{padding:38px 46px;max-width:1500px;width:100%}.head{display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:30px}.eyebrow{font-size:11px;text-transform:uppercase;letter-spacing:.12em;color:var(--blue);font-weight:700}.head h2{font-size:30px;letter-spacing:-.04em;margin:5px 0;color:#122037}.head p{margin:0;color:var(--muted)}.sync{background:#edf7f1;border:1px solid #c9ebd9;color:#237a50;border-radius:999px;padding:8px 12px;font-size:12px}.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-bottom:24px}.card,.panel{background:var(--surface);border:1px solid var(--line);border-radius:14px;box-shadow:0 5px 18px #15223808}.card{padding:18px 20px;position:relative;overflow:hidden}.card:after{content:"";position:absolute;right:0;top:0;width:4px;height:100%;background:#dbe4ff}.card:nth-child(2):after{background:#d9f4e7}.card:nth-child(3):after{background:#ffe9c8}.card:nth-child(4):after{background:#f6d8df}.label{font-size:12px;color:var(--muted)}.value{font-size:30px;font-weight:750;margin-top:8px;color:#152238}.accent{color:var(--blue)}.grid{display:grid;grid-template-columns:1.1fr .9fr;gap:18px}.panel{padding:20px}.panel h3{font-size:15px;margin:0 0 16px;color:#20304a}.table-wrap{overflow:auto}table{border-collapse:collapse;width:100%;font-size:13px}th{text-align:left;color:#7b8798;font-size:10px;text-transform:uppercase;letter-spacing:.08em;font-weight:700;background:#fbfcfe}th,td{padding:12px 11px;border-bottom:1px solid var(--line);white-space:nowrap}tr:hover td{background:#fafcff}td{font-variant-numeric:tabular-nums}.pill{border-radius:999px;padding:4px 9px;background:#edf2f7;color:#536277;font-size:11px}.pill.ok{background:#e5f7ee;color:#22794f}.pill.warn{background:#fff1df;color:#a45e11}.empty{padding:28px;color:#8792a2;text-align:center}.links{display:flex;flex-wrap:wrap;gap:9px;margin-top:18px}.links button{padding:9px 12px;border:1px solid #dce5f2;border-radius:8px;color:#2f5fc5;background:#fbfdff;cursor:pointer;font:inherit;font-size:12px}.links button:hover{background:#f0f5ff}.links a{padding:9px 12px;border:1px solid #dce5f2;border-radius:8px;color:#2f5fc5;text-decoration:none;background:#fbfdff;font-size:12px}.links a:hover{background:#f0f5ff;border-color:#a9bff0}@media(max-width:680px){.shell{grid-template-columns:1fr}aside{position:static;height:auto;padding:16px}aside .sub{display:none}nav{display:flex;overflow:auto}.nav-label{display:none}main{padding:24px}.cards{grid-template-columns:repeat(2,1fr)}.grid{grid-template-columns:1fr}}@media(max-width:520px){.cards{grid-template-columns:1fr}.head{display:block}.sync{display:inline-block;margin-top:14px}}
"""


def dashboard(db: Database) -> dict:
    metrics = dict(db.rows("SELECT COUNT(*) total, COALESCE(SUM(booked_count),0) reserved, COALESCE(SUM(CASE WHEN is_active=1 THEN total_capacity-booked_count ELSE 0 END),0) open FROM shifts WHERE canceled_at IS NULL")[0])
    metrics.update(dict(db.rows("SELECT SUM(CASE WHEN is_active=1 THEN 1 ELSE 0 END) active_shifts, SUM(CASE WHEN booked_count>total_capacity THEN 1 ELSE 0 END) over_capacity FROM shifts WHERE canceled_at IS NULL")[0]))
    attendance_summary = dict(db.rows("SELECT SUM(CASE WHEN status IN ('present_full','present_partial','in_progress','partial','full','حضور جزئی','درحال حضور','در حال حضور','حضور کامل') THEN 1 ELSE 0 END) present, SUM(CASE WHEN status='absent' THEN 1 ELSE 0 END) absent, SUM(CASE WHEN status='pending' THEN 1 ELSE 0 END) pending FROM attendance_events")[0])
    metrics.update(attendance_summary)
    decided = int(metrics["present"] or 0) + int(metrics["absent"] or 0)
    metrics["attendance_rate"] = round(100 * int(metrics["present"] or 0) / decided, 1) if decided else None
    runs = db.rows("SELECT source_key,status,finished_at,rows_written,retry_count,error_message FROM sync_runs ORDER BY started_at DESC LIMIT 8")
    present_statuses = {"present_full", "present_partial", "in_progress", "partial", "full", "حضور جزئی", "درحال حضور", "در حال حضور", "حضور کامل"}
    attendance_by_shift = {row["source_shift_id"]: int(row["attendance_count"] or 0) for row in db.rows("SELECT source_shift_id,COUNT(DISTINCT source_user_id) attendance_count FROM attendance_events WHERE status IN ('present_full','present_partial','in_progress','partial','full','حضور جزئی','درحال حضور','در حال حضور','حضور کامل') GROUP BY source_shift_id")}
    grouped = {}
    for shift in db.rows("SELECT source_shift_id,start_at,task_name,location_name,location_code,total_capacity,booked_count,is_active,canceled_at FROM shifts WHERE canceled_at IS NULL"):
        start = str(shift["start_at"] or "")
        work_date = start[:10]
        try:
            hour = int(start[11:13])
        except (ValueError, TypeError):
            hour = -1
        shift_name = "Shift 1 · Morning" if 6 <= hour <= 8 else ("Shift 2 · Evening" if 15 <= hour <= 20 else "Other")
        location = shift["location_name"] or shift["location_code"] or "—"
        key = (work_date, shift["task_name"], location, shift_name)
        item = grouped.setdefault(key, {"work_date": work_date, "task_name": shift["task_name"], "location": location, "shift_name": shift_name, "reserved": 0, "open": 0, "attendance_count": 0})
        item["reserved"] += int(shift["booked_count"] or 0)
        if shift["is_active"]:
            item["open"] += int(shift["total_capacity"] or 0) - int(shift["booked_count"] or 0)
        item["attendance_count"] += attendance_by_shift.get(shift["source_shift_id"], 0)
    latest = sorted(grouped.values(), key=lambda row: row["work_date"], reverse=True)[:18]
    issues = db.rows("SELECT severity,rule_code,entity_type,entity_key,created_at FROM data_quality_issues WHERE resolved_at IS NULL ORDER BY id DESC LIMIT 10")
    return {"metrics": metrics, "runs": runs, "latest": latest, "issues": issues}


def shift_performance_rows(db: Database, date_from: str = "", date_to: str = "", task: str = "", location: str = "") -> list[dict]:
    conditions, args = ["s.canceled_at IS NULL"], []
    if date_from:
        conditions.append("date(s.start_at) >= date(?)"); args.append(date_from)
    if date_to:
        conditions.append("date(s.start_at) <= date(?)"); args.append(date_to)
    if task:
        conditions.append("s.task_name=?"); args.append(task)
    if location:
        conditions.append("COALESCE(s.location_name,s.location_code,'')=?"); args.append(location)
    shifts = db.rows(f"SELECT s.id,s.source_shift_id,s.start_at,s.end_at,s.task_name,s.title,COALESCE(s.location_name,s.location_code,'—') location,s.total_capacity,s.booked_count,s.is_active FROM shifts s WHERE {' AND '.join(conditions)} ORDER BY s.start_at DESC", args)
    shift_ids = {row["source_shift_id"] for row in shifts}
    reservations = db.rows("SELECT source_shift_id,source_user_id,status FROM shift_reservations WHERE source_shift_id IN ({})".format(",".join("?" for _ in shift_ids)), tuple(shift_ids)) if shift_ids else []
    attendance = db.rows("SELECT source_shift_id,source_user_id,status FROM attendance_events WHERE source_shift_id IN ({})".format(",".join("?" for _ in shift_ids)), tuple(shift_ids)) if shift_ids else []
    reserved_by_shift: dict[str, set[str]] = {}
    canceled_by_shift: dict[str, set[str]] = {}
    for row in reservations:
        target = canceled_by_shift if str(row["status"]).lower() in {"canceled", "cancelled"} else reserved_by_shift
        target.setdefault(row["source_shift_id"], set()).add(row["source_user_id"])
    present_statuses = {"present_full", "present_partial", "in_progress", "partial", "full", "حضور جزئی", "درحال حضور", "در حال حضور", "حضور کامل"}
    present_by_shift: dict[str, set[str]] = {}
    absent_by_shift: dict[str, set[str]] = {}
    for row in attendance:
        if row["status"] in present_statuses:
            present_by_shift.setdefault(row["source_shift_id"], set()).add(row["source_user_id"])
        elif row["status"] == "absent":
            absent_by_shift.setdefault(row["source_shift_id"], set()).add(row["source_user_id"])
    result = []
    for shift in shifts:
        sid = shift["source_shift_id"]
        present = present_by_shift.get(sid, set())
        absent = absent_by_shift.get(sid, set()) | (reserved_by_shift.get(sid, set()) - present if str(shift["end_at"]) < datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S") else set())
        decided = len(present | absent)
        result.append({**shift, "reserved_detail": len(reserved_by_shift.get(sid, set())), "canceled_detail": len(canceled_by_shift.get(sid, set())), "open_capacity": max(0, int(shift["total_capacity"] or 0) - int(shift["booked_count"] or 0)) if shift["is_active"] else 0, "present_count": len(present), "absent_count": len(absent), "attendance_rate": round(100 * len(present) / decided, 1) if decided else None})
    return result


def attendance_audit_rows(db: Database, date_from: str = "", date_to: str = "") -> list[dict]:
    conditions, args = [], []
    if date_from:
        conditions.append("date(s.start_at)>=date(?)"); args.append(date_from)
    if date_to:
        conditions.append("date(s.start_at)<=date(?)"); args.append(date_to)
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    return db.rows(f"""SELECT date(s.start_at) work_date,s.start_at,s.end_at,s.task_name,s.title,COALESCE(s.location_name,s.location_code,'—') location,u.name,u.employee_code,u.mobile,r.status reservation_status,a.status attendance_status,json_extract(a.source_payload,'$.attendance_status_raw') attendance_raw
        FROM shifts s JOIN shift_reservations r ON r.source_shift_id=s.source_shift_id JOIN users u ON u.source_user_id=r.source_user_id LEFT JOIN attendance_events a ON a.source_shift_id=r.source_shift_id AND a.source_user_id=r.source_user_id{where} ORDER BY s.start_at DESC,u.name""", args)


def page(data: dict) -> str:
    m=data['metrics']
    def rows(items, cols):
        return ''.join('<tr>'+''.join(f'<td>{str(x.get(c, "â€”"))}</td>' for c in cols)+'</tr>' for x in items) or '<tr><td class=empty colspan="5">No data</td></tr>'
    css='''body{margin:0;background:#f5f7fb;color:#152238;font:14px Segoe UI,Arial}*{box-sizing:border-box}.shell{display:grid;grid-template-columns:230px 1fr;min-height:100vh}aside{background:#101d33;color:#dce6f5;padding:28px 18px}.brand{font-size:20px;font-weight:700;margin:0 10px 5px}.sub{color:#91a3be;font-size:12px;margin:0 10px 28px}nav a{display:block;color:#b9c8dc;text-decoration:none;padding:11px 12px;border-radius:9px;margin:3px 0}nav a:hover,nav a.active{background:#203557;color:white}main{padding:34px 42px;max-width:1450px}.top{display:flex;justify-content:space-between;margin-bottom:24px}h1{font-size:30px;letter-spacing:-.04em;margin:0 0 5px}.lead{color:#6c7a90;margin:0}.badge{background:#edf3ff;color:#285ab4;border:1px solid #c8d8f7;border-radius:99px;padding:7px 12px;height:max-content}.cards{display:grid;grid-template-columns:repeat(6,1fr);gap:12px;margin-bottom:18px}.card,.panel{background:#fff;border:1px solid #e5eaf1;border-radius:13px;box-shadow:0 3px 12px #15223808}.card{padding:16px;min-width:0}.label{font-size:11px;color:#6c7a90;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.value{font-size:27px;font-weight:700;margin-top:6px;font-variant-numeric:tabular-nums}.blue{color:#2f6fed}.green{color:#159a6b}.amber{color:#c77a16}.red{color:#c84b4b}.insights{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-bottom:18px}.insight{padding:15px 17px;background:#fff;border:1px solid #e5eaf1;border-radius:12px}.insight strong{display:block;font-size:12px;margin-bottom:4px}.insight span{color:#6c7a90;font-size:11px}.grid{display:grid;grid-template-columns:1.1fr .9fr;gap:16px;margin-bottom:16px}.panel{padding:19px;margin-bottom:16px}h2{font-size:15px;margin:0 0 15px}.table-wrap{overflow:auto}table{width:100%;border-collapse:collapse;white-space:nowrap}th,td{padding:10px;border-bottom:1px solid #e5eaf1;text-align:left}th{font-size:11px;color:#6c7a90;text-transform:uppercase;letter-spacing:.07em}.empty{text-align:center;color:#6c7a90;padding:22px}.links{display:flex;flex-wrap:wrap;gap:8px;margin-top:16px}.links button{padding:9px 12px;border:1px solid #dce5f2;border-radius:8px;color:#2f5fc5;background:#fbfdff;cursor:pointer;font:inherit;font-size:12px}.links button:hover{background:#f0f5ff}.links a{padding:8px 11px;border:1px solid #e5eaf1;border-radius:8px;color:#285ab4;text-decoration:none}@media(max-width:1100px){.cards{grid-template-columns:repeat(3,1fr)}}@media(max-width:780px){.cards,.insights{grid-template-columns:repeat(2,1fr)}.grid{grid-template-columns:1fr}}@media(max-width:680px){.shell{grid-template-columns:1fr}aside{padding:16px}nav{display:flex;overflow:auto}.sub{display:none}main{padding:22px}.cards,.insights{grid-template-columns:1fr 1fr}}'''
    insights = f'''<section class="insights"><div class="insight"><strong>Attendance rate</strong><span>{m.get('attendance_rate') if m.get('attendance_rate') is not None else '—'}% of decided attendance</span></div><div class="insight"><strong>Pending attendance</strong><span>{m.get('pending') or 0} rows still awaiting shift start</span></div><div class="insight"><strong>Capacity exceptions</strong><span class="{'red' if (m.get('over_capacity') or 0) else ''}">{m.get('over_capacity') or 0} shifts above capacity</span></div></section>'''
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Shiftino Data Control</title><style>{css}</style></head><body><div class="shell"><aside><div class="brand">SHIFTINO</div><p class="sub">Data operations console</p><nav><div class="nav-label">Workspace</div><a class="active" href="/">Overview</a><a href="/sync">Run sync</a><a href="/shift-performance">Shift performance</a><a href="/performance">People performance</a><a href="/shifts">Shifts</a><a href="/attendance">Attendance</a><a href="/reservations">Reservations</a><a href="/users">Users</a><a href="/groups">Groups</a><div class="nav-label">System</div><a href="/issues">Data quality</a><a href="/sync-runs">Sync runs</a><a href="/snapshots">Raw snapshots</a><a href="/history">Entity history</a><a href="/audit">Audit log</a></nav></aside><main><header class="top"><div><h1>Data control center</h1><p class="lead">One view for capacity, attendance and data quality.</p></div><div class="badge">SQLite · live snapshot</div></header><section class="panel" style="margin-bottom:18px"><h3>Primary reports</h3><p class="lead">Open a focused report when you need to act.</p><div class="links"><a href="/shift-performance">Shift performance</a><a href="/performance">People performance</a><a href="/sync">Update data</a></div></section><section class="cards"><div class="card"><div class="label">Stored shifts</div><div class="value blue">{m['total']}</div></div><div class="card"><div class="label">Active shifts</div><div class="value">{m.get('active_shifts') or 0}</div></div><div class="card"><div class="label">Reserved</div><div class="value">{m['reserved']}</div></div><div class="card"><div class="label">Open capacity</div><div class="value green">{m['open']}</div></div><div class="card"><div class="label">Present</div><div class="value green">{m.get('present') or 0}</div></div><div class="card"><div class="label">Absence</div><div class="value amber">{m.get('absent') or 0}</div></div></section>{insights}<div class="grid"><section class="panel"><h2>Capacity by work date</h2><div class="table-wrap"><table><tr><th>Date</th><th>Task</th><th>Location</th><th>Shift</th><th>Reserved</th><th>Present</th><th>Open</th></tr>{rows(data['latest'],['work_date','task_name','location','shift_name','reserved','attendance_count','open'])}</table></div></section><section class="panel"><h2>Recent synchronization</h2><div class="table-wrap"><table><tr><th>Source</th><th>Status</th><th>Rows</th><th>Retries</th><th>Finished</th></tr>{rows(data['runs'],['source_key','status','rows_written','retry_count','finished_at'])}</table></div></section></div><section class="panel"><h2>Data quality</h2><div class="table-wrap"><table><tr><th>Severity</th><th>Rule</th><th>Entity</th><th>Created</th></tr>{rows(data['issues'],['severity','rule_code','entity_key','created_at'])}</table></div><div class="links"><a href="/api/export/daily-summary.xlsx">Daily summary</a><a href="/api/export/shifts.xlsx">Shift records</a><a href="/api/export/performance.xlsx">People performance</a><a href="/api/export/attendance.csv">Attendance CSV</a></div></section></main></div></body></html>'''


QUERIES = {
    "/api/attendance": "SELECT * FROM attendance_events ORDER BY event_at DESC LIMIT 5000",
    "/api/reservations": "SELECT * FROM shift_reservations ORDER BY observed_at DESC LIMIT 5000",
    "/api/users": "SELECT * FROM users ORDER BY name LIMIT 5000",
    "/api/groups": "SELECT * FROM user_groups ORDER BY name LIMIT 5000",
    "/api/memberships": "SELECT * FROM user_group_memberships ORDER BY observed_at DESC LIMIT 5000",
    "/api/sync-runs": "SELECT * FROM sync_runs ORDER BY started_at DESC LIMIT 5000",
    "/api/issues": "SELECT * FROM data_quality_issues ORDER BY id DESC LIMIT 5000",
    "/api/snapshots": "SELECT id,sync_run_id,source_key,request_url,request_params,captured_at,page_number,payload_type,payload_sha256,is_complete FROM raw_source_snapshots ORDER BY id DESC LIMIT 5000",
    "/api/history": "SELECT * FROM entity_history ORDER BY valid_from DESC LIMIT 5000",
    "/api/plans": "SELECT * FROM plans ORDER BY work_date,department,location_code,shift_code",
    "/api/audit": "SELECT * FROM audit_log ORDER BY id DESC LIMIT 5000",
}


class Handler(BaseHTTPRequestHandler):
    db: Database

    def log_message(self, *_: object) -> None:
        return

    def _authorized(self) -> bool:
        expected = os.environ.get("SHIFTINO_ADMIN_TOKEN")
        if not expected:
            return True
        provided = self.headers.get("X-Admin-Token") or self.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        return provided == expected

    def send_body(self, body: str | bytes, status: int = 200, content_type: str = "text/html; charset=utf-8") -> None:
        encoded = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def send_json(self, value: Any, status: int = 200) -> None:
        self.send_body(json.dumps(value, ensure_ascii=False, default=str), status, "application/json; charset=utf-8")

    def table_page(self, title, rows):
        cols = list(rows[0].keys()) if rows else []
        head = ''.join('<th>'+str(c).replace('_',' ').title()+'</th>' for c in cols)
        body = ''.join('<tr>'+''.join('<td>'+str(r.get(c,'â€”'))+'</td>' for c in cols)+'</tr>' for r in rows) or '<tr><td class="empty">No records found</td></tr>'
        nav = '<div class="brand">SHIFTINO</div><p class="sub">Data operations console</p><nav><div class="nav-label">Workspace</div><a href="/">Overview</a><a href="/sync">Run sync</a><a href="/plans">Daily plans</a><a href="/shift-performance">Shift performance</a><a href="/shift-performance">Shift performance</a><a href="/performance">People performance</a><a href="/shifts">Shifts</a><a href="/attendance">Attendance</a><a href="/reservations">Reservations</a><a href="/users">Users</a><a href="/groups">Groups</a><div class="nav-label">System</div><a href="/sync-runs">Sync runs</a><a href="/issues">Quality issues</a><a href="/snapshots">Raw snapshots</a><a href="/history">Entity history</a><a href="/audit">Audit log</a></nav>'
        return '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+title+' Â· Shiftino</title><style>'+STYLE+' .detail-head{display:flex;justify-content:space-between;align-items:end;margin-bottom:24px}.detail-head h2{font-size:29px;letter-spacing:-.04em;margin:4px 0}.detail-head p{margin:0;color:var(--muted)}.count{font-size:12px;color:var(--muted);background:#fff;border:1px solid var(--line);border-radius:99px;padding:7px 11px}</style></head><body><div class="shell"><aside>'+nav+'</aside><main><div class="detail-head"><div><div class="eyebrow">Data explorer</div><h2>'+title+'</h2><p>Browse the latest records stored in Shiftino.</p></div><div class="count">'+str(len(rows))+' records</div></div><section class="panel"><div class="table-wrap"><table><thead><tr>'+head+'</tr></thead><tbody>'+body+'</tbody></table></div></section></main></div></body></html>'

    def do_POST(self) -> None:
        if not self._authorized():
            return self.send_json({"error": "unauthorized"}, 401)
        if self.path == "/plans":
            length = int(self.headers.get("Content-Length", "0"))
            form = parse_qs(self.rfile.read(length).decode("utf-8"))
            required = ["work_date", "department", "location_code", "shift_code", "plan_value"]
            if any(not form.get(k, [""])[0] for k in required):
                return self.send_body("Missing required plan fields", 400)
            self.db.upsert_plan({k: form[k][0] for k in required})
            self.db.audit("save_plan", self.client_address[0], self.path, {k: form[k][0] for k in required})
            self.send_response(303); self.send_header("Location", "/plans"); self.end_headers(); return
        if self.path == "/api/import-shift-range":
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            try:
                payload = json.loads(raw or "{}") if raw.lstrip().startswith("{") else {k: v[0] for k, v in parse_qs(raw).items()}
            except json.JSONDecodeError:
                return self.send_json({"error": "invalid_json"}, 400)
            date_from, date_to = payload.get("date_from"), payload.get("date_to")
            workbook = payload.get("workbook", "")
            if not date_from or not date_to:
                return self.send_json({"error": "date_from_and_date_to_required"}, 400)
            def worker():
                client = CdpClient(retry_policy=RetryPolicy(attempts=4, base_delay=0.8))
                result = sync_shifts(self.db, client, {"date_from": date_from, "date_to": date_to})
                if workbook:
                    importer = pathlib.Path(__file__).resolve().parents[1] / "tools" / "import_shift_export.py"
                    subprocess.run([sys.executable, str(importer), workbook, "--db", str(self.db.path)], check=False)
                self.db.audit("import_shift_range", self.client_address[0], self.path, {"date_from": date_from, "date_to": date_to, "workbook": workbook, "shift_sync": result})
            threading.Thread(target=worker, daemon=True).start()
            return self.send_json({"ok": True, "message": "Shift range import started"}, 202)
        if self.path != "/api/sync":
            return self.send_json({"error": "not_found"}, 404)
        length = int(self.headers.get("Content-Length", "0"))
        try: payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError: return self.send_json({"error": "invalid_json"}, 400)
        source = payload.get("source", "all")
        if source not in {"all", "shifts", "attendance", "shift_reservations", "user_groups"}:
            return self.send_json({"error": "unsupported_source"}, 400)
        def worker():
            client = CdpClient(retry_policy=RetryPolicy(attempts=4, base_delay=0.8))
            today = datetime.now(timezone.utc).date()
            params = {"date_from": (today - timedelta(days=7)).isoformat(), "date_to": (today + timedelta(days=14)).isoformat(), "dry_run": False}
            functions = {"shifts": sync_shifts, "attendance": sync_attendance, "shift_reservations": sync_reservations, "user_groups": sync_user_groups}
            result = sync_all(self.db, client, params) if source == "all" else functions[source](self.db, client, params)
            self.db.audit("manual_sync", self.client_address[0], self.path, {"source": source, "result": result})
        threading.Thread(target=worker, daemon=True).start()
        return self.send_json({"ok": True, "message": f"{source} sync started"}, 202)

    def do_GET(self) -> None:
        if not self._authorized():
            return self.send_json({"error": "unauthorized"}, 401)
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        if path == "/":
            self.db.audit("view_dashboard", self.client_address[0], self.path, {})
            return self.send_body(page(dashboard(self.db)))
        if path == "/performance":
            date_from = query.get("date_from", [""])[0]
            date_to = query.get("date_to", [""])[0]
            conditions = []
            args = []
            if date_from:
                conditions.append("date(s.start_at) >= date(?)"); args.append(date_from)
            if date_to:
                conditions.append("date(s.start_at) <= date(?)"); args.append(date_to)
            date_clause = " AND " + " AND ".join(conditions) if conditions else ""
            rows = self.db.rows(f"""SELECT u.source_user_id,u.name,u.mobile,u.employee_code,
                COUNT(DISTINCT CASE WHEN r.status NOT IN ('canceled','cancelled') THEN r.id END) reserved_count,
                COUNT(DISTINCT CASE WHEN r.status IN ('canceled','cancelled') THEN r.id END) canceled_count,
                COUNT(DISTINCT CASE WHEN a.status IN ('present_full','present_partial','in_progress','partial','full','حضور جزئی','درحال حضور','در حال حضور','حضور کامل') THEN r.id END) attended_count,
                COUNT(DISTINCT CASE WHEN r.status NOT IN ('canceled','cancelled') AND datetime(s.end_at) < datetime('now','localtime') AND NOT EXISTS (SELECT 1 FROM attendance_events a2 WHERE a2.source_user_id=r.source_user_id AND (a2.source_shift_id=r.source_shift_id OR a2.shift_key=COALESCE(r.shift_key,s.shift_key) OR a2.shift_core_key=COALESCE(r.shift_core_key,s.shift_core_key)) AND a2.status IN ('present_full','present_partial','in_progress','partial','full','حضور جزئی','درحال حضور','در حال حضور','حضور کامل')) THEN r.id END) absent_count
                FROM users u LEFT JOIN shift_reservations r ON r.source_user_id=u.source_user_id
                LEFT JOIN shifts s ON s.source_shift_id=r.source_shift_id OR (r.source_shift_id IS NULL AND (s.shift_key=r.shift_key OR s.shift_core_key=r.shift_core_key))
                LEFT JOIN attendance_events a ON a.source_user_id=r.source_user_id AND (a.source_shift_id=r.source_shift_id OR a.shift_key=COALESCE(r.shift_key,s.shift_key) OR a.shift_core_key=COALESCE(r.shift_core_key,s.shift_core_key))
                WHERE 1=1 {date_clause}
                GROUP BY u.source_user_id,u.name,u.mobile,u.employee_code ORDER BY reserved_count DESC""", args)
            rows = [dict(row) for row in rows]
            for row in rows:
                decided = int(row.get("attended_count") or 0) + int(row.get("absent_count") or 0)
                row["absence_rate"] = round(100 * int(row.get("absent_count") or 0) / decided, 1) if decided else None
            cols = ["name","employee_code","reserved_count","canceled_count","attended_count","absent_count","absence_rate"]
            labels = {"name":"Person","employee_code":"Employee code","reserved_count":"Reserved","canceled_count":"Canceled","attended_count":"Present","absent_count":"Absent","absence_rate":"Absence rate"}
            head = ''.join('<th>'+labels[c]+'</th>' for c in cols)
            body = ''.join('<tr>'+''.join('<td>'+('—' if row.get(c) is None else str(row.get(c))+('%' if c=="absence_rate" else ''))+'</td>' for c in cols)+'</tr>' for row in rows) or '<tr><td class="empty">No performance data</td></tr>'
            total_reserved=sum(int(row.get("reserved_count") or 0) for row in rows); total_present=sum(int(row.get("attended_count") or 0) for row in rows); total_absent=sum(int(row.get("absent_count") or 0) for row in rows)
            return self.send_body('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>People performance · Shiftino</title><style>'+STYLE+' .filters{display:flex;gap:10px;align-items:end;margin:16px 0;flex-wrap:wrap}.filters label{font-size:11px;color:var(--muted);display:flex;flex-direction:column;gap:5px}.filters input{height:36px;border:1px solid var(--line);border-radius:8px;padding:0 8px}.filters button{height:36px;border:0;border-radius:8px;background:#3667e8;color:#fff;padding:0 14px}.mini-cards{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:16px 0}.mini-card{background:#fff;border:1px solid var(--line);border-radius:10px;padding:13px}.mini-card small{display:block;color:var(--muted);font-size:11px}.mini-card strong{display:block;margin-top:4px;font-size:22px;font-variant-numeric:tabular-nums}@media(max-width:700px){.mini-cards{grid-template-columns:repeat(2,1fr)}}</style></head><body><div class="shell"><aside><div class="brand">SHIFTINO</div><p class="sub">Data operations console</p><nav><a href="/">Overview</a><a href="/shift-performance">Shift performance</a><a class="active" href="/performance">People performance</a><a href="/shifts">Shifts</a><a href="/groups">Groups</a><a href="/sync-runs">Sync runs</a></nav></aside><main><div class="detail-head"><div><div class="eyebrow">People analytics</div><h2>People performance</h2><p>One row per person. Review reservations, attendance and absence rate.</p></div><div class="count">'+str(len(rows))+' people</div></div><form class="filters"><label>From<input name="date_from" type="date" value="'+date_from+'"></label><label>To<input name="date_to" type="date" value="'+date_to+'"></label><button>Apply range</button></form><div class="mini-cards"><div class="mini-card"><small>People</small><strong>'+str(len(rows))+'</strong></div><div class="mini-card"><small>Reserved</small><strong>'+str(total_reserved)+'</strong></div><div class="mini-card"><small>Present</small><strong>'+str(total_present)+'</strong></div><div class="mini-card"><small>Absent</small><strong>'+str(total_absent)+'</strong></div></div><p><a href="/api/export/performance.xlsx">Download filtered Excel report</a></p><section class="panel"><div class="table-wrap"><table><thead><tr>'+head+'</tr></thead><tbody>'+body+'</tbody></table></div></section></main></div></body></html>')
        if path == "/attendance-audit":
            date_from = query.get("date_from", [""])[0]; date_to = query.get("date_to", [""])[0]
            rows = [dict(row) for row in attendance_audit_rows(self.db, date_from, date_to)]
            present = sum(1 for row in rows if row.get("attendance_status") in {"present_full", "present_partial", "in_progress", "partial", "full"})
            absent = sum(1 for row in rows if row.get("attendance_status") == "absent")
            pending = sum(1 for row in rows if row.get("attendance_status") == "pending")
            canceled = sum(1 for row in rows if str(row.get("reservation_status", "")).lower() in {"canceled", "cancelled"})
            cols = ["work_date", "name", "employee_code", "task_name", "title", "location", "reservation_status", "attendance_raw", "attendance_status"]
            labels = {"work_date":"Date", "name":"Person", "employee_code":"Employee code", "task_name":"Task", "title":"Shift", "location":"Location", "reservation_status":"Reservation", "attendance_raw":"Panel attendance", "attendance_status":"Normalized"}
            head = ''.join('<th>'+labels[c]+'</th>' for c in cols)
            body = ''.join('<tr>'+''.join('<td>'+('—' if row.get(c) is None else str(row.get(c)))+'</td>' for c in cols)+'</tr>' for row in rows) or '<tr><td class="empty" colspan="9">No attendance audit rows</td></tr>'
            return self.send_body('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Attendance audit · Shiftino</title><style>'+STYLE+' .filters{display:flex;gap:10px;align-items:end;margin:16px 0;flex-wrap:wrap}.filters label{font-size:11px;color:var(--muted);display:flex;flex-direction:column;gap:5px}.filters input{height:36px;border:1px solid var(--line);border-radius:8px;padding:0 8px}.filters button{height:36px;border:0;border-radius:8px;background:#3667e8;color:#fff;padding:0 14px}.mini-cards{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:16px 0}.mini-card{background:#fff;border:1px solid var(--line);border-radius:10px;padding:13px}.mini-card small{display:block;color:var(--muted);font-size:11px}.mini-card strong{display:block;margin-top:4px;font-size:22px;font-variant-numeric:tabular-nums}@media(max-width:700px){.mini-cards{grid-template-columns:repeat(2,1fr)}}</style></head><body><div class="shell"><aside><div class="brand">SHIFTINO</div><p class="sub">Data operations console</p><nav><a href="/">Overview</a><a href="/shift-performance">Shift performance</a><a href="/performance">People performance</a><a class="active" href="/attendance-audit">Attendance audit</a><a href="/shifts">Shifts</a><a href="/groups">Groups</a></nav></aside><main><div class="detail-head"><div><div class="eyebrow">Data quality</div><h2>Attendance audit</h2><p>Review panel status beside the normalized value for every person and shift.</p></div><div class="count">'+str(len(rows))+' rows</div></div><form class="filters"><label>From<input name="date_from" type="date" value="'+date_from+'"></label><label>To<input name="date_to" type="date" value="'+date_to+'"></label><button>Apply date filter</button></form><div class="mini-cards"><div class="mini-card"><small>Present</small><strong>'+str(present)+'</strong></div><div class="mini-card"><small>Absent</small><strong>'+str(absent)+'</strong></div><div class="mini-card"><small>Pending</small><strong>'+str(pending)+'</strong></div><div class="mini-card"><small>Canceled reservations</small><strong>'+str(canceled)+'</strong></div></div><section class="panel"><div class="table-wrap"><table><thead><tr>'+head+'</tr></thead><tbody>'+body+'</tbody></table></div></section></main></div></body></html>')
        if path == "/shift-performance":
            date_from = query.get("date_from", [""])[0]; date_to = query.get("date_to", [""])[0]; task = query.get("task", [""])[0]; location = query.get("location", [""])[0]
            rows = shift_performance_rows(self.db, date_from, date_to, task, location)
            cols = ["start_at", "task_name", "title", "location", "total_capacity", "booked_count", "open_capacity", "reserved_detail", "canceled_detail", "present_count", "absent_count", "attendance_rate"]
            labels = {"start_at":"Start", "task_name":"Task", "title":"Shift", "location":"Location", "total_capacity":"Capacity", "booked_count":"Booked", "open_capacity":"Open", "reserved_detail":"Detail reserved", "canceled_detail":"Canceled", "present_count":"Present", "absent_count":"Absent", "attendance_rate":"Attendance rate"}
            head = ''.join('<th>'+labels[c]+'</th>' for c in cols)
            body = ''.join('<tr>'+''.join('<td>'+('—' if row.get(c) is None else str(row.get(c)))+('%' if c=="attendance_rate" and row.get(c) is not None else '')+'</td>' for c in cols)+'</tr>' for row in rows) or '<tr><td class="empty" colspan="12">No shift performance data</td></tr>'
            return self.send_body('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Shift performance · Shiftino</title><style>'+STYLE+' .filters{display:flex;gap:10px;align-items:end;margin:16px 0;flex-wrap:wrap}.filters label{font-size:11px;color:var(--muted);display:flex;flex-direction:column;gap:5px}.filters input{height:36px;border:1px solid var(--line);border-radius:8px;padding:0 8px}.filters button{height:36px;border:0;border-radius:8px;background:#3667e8;color:#fff;padding:0 14px}.metric{font-variant-numeric:tabular-nums}</style></head><body><div class="shell"><aside><div class="brand">SHIFTINO</div><p class="sub">Data operations console</p><nav><a href="/">Overview</a><a class="active" href="/shift-performance">Shift performance</a><a href="/shift-performance">Shift performance</a><a href="/performance">People performance</a><a href="/shifts">Shifts</a><a href="/attendance">Attendance</a><a href="/reservations">Reservations</a><a href="/groups">Groups</a></nav></aside><main><div class="detail-head"><div><div class="eyebrow">Shift analytics</div><h2>Shift performance</h2><p>Capacity, reservations, attendance and absences per shift.</p></div><div class="count">'+str(len(rows))+' shifts</div></div><form class="filters"><label>From<input name="date_from" type="date" value="'+date_from+'"></label><label>To<input name="date_to" type="date" value="'+date_to+'"></label><label>Task<input name="task" value="'+task+'" placeholder="Dispatch"></label><label>Location<input name="location" value="'+location+'" placeholder="Mehrabad"></label><button>Apply filters</button></form><p><a href="/api/export/shifts.xlsx">Download shift records</a></p><section class="panel"><div class="table-wrap"><table><thead><tr>'+head+'</tr></thead><tbody>'+body+'</tbody></table></div></section></main></div></body></html>')
        if path == "/plans":
            return self.send_body('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Daily plans · Shiftino</title><style>'+STYLE+' .form{display:grid;grid-template-columns:repeat(5,1fr);gap:10px}.form input,.form select{height:38px;border:1px solid var(--line);border-radius:8px;padding:0 9px}.form button{background:#3667e8;color:white;border:0;border-radius:8px;padding:0 16px}.hint{color:var(--muted);font-size:12px;margin:8px 0 18px}@media(max-width:800px){.form{grid-template-columns:1fr 1fr}}</style></head><body><div class="shell"><aside><div class="brand">SHIFTINO</div><p class="sub">Data operations console</p><nav><a href="/">Overview</a><a href="/sync">Run sync</a><a class="active" href="/plans">Daily plans</a><a href="/shifts">Shifts</a><a href="/attendance">Attendance</a><a href="/reservations">Reservations</a></nav></aside><main><div class="detail-head"><div><div class="eyebrow">Planning</div><h2>Daily plans</h2><p>Set target headcount by date, department, location and shift.</p></div></div><section class="panel"><form class="form" method="post" action="/plans"><input name="work_date" type="date" required><input name="department" placeholder="Department" required><input name="location_code" placeholder="Location" required><select name="shift_code"><option value="AM">Shift 1 · Morning</option><option value="PM">Shift 2 · Evening</option></select><input name="plan_value" type="number" min="0" placeholder="Plan" required><button>Save plan</button></form><p class="hint">Shift 1 is detected from starts at 06:00–08:59. Shift 2 is detected from starts at 15:00–20:59.</p></section><section class="panel"><h3>Saved plans</h3><div class="table-wrap"><table><tr><th>Date</th><th>Department</th><th>Location</th><th>Shift</th><th>Plan</th><th>Source</th></tr>'+''.join('<tr><td>'+str(r['work_date'])+'</td><td>'+str(r['department'])+'</td><td>'+str(r['location_code'])+'</td><td>'+('Shift 1 · Morning' if r['shift_code']=='AM' else 'Shift 2 · Evening')+'</td><td>'+str(r['plan_value'])+'</td><td>'+str(r['source'])+'</td></tr>' for r in self.db.rows('SELECT * FROM plans ORDER BY work_date DESC,department,location_code,shift_code'))+'</table></div></section></main></div></body></html>')
        if path == "/sync":
            body = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Shift data update</title><style>/*STYLE*/.sync-page{max-width:1120px}.sync-head{display:flex;justify-content:space-between;align-items:flex-start;gap:20px;margin-bottom:24px}.sync-head h2{font-size:30px;margin:4px 0}.sync-head p{margin:0;color:var(--muted)}.sync-hero{display:grid;grid-template-columns:minmax(0,1.2fr) minmax(260px,.8fr);gap:16px}.sync-form{background:#152238;color:#f5f8ff;border-radius:14px;padding:24px;box-shadow:0 12px 30px #10233b1c}.sync-form h3{font-size:21px;margin:0 0 7px}.sync-form>p{color:#aebed5;font-size:13px;margin:0 0 20px}.form-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}.form-grid .wide{grid-column:1/-1}.form-grid label{display:flex;flex-direction:column;gap:6px;color:#b8c7da;font-size:11px}.form-grid input{height:40px;border:1px solid #3b4c66;border-radius:8px;background:#0f1a2c;color:#f5f8ff;padding:0 10px;direction:ltr;font:inherit}.form-grid input:focus-visible{outline:3px solid #83a7ff80;outline-offset:1px}.form-grid button{height:40px;border:0;border-radius:8px;background:#7d9cff;color:#fff;font-weight:600;cursor:pointer}.form-grid button:disabled{opacity:.65;cursor:wait}.sync-result{display:none;margin-top:14px;padding:11px;border-radius:8px;font-size:12px}.sync-result.show{display:block}.sync-result.loading{display:block;background:#203557;color:#dbe8fb}.sync-result.success{background:#e7f7ef;color:#18764d}.sync-result.error{background:#fff0f0;color:#a33c3c}.steps{background:#fff;border:1px solid var(--line);border-radius:14px;padding:20px}.steps h3{font-size:14px;margin:0 0 14px}.step{display:grid;grid-template-columns:28px 1fr;gap:9px;margin:14px 0}.step-number{width:28px;height:28px;border-radius:8px;background:#edf2ff;color:#3667e8;display:grid;place-items:center;font-weight:700}.step strong{display:block;font-size:13px}.step span{display:block;color:var(--muted);font-size:11px;line-height:1.5;margin-top:2px}.legacy{margin-top:16px}.legacy summary{cursor:pointer;color:var(--muted);font-size:12px;padding:10px 0}.legacy .run{display:flex;justify-content:space-between;align-items:center;border-top:1px solid var(--line);padding:13px 0}.legacy .run h3{margin:0;font-size:13px}.legacy .run p{margin:3px 0 0;color:var(--muted);font-size:11px}.legacy a{background:#f0f4ff;color:#2f5fc5;text-decoration:none;border:1px solid #dce5f2;border-radius:8px;padding:8px 11px;font-size:11px}@media(max-width:900px){.sync-hero{grid-template-columns:1fr}}@media(max-width:620px){.sync-head{display:block}.form-grid{grid-template-columns:1fr}.form-grid .wide{grid-column:auto}.shell{grid-template-columns:1fr}aside{height:auto;position:static}}</style></head><body><div class="shell"><aside><div class="brand">SHIFTINO</div><p class="sub">Data operations console</p><nav><a href="/">Overview</a><a class="active" href="/sync">Shift data update</a><a href="/shift-performance">Shift performance</a><a href="/performance">People performance</a><a href="/shifts">Shifts</a><a href="/attendance">Attendance</a><a href="/reservations">Reservations</a><a href="/users">Users</a><a href="/groups">Groups</a><a href="/issues">Data quality</a></nav></aside><main class="sync-page"><div class="sync-head"><div><div class="eyebrow">Data operations</div><h2>Shift data update</h2><p>Read a shift range and connect reservations and attendance to each shift.</p></div><div class="count">Ready</div></div><div class="sync-hero"><section class="sync-form"><h3>Import a shift range</h3><p>All pages in the range are crawled. The Excel export is matched by shift and employee.</p><form class="form-grid" id="sync-form" action="/api/import-shift-range"><label>From<input name="date_from" type="date" required></label><label>To<input name="date_to" type="date" required></label><label class="wide">Excel export path<input name="workbook" type="text" placeholder="C:\Users\...\Downloads\shifts.xlsx" autocomplete="off"></label><button type="submit">Start update</button></form><div id="sync-result" class="sync-result" aria-live="polite"></div></section><aside class="steps"><h3>What happens next</h3><div class="step"><div class="step-number">1</div><div><strong>Crawl pages</strong><span>Capacity, booking count and active status are saved.</span></div></div><div class="step"><div class="step-number">2</div><div><strong>Match the Excel export</strong><span>Employee and attendance status are connected using shift identity and employee code.</span></div></div><div class="step"><div class="step-number">3</div><div><strong>Review quality</strong><span>Unmatched rows remain visible in data quality issues.</span></div></div></aside></div><details class="legacy"><summary>Legacy source adapters</summary><div class="run"><div><h3>Run all legacy sources</h3><p>Use the older endpoint adapters</p></div><a href="/api/sync?source=all">Run</a></div><div class="run"><div><h3>Shifts only</h3><p>Refresh capacity and availability</p></div><a href="/api/sync?source=shifts">Run</a></div></details></main></div><script>const form=document.getElementById("sync-form"),button=form.querySelector("button"),result=document.getElementById("sync-result");form.addEventListener("submit",async event=>{event.preventDefault();button.disabled=true;button.textContent="Starting?";result.className="sync-result show loading";result.textContent="Request accepted. The crawl is running in the background?";try{const response=await fetch(form.action,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(Object.fromEntries(new FormData(form)))});const payload=await response.json();if(!response.ok)throw new Error(payload.error||"Could not start the update");result.className="sync-result show success";result.textContent="Update started. Follow its result in Sync runs and Data quality."}catch(error){result.className="sync-result show error";result.textContent=error.message+" Check the date range and Excel path."}finally{button.disabled=false;button.textContent="Start update"}});</script></body></html>"""
            return self.send_body(body.replace("/*STYLE*/", STYLE))
        view_queries = {"/shifts":"SELECT * FROM shifts ORDER BY start_at DESC LIMIT 5000", "/attendance":"SELECT * FROM attendance_events ORDER BY event_at DESC LIMIT 5000", "/reservations":"SELECT * FROM shift_reservations ORDER BY observed_at DESC LIMIT 5000", "/users":"SELECT * FROM users ORDER BY name LIMIT 5000", "/groups":"SELECT * FROM user_groups ORDER BY name LIMIT 5000", "/sync-runs":"SELECT * FROM sync_runs ORDER BY started_at DESC LIMIT 5000", "/issues":"SELECT * FROM data_quality_issues ORDER BY id DESC LIMIT 5000", "/snapshots":"SELECT * FROM raw_source_snapshots ORDER BY id DESC LIMIT 5000", "/history":"SELECT * FROM entity_history ORDER BY valid_from DESC LIMIT 5000", "/audit":"SELECT * FROM audit_log ORDER BY id DESC LIMIT 5000"}
        if path in view_queries:
            return self.send_body(self.table_page(path.strip('/').replace('-', ' ').title(), self.db.rows(view_queries[path])))
        if path == "/api/sync":
            source = query.get("source", ["all"])[0]
            functions = {"shifts": sync_shifts, "attendance": sync_attendance, "shift_reservations": sync_reservations, "user_groups": sync_user_groups}
            if source not in functions and source != "all":
                return self.send_json({"error": "unsupported_source"}, 400)
            def worker():
                client = CdpClient(retry_policy=RetryPolicy(attempts=4, base_delay=0.8))
                today = datetime.now(timezone.utc).date()
                params = {"date_from": (today - timedelta(days=7)).isoformat(), "date_to": (today + timedelta(days=14)).isoformat()}
                sync_all(self.db, client, params) if source == "all" else functions[source](self.db, client, params)
            threading.Thread(target=worker, daemon=True).start()
            return self.send_body("<p>Sync started. <a href='/'>Return to dashboard</a></p>", 202)
        if path == "/api/health":
            return self.send_json({"ok": True, "metrics": dashboard(self.db)["metrics"], "latest_runs": dashboard(self.db)["runs"][:4]})
        if path == "/api/shifts":
            conditions, args = [], []
            for key, column in (("date_from", "date(start_at) >= date(?)"), ("date_to", "date(start_at) <= date(?)")):
                if query.get(key):
                    conditions.append(column); args.append(query[key][0])
            if query.get("task"):
                conditions.append("task_name=?"); args.append(query["task"][0])
            if query.get("is_active") in (["0"], ["1"]):
                conditions.append("is_active=?"); args.append(int(query["is_active"][0]))
            sql = "SELECT * FROM shifts" + (" WHERE " + " AND ".join(conditions) if conditions else "") + " ORDER BY start_at DESC LIMIT 5000"
            return self.send_json(self.db.rows(sql, args))
        if path.startswith("/api/raw/"):
            snapshot_id = path.rsplit("/", 1)[-1]
            rows = self.db.rows("SELECT * FROM raw_source_snapshots WHERE id=?", (snapshot_id,))
            return self.send_json(rows[0] if rows else {"error": "not_found"}, 200 if rows else 404)
        if path.startswith("/api/history/"):
            entity_key = unquote(path.rsplit("/", 1)[-1])
            return self.send_json(self.db.rows("SELECT * FROM entity_history WHERE entity_key=? ORDER BY valid_from", (entity_key,)))
        if path in QUERIES:
            sql = QUERIES[path]
            args: list[Any] = []
            if path == "/api/history" and query.get("entity_type"):
                sql = "SELECT * FROM entity_history WHERE entity_type=? ORDER BY valid_from DESC LIMIT 5000"; args = [query["entity_type"][0]]
            if path == "/api/snapshots" and query.get("source"):
                sql = "SELECT id,sync_run_id,source_key,request_url,request_params,captured_at,page_number,payload_type,payload_sha256,is_complete FROM raw_source_snapshots WHERE source_key=? ORDER BY id DESC LIMIT 5000"; args = [query["source"][0]]
            return self.send_json(self.db.rows(sql, args))
        if path.startswith("/api/export/") and path.endswith(".csv"):
            name = path.rsplit("/", 1)[-1][:-4]
            table = {"shifts": "shifts", "attendance": "attendance_events", "reservations": "shift_reservations", "users": "users", "plans": "plans"}.get(name)
            if not table:
                return self.send_json({"error": "unsupported_export"}, 404)
            if table:
                rows = self.db.rows(f"SELECT * FROM {table} ORDER BY 1")
            output = io.StringIO(); writer = csv.DictWriter(output, fieldnames=list(rows[0].keys()) if rows else ["empty"]); writer.writeheader(); writer.writerows(rows)
            self.db.audit("export_csv", self.client_address[0], self.path, {"table": table, "rows": len(rows), "query": query})
            return self.send_body("\ufeff" + output.getvalue(), content_type="text/csv; charset=utf-8")
        if path.startswith("/api/export/") and path.endswith(".xlsx"):
            name = path.rsplit("/", 1)[-1][:-5]
            table = {"shifts": "shifts", "attendance": "attendance_events", "reservations": "shift_reservations", "users": "users", "plans": "plans"}.get(name)
            if name == "performance":
                date_from = query.get("date_from", [""])[0]; date_to = query.get("date_to", [""])[0]; conditions=[]; args=[]
                if date_from: conditions.append("date(s.start_at)>=date(?)"); args.append(date_from)
                if date_to: conditions.append("date(s.start_at)<=date(?)"); args.append(date_to)
                clause = " AND " + " AND ".join(conditions) if conditions else ""
                rows = self.db.rows(f"""SELECT u.source_user_id,u.name,u.mobile,u.employee_code,
                    COUNT(DISTINCT CASE WHEN r.status NOT IN ('canceled','cancelled') THEN r.id END) reserved_count,
                    COUNT(DISTINCT CASE WHEN r.status IN ('canceled','cancelled') THEN r.id END) canceled_count,
                    COUNT(DISTINCT CASE WHEN a.status IN ('present_full','present_partial','in_progress','partial','full','حضور جزئی','درحال حضور','در حال حضور','حضور کامل') THEN r.id END) attended_count,
                    COUNT(DISTINCT CASE WHEN r.status NOT IN ('canceled','cancelled') AND datetime(s.end_at) < datetime('now','localtime') AND NOT EXISTS (SELECT 1 FROM attendance_events a2 WHERE a2.source_user_id=r.source_user_id AND (a2.source_shift_id=r.source_shift_id OR a2.shift_key=COALESCE(r.shift_key,s.shift_key) OR a2.shift_core_key=COALESCE(r.shift_core_key,s.shift_core_key)) AND a2.status IN ('present_full','present_partial','in_progress','partial','full','حضور جزئی','درحال حضور','در حال حضور','حضور کامل')) THEN r.id END) absent_count
                    FROM users u LEFT JOIN shift_reservations r ON r.source_user_id=u.source_user_id LEFT JOIN shifts s ON s.source_shift_id=r.source_shift_id OR (r.source_shift_id IS NULL AND (s.shift_key=r.shift_key OR s.shift_core_key=r.shift_core_key)) LEFT JOIN attendance_events a ON a.source_user_id=r.source_user_id AND (a.source_shift_id=r.source_shift_id OR a.shift_key=COALESCE(r.shift_key,s.shift_key) OR a.shift_core_key=COALESCE(r.shift_core_key,s.shift_core_key)) WHERE 1=1 {clause} GROUP BY u.source_user_id,u.name,u.mobile,u.employee_code ORDER BY reserved_count DESC""", args)
                table = None
            if name == "daily-summary":
                rows = self.db.rows("SELECT date(s.start_at) work_date,s.task_name,COALESCE(s.location_name,s.location_code,'—') location,CASE WHEN CAST(strftime('%H',s.start_at) AS INTEGER) BETWEEN 6 AND 8 THEN 'Shift 1 · Morning' WHEN CAST(strftime('%H',s.start_at) AS INTEGER) BETWEEN 15 AND 20 THEN 'Shift 2 · Evening' ELSE 'Other' END shift_name,SUM(s.booked_count) reserved,SUM((SELECT COUNT(DISTINCT a.source_user_id) FROM attendance_events a WHERE (a.source_shift_id=s.source_shift_id OR a.shift_key=s.shift_key OR a.shift_core_key=s.shift_core_key) AND a.status IN ('present_full','present_partial','in_progress','partial','full','حضور جزئی','درحال حضور','در حال حضور','حضور کامل'))) attendance_count,SUM(CASE WHEN s.is_active=1 THEN s.total_capacity-s.booked_count ELSE 0 END) open FROM shifts s WHERE s.canceled_at IS NULL GROUP BY date(s.start_at),s.task_name,location,shift_name ORDER BY work_date DESC")
                table = None
            if not table:
                if name not in {"performance", "daily-summary"}:
                    return self.send_json({"error": "unsupported_export"}, 404)
            if table:
                rows = self.db.rows(f"SELECT * FROM {table} ORDER BY 1")
            workbook = Workbook(); sheet = workbook.active; sheet.title = name[:31]
            headers = list(rows[0].keys()) if rows else ["empty"]
            sheet.append(headers)
            for cell in sheet[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="1F4E78")
            for row in rows:
                sheet.append([row.get(header) for header in headers])
            sheet.freeze_panes = "A2"
            for column in sheet.columns:
                width = min(45, max(12, max(len(str(cell.value or "")) for cell in column) + 2))
                sheet.column_dimensions[column[0].column_letter].width = width
            buffer = io.BytesIO(); workbook.save(buffer)
            self.db.audit("export_xlsx", self.client_address[0], self.path, {"table": table or name, "rows": len(rows)})
            self.send_response(200); self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"); self.send_header("Content-Disposition", f"attachment; filename={name}.xlsx"); self.send_header("Content-Length", str(len(buffer.getvalue()))); self.end_headers(); self.wfile.write(buffer.getvalue()); return
        return self.send_json({"error": "not_found"}, 404)


def serve(db: Database, host: str = "127.0.0.1", port: int = 8787) -> None:
    Handler.db = db
    def daily_sync():
        while True:
            try:
                client = CdpClient(retry_policy=RetryPolicy(attempts=4, base_delay=0.8))
                sync_all(db, client, {"date_from": datetime.now(timezone.utc).date().isoformat()})
            except Exception as exc:
                db.audit("automatic_sync_error", "scheduler", "/api/sync", {"error": str(exc)})
            time.sleep(86400)
    threading.Thread(target=daily_sync, daemon=True).start()
    print(f"Shiftino admin panel: http://{host}:{port}")
    ThreadingHTTPServer((host, port), Handler).serve_forever()















