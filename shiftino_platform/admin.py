from __future__ import annotations

import csv
import io
import json
import os
import threading
import time
from datetime import datetime, timezone
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from .db import Database
from .date_picker import DATE_PICKER
from .locations import report_location
from .panel_ui import LOGO_URL, PAGE_SIZE, layout, page_number, paging, table as render_table
from .panel_views import overview, plans, report
from .plans import plan_key, plan_targets
from .panel_sync import LIVE_SOURCES, MAX_WORKBOOK_SIZE, SOURCES, PanelSync, UpdateInProgress, default_range, recover_interrupted_runs, validate_range
from .sources import CdpClient, SourceError
from .sync_page import sync_page
from .plans import load_plan_file


# Use the local time recorded by Shiftino in the ISO start timestamp.
SHIFT_PERIOD_SQL = """
    CASE
        WHEN substr(s.start_at, 12, 5) BETWEEN '06:00' AND '08:59' THEN 'Day'
        WHEN substr(s.start_at, 12, 5) BETWEEN '15:00' AND '20:59' THEN 'Night'
        ELSE 'Other'
    END
"""
SHIFT_LOCATION_SQL = "report_location(s.location_name, s.location_code)"
WORKBOOK_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

SHIFT_PERFORMANCE_COLUMNS = {
    "work_date": "Date",
    "task_name": "Task",
    "location": "Location",
    "shift_name": "Shift period",
    "shift_count": "Shifts",
    "total_capacity": "Capacity",
    "booked_count": "Booked",
    "fulfillment_rate": "Fulfillment rate",
    "open_capacity": "Open",
    "attendance_plan": "Plan",
    "present_count": "Present",
    "attendance_rate_vs_plan": "Attendance rate vs plan",
    "absent_count": "Absent",
    "attendance_rate": "Attendance rate",
    "reserved_detail": "Reservation records",
    "canceled_detail": "Canceled",
}
SHIFT_PERFORMANCE_RATE_COLUMNS = ("fulfillment_rate", "attendance_rate", "attendance_rate_vs_plan")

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
    for shift in db.rows(f"""SELECT s.source_shift_id,substr(s.start_at, 1, 10) work_date,s.task_name,
        {SHIFT_LOCATION_SQL} location,s.total_capacity,s.booked_count,s.is_active,{SHIFT_PERIOD_SQL} shift_name
        FROM shifts s WHERE s.canceled_at IS NULL"""):
        work_date = shift["work_date"]
        shift_name = shift["shift_name"]
        location = shift["location"]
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
        conditions.append("s.start_at >= date(?)")
        args.append(date_from)
    if date_to:
        conditions.append("s.start_at < date(?, '+1 day')")
        args.append(date_to)
    if task:
        conditions.append("s.task_name=?"); args.append(task)
    if location:
        conditions.append(f"{SHIFT_LOCATION_SQL}=?")
        args.append(report_location(location, None))
    shifts = db.rows(f"""SELECT s.source_shift_id,substr(s.start_at, 1, 10) work_date,s.end_at,s.task_name,
        {SHIFT_PERIOD_SQL} shift_name,{SHIFT_LOCATION_SQL} location,
        s.total_capacity,s.booked_count,s.is_active
        FROM shifts s WHERE {' AND '.join(conditions)}
        ORDER BY work_date DESC,s.task_name,location,shift_name""", args)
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
    dimensions = ("work_date", "task_name", "location", "shift_name")
    groups = {}
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    for shift in shifts:
        sid = shift["source_shift_id"]
        reserved = reserved_by_shift.get(sid, set())
        present = present_by_shift.get(sid, set())
        absent = absent_by_shift.get(sid, set()) | (reserved - present if shift["end_at"] < now else set())
        capacity = shift["total_capacity"]
        booked = shift["booked_count"]
        counts = {
            "shift_count": 1,
            "total_capacity": capacity,
            "booked_count": booked,
            "open_capacity": max(0, capacity - booked) if shift["is_active"] else 0,
            "reserved_detail": len(reserved),
            "canceled_detail": len(canceled_by_shift.get(sid, set())),
            "present_count": len(present),
            "absent_count": len(absent),
            "decided_count": len(present | absent),
        }
        key = tuple(shift[field] for field in dimensions)
        if key not in groups:
            groups[key] = {**dict(zip(dimensions, key)), **counts}
        else:
            for field, count in counts.items():
                groups[key][field] += count

    targets = plan_targets(db) if groups else {}
    for key, group in groups.items():
        capacity = group["total_capacity"]
        group["fulfillment_rate"] = round(100 * group["booked_count"] / capacity, 1) if capacity else None
        decided = group.pop("decided_count")
        group["attendance_rate"] = round(100 * group["present_count"] / decided, 1) if decided else None
        planned = targets.get(plan_key(*key))
        group["attendance_plan"] = planned
        group["attendance_rate_vs_plan"] = round(100 * group["present_count"] / planned, 1) if planned else None
    return list(groups.values())


