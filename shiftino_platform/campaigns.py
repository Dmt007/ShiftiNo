from __future__ import annotations

import re
from datetime import date, datetime

from persiantools.jdatetime import JalaliDate

from .db import Database, now
from .keys import normalize_key_value, whole_toman_digits
from .report_dimensions import ATTENDANCE_RAW_SQL, BOOKING_KIND_SQL, REPORT_BOOKING_SQL, TEHRAN


PATH = "/campaigns"
BUDGET_PATH = PATH + "/budget"
EXPORT = "/api/export/campaign-reached.xlsx"
DEFAULT_REWARD_TOMANS = 3_000_000
LIFECYCLES = {"passed": "Passed", "current": "Current", "upcoming": "Up coming"}
PARTICIPANTS = {"all": "All people", "eligible": "Bonus eligible", "reached": "Enough reservations",
                "in-progress": "Reservations below target", "no-bookings": "No bookings"}
EXPORT_COLUMNS = {
    "name": "Name", "employee_code": "Employee code", "mobile": "Mobile", "source_user_id": "Shiftino user ID",
    "bookings": "Reserved shifts", "attended_shifts": "Attended shifts", "minimum_bookings": "Target",
    "bonus_status": "Bonus status", "reward_tomans": "Bonus (tomans)",
}


def _calendar_date(value: str) -> date:
    parts = re.fullmatch(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})", value.strip())
    if not parts:
        raise ValueError("Choose valid start and end dates.")
    year, month, day = map(int, parts.groups())
    try:
        if 1300 <= year < 1500:
            return JalaliDate(year, month, day).to_gregorian()
        if 1900 <= year <= 9998:
            return date(year, month, day)
    except ValueError:
        pass
    raise ValueError("Enter valid start and end dates.")


def create(db: Database, fields: dict[str, str]) -> int:
    name = fields.get("name", "").strip()
    if not name or len(name) > 120:
        raise ValueError("Enter a campaign name up to 120 characters.")
    start = _calendar_date(fields.get("date_from", ""))
    end = _calendar_date(fields.get("date_to", ""))
    if start > end:
        raise ValueError("The end date must be on or after the start date.")
    count = normalize_key_value(fields.get("minimum_bookings"))
    if not re.fullmatch(r"[0-9]{1,9}", count) or int(count) < 1:
        raise ValueError("Enter a positive whole number of attended shifts.")
    digits = whole_toman_digits(fields.get("reward_tomans", DEFAULT_REWARD_TOMANS))
    if not digits or len(digits) > 15 or int(digits) < 1:
        raise ValueError("Enter a positive bonus in whole tomans, up to 15 digits.")
    budget = _budget_amount(fields.get("budget_tomans", ""))
    with db.transaction() as conn:
        return conn.execute("""INSERT INTO reservation_campaigns
            (name,date_from,date_to,minimum_bookings,reward_tomans,budget_tomans,created_at) VALUES (?,?,?,?,?,?,?)""",
            (name, start.isoformat(), end.isoformat(), int(count), int(digits), budget, now())).lastrowid


def _budget_amount(value: str) -> int | None:
    if not value.strip():
        return None
    digits = whole_toman_digits(value)
    if not digits or len(digits) > 15 or int(digits) < 1:
        raise ValueError("Enter a positive budget in whole tomans, up to 15 digits, or leave it blank.")
    return int(digits)


def update_budget(db: Database, campaign_id: int, value: str) -> int | None:
    budget = _budget_amount(value)
    with db.transaction() as conn:
        result = conn.execute("UPDATE reservation_campaigns SET budget_tomans=? WHERE id=?", (budget, campaign_id))
        if not result.rowcount:
            raise LookupError("Campaign not found.")
    return budget


