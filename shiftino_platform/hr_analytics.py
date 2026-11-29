from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .db import Database
from .locations import report_location
from .plans import plan_key, plan_targets
from .report_dimensions import ATTENDANCE_JOIN_SQL, ATTENDANCE_OBSERVED_SQL, ATTENDANCE_RAW_SQL, REPORT_BOOKING_SQL, SHIFT_LOCATION_SQL, SHIFT_PERIOD_SQL, attendance_outcome, booking_kind


HR_PATH = "/hr-analytics"
HR_EXPORT = "/api/export/hr-analytics.xlsx"
HR_VIEWS = {"staffing": "Staffing gaps", "attendance": "Attendance patterns", "cancellations": "Booking cancellations"}

PERIOD_LABEL = {"AM": "Day", "PM": "Night"}


@dataclass
class ReportTable:
    title: str
    columns: dict[str, str]
    rows: list[dict]
    rates: tuple[str, ...] = ()
    empty: str = "No records match the selected filters."


@dataclass
class HrReport:
    description: str
    cards: tuple[tuple[str, object, str], ...]
    notes: tuple[str, ...]
    tables: tuple[ReportTable, ...]


def report_dates(view: str, today: date) -> tuple[str, str]:
    if view == "staffing":
        return today.isoformat(), (today + timedelta(days=13)).isoformat()
    return (today - timedelta(days=27)).isoformat(), today.isoformat()


def _percent(numerator: int, denominator: int) -> float | None:
    return round(100 * numerator / denominator, 1) if denominator else None


def _percent_label(value: float | None) -> str | None:
    return f"{value:.1f}%" if value is not None else None


def _local_time(value: str | None, zone: ZoneInfo) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return stamp.astimezone(zone) if stamp.tzinfo else stamp.replace(tzinfo=zone)


def _week_start(work_date: str) -> str:
    day = date.fromisoformat(work_date)
    return (day - timedelta(days=(day.weekday() + 2) % 7)).isoformat()


def _matches_fields(key: tuple[str, str, str, str], fields: dict[str, str]) -> bool:
    day, task, site, _ = key
    return (
        fields["date_from"] <= day <= fields["date_to"]
        and (not fields["task"] or task == fields["task"])
        and (not fields["location"] or site == fields["location"])
    )


def _staffing(db: Database, fields: dict[str, str]) -> HrReport:
    shifts = db.rows(f"""SELECT substr(s.start_at,1,10) work_date,s.task_name,{SHIFT_LOCATION_SQL} location,
        {SHIFT_PERIOD_SQL} shift_name,COUNT(*) shift_count,SUM(s.booked_count) booked,
        SUM(CASE WHEN is_active=1 THEN s.total_capacity ELSE 0 END) opened_capacity,
        SUM(CASE WHEN is_active=1 THEN MAX(0,s.total_capacity-s.booked_count) ELSE 0 END) open_capacity
        FROM shifts s WHERE s.canceled_at IS NULL AND s.start_at>=? AND s.start_at<date(?, '+1 day')
        GROUP BY work_date,s.task_name,location,shift_name""", (fields["date_from"], fields["date_to"]))
    actual = defaultdict(Counter)
    for row in shifts:
        key = plan_key(row["work_date"], row["task_name"], row["location"], row["shift_name"])
        if _matches_fields(key, fields):
            actual[key].update(booked=row["booked"], opened_capacity=row["opened_capacity"],
                               open_capacity=row["open_capacity"], shifts=row["shift_count"])

    targets = {key: size for key, size in plan_targets(db, "capacity").items() if _matches_fields(key, fields)}
    rows = []
    for key, target in targets.items():
        day, task, site, period = key
        posted = actual.get(key, Counter())
        booked, opened_capacity = posted["booked"], posted["opened_capacity"]
        gap = max(target - opened_capacity, 0)
        if not gap:
            status = "Capacity opened"
        elif not posted["shifts"]:
            status = "No shift listed"
        else:
            status = "Open more capacity"
        rows.append({
            "work_date": day, "task": task, "location": site, "shift_name": PERIOD_LABEL.get(period, period),
            "plan": target, "opened_capacity": opened_capacity, "coverage": _percent(opened_capacity, target),
            "booked": booked, "open_capacity": posted["open_capacity"], "gap": gap, "status": status,
        })
    rows.sort(key=lambda row: (-row["gap"], row["work_date"], row["task"], row["location"], row["shift_name"]))
    planned = sum(row["plan"] for row in rows)
    shortfall = sum(row["gap"] for row in rows)
    return HrReport(
        "Compare opened shift capacity with the daily capacity plan.",
        (
            ("Planned capacity", planned, ""),
            ("Capacity plan coverage", _percent_label(_percent(planned - shortfall, planned)), "good"),
            ("Capacity still to open", shortfall, "warn"),
            ("Shift groups without a capacity plan", len(actual.keys() - targets.keys()), ""),
        ),
        (
            "Shortfalls are calculated per shift group.",
            "Opened capacity is the total capacity of active shifts. Open slots are the slots still available to book.",
        ),
        (ReportTable(
            "Capacity by shift group",
            {"work_date": "Date", "task": "Task", "location": "Location", "shift_name": "Shift period",
             "plan": "Capacity plan", "opened_capacity": "Opened capacity", "coverage": "Opened capacity vs plan",
             "gap": "Capacity gap", "booked": "Booked", "open_capacity": "Open slots", "status": "Staffing action"},
            rows, ("coverage",), "No capacity plans match this range.",
        ),),
    )