def people_performance_rows(db: Database, date_from: str = "", date_to: str = "") -> list[dict]:
    conditions = []
    args = []
    if date_from:
        conditions.append("date(s.start_at) >= date(?)"); args.append(date_from)
    if date_to:
        conditions.append("date(s.start_at) <= date(?)"); args.append(date_to)
    date_clause = " AND " + " AND ".join(conditions) if conditions else ""
    return db.rows(f"""SELECT u.source_user_id,u.name,u.mobile,u.employee_code,
        COUNT(DISTINCT CASE WHEN r.status NOT IN ('canceled','cancelled') THEN r.id END) reserved_count,
        COUNT(DISTINCT CASE WHEN r.status IN ('canceled','cancelled') THEN r.id END) canceled_count,
        COUNT(DISTINCT CASE WHEN a.status IN ('present_full','present_partial','in_progress','partial','full','حضور جزئی','درحال حضور','در حال حضور','حضور کامل') THEN r.id END) attended_count,
        COUNT(DISTINCT CASE WHEN r.status NOT IN ('canceled','cancelled') AND datetime(s.end_at) < datetime('now','localtime') AND NOT EXISTS (SELECT 1 FROM attendance_events a2 WHERE a2.source_user_id=r.source_user_id AND (a2.source_shift_id=r.source_shift_id OR a2.shift_key=COALESCE(r.shift_key,s.shift_key) OR a2.shift_core_key=COALESCE(r.shift_core_key,s.shift_core_key)) AND a2.status IN ('present_full','present_partial','in_progress','partial','full','حضور جزئی','درحال حضور','در حال حضور','حضور کامل')) THEN r.id END) absent_count
        FROM users u LEFT JOIN shift_reservations r ON r.source_user_id=u.source_user_id
        LEFT JOIN shifts s ON s.source_shift_id=r.source_shift_id
        LEFT JOIN attendance_events a ON a.source_user_id=r.source_user_id AND (a.source_shift_id=r.source_shift_id OR a.shift_key=COALESCE(r.shift_key,s.shift_key) OR a.shift_core_key=COALESCE(r.shift_core_key,s.shift_core_key))
        WHERE 1=1 {date_clause}
        GROUP BY u.source_user_id,u.name,u.mobile,u.employee_code ORDER BY reserved_count DESC,u.name,u.source_user_id""", args)


def attendance_audit_source(date_from: str, date_to: str) -> tuple[str, list]:
    conditions, args = [], []
    if date_from:
        conditions.append("date(s.start_at)>=date(?)"); args.append(date_from)
    if date_to:
        conditions.append("date(s.start_at)<=date(?)"); args.append(date_to)
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    return f"""FROM shifts s JOIN shift_reservations r ON r.source_shift_id=s.source_shift_id
        JOIN users u ON u.source_user_id=r.source_user_id
        LEFT JOIN attendance_events a ON a.source_shift_id=r.source_shift_id AND a.source_user_id=r.source_user_id{where}""", args


