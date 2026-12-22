from __future__ import annotations

import csv
import io
import json
import os
import sys
import threading
import time
import traceback
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from hmac import compare_digest
from openpyxl import Workbook
from openpyxl.styles import Alignment
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse
from zoneinfo import ZoneInfo

from . import bulk_sms, campaigns, first_booking, quests
from .quest_views import page as quest_page
from .first_booking_views import page as first_booking_page
from .campaign_views import render_campaigns
from .capacity_opening import DEFAULT_PREPAYMENT_TOMANS, PERIOD_NAMES, prepare_opening
from . import shift_activation
from .db import Database
from .date_picker import DATE_PICKER
from .hr_analytics import HR_EXPORT, HR_PATH, HR_VIEWS, hr_report, report_dates
from .hr_views import render_hr_report
from .keys import mobile_for_sms
from .locations import report_location
from .panel_ui import DATA_UPDATE_SLOT, LOGO_URL, NAV_ICONS_URL, PAGE_SIZE, data_update_badge, layout, link, page_number, paging, table as render_table, with_query
from .panel_views import PLAN_COLUMNS, overview, plans, report, shift_opening, user_group_filter
from .attendance_analytics import ANALYTICS_PATH, DIMENSIONS, attendance_distribution, analytics_page
from .reports_views import REPORTS_PATH, reports_page
from .people_performance import people_performance_rows
from .plans import PLAN_DIMENSIONS, PLAN_VALUES, plan_entry, plan_key, plan_targets
from .panel_sync import ATTENDANCE_WORKBOOK, LIVE_SOURCES, MAX_WORKBOOK_SIZE, SOURCES, PanelSync, UpdateInProgress, default_range, recover_interrupted_runs, validate_range
from .report_dimensions import ATTENDANCE_JOIN_SQL, ATTENDANCE_OUTCOME_SQL, ATTENDANCE_RAW_SQL, BOOKING_KIND_SQL, REPORT_BOOKING_SQL, SHIFT_LOCATION_SQL, SHIFT_PERIOD_SQL, TEHRAN
from .runtime import runtime_directory
from .sources import CdpClient, SourceError
from .sync_page import sync_page
from .warning_views import warning_page
from .warnings import (
    LEGACY_SMS_MESSAGE, WARNING_EXPORT, WARNING_PATH, WARNING_TEMPLATE_EXPORT, prepare_warning_batch,
    delete_warning_batch, record_warning_dispatch, update_warning_account, update_warning_gender, update_warning_message,
    monitoring_recipients, warning_recipients, warning_settings, warning_shift_history, warning_test_contact, warning_workbook,
)
from .group_management import GROUP_NAMES_BY_ID, MAX_UPLOAD, execute_batch as execute_group_management_batch, page as group_management_page, preview_upload
from .xlsx_export import write_sheet
from .sms_recipients import SMS_TEST_CONTACT, with_test_recipient


WORKBOOK_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_FORM_SIZE = 64 * 1024
MAX_SQLITE_ID = 2**63 - 1


def sqlite_id(value: str, message: str) -> int:
    try:
        identifier = int(value)
    except ValueError:
        raise ValueError(message) from None
    if not 1 <= identifier <= MAX_SQLITE_ID:
        raise ValueError(message)
    return identifier

SHIFT_PERFORMANCE_COLUMNS = {
    "work_date": "Date",
    "task_name": "Task",
    "location": "Location",
    "shift_name": "Shift period",
    "shift_count": "Shifts",
    "total_capacity": "Capacity",
    "booked_count": "Booked",
    "fulfillment_rate": "Fulfillment rate",
    "open_capacity": "Open slots",
    "capacity_plan": "Capacity plan",
    "opened_capacity": "Opened capacity",
    "attendance_plan": "Attendance plan",
    "present_count": "Present",
    "absent_count": "Absent",
    "attendance_rate": "Attendance rate",
    "absent_rate_of_booked": "Absent rate of booked",
    "reserved_detail": "Reservation records",
    "canceled_detail": "Canceled",
}
SHIFT_PERFORMANCE_RATE_COLUMNS = ("fulfillment_rate", "attendance_rate", "absent_rate_of_booked")


def last_data_update(db: Database) -> dict[str, str] | None:
    stamp = db.scalar("""SELECT MAX(updated_at) FROM (
        SELECT MAX(last_seen_at) AS updated_at FROM shifts
        UNION ALL SELECT MAX(last_seen_at) FROM users
        UNION ALL SELECT MAX(last_seen_at) FROM user_groups
        UNION ALL SELECT MAX(observed_at) FROM user_group_memberships
        UNION ALL SELECT MAX(observed_at) FROM shift_reservations
        UNION ALL SELECT MAX(observed_at) FROM attendance_events
    )""")
    if not stamp:
        return None
    updated = datetime.fromisoformat(stamp)
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=timezone.utc)
    local = updated.astimezone(ZoneInfo("Asia/Tehran"))
    return {"datetime": local.isoformat(timespec="seconds"), "label": f"{local:%Y-%m-%d %H:%M} Tehran"}


def shift_attendance_counts(db: Database, where: str = "1", args=()) -> dict[str, dict]:
    rows = db.rows(f"""SELECT source_shift_id,
        SUM(kind IS 'booked') reserved_detail, SUM(kind IS 'canceled') canceled_detail,
        SUM(outcome IS 'present') present_count, SUM(outcome IS 'absent') absent_count
        FROM (
            SELECT s.source_shift_id, {BOOKING_KIND_SQL} kind, {ATTENDANCE_OUTCOME_SQL} outcome
            FROM reportable_shifts s JOIN shift_reservations r ON r.source_shift_id=s.source_shift_id
            {ATTENDANCE_JOIN_SQL} WHERE {where} AND {REPORT_BOOKING_SQL}
        ) GROUP BY source_shift_id""", args)
    return {row.pop("source_shift_id"): row for row in rows}


def dashboard(db: Database, *, grain="week", metric="reserve_per_agent") -> dict:
    today = datetime.now(TEHRAN).date()
    latest_stored = db.scalar("SELECT MAX(date(start_at)) FROM reportable_shifts")
    if latest_stored and latest_stored < (today - timedelta(days=29)).isoformat():
        today = date.fromisoformat(latest_stored)
    period_start = today - timedelta(days=29)
    date_filter = "date(start_at)>=date(?) AND date(start_at)<=date(?)"
    metrics = dict(db.rows(f"SELECT COUNT(*) total, COALESCE(SUM(booked_count),0) reserved, COALESCE(SUM(CASE WHEN is_active=1 THEN MAX(0,total_capacity-booked_count) ELSE 0 END),0) open FROM reportable_shifts WHERE {date_filter}", (period_start.isoformat(), today.isoformat()))[0])
    metrics.update(dict(db.rows(f"SELECT SUM(CASE WHEN is_active=1 THEN 1 ELSE 0 END) active_shifts, SUM(CASE WHEN booked_count>total_capacity THEN 1 ELSE 0 END) over_capacity FROM reportable_shifts WHERE {date_filter}", (period_start.isoformat(), today.isoformat()))[0]))
    attendance_by_shift = shift_attendance_counts(db, date_filter, (period_start.isoformat(), today.isoformat()))
    metrics["present"] = sum(row["present_count"] for row in attendance_by_shift.values())
    metrics["absent"] = sum(row["absent_count"] for row in attendance_by_shift.values())
    runs = db.rows("SELECT source_key,status,finished_at,rows_written,retry_count,error_message FROM sync_runs ORDER BY started_at DESC LIMIT 8")
    grouped = {}
    for shift in db.rows(f"""SELECT s.source_shift_id,substr(s.start_at, 1, 10) work_date,s.task_name,
        {SHIFT_LOCATION_SQL} location,s.total_capacity,s.booked_count,s.is_active,{SHIFT_PERIOD_SQL} shift_name
        FROM reportable_shifts s WHERE date(s.start_at)>=date(?) AND date(s.start_at)<=date(?)""", (period_start.isoformat(), today.isoformat())):
        work_date = shift["work_date"]
        shift_name = shift["shift_name"]
        location = shift["location"]
        key = (work_date, shift["task_name"], location, shift_name)
        item = grouped.setdefault(key, {"work_date": work_date, "task_name": shift["task_name"], "location": location, "shift_name": shift_name, "reserved": 0, "open": 0, "attendance_count": 0})
        item["reserved"] += int(shift["booked_count"] or 0)
        if shift["is_active"]:
            item["open"] += max(0, int(shift["total_capacity"] or 0) - int(shift["booked_count"] or 0))
        item["attendance_count"] += attendance_by_shift.get(shift["source_shift_id"], {}).get("present_count", 0)
    present_by_plan = {}
    for key, group in grouped.items():
        normalized = plan_key(*key)
        present_by_plan[normalized] = present_by_plan.get(normalized, 0) + group["attendance_count"]
    targets = {key: target for key, target in plan_targets(db).items() if target and period_start.isoformat() <= key[0] <= today.isoformat()}
    planned = sum(targets.values())
    present = sum(present_by_plan.get(key, 0) for key in targets)
    metrics["attendance_rate"] = round(100 * present / planned, 1) if planned else None
    latest = sorted(grouped.values(), key=lambda row: row["work_date"], reverse=True)[:18]
    issues = db.rows("SELECT severity,rule_code,entity_type,entity_key,created_at FROM data_quality_issues WHERE resolved_at IS NULL ORDER BY id DESC LIMIT 10")
    metrics["operator_kpis"] = operator_kpis(db, grain=grain)
    metrics["operator_kpis"]["trend_metric"] = metric if metric in {"wau", "mau", "reserve_per_agent", "sah", "sah_per_agent", "ala", "churn_rate", "top_10_share"} else "reserve_per_agent"
    metrics["period_start"] = period_start.isoformat()
    metrics["period_end"] = today.isoformat()
    return {"metrics": metrics, "runs": runs, "latest": latest, "issues": issues}