def _booking_facts(db: Database, fields: dict[str, str], now: datetime, *, started_only: bool = False):
    rows = db.rows(f"""SELECT s.start_at,s.end_at,substr(s.start_at,1,10) work_date,s.task_name,{SHIFT_LOCATION_SQL} location,
        {SHIFT_PERIOD_SQL} shift_name,r.status reservation_status,a.status attendance_status,{ATTENDANCE_RAW_SQL} attendance_raw,
        {ATTENDANCE_OBSERVED_SQL} attendance_observed_at,
        COALESCE(json_extract(r.source_payload,'$.canceled_at'),json_extract(r.source_payload,'$.cancelled_at')) source_canceled_at
        FROM shifts s JOIN shift_reservations r ON r.source_shift_id=s.source_shift_id
        {ATTENDANCE_JOIN_SQL}
        WHERE s.canceled_at IS NULL AND s.start_at>=? AND s.start_at<date(?, '+1 day') AND {REPORT_BOOKING_SQL}""",
        (fields["date_from"], fields["date_to"]))
    for row in rows:
        key = plan_key(row["work_date"], row["task_name"], row["location"], row["shift_name"])
        if not _matches_fields(key, fields):
            continue
        start = _local_time(row["start_at"], now.tzinfo)
        if not started_only or (start is not None and start <= now):
            row["task_name"] = key[1]
            yield row, start


def _attendance_counts(counts: Counter) -> dict:
    return {
        "booked": counts["booked"], "present": counts["present"], "absent": counts["absent"],
        "absence_rate": _percent(counts["absent"], counts["booked"]),
    }


def _attendance(db: Database, fields: dict[str, str], now: datetime) -> HrReport:
    total = Counter()
    segments = defaultdict(Counter)
    weeks = defaultdict(Counter)
    for row, _ in _booking_facts(db, fields, now, started_only=True):
        if booking_kind(row["reservation_status"]) != "booked":
            continue
        outcome = attendance_outcome(row["attendance_status"], row["attendance_raw"], row["end_at"],
                                     now, row["attendance_observed_at"])
        for counts in (total, weeks[_week_start(row["work_date"])],
                       segments[(row["task_name"] or "—", row["location"], row["shift_name"])]):
            counts["booked"] += 1
            if outcome:
                counts[outcome] += 1
    measures = _attendance_counts(total)
    rates = ("absence_rate",)
    columns = {"booked": "Eligible bookings", "present": "Present", "absent": "Absent",
               "absence_rate": "Absent rate of booked"}
    by_week = [
        {"week": week, **_attendance_counts(counts)}
        for week, counts in sorted(weeks.items(), reverse=True)
    ]
    by_segment = [
        {"task": task, "location": site, "shift_name": period, **_attendance_counts(counts)}
        for (task, site, period), counts in segments.items()
    ]
    by_segment.sort(key=lambda row: (-row["absent"], -row["booked"], row["task"], row["location"], row["shift_name"]))
    return HrReport(
        "Track where absences affect staffing and check how much attendance is recorded.",
        (
            ("Eligible bookings", measures["booked"], ""),
            ("Present", measures["present"], "good"),
            ("Absent", measures["absent"], "warn"),
            ("Absent rate of booked", _percent_label(measures["absence_rate"]), "warn"),
        ),
        (
            "Absence rate uses eligible bookings for shifts that have started.",
            "A pending record counts as absent when its source was captured after shift end.",
            "Weeks start on Saturday. The selected range may include partial weeks.",
        ),
        (
            ReportTable("Absence by task, location and shift", {"task": "Task", "location": "Location", "shift_name": "Shift period", **columns}, by_segment, rates),
            ReportTable("Weekly attendance trend", {"week": "Week of", **columns}, by_week, rates),
        ),
    )