def attendance_audit_rows(
    db: Database, date_from: str = "", date_to: str = "", *, limit: int | None = None, offset: int = 0,
) -> list[dict]:
    source, args = attendance_audit_source(date_from, date_to)
    paging_sql = ""
    if limit is not None:
        paging_sql = " LIMIT ? OFFSET ?"
        args.extend((limit, offset))
    return db.rows(f"""SELECT date(s.start_at) work_date,s.start_at,s.end_at,s.task_name,
        {SHIFT_PERIOD_SQL} shift_name,{SHIFT_LOCATION_SQL} location,
        u.name,u.employee_code,u.mobile,r.status reservation_status,a.status attendance_status,
        json_extract(a.source_payload,'$.attendance_status_raw') attendance_raw
        {source} ORDER BY s.start_at DESC,u.name,r.id{paging_sql}""", args)


RECORD_VIEWS = {
    "/shifts": ("Shifts", "shifts", "start_at DESC, id DESC"),
    "/attendance": ("Attendance", "attendance_events", "event_at DESC, id DESC"),
    "/reservations": ("Reservations", "shift_reservations", "observed_at DESC, id DESC"),
    "/users": ("Users", "users", "name, id"),
    "/groups": ("Groups", "user_groups", "name, id"),
    "/sync-runs": ("Sync runs", "sync_runs", "started_at DESC, id DESC"),
    "/issues": ("Data quality", "data_quality_issues", "id DESC"),
    "/snapshots": ("Raw snapshots", "raw_source_snapshots", "id DESC"),
    "/history": ("Entity history", "entity_history", "valid_from DESC, id DESC"),
    "/audit": ("Audit log", "audit_log", "id DESC"),
}