def index(db: Database, today: date | None = None) -> list[dict]:
    as_of = (today or datetime.now(TEHRAN).date()).isoformat()
    rows = db.rows("SELECT * FROM reservation_campaigns ORDER BY date_from DESC,id DESC")
    for row in rows:
        if row["date_to"] < as_of:
            row["lifecycle"] = "passed"
        elif row["date_from"] > as_of:
            row["lifecycle"] = "upcoming"
        else:
            row["lifecycle"] = "current"
    return rows


_ROSTER_SQL = """WITH identified AS (
        SELECT id,source_user_id,name,employee_code,mobile,last_seen_at,is_active,
            NULLIF(trim(employee_code),'') code, report_mobile_for_sms(mobile) phone FROM users
    ), roster AS (
        SELECT *, CASE WHEN code IS NOT NULL AND phone IS NOT NULL THEN
            FIRST_VALUE(source_user_id) OVER (PARTITION BY code,phone
                ORDER BY (name IS NOT NULL AND name<>'') DESC,last_seen_at DESC,id DESC)
            ELSE source_user_id END person_id
        FROM identified
    )"""
_BOOKING_JOIN_SQL = """JOIN shift_reservations r ON r.source_shift_id=s.source_shift_id
    JOIN roster p ON p.source_user_id=r.source_user_id"""
_VALID_BOOKING_SQL = f"""s.canceled_at IS NULL AND NULLIF(trim(r.canceled_at),'') IS NULL
    AND {BOOKING_KIND_SQL}='booked' AND {REPORT_BOOKING_SQL}"""
_ATTENDANCE_JOIN_SQL = """JOIN attendance_events a ON a.source_shift_id=s.source_shift_id
    JOIN roster p ON p.source_user_id=a.source_user_id"""
_VALID_ATTENDANCE_SQL = f"""s.canceled_at IS NULL
    AND report_attendance_outcome(a.status,{ATTENDANCE_RAW_SQL},NULL,NULL,NULL)='present'"""
# An Excel copy counts as the live shift when its identity resolves uniquely.
_ATTENDANCE_SHIFT_SQL = """CASE WHEN s.source_shift_id LIKE 'excel-shift:%' THEN COALESCE(
    (SELECT CASE WHEN COUNT(*)=1 THEN MIN(real.source_shift_id) END FROM shifts real
     WHERE real.shift_key=s.shift_key AND real.canceled_at IS NULL AND real.source_shift_id NOT LIKE 'excel-shift:%'),
    (SELECT CASE WHEN COUNT(*)=1 THEN MIN(real.source_shift_id) END FROM shifts real
     WHERE real.shift_core_key=s.shift_core_key AND real.canceled_at IS NULL AND real.source_shift_id NOT LIKE 'excel-shift:%'),
    s.source_shift_id) ELSE s.source_shift_id END"""


def summaries(db: Database, campaign_ids: list[int]) -> dict[int, dict]:
    if not campaign_ids:
        return {}
    placeholders = ",".join("?" for _ in campaign_ids)
    rows = db.rows(f"""{_ROSTER_SQL}, selected AS (
        SELECT id,date_from,date_to,minimum_bookings FROM reservation_campaigns WHERE id IN ({placeholders})
    ), booked AS (
        SELECT c.id,p.person_id,COUNT(DISTINCT r.source_shift_id) bookings
        FROM selected c JOIN shifts s ON s.start_at>=c.date_from AND s.start_at<date(c.date_to,'+1 day')
        {_BOOKING_JOIN_SQL} WHERE {_VALID_BOOKING_SQL}
        GROUP BY c.id,p.person_id
    ), active_roster AS (
        SELECT DISTINCT person_id FROM roster WHERE is_active=1
    ), attended_shifts AS (
        SELECT c.id,p.person_id,c.minimum_bookings,COUNT(DISTINCT {_ATTENDANCE_SHIFT_SQL}) shifts
        FROM selected c JOIN shifts s ON s.start_at>=c.date_from AND s.start_at<date(c.date_to,'+1 day')
        {_ATTENDANCE_JOIN_SQL} WHERE {_VALID_ATTENDANCE_SQL}
        GROUP BY c.id,p.person_id
    ), attendance AS (
        SELECT a.id,COUNT(active.person_id) attended_people,COUNT(*) all_attendees,
            SUM(a.shifts>=a.minimum_bookings) reached_attendance
        FROM attended_shifts a LEFT JOIN active_roster active ON active.person_id=a.person_id
        GROUP BY a.id
    ), bookings AS (
        SELECT c.id, COALESCE(SUM(b.bookings >= c.minimum_bookings),0) reached,
            COALESCE(SUM(b.bookings < c.minimum_bookings),0) in_progress,COUNT(active.person_id) booked_active_people
        FROM selected c LEFT JOIN booked b ON b.id=c.id
        LEFT JOIN active_roster active ON active.person_id=b.person_id GROUP BY c.id
    )
    SELECT b.*,COALESCE(a.attended_people,0) attended_people,(SELECT COUNT(*) FROM active_roster) active_people,
        COALESCE(a.all_attendees,0) all_attendees,COALESCE(a.reached_attendance,0) reached_attendance
    FROM bookings b LEFT JOIN attendance a ON a.id=b.id""", campaign_ids)
    return {row["id"]: row for row in rows}