def _cancellation_counts(counts: Counter) -> dict:
    known = counts["early"] + counts["late"] + counts["after_start"]
    canceled = known + counts["unknown_time"]
    return {
        "bookings": counts["kept"] + canceled, "canceled": canceled,
        "cancellation_rate": _percent(canceled, counts["kept"] + canceled), "known_time": known,
        "early": counts["early"], "late": counts["late"], "after_start": counts["after_start"],
        "unknown_time": counts["unknown_time"], "late_share": _percent(counts["late"], known),
    }


def _cancellations(db: Database, fields: dict[str, str], now: datetime) -> HrReport:
    total = Counter()
    weeks = defaultdict(Counter)
    segments = defaultdict(Counter)
    for row, start in _booking_facts(db, fields, now):
        status = booking_kind(row["reservation_status"])
        if status == "booked":
            outcome = "kept"
        elif status == "canceled":
            canceled = _local_time(row["source_canceled_at"], now.tzinfo)
            if start is None or canceled is None or canceled > now:
                outcome = "unknown_time"
            else:
                hours_before = (start.timestamp() - canceled.timestamp()) / 3600
                outcome = "after_start" if hours_before <= 0 else "late" if hours_before < 24 else "early"
        else:
            continue
        total[outcome] += 1
        weeks[_week_start(row["work_date"])][outcome] += 1
        segments[(row["task_name"] or "—", row["location"], row["shift_name"])][outcome] += 1
    measures = _cancellation_counts(total)
    rates = ("cancellation_rate", "late_share")
    columns = {"bookings": "Recorded bookings", "canceled": "Canceled", "cancellation_rate": "Cancellation rate",
               "known_time": "Known time", "early": "24h+ before", "late": "Under 24h before", "after_start": "At or after start",
               "unknown_time": "Unknown time", "late_share": "Late share of known times"}
    by_segment = [
        {"task": task, "location": site, "shift_name": period, **_cancellation_counts(counts)}
        for (task, site, period), counts in segments.items()
    ]
    by_segment.sort(key=lambda row: (-row["canceled"], -row["bookings"], row["task"], row["location"], row["shift_name"]))
    by_week = [
        {"week": week, **_cancellation_counts(counts)}
        for week, counts in sorted(weeks.items(), reverse=True)
    ]
    return HrReport(
        "Find where booking cancellations are concentrated and how much notice is recorded.",
        (
            ("Recorded bookings", measures["bookings"], ""),
            ("Canceled", measures["canceled"], "warn"),
            ("Cancellation rate", _percent_label(measures["cancellation_rate"]), "warn"),
            ("Under 24h before", measures["late"], "warn"),
            ("Cancellation time coverage", _percent_label(_percent(measures["known_time"], measures["canceled"])), ""),
            ("Unknown time", measures["unknown_time"], ""),
        ),
        (
            "Cancellation rate is canceled divided by kept plus canceled records. Each person and shift contributes its latest stored record.",
            "Notice is based on cancellation timestamps supplied by Shiftino. Late share uses cancellations with a known time.",
            "Dates refer to shift starts. Weeks start on Saturday and may be partial.",
        ),
        (
            ReportTable("Cancellations by task, location and shift", {"task": "Task", "location": "Location", "shift_name": "Shift period", **columns}, by_segment, rates),
            ReportTable("Weekly cancellation trend", {"week": "Week of", **columns}, by_week, rates),
        ),
    )


def hr_report(db: Database, view: str, fields: dict[str, str], now: datetime | None = None) -> HrReport:
    now = now if now is not None else datetime.now(ZoneInfo("Asia/Tehran"))
    fields = {
        **fields,
        "task": plan_key("", fields["task"], None, "")[1],
        "location": report_location(fields["location"], None) if fields["location"] else "",
    }
    if view == "staffing":
        return _staffing(db, fields)
    if view == "attendance":
        return _attendance(db, fields, now)
    return _cancellations(db, fields, now)