def operator_kpis(db: Database, *, today=None, grain="week") -> dict:
    today = today or datetime.now(TEHRAN).date()
    grain = grain if grain in {"day", "week", "month"} else "week"
    rows = db.rows(f"""SELECT r.source_user_id, u.is_active, date(s.start_at) work_date,
        (julianday(s.end_at)-julianday(s.start_at))*24.0 hours
        FROM reportable_shifts s JOIN shift_reservations r ON r.source_shift_id=s.source_shift_id
        JOIN users u ON u.source_user_id=r.source_user_id
        WHERE {BOOKING_KIND_SQL}='booked'""")

    def add_period(start: date, amount: int) -> date:
        if grain == "day":
            return start + timedelta(days=amount)
        if grain == "week":
            return start + timedelta(days=7 * amount)
        month = start.month - 1 + amount
        year, month = start.year + month // 12, month % 12 + 1
        import calendar
        return date(year, month, min(start.day, calendar.monthrange(year, month)[1]))

    if grain == "day":
        period_start = today - timedelta(days=11)
    elif grain == "week":
        period_start = today - timedelta(days=today.weekday() + 7 * 11)
    else:
        period_start = today.replace(day=1)
        for _ in range(11):
            period_start = add_period(period_start, -1)

    periods = []
    cursor = period_start
    for _ in range(12):
        next_start = add_period(cursor, 1)
        end = min(today, next_start - timedelta(days=1))
        periods.append((cursor, end))
        cursor = next_start

    def summarize(start: date, end: date, previous_start: date | None = None, previous_end: date | None = None) -> dict:
        start_text, end_text = start.isoformat(), end.isoformat()
        selected = [row for row in rows if row["work_date"] and start_text <= row["work_date"] <= end_text]
        people = {row["source_user_id"] for row in selected}
        reservations = Counter(row["source_user_id"] for row in selected)
        total = sum(reservations.values())
        top_count = max(1, (len(reservations) + 9) // 10) if reservations else 0
        top_share = 100 * sum(sorted(reservations.values(), reverse=True)[:top_count]) / total if total else None
        previous_people = set()
        if previous_start and previous_end:
            previous_people = {row["source_user_id"] for row in rows if row["work_date"] and previous_start.isoformat() <= row["work_date"] <= previous_end.isoformat()}
        active_people = {row["source_user_id"] for row in selected if row["is_active"] == 1}
        last_by_person = {}
        for row in rows:
            if row["work_date"] and row["source_user_id"] in active_people:
                last_by_person[row["source_user_id"]] = max(last_by_person.get(row["source_user_id"], ""), row["work_date"])
        ala = [(end - datetime.fromisoformat(last).date()).days for last in last_by_person.values()]
        return {
            "wau": len({row["source_user_id"] for row in rows if row["work_date"] and (end - timedelta(days=6)).isoformat() <= row["work_date"] <= end_text}),
            "mau": len(people), "reserve_per_agent": round(total / len(people), 1) if people else None,
            "sah": round(sum(max(0.0, float(row["hours"] or 0)) for row in selected), 1),
            "sah_per_agent": round(sum(max(0.0, float(row["hours"] or 0)) for row in selected) / len(people), 1) if people else None,
            "ala": round(sum(ala) / len(ala), 1) if ala else None,
            "churn_rate": round(100 * len(previous_people - people) / len(previous_people), 1) if previous_people else None,
            "top_10_share": round(top_share, 1) if top_share is not None else None,
        }

    trend = []
    for index, (start, end) in enumerate(periods):
        previous = periods[index - 1] if index else (add_period(start, -1), start - timedelta(days=1))
        values = summarize(start, end, previous[0], previous[1])
        values["label"] = start.strftime("%d %b") if grain == "day" else (start.strftime("%d %b") if grain == "week" else start.strftime("%b %Y"))
        trend.append(values)
    # KPI cards keep their definitions stable. WAU uses seven days, while the
    # monthly activity and operator health measures use the latest 28 days.
    current_start = today - timedelta(days=27)
    previous_start = today - timedelta(days=55)
    previous_end = current_start - timedelta(days=1)
    latest = summarize(current_start, today, previous_start, previous_end)
    return {**latest, "period_start": current_start.isoformat(), "period_end": today.isoformat(), "grain": grain, "trend": trend}


def shift_performance_rows(db: Database, date_from: str = "", date_to: str = "", task: str = "", location: str = "") -> list[dict]:
    conditions, args = [], []
    if date_from:
        conditions.append("s.start_at >= date(?)")
        args.append(date_from)
    if date_to:
        conditions.append("s.start_at < date(?, '+1 day')")
        args.append(date_to)
    task_filter = plan_key("", task, None, "")[1]
    location_filter = report_location(location, None) if location else ""
    if location:
        conditions.append(f"{SHIFT_LOCATION_SQL}=?")
        args.append(location_filter)
    where = " AND ".join(conditions) or "1"
    shifts = db.rows(f"""SELECT s.source_shift_id,substr(s.start_at, 1, 10) work_date,s.task_name,
        {SHIFT_PERIOD_SQL} shift_name,{SHIFT_LOCATION_SQL} location,
        s.total_capacity,s.booked_count,s.is_active
        FROM reportable_shifts s WHERE {where}
        ORDER BY work_date DESC,s.task_name,location,shift_name""", args)
    if task_filter:
        shifts = [shift for shift in shifts if plan_key("", shift["task_name"], None, "")[1] == task_filter]
    attendance_by_shift = shift_attendance_counts(db, where, args) if shifts else {}
    empty_attendance = {"reserved_detail": 0, "canceled_detail": 0, "present_count": 0, "absent_count": 0}
    dimensions = ("work_date", "task_name", "location", "shift_name")
    groups = {}
    for shift in shifts:
        capacity = shift["total_capacity"]
        booked = shift["booked_count"]
        counts = {
            "shift_count": 1,
            "total_capacity": capacity,
            "booked_count": booked,
            "open_capacity": max(0, capacity - booked) if shift["is_active"] else 0,
            "opened_capacity": capacity if shift["is_active"] else 0,
            **attendance_by_shift.get(shift["source_shift_id"], empty_attendance),
        }
        counts["unrecorded_count"] = max(
            0, counts["reserved_detail"] - counts["present_count"] - counts["absent_count"],
        )
        key = plan_key(*(shift[field] for field in dimensions))
        if key not in groups:
            groups[key] = {**{field: shift[field] for field in dimensions}, **counts}
        else:
            for field, count in counts.items():
                groups[key][field] += count

    targets = plan_targets(db)
    capacity_targets = plan_targets(db, "capacity")
    for key in sorted(targets.keys() | capacity_targets.keys()):
        day, department, site, period = key
        if ((date_from and day < date_from) or (date_to and day > date_to)
                or (task_filter and department != task_filter) or (location_filter and site != location_filter)):
            continue
        if key not in groups:
            groups[key] = {
                "work_date": day, "task_name": department, "location": site,
                "shift_name": {"AM": "Day", "PM": "Night"}.get(period, period),
                "shift_count": 0, "total_capacity": 0, "booked_count": 0, "open_capacity": 0,
                "opened_capacity": 0, **empty_attendance,
            }
    for key, group in groups.items():
        capacity = group["total_capacity"]
        group["fulfillment_rate"] = round(100 * group["booked_count"] / capacity, 1) if capacity else None
        planned = targets.get(key)
        group["attendance_plan"] = planned
        group["attendance_rate"] = round(100 * group["present_count"] / planned, 1) if planned else None
        capacity_plan = capacity_targets.get(key)
        group["capacity_plan"] = capacity_plan
        booked, absent = group["booked_count"], group["absent_count"]
        group["absent_rate_of_booked"] = round(100 * absent / booked, 1) if booked and absent <= booked else None
    return sorted(groups.values(), key=lambda row: row["work_date"], reverse=True)


def attendance_audit_source(date_from: str, date_to: str) -> tuple[str, list]:
    conditions, args = [REPORT_BOOKING_SQL], []
    if date_from:
        conditions.append("s.start_at>=date(?)"); args.append(date_from)
    if date_to:
        conditions.append("s.start_at<date(?, '+1 day')"); args.append(date_to)
    return f"""FROM reportable_shifts s JOIN shift_reservations r ON r.source_shift_id=s.source_shift_id
        JOIN users u ON u.source_user_id=r.source_user_id
        {ATTENDANCE_JOIN_SQL} WHERE {' AND '.join(conditions)}""", args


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
        u.name,u.employee_code,u.mobile,r.status reservation_status,{ATTENDANCE_OUTCOME_SQL} attendance_status,
        COALESCE({ATTENDANCE_RAW_SQL},a.status) attendance_raw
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
    "/users": ("name", "employee_code", "mobile", "group_names", "is_active"),
    "/groups": ("name", "is_active", "last_seen_at"),
    "/sync-runs": ("source_key", "status", "started_at", "rows_written", "error_message"),
    "/issues": ("severity", "rule_code", "entity_type", "created_at"),
    "/snapshots": ("captured_at", "source_key", "request_url", "page_number"),
    "/history": ("entity_type", "entity_key", "valid_from", "valid_to"),
    "/audit": ("created_at", "action", "actor", "request_path"),
}