def metric_groups(campaign: dict, counts: dict) -> tuple[dict, dict]:
    budget = campaign["budget_tomans"]
    active = counts["active_people"]

    def metrics(reached: int, people: int, active_participants: int) -> dict:
        bonus = reached * campaign["reward_tomans"]
        return {
            "reached": reached, "people": people, "active_participants": active_participants,
            "engagement_rate": active_participants / active if active else None,
            "reach_rate": reached / people if people else None,
            "bonus": bonus, "budget_usage": bonus / budget if budget else None,
        }

    actual = metrics(counts["reached_attendance"], counts["all_attendees"], counts["attended_people"])
    potential = actual if campaign["lifecycle"] == "passed" else metrics(
        counts["reached"], counts["reached"] + counts["in_progress"], counts["booked_active_people"])
    return potential, actual


def participants(db: Database, campaign: dict) -> list[dict]:
    dates = (campaign["date_from"], campaign["date_to"])
    rows = db.rows(f"""{_ROSTER_SQL}, booked AS (
        SELECT p.person_id, COUNT(DISTINCT r.source_shift_id) bookings
        FROM shifts s {_BOOKING_JOIN_SQL}
        WHERE s.start_at>=? AND s.start_at<date(?, '+1 day') AND {_VALID_BOOKING_SQL}
        GROUP BY p.person_id
    ), attended AS (
        SELECT p.person_id, COUNT(DISTINCT {_ATTENDANCE_SHIFT_SQL}) shifts
        FROM shifts s {_ATTENDANCE_JOIN_SQL}
        WHERE s.start_at>=? AND s.start_at<date(?, '+1 day') AND {_VALID_ATTENDANCE_SQL}
        GROUP BY p.person_id
    )
    SELECT p.source_user_id,p.name,p.employee_code,COALESCE(p.phone,p.mobile) mobile,
        COALESCE(b.bookings,0) bookings,COALESCE(a.shifts,0) attended_shifts
    FROM roster p LEFT JOIN booked b ON b.person_id=p.person_id
    LEFT JOIN attended a ON a.person_id=p.person_id
    WHERE p.person_id=p.source_user_id
    ORDER BY bookings DESC,attended_shifts DESC,COALESCE(p.name,''),p.source_user_id""", (*dates, *dates))
    goal = campaign["minimum_bookings"]
    for row in rows:
        count = row["bookings"]
        row["progress_status"] = "reached" if count >= goal else ("in-progress" if count else "no-bookings")
        row["status"] = PARTICIPANTS[row["progress_status"]]
        row["minimum_bookings"] = goal
        eligible = row["attended_shifts"] >= goal
        row["bonus_eligible"] = eligible
        row["bonus_status"] = "Eligible" if eligible else "Below attendance target"
        row["reward_tomans"] = campaign["reward_tomans"] if eligible else 0
    return rows