RECORD_PRIORITIES = {
    "/shifts": ("start_at", "task_name", "location_name", "title", "booked_count", "total_capacity", "is_active"),
    "/attendance": ("event_at", "status", "source_user_id", "source_shift_id"),
    "/reservations": ("observed_at", "status", "source_user_id", "source_shift_id"),
    "/users": ("name", "employee_code", "mobile", "is_active"),
    "/groups": ("name", "is_active", "last_seen_at"),
    "/sync-runs": ("source_key", "status", "started_at", "rows_written", "error_message"),
    "/issues": ("severity", "rule_code", "entity_type", "created_at"),
    "/snapshots": ("captured_at", "source_key", "request_url", "page_number"),
    "/history": ("entity_type", "entity_key", "valid_from", "valid_to"),
    "/audit": ("created_at", "action", "actor", "request_path"),
}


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
        if content_type.startswith("text/html") and isinstance(body, str) and 'type="date"' in body:
            body = body.replace("</body>", DATE_PICKER + "</body>", 1)
        encoded = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if content_type.startswith(("text/html", "application/json")):
            self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def send_json(self, value: Any, status: int = 200) -> None:
        self.send_body(json.dumps(value, ensure_ascii=False, default=str), status, "application/json; charset=utf-8")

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

        parsed = urlparse(self.path)
        query = {key: values[0] for key, values in parse_qs(parsed.query).items()}
        if parsed.path == "/api/import-shift-range":
            return self.start_range_update(query)
        if parsed.path == "/api/sync/open-shiftino":
            try:
                CdpClient().open_admin_tab()
            except SourceError as exc:
                return self.send_json({"message": str(exc)}, 503)
            return self.send_json({"message": "Shiftino opened in connected Chrome. Sign in there, then check the connection."})
        if parsed.path == "/api/sync":
            try:
                payload = self.read_update_fields()
            except ValueError as exc:
                return self.send_json({"error": str(exc)}, 400)
            return self.start_source_update(payload.get("source", "all"), payload)
        return self.send_json({"error": "not_found"}, 404)

    def read_update_fields(self, length: int | None = None) -> dict:
        if length is None:
            length = int(self.headers.get("Content-Length", "0"))
        if not 0 <= length <= 64 * 1024:
            raise ValueError("Update form is too large.")
        raw = self.rfile.read(length).decode("utf-8")
        if self.headers.get_content_type() == "application/json" or raw.lstrip().startswith("{"):
            fields = json.loads(raw or "{}")
            if not isinstance(fields, dict):
                raise ValueError("Send the update fields as a JSON object.")
            return fields
        return {key: values[0] for key, values in parse_qs(raw).items()}

    def start_range_update(self, fields: dict) -> None:
        workbook = None
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if self.headers.get_content_type() == WORKBOOK_CONTENT_TYPE:
                if not 0 < length <= MAX_WORKBOOK_SIZE:
                    return self.send_json({"error": "Choose a nonempty .xlsx workbook up to 32 MB."}, 413)
                date_from, date_to = validate_range(fields.get("date_from"), fields.get("date_to"))
                self.connection.settimeout(30)
                workbook = self.rfile.read(length)
                if len(workbook) != length or not workbook.startswith(b"PK"):
                    raise ValueError("The upload is incomplete or is not an .xlsx workbook.")
            else:
                fields = {**fields, **self.read_update_fields(length)}
                date_from, date_to = validate_range(fields.get("date_from"), fields.get("date_to"))
                workbook_path = fields.get("workbook")
                if workbook_path:
                    if not isinstance(workbook_path, str):
                        raise ValueError("Provide a valid workbook path.")
                    workbook = Path(workbook_path)
                    if workbook.suffix.casefold() != ".xlsx" or not workbook.is_file():
                        raise ValueError("The .xlsx workbook path was not found.")
            sources = []
            if fields.get("live", "1") in (True, "true", "1"):
                sources.extend(("shifts", "shift_reservations"))
            if fields.get("groups") in (True, "true", "1"):
                sources.append("user_groups")
            return self.start_update(date_from, date_to, tuple(sources), workbook)
        except (OSError, ValueError) as exc:
            return self.send_json({"error": str(exc)}, 400)

    def start_source_update(self, source: object, fields: dict) -> None:
        if not isinstance(source, str) or (source != "all" and source not in SOURCES):
            return self.send_json({"error": "Unsupported source."}, 400)
        start, end = default_range()
        try:
            date_from, date_to = validate_range(fields.get("date_from", start), fields.get("date_to", end))
        except ValueError as exc:
            return self.send_json({"error": str(exc)}, 400)
        return self.start_update(date_from, date_to, tuple(SOURCES) if source == "all" else (source,))

    def start_update(self, date_from: str, date_to: str, sources: tuple[str, ...], workbook=None) -> None:
        try:
            run_id = PanelSync(self.db).start(date_from, date_to, sources, workbook)
        except ValueError as exc:
            return self.send_json({"error": str(exc)}, 400)
        except UpdateInProgress as exc:
            return self.send_json({"error": str(exc), "run_id": exc.run_id}, 409)
        return self.send_json({"ok": True, "run_id": run_id, "message": "Update started"}, 202)

    def do_GET(self) -> None:
        if not self._authorized():
            return self.send_json({"error": "unauthorized"}, 401)
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        requested_page = query.get("page", ["1"])[0]
        if path == LOGO_URL:
            logo = Path(__file__).with_name("assets") / "shiftino-logo.png"
            return self.send_body(logo.read_bytes(), content_type="image/png")
        if path == "/":
            self.db.audit("view_dashboard", self.client_address[0], self.path, {})
            return self.send_body(overview(dashboard(self.db)))
        if path == "/performance":
            date_from = query.get("date_from", [""])[0]
            date_to = query.get("date_to", [""])[0]
            rows = people_performance_rows(self.db, date_from, date_to)
            for row in rows:
                decided = int(row.get("attended_count") or 0) + int(row.get("absent_count") or 0)
                row["absence_rate"] = round(100 * int(row.get("absent_count") or 0) / decided, 1) if decided else None
            fields = {"date_from": date_from, "date_to": date_to}
            columns = {"name": "Person", "employee_code": "Employee code", "reserved_count": "Booked",
                       "canceled_count": "Canceled", "attended_count": "Present", "absent_count": "Absent",
                       "absence_rate": "Absence rate"}
            cards = (
                ("People", len(rows), ""),
                ("Booked", sum(row["reserved_count"] for row in rows), ""),
                ("Present", sum(row["attended_count"] for row in rows), "good"),
                ("Absent", sum(row["absent_count"] for row in rows), "warn"),
            )
            return self.send_body(report(
                path, "People performance", "Review bookings, attendance and absences by person.",
                rows, columns, fields, requested_page, label="People", unit="people",
                rates=("absence_rate",), cards=cards, export="/api/export/performance.xlsx",
            ))
        if path == "/attendance-audit":
            date_from = query.get("date_from", [""])[0]; date_to = query.get("date_to", [""])[0]
            source, params = attendance_audit_source(date_from, date_to)
            summary = self.db.rows(f"""SELECT COUNT(*) total,
                SUM(a.status IN ('present_full','present_partial','in_progress','partial','full')) present,
                SUM(a.status='absent') absent, SUM(a.status='pending') pending,
                SUM(lower(r.status) IN ('canceled','cancelled')) canceled {source}""", params)[0]
            number = page_number(requested_page, summary["total"])
            rows = attendance_audit_rows(self.db, date_from, date_to, limit=PAGE_SIZE, offset=(number - 1) * PAGE_SIZE)
            fields = {"date_from": date_from, "date_to": date_to}
            columns = {"start_at": "Shift start", "name": "Person", "employee_code": "Employee code",
                       "task_name": "Task", "location": "Location", "shift_name": "Shift period",
                       "reservation_status": "Reservation", "attendance_raw": "Shiftino status", "attendance_status": "Counted as"}
            cards = (("Present", summary["present"] or 0, "good"), ("Absent", summary["absent"] or 0, "warn"),
                     ("Pending", summary["pending"] or 0, ""), ("Canceled reservations", summary["canceled"] or 0, ""))
            return self.send_body(report(
                path, "Attendance audit", "Review the source and reporting status for each person and shift.",
                rows, columns, fields, requested_page, label="Attendance records", unit="records", cards=cards,
                total=summary["total"],
            ))
        if path == "/shift-performance":
            date_from = query.get("date_from", [""])[0]; date_to = query.get("date_to", [""])[0]; task = query.get("task", [""])[0]; location = query.get("location", [""])[0]
            filters = {"date_from": date_from, "date_to": date_to, "task": task, "location": location}
            rows = shift_performance_rows(self.db, **filters)
            return self.send_body(report(
                path, "Shift performance", "Capacity, bookings and attendance by date, task, location and shift period.",
                rows, SHIFT_PERFORMANCE_COLUMNS, filters, requested_page, label="Shift groups", unit="groups",
                rates=SHIFT_PERFORMANCE_RATE_COLUMNS,
                extra_fields=(("task", "Task", "e.g. Dispatch"), ("location", "Location", "e.g. Mehrabad")),
                export="/api/export/shift-performance.xlsx",
                note="Day starts 06:00–08:59 · Night starts 15:00–20:59 · Attendance rate vs plan = Present ÷ Plan",
            ))
        if path == "/plans":
            entries = self.db.rows("SELECT * FROM plans ORDER BY work_date DESC,department,location_code,shift_code")
            return self.send_body(plans(entries, requested_page))
        if path == "/sync":
            return self.send_body(sync_page(*default_range()))
        if path in RECORD_VIEWS:
            title, source, sort = RECORD_VIEWS[path]
            total = self.db.scalar(f"SELECT COUNT(*) FROM {source}")
            number = page_number(requested_page, total)
            entries = self.db.rows(f"SELECT * FROM {source} ORDER BY {sort} LIMIT ? OFFSET ?",
                                   (PAGE_SIZE, (number - 1) * PAGE_SIZE))
            keys = tuple(dict.fromkeys((*RECORD_PRIORITIES[path], *entries[0]))) if entries else RECORD_PRIORITIES[path]
            columns = {key: key.replace("_", " ").title() for key in keys}
            content = render_table(title, entries, columns, footer=paging(path, {}, number, total, "records"), show_heading=False)
            return self.send_body(layout(path, title, "", content))
        if path == "/api/sync":
            fields = {key: values[0] for key, values in query.items()}
            return self.start_source_update(fields.get("source", "all"), fields)
        if path == "/api/sync/connection":
            try:
                CdpClient().admin_tab()
            except SourceError as exc:
                return self.send_json({"ready": False, "message": str(exc)})
            return self.send_json({"ready": True, "message": "Shiftino admin tab found in connected Chrome."})
        if path == "/api/sync/status":
            run_id = query.get("id", [""])[0]
            if run_id and not run_id.isdecimal():
                return self.send_json({"error": "Invalid update ID."}, 400)
            run = PanelSync(self.db).status(int(run_id) if run_id else None)
            return self.send_json({"run": run}, 404 if run_id and run is None else 200)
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
                date_from = query.get("date_from", [""])[0]
                date_to = query.get("date_to", [""])[0]
                rows = people_performance_rows(self.db, date_from, date_to)
                table = None
            if name == "daily-summary":
                rows = self.db.rows(f"SELECT date(s.start_at) work_date,s.task_name,{SHIFT_LOCATION_SQL} location,{SHIFT_PERIOD_SQL} shift_name,SUM(s.booked_count) reserved,SUM((SELECT COUNT(DISTINCT a.source_user_id) FROM attendance_events a WHERE (a.source_shift_id=s.source_shift_id OR a.shift_key=s.shift_key OR a.shift_core_key=s.shift_core_key) AND a.status IN ('present_full','present_partial','in_progress','partial','full','حضور جزئی','درحال حضور','در حال حضور','حضور کامل'))) attendance_count,SUM(CASE WHEN s.is_active=1 THEN s.total_capacity-s.booked_count ELSE 0 END) open FROM shifts s WHERE s.canceled_at IS NULL GROUP BY date(s.start_at),s.task_name,location,shift_name ORDER BY work_date DESC")
                table = None
            if name == "shift-performance":
                filters = {key: query[key][0] for key in ("date_from", "date_to", "task", "location") if key in query}
                rows = shift_performance_rows(self.db, **filters)
            if not table:
                if name not in {"performance", "daily-summary", "shift-performance"}:
                    return self.send_json({"error": "unsupported_export"}, 404)
            if table:
                rows = self.db.rows(f"SELECT * FROM {table} ORDER BY 1")
            workbook = Workbook(); sheet = workbook.active; sheet.title = name[:31]
            if name == "shift-performance":
                headers = list(SHIFT_PERFORMANCE_COLUMNS)
                sheet.append(list(SHIFT_PERFORMANCE_COLUMNS.values()))
            else:
                headers = list(rows[0].keys()) if rows else ["empty"]
                sheet.append(headers)
            rate_columns = [
                col for col, key in enumerate(headers, 1) if key in SHIFT_PERFORMANCE_RATE_COLUMNS
            ] if name == "shift-performance" else []
            for cell in sheet[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="B300AD")
            for row in rows:
                sheet.append([row.get(header) for header in headers])
                for col in rate_columns:
                    rate_cell = sheet.cell(row=sheet.max_row, column=col)
                    if rate_cell.value is not None:
                        rate_cell.value /= 100
                        rate_cell.number_format = "0.0%"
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
    with ThreadingHTTPServer((host, port), Handler) as server:
        recover_interrupted_runs(db)

        def daily_sync():
            while True:
                time.sleep(86400)
                try:
                    CdpClient().admin_tab()
                    PanelSync(db).start(*default_range(), LIVE_SOURCES)
                except (SourceError, UpdateInProgress):
                    continue

        threading.Thread(target=daily_sync, daemon=True).start()
        print(f"Shiftino admin panel: http://{host}:{port}")
        server.serve_forever()