USER_GROUP_FILTER = """
    WHERE (? = '' OR EXISTS (
        SELECT 1 FROM user_group_memberships m
        WHERE m.source_user_id=u.source_user_id AND m.is_current=1 AND m.source_group_id=?
    ))
"""


def user_records(db: Database, group: str, *, limit: int | None = None, offset: int = 0) -> list[dict]:
    args = (group, group)
    paging_sql = ""
    if limit is not None:
        paging_sql = " LIMIT ? OFFSET ?"
        args += (limit, offset)
    return db.rows(f"""SELECT u.*, (
        SELECT group_concat(name, '، ') FROM (
            SELECT g.name FROM user_group_memberships m
            JOIN user_groups g ON g.source_group_id=m.source_group_id
            WHERE m.source_user_id=u.source_user_id AND m.is_current=1
            ORDER BY g.name, g.source_group_id
        )
    ) AS group_names FROM users u {USER_GROUP_FILTER} ORDER BY u.name, u.id{paging_sql}""", args)


def record_columns(db: Database, path: str, rows: list[dict]) -> dict[str, str]:
    source = RECORD_VIEWS[path][1]
    keys = rows[0] if rows else (row["name"] for row in db.rows(f"PRAGMA table_info({source})"))
    columns = {key: key.replace("_", " ").title() for key in dict.fromkeys((*RECORD_PRIORITIES[path], *keys))}
    if path == "/users":
        columns["group_names"] = "Groups"
    return columns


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

    def handle_one_request(self) -> None:
        try:
            super().handle_one_request()
        except Exception:
            details = traceback.format_exc()
            executable_directory = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
            log_paths = (runtime_directory() / "logs" / "shiftino_panel_error.log",
                         executable_directory / "shiftino_panel_error.log",
                         Path.cwd() / "shiftino_panel_error.log",
                         Path(os.environ.get("TEMP", ".")) / "shiftino_panel_error.log")
            for log_path in log_paths:
                try:
                    with log_path.open("a", encoding="utf-8") as log:
                        log.write(details + "\n")
                    break
                except OSError:
                    continue
            try:
                self.send_error(500, "Shiftino panel request failed")
            except Exception:
                self.close_connection = True

    def _authorized(self) -> bool:
        expected = os.environ.get("SHIFTINO_ADMIN_TOKEN")
        if not expected:
            return True
        provided = self.headers.get("X-Admin-Token") or self.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        return compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))

    def _same_origin_write(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return self.headers.get("Sec-Fetch-Site") not in {"cross-site", "same-site"}
        host = self.headers.get("Host", "").lower()
        return bool(host and origin.lower() in {f"http://{host}", f"https://{host}"})

    def send_body(self, body: str | bytes, status: int = 200, content_type: str = "text/html; charset=utf-8") -> None:
        if content_type.startswith("text/html") and isinstance(body, str):
            if DATA_UPDATE_SLOT in body:
                badge = data_update_badge(last_data_update(self.db))
                body = body.replace(DATA_UPDATE_SLOT, badge, 1)
            if 'type="date"' in body:
                body = body.replace("</body>", DATE_PICKER + "</body>", 1)
        encoded = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if not content_type.startswith("image/"):
            self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def send_json(self, value: Any, status: int = 200) -> None:
        self.send_body(json.dumps(value, ensure_ascii=False, default=str), status, "application/json; charset=utf-8")

    def send_workbook(self, workbook: Workbook, name: str, details: dict, *, summary: str = "") -> None:
        buffer = io.BytesIO()
        workbook.save(buffer)
        payload = buffer.getvalue()
        self.db.audit("export_xlsx", self.client_address[0], self.path, details)
        self.send_response(200)
        self.send_header("Content-Type", WORKBOOK_CONTENT_TYPE)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Disposition", f"attachment; filename={name}.xlsx")
        if summary:
            self.send_header("X-SMS-Summary", summary)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def export_bulk_sms(self) -> None:
        fields = {}
        try:
            fields = {k: v[0] for k, v in parse_qs(self.read_request_text()).items()}
            if fields.get("campaign") == bulk_sms.NOTICE:
                pending = bulk_sms.notice_rows(self.db, pending_only=True)
                workbook = bulk_sms.notice_workbook(pending)
                staff_count = workbook.active.max_row - 2  # Exclude the header and test contact.
                return self.send_workbook(workbook, bulk_sms.NOTICE,
                    {"campaign": bulk_sms.NOTICE, "rows": workbook.active.max_row - 1, "test_sms": True},
                    summary=f"Exported {staff_count} pending notices. The test number is last.")
            parameters = bulk_sms.campaign_parameters(fields)
            audience = fields.get("active_only", "1")
            if audience not in ("0", "1"):
                raise ValueError("Choose a valid recipient filter.")
            active_only = audience == "1"
            client = CdpClient()
            directory = client.active_user_export(MAX_WORKBOOK_SIZE) if active_only else client.user_export(MAX_WORKBOOK_SIZE)
            mobiles, invalid, duplicates = bulk_sms.directory_recipients(directory, active_only=active_only)
            if not mobiles:
                raise ValueError(f"No matching recipients have a valid mobile number. Invalid or missing numbers: {invalid}.")
        except (ValueError, OSError, SourceError) as exc:
            status = 502 if isinstance(exc, SourceError) else 400
            if "application/json" in self.headers.get("Accept", ""):
                return self.send_json({"error": str(exc)}, status)
            return self.send_body(bulk_sms.bulk_sms_page(bulk_sms.campaign_templates(self.db), fields, str(exc),
                                  notices=bulk_sms.notice_rows(self.db)), status)
        campaign = fields["campaign"]
        workbook = bulk_sms.campaign_workbook(mobiles, parameters)
        count = workbook.active.max_row - 1
        details = {"campaign": campaign, "active_only": active_only, "rows": count, "test_sms": True, "invalid": invalid, "duplicates": duplicates,
                   **{key: str(value) for key, value in parameters.items()}}
        summary = (f"Exported {count:,} unique mobile numbers. The test number is last. "
                   f"Skipped {invalid} invalid or missing numbers and {duplicates} duplicates.")
        return self.send_workbook(workbook, campaign, details, summary=summary)

    def serve_hr_report(self, query: dict[str, list[str]], export: bool = False) -> None:
        view = query.get("view", ["staffing"])[0]
        if view not in HR_VIEWS:
            view = "staffing"
        now = datetime.now(ZoneInfo("Asia/Tehran"))
        start, end = report_dates(view, now.date())
        fields = {
            "date_from": query.get("date_from", [start])[0],
            "date_to": query.get("date_to", [end])[0],
            "task": query.get("task", [""])[0].strip(),
            "location": query.get("location", [""])[0].strip(),
        }
        try:
            fields["date_from"], fields["date_to"] = validate_range(fields["date_from"], fields["date_to"])
        except ValueError as exc:
            if export:
                return self.send_json({"error": str(exc)}, 400)
            return self.send_body(render_hr_report(view, fields, None, str(exc)), 400)
        result = hr_report(self.db, view, fields, now)
        if not export:
            return self.send_body(render_hr_report(view, fields, result))

        workbook = Workbook()
        summary = workbook.active
        summary.title = "Summary"
        items = [("Report", HR_VIEWS[view]), ("From", fields["date_from"]), ("To", fields["date_to"]),
                 ("Task", fields["task"] or "All"), ("Location", fields["location"] or "All")]
        items.extend((label, value) for label, value, _ in result.cards)
        items.extend(("Metric definition", note) for note in result.notes)
        write_sheet(summary, {"label": "Metric", "value": "Value"}, [
            {"label": label, "value": value} for label, value in items
        ])
        summary.column_dimensions["B"].width = 82
        for index, (label, value) in enumerate(items, 2):
            if label == "Metric definition":
                summary.cell(index, 2).alignment = Alignment(wrap_text=True, vertical="top")
                summary.row_dimensions[index].height = 40
        for section in result.tables:
            sheet = workbook.create_sheet(section.title[:31])
            write_sheet(sheet, section.columns, section.rows, section.rates)
            if section.rows:
                sheet.auto_filter.ref = sheet.dimensions
        return self.send_workbook(workbook, f"hr-{view}", {"report": view, **fields})

    def serve_campaigns(self, query: dict[str, list[str]], *, form: dict | None = None, error: str = "",
                        budget_form: dict | None = None) -> None:
        items = campaigns.index(self.db)
        lifecycle = query.get("status", [""])[0]
        if lifecycle not in campaigns.LIFECYCLES:
            available = {item["lifecycle"] for item in items}
            lifecycle = next((key for key in ("current", "upcoming", "passed") if key in available), "current")
        requested = query.get("campaign", [""])[0]
        selected = next((item for item in items if str(item["id"]) == requested), None)
        if selected:
            lifecycle = selected["lifecycle"]
        summaries = campaigns.summaries(self.db, [item["id"] for item in items if item["lifecycle"] == lifecycle])
        open_people = selected and any(key in query for key in ("people", "q", "page"))
        people = campaigns.participants(self.db, selected) if open_people else None
        if people is not None:
            summaries[selected["id"]].update(
                reached=sum(row["progress_status"] == "reached" for row in people),
                in_progress=sum(row["progress_status"] == "in-progress" for row in people),
                reached_attendance=sum(row["bonus_eligible"] for row in people),
                all_attendees=sum(row["attended_shifts"] > 0 for row in people),
            )
        status_filter = query.get("people", ["all"])[0]
        if status_filter not in campaigns.PARTICIPANTS:
            status_filter = "all"
        search = query.get("q", [""])[0].strip()[:120]
        return self.send_body(render_campaigns(items, lifecycle, summaries, selected, people, status_filter,
                                               query.get("page", ["1"])[0], search, form or {}, error,
                                               budget_form=budget_form),
                              400 if error else 200)

    def save_campaign_budget(self) -> None:
        try:
            form = {key: values[0] for key, values in parse_qs(self.read_request_text(), keep_blank_values=True).items()}
            campaign_id = sqlite_id(form.get("campaign", ""), "Choose a campaign.")
        except (OSError, ValueError) as exc:
            return self.send_json({"error": str(exc)}, 400)
        fields = {"campaign": str(campaign_id), "people": form.get("people") or "all", "q": form.get("q", "")}
        try:
            budget = campaigns.update_budget(self.db, campaign_id, form.get("budget_tomans", ""))
        except ValueError as exc:
            return self.serve_campaigns({key: [value] for key, value in fields.items()}, error=str(exc), budget_form=form)
        except LookupError as exc:
            return self.send_json({"error": str(exc)}, 404)
        self.db.audit("set_reservation_campaign_budget", self.client_address[0], self.path,
                      {"campaign": campaign_id, "budget_tomans": budget})
        self.send_response(303)
        self.send_header("Location", with_query(campaigns.PATH, fields) + "#campaign-budget")
        self.end_headers()

    def export_campaign(self, query: dict[str, list[str]]) -> None:
        try:
            campaign_id = sqlite_id(query.get("campaign", [""])[0], "Choose a campaign.")
        except ValueError as exc:
            return self.send_json({"error": str(exc)}, 400)
        with self.db.transaction():
            selected = next((item for item in campaigns.index(self.db) if item["id"] == campaign_id), None)
            if selected:
                people = campaigns.participants(self.db, selected)
                counts = campaigns.summaries(self.db, [campaign_id])[campaign_id]
        if not selected:
            return self.send_json({"error": "Campaign not found."}, 404)
        eligible = [row for row in people if row["bonus_eligible"]]
        potential, actual = campaigns.metric_groups(selected, counts)
        budget = selected["budget_tomans"]
        active = counts["active_people"]
        with closing(Workbook()) as workbook:
            sheet = workbook.active
            sheet.title = "Eligible"
            write_sheet(sheet, campaigns.EXPORT_COLUMNS, eligible)
            sheet.auto_filter.ref = sheet.dimensions
            summary = workbook.create_sheet("Campaign")
            details = [("Campaign", selected["name"]), ("Start date", selected["date_from"]),
                       ("End date", selected["date_to"]),
                       ("Minimum attended shifts", selected["minimum_bookings"]),
                       ("Bonus per person (tomans)", selected["reward_tomans"]), ("Bonus eligible", len(eligible)),
                       ("Earned bonus (tomans)", actual["bonus"]), ("Active people", active),
                       ("Active people with attendance", counts["attended_people"]),
                       ("Engagement rate", actual["engagement_rate"]),
                       ("Budget (tomans)", budget), ("Budget usage", actual["budget_usage"]),
                       ("People with attendance", actual["people"]),
                       ("People who reached the attendance target", len(eligible)),
                       ("Reach rate", actual["reach_rate"]),
                       ("People with enough reservations", counts["reached"]),
                       ("Potential bonus (tomans)", potential["bonus"]),
                       ("Potential budget usage", potential["budget_usage"]),
                       ("Potential engagement rate", potential["engagement_rate"]),
                       ("Potential reach rate", potential["reach_rate"]),
                       ("Potential people at target", potential["reached"])]
            write_sheet(summary, {"field": "Field", "value": "Value"},
                        [{"field": field, "value": value} for field, value in details])
            for row, (field, _) in enumerate(details, 2):
                if field in {"Engagement rate", "Budget usage", "Reach rate", "Potential budget usage",
                             "Potential engagement rate", "Potential reach rate"}:
                    summary.cell(row, 2).number_format = "0.0%"
            return self.send_workbook(workbook, f"campaign-{campaign_id}-eligible", {"campaign": campaign_id, "rows": len(eligible)})

    def serve_warning_report(self, fields: dict, *, error: str = "", status: int = 200) -> None:
        batches = self.db.rows("""SELECT b.*, COUNT(w.mobile) AS recipient_count, COUNT(w.sent_at) AS sent_count
            FROM warning_batches b JOIN warning_recipients w ON w.batch_id=b.id
            GROUP BY b.id ORDER BY b.id DESC""")
        if fields.get("view") == "monitor":
            batch = next((b for b in batches if str(b["id"]) == fields.get("batch")), batches[0] if batches else None)
        elif fields.get("batch"):
            batch = next((item for item in batches if str(item["id"]) == fields["batch"]), None)
            if batch is None and not error:
                error, status = "This warning batch was not found.", 404
        else:
            date_from, date_to = fields.get("date_from"), fields.get("date_to")
            if error:
                batch = None
            elif date_from or date_to:
                batch = next((item for item in batches if
                              (item["date_from"], item["date_to"]) == (date_from, date_to)), None)
            else:
                batch = batches[0] if batches else None
        rows = []
        monitored_recipient = None
        shift_history = []
        test_contact = None
        if fields.get("view") == "monitor":
            as_of = datetime.now(TEHRAN).isoformat(sep=" ", timespec="seconds")
            with self.db.transaction():
                rows = monitoring_recipients(self.db, as_of)
                if fields.get("recipient"):
                    history_recipient = next(iter(self.db.rows("""SELECT rowid AS recipient_id,batch_id,mobile
                        FROM warning_recipients WHERE rowid=? AND sent_at IS NOT NULL""", (fields["recipient"],))), None)
                    if history_recipient:
                        mobile = mobile_for_sms(history_recipient["mobile"]) or history_recipient["mobile"]
                        monitored_recipient = next((r for r in rows if (mobile_for_sms(r["mobile"]) or r["mobile"]) == mobile), None)
                    if monitored_recipient is None:
                        error, status = "This recipient is not being monitored.", 404
                    else:
                        shift_history = warning_shift_history(self.db, history_recipient["batch_id"],
                                                              history_recipient["recipient_id"], as_of)
        elif batch:
            rows = warning_recipients(self.db, batch["id"])
            test_contact = warning_test_contact(self.db)
            for row in rows:
                if row["status"] == "To send":
                    row["recipient"] = row["mobile"]
        return self.send_body(warning_page(fields, batches, batch, rows, error=error,
                                           recorded=fields.get("recorded", ""),
                                           monitored_recipient=monitored_recipient, shift_history=shift_history,
                                           test_contact=test_contact), status)

    def post_warning_report(self) -> None:
        fields = {}
        try:
            form = parse_qs(self.read_request_text(), keep_blank_values=True)
            fields = {key: values[0] for key, values in form.items()}
            action = fields.get("action")
            if action in {"update_template", "update_gender", "delete", "record", "mark_inactive", "deactivate", "activate"}:
                batch_id = sqlite_id(fields.get("batch", ""), "Choose a warning batch.")
            if action == "prepare":
                settings = warning_settings(fields)
                people = people_performance_rows(self.db, settings.date_from, settings.date_to)
                batch_id = prepare_warning_batch(self.db, settings, people)
                self.db.audit("prepare_warning_batch", self.client_address[0], self.path, {"batch": batch_id})
                target = with_query(WARNING_PATH, {"batch": batch_id})
            elif action == "update_template":
                update_warning_message(self.db, batch_id, fields)
                self.db.audit("update_warning_template", self.client_address[0], self.path, {"batch": batch_id})
                target = with_query(WARNING_PATH, {"batch": batch_id, "template_saved": "1"})
            elif action == "update_gender":
                mobile, gender = fields.get("mobile", ""), fields.get("gender", "")
                update_warning_gender(self.db, batch_id, mobile, gender)
                self.db.audit("update_warning_gender", self.client_address[0], self.path,
                              {"batch": batch_id, "mobile": mobile, "gender": gender})
                target = with_query(WARNING_PATH, {"batch": batch_id, "gender_saved": "1"}) + "#warning-recipients"
            elif action in {"mark_inactive", "deactivate", "activate"}:
                fields["view"] = "monitor"
                recipient_id = sqlite_id(fields.get("account_recipient", ""), "Choose a monitored recipient.")
                update_warning_account(self.db, batch_id, recipient_id, action)
                self.db.audit("warning_account_" + action, self.client_address[0], self.path,
                              {"batch": batch_id, "recipient": recipient_id})
                target = with_query(WARNING_PATH, {"batch": batch_id, "view": "monitor",
                                    "threshold": fields.get("threshold"), "status": fields.get("status"),
                                    "account": fields.get("account"), "recipient": fields.get("recipient")})
                target += f"#warning-account-{recipient_id}"
            elif action == "delete":
                deleted = delete_warning_batch(self.db, batch_id)
                self.db.audit("delete_warning_batch", self.client_address[0], self.path, deleted)
                target = with_query(WARNING_PATH, {"deleted": "1"})
            elif action == "record":
                recorded = record_warning_dispatch(self.db, batch_id, form.get("recipient", []), fields.get("sent_at", ""))
                self.db.audit("record_warning_sms_sent", self.client_address[0], self.path,
                              {"batch": batch_id, "recorded": recorded})
                target = with_query(WARNING_PATH, {"batch": batch_id, "view": "monitor", "recorded": recorded})
            else:
                raise ValueError("Unsupported warning action.")
        except SourceError as exc:
            return self.serve_warning_report(fields, error=f"Account status could not be verified. {exc}", status=502)
        except (OSError, ValueError) as exc:
            return self.serve_warning_report(fields, error=str(exc), status=400)
        self.send_response(303)
        self.send_header("Location", target)
        self.end_headers()

    def first_booking_request(self, form, *, post=False):
        fields = {k: values[0] for k, values in form.items()}
        as_of = first_booking.local_now()
        try:
            if not post and not fields.get("download"):
                return self.send_body(first_booking_page(self.db, fields))
            if post and fields.get("action") == "prepare":
                batch_id = first_booking.prepare(self.db, fields, as_of)
                target = with_query(first_booking.PATH, {"batch": batch_id})
            elif post and fields.get("action") == "delete":
                batch_id = sqlite_id(fields.get("batch", ""), "Choose a saved first-booking list.")
                first_booking.delete_batch(self.db, batch_id, as_of)
                target = with_query(first_booking.PATH, {"deleted": "1"})
            else:
                batch_id = sqlite_id(fields.get("batch", ""), "Choose a saved first-booking list.")
                if not post:
                    batch = first_booking.batch_info(self.db, batch_id)
                    if fields["download"] == "text":
                        self.send_response(200)
                        self.send_header("Content-Type", "text/plain; charset=utf-8")
                        self.send_header("Content-Disposition", f'attachment; filename="first-booking-{batch_id}.txt"')
                        data = batch["message_template"].encode("utf-8")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        return self.wfile.write(data)
                    if fields["download"] != "xlsx":
                        raise ValueError("Choose an SMS export format.")
                    book = first_booking.export_list(self.db, batch, as_of)
                    return self.send_workbook(book, f"first-booking-{batch_id}", {"batch": batch_id, "rows": book.active.max_row - 1})
                action = fields.get("action")
                if action == "update_gender":
                    batch = first_booking.batch_info(self.db, batch_id)
                    first_booking.update_gender(self.db, batch, fields.get("mobile"), fields.get("gender"), as_of)
                elif action == "record":
                    first_booking.record(self.db, batch_id, form.get("recipient", []), fields.get("sent_at"), as_of,
                                         fields.get("received_at", ""))
                elif action == "confirm_receipt":
                    person = sqlite_id(fields.get("person", ""), "Choose a monitored recipient.")
                    first_booking.confirm_receipt(self.db, batch_id, person, fields.get("received_at"), as_of)
                elif action in {"mark_inactive", "deactivate", "activate"}:
                    person = sqlite_id(fields.get("person", ""), "Choose a monitored recipient.")
                    row = next((r for r in first_booking.monitoring(self.db, as_of)
                                if r["id"] == person and r["batch_id"] == batch_id), None)
                    if (not row or not row["identity_current"]
                            or (action == "activate" and row["account_status"] not in ("manual_inactive", "verified_inactive"))
                            or (action != "activate" and not row["deadline_missed"])):
                        raise ValueError("Refresh monitoring. This account is no longer eligible for that action.")
                    update_warning_account(self.db, batch_id, person, action, first_booking=True)
                else:
                    raise ValueError("Unsupported first-booking warning action.")
                target = (with_query(first_booking.PATH, {"batch": batch_id}) + "#warning-recipients"
                          if action == "update_gender" else with_query(first_booking.PATH, {"view": "monitor"}))
            self.db.audit("first_booking_" + fields["action"], self.client_address[0], self.path, {"batch": batch_id})
        except (ValueError, SourceError) as exc:
            # Render the builder even when the underlying directory has never been synced.
            if fields.get("action") in ("activate", "deactivate", "mark_inactive", "confirm_receipt"):
                fields["view"] = "monitor"
            return self.send_body(first_booking_page(self.db, fields, error=str(exc)), 400)
        self.send_response(303)
        self.send_header("Location", target)
        self.end_headers()

    def do_POST(self) -> None:
        if not self._authorized():
            return self.send_json({"error": "unauthorized"}, 401)
        if not self._same_origin_write():
            return self.send_json({"error": "Submit changes from the Shiftino panel."}, 403)
        parsed = urlparse(self.path)
        if parsed.path == first_booking.PATH:
            try:
                form = parse_qs(self.read_request_text(), keep_blank_values=True)
            except (OSError, ValueError) as exc:
                return self.send_json({"error": str(exc)}, 400)
            return self.first_booking_request(form, post=True)
        if parsed.path == campaigns.BUDGET_PATH:
            return self.save_campaign_budget()
        if parsed.path == campaigns.PATH:
            form = {}
            try:
                form = {key: values[0] for key, values in parse_qs(self.read_request_text(), keep_blank_values=True).items()}
                campaign = campaigns.create(self.db, form)
            except (OSError, ValueError) as exc:
                return self.serve_campaigns({}, form=form, error=str(exc))
            self.db.audit("create_reservation_campaign", self.client_address[0], self.path, {"campaign": campaign})
            self.send_response(303)
            self.send_header("Location", with_query(campaigns.PATH, {"campaign": campaign}))
            self.end_headers()
            return
        if parsed.path == "/api/quests":
            try:
                form = self.read_update_fields()
                quest_id = quests.create(self.db, form)
                if form.get("snapshot", "1") == "1":
                    quests.snapshot_audience(self.db, quest_id, group_id=form.get("group_id") or None,
                                             active_only=form.get("active_only", "1") == "1")
                if form.get("activate") == "1":
                    quests.activate(self.db, quest_id)
                return self.send_json({"id": quest_id}, 201)
            except (OSError, ValueError) as exc:
                return self.send_json({"error": str(exc)}, 400)
        if parsed.path == "/quests":
            try:
                form = {key: values[0] for key, values in parse_qs(self.read_request_text(), keep_blank_values=True).items()}
                quest_id = quests.create(self.db, form)
                quests.snapshot_audience(self.db, quest_id, group_id=form.get("group_id") or None,
                                         active_only=form.get("active_only", "1") == "1")
                quests.activate(self.db, quest_id)
                self.send_response(303)
                self.send_header("Location", "/quests")
                self.end_headers()
            except (OSError, ValueError) as exc:
                return self.send_body(quest_page(quests.list_quests(self.db), str(exc), self.db.rows("SELECT source_group_id,name FROM user_groups ORDER BY name")), 400)
            return
        if parsed.path == "/api/quests/activate":
            try:
                form = self.read_update_fields()
                quest_id = sqlite_id(str(form.get("quest", "")), "Choose a quest.")
                quests.activate(self.db, quest_id)
                return self.send_json({"activated": True})
            except (OSError, ValueError) as exc:
                return self.send_json({"error": str(exc)}, 400)
        if parsed.path == bulk_sms.NOTICE_GENDER_PATH:
            try:
                form = parse_qs(self.read_request_text())
                notice_id = sqlite_id(form.get("notice", [""])[0], "Choose a pending notice.")
                saved = bulk_sms.update_notice_gender(self.db, notice_id, form.get("gender", [""])[0])
            except (OSError, ValueError) as exc:
                if "application/json" in self.headers.get("Accept", ""):
                    return self.send_json({"error": str(exc)}, 400)
                return self.send_body(bulk_sms.bulk_sms_page(bulk_sms.campaign_templates(self.db),
                    {"campaign": bulk_sms.NOTICE}, str(exc), notices=bulk_sms.notice_rows(self.db)), 400)
            if "application/json" in self.headers.get("Accept", ""):
                return self.send_json(saved)
            self.send_response(303)
            self.send_header("Location", with_query(bulk_sms.PATH, {"campaign": bulk_sms.NOTICE}))
            self.end_headers()
            return
        if parsed.path == bulk_sms.NOTICE_SENT_PATH:
            try:
                form = parse_qs(self.read_request_text())
                ids = [sqlite_id(v, "Invalid notice.") for v in form.get("notice_id", [])]
                bulk_sms.record_notices(self.db, ids)
            except (OSError, ValueError) as exc:
                return self.send_body(bulk_sms.bulk_sms_page(bulk_sms.campaign_templates(self.db),
                    {"campaign": bulk_sms.NOTICE}, str(exc), notices=bulk_sms.notice_rows(self.db)), 400)
            self.send_response(303)
            self.send_header("Location", with_query(bulk_sms.PATH, {"campaign": bulk_sms.NOTICE}))
            self.end_headers()
            return
        if parsed.path == bulk_sms.TEMPLATE_PATH:
            try:
                form = parse_qs(self.read_request_text())
                campaign = form.get("campaign", [""])[0]
                bulk_sms.save_template(self.db, campaign, form.get("message", [""])[0])
            except (ValueError, OSError) as exc:
                return self.send_json({"error": str(exc)}, 400)
            if "application/json" in self.headers.get("Accept", ""):
                return self.send_json({"saved": True})
            self.send_response(303)
            self.send_header("Location", with_query(bulk_sms.PATH, {"campaign": campaign}))
            self.end_headers()
            return
        if parsed.path == bulk_sms.PATH:
            return self.export_bulk_sms()
        if parsed.path == "/api/shift-opening":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= MAX_WORKBOOK_SIZE:
                    return self.send_json({"error": "Choose a nonempty .xlsx or .xlsm workbook up to 32 MB."}, 413)
                self.connection.settimeout(30)
                raw = self.rfile.read(length)
                if len(raw) != length:
                    raise ValueError("The plan upload is incomplete.")
                deposit = parse_qs(parsed.query, keep_blank_values=True).get("deposit", [DEFAULT_PREPAYMENT_TOMANS])[0]
                opening = prepare_opening(raw, deposit)
                payload = opening.archive()
                batch = shift_activation.save_batch(self.db, opening.rows, workbooks=opening.workbooks, plans=opening.plans)
            except (OSError, ValueError) as exc:
                return self.send_json({"error": str(exc)}, 400)
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", 'attachment; filename="shift-opening.zip"')
            self.send_header("X-Opening-Batch", str(batch))
            self.send_header("X-Opening-Count", str(sum(map(len, opening.rows.values()))))
            self.send_header("X-Plan-Count", str(len(opening.plans)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if parsed.path in {"/api/shift-opening/activate", "/api/shift-opening/delete"}:
            try:
                form = parse_qs(self.read_request_text())
                batch = sqlite_id(form.get("batch", [""])[0], "Choose a template batch.")
                period = form.get("period", ["all"])[0]
                if parsed.path.endswith("/delete"):
                    shift_activation.delete_batch(self.db, batch, period)
                    result = {"deleted": True}
                else:
                    shift_activation.activate(self.db, batch, period, CdpClient())
                    result = {"rows": shift_activation.targets(self.db, batch, period)}
                status = 200
            except ValueError as exc:
                result, status = {"error": str(exc)}, 400
            except SourceError as exc:
                status = {"ACTIVATION_BUSY": 409, "RATE_LIMITED": 429}.get(exc.code, 502)
                result = {"error": str(exc), "code": exc.code}
            try:
                return self.send_json(result, status)
            except ConnectionError:
                # The browser can reload while the activation finishes.
                return
        if parsed.path == "/plans":
            try:
                form = parse_qs(self.read_request_text())
                fields = {key: values[0] for key, values in form.items()}
                payload = plan_entry(
                    tuple(fields.get(key) for key in PLAN_DIMENSIONS),
                    fields.get(PLAN_VALUES[0]), fields.get(PLAN_VALUES[1], fields.get("plan_value")),
                )
            except (OSError, ValueError) as exc:
                return self.send_body(str(exc), 400, "text/plain; charset=utf-8")
            self.db.upsert_plan(payload)
            self.db.audit("save_plan", self.client_address[0], self.path, payload)
            self.send_response(303); self.send_header("Location", "/plans"); self.end_headers(); return

        query = {key: values[0] for key, values in parse_qs(parsed.query).items()}
        if parsed.path == WARNING_PATH:
            return self.post_warning_report()
        if parsed.path == "/api/sync/cancel":
            raw_id = query.get("id", "")
            try:
                run_id = sqlite_id(raw_id, "Invalid update ID.") if raw_id else None
                canceled = PanelSync(self.db).cancel(run_id)
            except ValueError as exc:
                return self.send_json({"error": str(exc)}, 400)
            if canceled is None:
                return self.send_json({"error": "No update is currently running."}, 409)
            return self.send_json({"ok": True, "run_id": canceled, "message": "Stopping update."})
        if parsed.path == "/api/import-shift-range":
            return self.start_range_update(query)
        if parsed.path == "/api/group-management/preview":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= MAX_UPLOAD:
                    return self.send_json({"error": "Choose a nonempty workbook up to 32 MB."}, 413)
                raw = self.rfile.read(length)
                group_value = query.get("group", "")
                result = preview_upload(raw, query.get("filename", "upload.xlsx"), GROUP_NAMES_BY_ID.get(group_value, group_value))
                return self.send_json(result)
            except (OSError, ValueError) as exc:
                return self.send_json({"error": str(exc)}, 400)
        if parsed.path == "/api/group-management/final":
            try:
                fields = self.read_update_fields()
                raw_tokens = fields.get("tokens", fields.get("token", []))
                if isinstance(raw_tokens, str):
                    raw_tokens = [raw_tokens]
                self.db.audit("group_management_started", self.client_address[0], self.path, {"token_count": len(raw_tokens)})
                result = execute_group_management_batch([str(token) for token in raw_tokens], CdpClient())
                self.db.audit("group_management_finalized", self.client_address[0], self.path, {
                    "groups": result.get("groups", []),
                    "cleared": result.get("cleared", 0),
                    "assigned": result.get("assigned", 0),
                    "fallback_added": result.get("fallback_added", 0),
                    "import_missing_count": len(result.get("import_missing", [])),
                    "unresolved_count": len(result.get("missing", [])),
                })
                return self.send_json(result)
            except (OSError, ValueError, SourceError) as exc:
                self.db.audit("group_management_failed", self.client_address[0], self.path, {"error": str(exc)})
                return self.send_json({
                    "error": str(exc),
                    "code": getattr(exc, "code", "GROUP_UPDATE_FAILED"),
                    "retry_after": getattr(exc, "retry_after", None),
                }, 429 if getattr(exc, "code", "") == "RATE_LIMITED" else 502)
        if parsed.path == "/api/sync/open-shiftino":
            try:
                CdpClient().open_admin_tab(activate=True)
            except SourceError as exc:
                return self.send_json({"message": str(exc)}, 503)
            return self.send_json({"message": "Shiftino is open in Chrome. Sign in if prompted."})
        if parsed.path == "/api/sync":
            try:
                payload = self.read_update_fields()
            except (OSError, ValueError) as exc:
                return self.send_json({"error": str(exc)}, 400)
            return self.start_source_update(payload.get("source", "all"), payload)
        return self.send_json({"error": "not_found"}, 404)

    def read_request_text(self, length: int | None = None) -> str:
        if length is None:
            length = int(self.headers.get("Content-Length", "0"))
        if not 0 <= length <= MAX_FORM_SIZE:
            raise ValueError("Invalid form size.")
        self.connection.settimeout(30)
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise ValueError("The form data is incomplete.")
        return raw.decode("utf-8")

    def read_update_fields(self, length: int | None = None) -> dict:
        raw = self.read_request_text(length)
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
                if workbook is None:
                    sources.append(ATTENDANCE_WORKBOOK)
            if fields.get("groups") in (True, "true", "1"):
                sources.append("user_groups")
            if fields.get("directory") in (True, "true", "1"):
                sources.append("user_directory")
            return self.start_update(date_from, date_to, tuple(sources), workbook)
        except (OSError, ValueError) as exc:
            return self.send_json({"error": str(exc)}, 400)

    def start_source_update(self, source: object, fields: dict) -> None:
        if not isinstance(source, str) or (source not in ("all", ATTENDANCE_WORKBOOK) and source not in SOURCES):
            return self.send_json({"error": "Unsupported source."}, 400)
        start, end = default_range()
        try:
            date_from, date_to = validate_range(fields.get("date_from", start), fields.get("date_to", end))
        except ValueError as exc:
            return self.send_json({"error": str(exc)}, 400)
        return self.start_update(date_from, date_to, LIVE_SOURCES if source == "all" else (source,))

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
        if path == first_booking.PATH:
            return self.first_booking_request(query)
        if path == campaigns.PATH:
            return self.serve_campaigns(query)
        if path == "/quests":
            selected = None
            member_rows = sms_rows = None
            if query.get("quest"):
                try:
                    selected_id = sqlite_id(query["quest"][0], "Choose a quest.")
                    selected = next((row for row in quests.list_quests(self.db) if row["id"] == selected_id), None)
                    if selected:
                        member_rows = quests.members(self.db, selected_id)
                        sms_rows = quests.sms_rows(self.db, selected_id)
                except ValueError:
                    selected = None
            return self.send_body(quest_page(quests.list_quests(self.db), groups=self.db.rows("SELECT source_group_id,name FROM user_groups ORDER BY name"), selected=selected, member_rows=member_rows, sms_rows=sms_rows))
        if path == "/api/quests":
            return self.send_json({"quests": quests.list_quests(self.db)})
        if path == "/api/quests/audience-preview":
            definition = {key: values[0] for key, values in query.items()}
            return self.send_json({"count": len(quests.audience_preview(self.db, definition))})
        if path == "/api/quest-members":
            try:
                quest_id = sqlite_id(query.get("quest", [""])[0], "Choose a quest.")
            except ValueError as exc:
                return self.send_json({"error": str(exc)}, 400)
            return self.send_json({"members": quests.members(self.db, quest_id)})
        if path == "/api/quests/export-sms":
            try:
                quest_id = sqlite_id(query.get("quest", [""])[0], "Choose a quest.")
                rows = quests.sms_rows(self.db, quest_id)
                workbook = Workbook()
                sheet = workbook.active
                sheet.title = "SMS"
                export_rows = [{"mobile": row["mobile"], "name": row["name"], "message": row["message"], "stage": row["stage"]} for row in rows]
                write_sheet(sheet, {"mobile":"mobile", "name":"Name", "message":"message", "stage":"stage"},
                            with_test_recipient(export_rows, {**SMS_TEST_CONTACT, "message": "Quest test SMS", "stage": "test"}))
                return self.send_workbook(workbook, f"quest-sms-{quest_id}", {"quest": quest_id, "rows": len(export_rows), "test_sms": True})
            except ValueError as exc:
                return self.send_json({"error": str(exc)}, 400)
        if path == campaigns.EXPORT:
            return self.export_campaign(query)
        if path == "/shift-opening":
            return self.send_body(shift_opening())
        if path == "/api/shift-opening/batches":
            return self.send_json({"batches": shift_activation.batches(self.db)})
        if path == "/api/shift-opening/workbook":
            try:
                batch = sqlite_id(query.get("batch", [""])[0], "Choose a saved batch.")
                period = query.get("period", [""])[0]
                if period not in PERIOD_NAMES:
                    raise ValueError("Choose a Morning or Night batch.")
            except ValueError as exc:
                return self.send_json({"error": str(exc)}, 400)
            workbook = self.db.scalar("SELECT workbook FROM opening_workbooks WHERE batch_id=? AND period=?", (batch, period))
            if workbook is None:
                return self.send_json({"error": "No saved workbook for this batch."}, 404)
            self.send_response(200)
            self.send_header("Content-Type", WORKBOOK_CONTENT_TYPE)
            self.send_header("Content-Disposition", f'attachment; filename="shift-opening-{batch}-{PERIOD_NAMES[period]}.xlsx"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(workbook)))
            self.end_headers()
            self.wfile.write(workbook)
            return
        if path in {"/api/shift-opening/status", "/api/shift-opening/progress"}:
            try:
                batch = sqlite_id(query.get("batch", [""])[0], "Choose a template batch.")
                period = query.get("period", ["all"])[0]
                job = shift_activation.activation_progress(batch, period)
                if path.endswith("/progress"):
                    return self.send_json({"progress": job})
                return self.send_json({"rows": shift_activation.targets(self.db, batch, period), "progress": job})
            except ValueError as exc:
                return self.send_json({"error": str(exc)}, 400)
        if path == bulk_sms.PATH:
            return self.send_body(bulk_sms.bulk_sms_page(bulk_sms.campaign_templates(self.db),
                                  {"campaign": query.get("campaign", [""])[0]}, notices=bulk_sms.notice_rows(self.db)))
        if path == LOGO_URL:
            logo = Path(__file__).with_name("assets") / "shiftino-logo.png"
            return self.send_body(logo.read_bytes(), content_type="image/png")
        if path == NAV_ICONS_URL:
            icons = Path(__file__).with_name("assets") / "navigation.svg"
            return self.send_body(icons.read_bytes(), content_type="image/svg+xml")
        if path == "/":
            self.db.audit("view_dashboard", self.client_address[0], self.path, {})
            return self.send_body(overview(dashboard(self.db, grain=query.get("grain", ["week"])[0], metric=query.get("metric", ["reserve_per_agent"])[0])))
        if path == REPORTS_PATH:
            return self.send_body(reports_page())
        if path == "/group-management":
            history = self.db.rows("SELECT action,details_json,created_at FROM audit_log WHERE action LIKE 'group_management_%' ORDER BY id DESC LIMIT 20")
            return self.send_body(group_management_page(history))
        if path in {HR_PATH, HR_EXPORT}:
            return self.serve_hr_report(query, export=path == HR_EXPORT)
        if path == WARNING_PATH:
            return self.serve_warning_report({key: values[0] for key, values in query.items()})
        if path in (WARNING_EXPORT, WARNING_TEMPLATE_EXPORT):
            try:
                batch_id = sqlite_id(query.get("batch", [""])[0], "Choose a warning batch.")
            except ValueError as exc:
                return self.send_json({"error": str(exc)}, 400)
            if path == WARNING_TEMPLATE_EXPORT:
                rows = self.db.rows("SELECT message_template FROM warning_batches WHERE id=?", (batch_id,))
                if not rows:
                    return self.send_json({"error": "This warning batch was not found."}, 404)
                payload = (rows[0]["message_template"] or LEGACY_SMS_MESSAGE).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Disposition", f"attachment; filename=attendance-warning-template-{batch_id}.txt")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                return self.wfile.write(payload)
            recipients = warning_recipients(self.db, batch_id)
            if not recipients:
                return self.send_json({"error": "This warning batch was not found."}, 404)
            rows = [row for row in recipients if row["status"] == "To send"]
            test_contact = warning_test_contact(self.db)
            return self.send_workbook(warning_workbook(rows, test_contact, batch=recipients[0]), f"attendance-warnings-{batch_id}",
                                      {"batch": batch_id, "rows": len(rows), "test_sms": test_contact is not None})
        if path == "/performance":
            date_from = query.get("date_from", [""])[0]
            date_to = query.get("date_to", [""])[0]
            rows = people_performance_rows(self.db, date_from, date_to)
            fields = {"date_from": date_from, "date_to": date_to}
            columns = {"name": "Person", "employee_code": "Employee code", "reserved_days": "Booked days",
                       "reserved_count": "Booked shifts",
                       "canceled_count": "Canceled", "attended_count": "Present", "absent_count": "Absent",
                       "absence_rate": "Absent rate of booked"}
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
                actions=link(with_query(WARNING_PATH, fields), "Attendance warnings"),
                note="A pending record counts as absent when its source was captured after shift end.",
            ))
        if path == ANALYTICS_PATH:
            today = datetime.now(TEHRAN).date()
            date_from = query.get("date_from", [(today - timedelta(days=29)).isoformat()])[0]
            date_to = query.get("date_to", [today.isoformat()])[0]
            dimension = query.get("dimension", ["day"])[0]
            try:
                date_from, date_to = validate_range(date_from, date_to)
            except ValueError:
                date_from, date_to = (today - timedelta(days=29)).isoformat(), today.isoformat()
            rows, summary = attendance_distribution(self.db, date_from, date_to, dimension)
            return self.send_body(analytics_page({"date_from": date_from, "date_to": date_to, "dimension": dimension}, rows, summary))
        if path == "/attendance-audit":
            date_from = query.get("date_from", [""])[0]; date_to = query.get("date_to", [""])[0]
            source, params = attendance_audit_source(date_from, date_to)
            summary = self.db.rows(f"""SELECT COUNT(*) total, SUM(outcome IS 'present') present,
                SUM(outcome IS 'absent') absent, SUM(kind IS 'canceled') canceled
                FROM (SELECT {ATTENDANCE_OUTCOME_SQL} outcome, {BOOKING_KIND_SQL} kind {source})""", params)[0]
            number = page_number(requested_page, summary["total"])
            rows = attendance_audit_rows(self.db, date_from, date_to, limit=PAGE_SIZE, offset=(number - 1) * PAGE_SIZE)
            fields = {"date_from": date_from, "date_to": date_to}
            columns = {"start_at": "Shift start", "name": "Person", "employee_code": "Employee code",
                       "task_name": "Task", "location": "Location", "shift_name": "Shift period",
                       "reservation_status": "Reservation", "attendance_raw": "Shiftino status", "attendance_status": "Counted as"}
            cards = (("Present", summary["present"] or 0, "good"), ("Absent", summary["absent"] or 0, "warn"),
                     ("Canceled reservations", summary["canceled"] or 0, ""))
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
                note="A pending record counts as absent when its source was captured after shift end. Absence rate is unavailable if absences exceed the source booking count.",
            ))
        if path == "/plans":
            entries = self.db.rows("SELECT * FROM plans ORDER BY work_date DESC,department,location_code,shift_code")
            return self.send_body(plans(entries, requested_page))
        if path == "/sync":
            defaults = default_range()
            try:
                dates = validate_range(query.get("date_from", [defaults[0]])[0],
                                       query.get("date_to", [defaults[1]])[0])
            except ValueError:
                dates = defaults
            return self.send_body(sync_page(*dates))
        if path in RECORD_VIEWS:
            title, source, sort = RECORD_VIEWS[path]
            fields = {}
            controls = ""
            if path == "/users":
                group = query.get("group", [""])[0]
                fields = {"group": group}
                total = self.db.scalar(f"SELECT COUNT(*) FROM users u {USER_GROUP_FILTER}", (group, group))
                groups = self.db.rows("SELECT source_group_id, name FROM user_groups ORDER BY name, source_group_id")
                controls = user_group_filter(groups, group)
            else:
                total = self.db.scalar(f"SELECT COUNT(*) FROM {source}")
            number = page_number(requested_page, total)
            if path == "/users":
                entries = user_records(self.db, group, limit=PAGE_SIZE, offset=(number - 1) * PAGE_SIZE)
            else:
                entries = self.db.rows(f"SELECT * FROM {source} ORDER BY {sort} LIMIT ? OFFSET ?",
                                       (PAGE_SIZE, (number - 1) * PAGE_SIZE))
            content = controls + render_table(
                title, entries, record_columns(self.db, path, entries),
                footer=paging(path, fields, number, total, "records"), show_heading=False,
            )
            download = link(with_query(f"/api/export{path}.xlsx", fields), "Download Excel")
            return self.send_body(layout(path, title, "", content, actions=download))
        if path == "/api/sync":
            fields = {key: values[0] for key, values in query.items()}
            return self.start_source_update(fields.get("source", "all"), fields)
        if path == "/api/sync/connection":
            try:
                CdpClient().admin_tab()
            except SourceError as exc:
                return self.send_json({"ready": False, "message": str(exc)})
            return self.send_json({"ready": True, "message": "Shiftino is open in Chrome for live updates."})
        if path == "/api/sync/status":
            raw_id = query.get("id", [""])[0]
            try:
                run_id = sqlite_id(raw_id, "Invalid update ID.") if raw_id else None
            except ValueError as exc:
                return self.send_json({"error": str(exc)}, 400)
            run = PanelSync(self.db).status(run_id)
            result = {"run": run}
            if run and run["finished_at"]:
                result["last_data_update"] = last_data_update(self.db)
            return self.send_json(result, 404 if run_id and run is None else 200)
        if path == "/api/health":
            state = dashboard(self.db)
            return self.send_json({"ok": True, "metrics": state["metrics"], "latest_runs": state["runs"][:4]})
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
            record_path = "/" + name
            if record_path in RECORD_VIEWS:
                return self.export_records(record_path, query)
            if name == "plans":
                rows = self.db.rows("SELECT * FROM plans ORDER BY work_date DESC,department,location_code,shift_code")
            elif name == "performance":
                date_from = query.get("date_from", [""])[0]
                date_to = query.get("date_to", [""])[0]
                rows = people_performance_rows(self.db, date_from, date_to)
            elif name == "daily-summary":
                rows = [{
                    "work_date": row["work_date"], "task_name": row["task_name"], "location": row["location"],
                    "shift_name": row["shift_name"], "reserved": row["booked_count"],
                    "attendance_count": row["present_count"], "open": row["open_capacity"],
                } for row in shift_performance_rows(self.db) if row["shift_count"]]
            elif name == "shift-performance":
                filters = {key: query[key][0] for key in ("date_from", "date_to", "task", "location") if key in query}
                rows = shift_performance_rows(self.db, **filters)
            else:
                return self.send_json({"error": "unsupported_export"}, 404)
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = name[:31]
            if name == "shift-performance":
                columns = SHIFT_PERFORMANCE_COLUMNS
                rates = SHIFT_PERFORMANCE_RATE_COLUMNS
            elif name == "plans":
                columns, rates = PLAN_COLUMNS, ()
            else:
                headers = list(rows[0].keys()) if rows else ["empty"]
                columns = dict(zip(headers, headers))
                rates = ("absence_rate",) if name == "performance" else ()
            write_sheet(sheet, columns, rows, rates)
            return self.send_workbook(workbook, name, {"table": name, "rows": len(rows)})
        return self.send_json({"error": "not_found"}, 404)

    def export_records(self, path: str, query: dict[str, list[str]]) -> None:
        title, source, sort = RECORD_VIEWS[path]
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = title
        if path == "/users":
            group = query.get("group", [""])[0]
            # Both sheets reflect the same snapshot of users and memberships.
            with self.db.transaction():
                rows = user_records(self.db, group)
                memberships = self.db.rows(f"""SELECT u.name, u.employee_code, u.source_user_id,
                    g.name AS group_name, m.source_group_id, m.is_current, m.assigned_at, m.removed_at, m.observed_at
                    FROM users u JOIN user_group_memberships m ON m.source_user_id=u.source_user_id
                    LEFT JOIN user_groups g ON g.source_group_id=m.source_group_id
                    {USER_GROUP_FILTER} ORDER BY u.name, u.id, m.is_current DESC, g.name, m.id""",
                    (group, group))
            write_sheet(workbook.create_sheet("Group memberships"), {
                "name": "Name", "employee_code": "Employee code", "source_user_id": "Source user ID",
                "group_name": "Group", "source_group_id": "Source group ID", "is_current": "Current",
                "assigned_at": "Assigned at", "removed_at": "Removed at", "observed_at": "Observed at",
            }, memberships)
            workbook["Group memberships"].auto_filter.ref = workbook["Group memberships"].dimensions
        else:
            rows = self.db.rows(f"SELECT * FROM {source} ORDER BY {sort}")
        write_sheet(sheet, record_columns(self.db, path, rows), rows)
        sheet.auto_filter.ref = sheet.dimensions
        return self.send_workbook(workbook, path[1:], {"table": source, "rows": len(rows), "query": query})


def run_panel(db: Database, server: ThreadingHTTPServer, *, should_sync=lambda: True) -> None:
    server.RequestHandlerClass.db = db
    recover_interrupted_runs(db)

    def daily_sync():
        while True:
            time.sleep(86400)
            if should_sync():
                try:
                    PanelSync(db).start(*default_range(), LIVE_SOURCES)
                except UpdateInProgress:
                    continue

    threading.Thread(target=daily_sync, daemon=True).start()
    print(f"Shiftino admin panel: http://{server.server_name}:{server.server_port}")
    server.serve_forever()


def serve(db: Database, host: str = "127.0.0.1", port: int = 8790) -> None:
    with ThreadingHTTPServer((host, port), Handler) as server:
        run_panel(db, server)
