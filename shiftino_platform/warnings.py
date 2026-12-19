from __future__ import annotations

import re
import sqlite3
import threading
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from string import Formatter

from openpyxl import load_workbook

from .db import Database, now
from .keys import mobile_for_sms
from .people_performance import people_performance_rows
from .sms_recipients import SMS_TEST_CONTACT, with_test_recipient
from .sources import CdpClient
from .panel_sync import validate_range
from .report_dimensions import (
    ATTENDANCE_JOIN_SQL, BOOKING_KIND_SQL, REPORT_BOOKING_SQL, SHIFT_LOCATION_SQL, TEHRAN, attendance_outcome_sql,
)


WARNING_PATH = "/attendance-warnings"
WARNING_EXPORT = "/api/export/attendance-warnings.xlsx"
WARNING_TEMPLATE_EXPORT = "/api/export/attendance-warning-template.txt"
WARNING_WORKBOOK = Path(__file__).with_name("assets") / "shiftino-warning-sms-template.xlsx"
DEFAULT_MINIMUM_BOOKINGS = 3
DEFAULT_ABSENCE_PERCENT = 40
DEFAULT_RESERVATION_UNIT = "shifts"
WARNING_ADDITIONAL_ABSENCES = 1
DEFAULT_LOOKBACK_DAYS = 21
MAX_TEMPLATE_LENGTH = 4000
SMS_COLUMNS = {"mobile": "mobile", "name": "Name", "period": "Period",
               "absence_count": "CountOfAbsence", "additional_absences": "n"}
SMS_FIELDS = {column: key for key, column in SMS_COLUMNS.items() if key != "mobile"}
SMS_NAME_TITLES = {"male": "آقای", "female": "خانم"}
LEGACY_SMS_MESSAGE = """سلام {Name}،
طبق سوابق حضور و غیاب، در {Period} برای شما {CountOfAbsence} غیبت ثبت شده است. در صورت ثبت {n} غیبت دیگر، حساب کاربری شما تعلیق خواهد شد.

منابع انسانی اسنپ‌شاپ
لغو ۱۱"""
SMS_MESSAGE = """سلام {Name}
طبق سوابق حضور و غیاب، در {Period} هفتهٔ گذشته {CountOfAbsence} غیبت برای شما ثبت شده است. در صورت ثبت {n} غیبت دیگر، حساب کاربری شما تعلیق خواهد شد.

منابع انسانی اسنپ‌شاپ
لغو ۱۱"""
PERSIAN_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
ASCII_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


@dataclass(frozen=True)
class WarningSettings:
    date_from: str
    date_to: str
    reservation_unit: str
    minimum_bookings: int
    absence_threshold_bp: int
    additional_absences: int
    message_template: str
    period: str


def warning_message(fields: dict, date_from: str, date_to: str) -> tuple[str, str]:
    message = fields.get("message_template", SMS_MESSAGE).replace("\r\n", "\n").strip()
    if not message or len(message) > MAX_TEMPLATE_LENGTH:
        raise ValueError(f"Enter an SMS template between 1 and {MAX_TEMPLATE_LENGTH:,} characters.")
    try:
        parts = list(Formatter().parse(message))
    except ValueError:
        raise ValueError("Check the braces in the SMS template.") from None
    if any(field is not None and (field not in SMS_FIELDS or spec or conversion)
           for _, field, spec, conversion in parts):
        raise ValueError("Use only {Name}, {Period}, {CountOfAbsence} and {n} as placeholders.")

    period = fields.get("sms_period", "").strip()
    if len(period) > 100 or "\n" in period or "\r" in period:
        raise ValueError("Enter a single-line SMS period of up to 100 characters.")
    if not period:
        days = (date.fromisoformat(date_to) - date.fromisoformat(date_from)).days + 1
        period = str((days + 6) // 7).translate(PERSIAN_DIGITS)
    return message, period


def warning_sms_values(row: dict) -> dict:
    title = SMS_NAME_TITLES.get(row.get("gender"))
    if not title:
        return row
    name = re.sub(r"^(?:آقای?|خانم|خانوم)\s+", "", row["name"].strip())
    return {**row, "name": f"{title} {name}"}


def render_warning_message(template: str, row: dict) -> str:
    values = warning_sms_values(row)
    return template.format_map({column: values[key] for column, key in SMS_FIELDS.items()})


def warning_date_range() -> tuple[str, str]:
    today = datetime.now(TEHRAN).date()
    return (today - timedelta(days=DEFAULT_LOOKBACK_DAYS)).isoformat(), (today - timedelta(days=1)).isoformat()


def warning_settings(fields: dict) -> WarningSettings:
    default_from, default_to = warning_date_range()
    date_from, date_to = validate_range(fields.get("date_from", default_from), fields.get("date_to", default_to))
    unit = fields.get("reservation_unit", DEFAULT_RESERVATION_UNIT)
    if unit not in {"days", "shifts"}:
        raise ValueError("Choose booked days or booked shifts.")
    try:
        minimum = int(fields.get("minimum_bookings", DEFAULT_MINIMUM_BOOKINGS))
    except (ValueError, TypeError):
        raise ValueError("Enter a whole number for minimum bookings.") from None
    if not 1 <= minimum <= 999999:
        raise ValueError("Enter at least one booked day or shift, up to 999,999.")
    percent = str(fields.get("absence_percent", DEFAULT_ABSENCE_PERCENT)).strip().translate(ASCII_DIGITS)
    if not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,2})?", percent) or Decimal(percent) > 100:
        raise ValueError("Enter an absence rate from 0 to 100, with up to two decimal places.")
    message, period = warning_message(fields, date_from, date_to)
    return WarningSettings(date_from, date_to, unit, minimum, int(Decimal(percent) * 100),
                           WARNING_ADDITIONAL_ABSENCES, message, period)


def warning_candidates(people: list[dict], settings: WarningSettings) -> tuple[list[dict], int]:
    by_mobile = defaultdict(list)
    skipped_ids = set()
    booking_key = "reserved_days" if settings.reservation_unit == "days" else "reserved_count"
    for row in people:
        if (row[booking_key] < settings.minimum_bookings
                or 10000 * row["absent_count"] <= settings.absence_threshold_bp * row["reserved_count"]):
            continue
        mobile = mobile_for_sms(row["mobile"])
        if mobile and (row["name"] or "").strip():
            by_mobile[mobile].append(row)
        else:
            skipped_ids.add(row["source_user_id"])

    recipients = []
    for mobile, rows in by_mobile.items():
        codes = {row["employee_code"] for row in rows if row["employee_code"]}
        names = {row["name"].strip() for row in rows}
        if len(codes) > 1 or (not codes and len(names) > 1):
            skipped_ids.update(row["source_user_id"] for row in rows)
            continue
        person = max(rows, key=lambda row: (bool(row["employee_code"]), row["source_user_id"] != row["employee_code"]))
        recipients.append({**person, "mobile": mobile})
    recipients.sort(key=lambda row: (-row["absent_count"], row["name"], row["mobile"]))
    return recipients, len(skipped_ids)


def warning_identity_keys(row: dict) -> set[tuple[str, str]]:
    keys = {
        "mobile": mobile_for_sms(row["mobile"]),
        "source_user_id": row["source_user_id"].strip(),
        "employee_code": (row["employee_code"] or "").strip().casefold(),
    }
    return {(kind, value) for kind, value in keys.items() if value}


def warning_test_contact(db: Database) -> dict:
    return next(iter(db.rows("SELECT name, mobile FROM warning_test_contact WHERE id=1")), SMS_TEST_CONTACT)


def warning_test_contacts(configured: dict | None) -> list[dict]:
    return with_test_recipient([configured] if configured else [], SMS_TEST_CONTACT)


def warning_test_row(contact: dict, batch: dict) -> dict:
    return {
        **contact, "period": batch["period"], "additional_absences": batch["additional_absences"],
        "absence_count": 0, "status": "Test SMS",
    }


def with_warning_test_contacts(rows: list[dict], batch: dict, test_contact: dict | None) -> list[dict]:
    for contact in warning_test_contacts(test_contact):
        rows = with_test_recipient(rows, warning_test_row(contact, batch))
    return rows


def warning_send_states(db: Database, rows: list[dict]) -> list[str]:
    sent_keys = {key for row in db.rows("SELECT mobile, source_user_id, employee_code FROM warning_dispatch_history")
                 for key in warning_identity_keys(row)}
    contact = warning_test_contact(db)
    test_mobiles = {("mobile", mobile_for_sms(c["mobile"])) for c in warning_test_contacts(contact)}
    listed_keys: set[tuple[str, str]] = set()
    states = []
    for row in rows:
        keys = warning_identity_keys(row)
        if row.get("sent_at"):
            states.append("Sent")
        elif keys & test_mobiles:
            states.append("Test number")
        elif keys & sent_keys:
            states.append("Previously warned")
        elif keys & listed_keys:
            states.append("Duplicate recipient")
        else:
            states.append("To send")
            listed_keys.update(keys)
    return states


def prepare_warning_batch(db: Database, settings: WarningSettings, people: list[dict]) -> int:
    batch_key = (settings.date_from, settings.date_to, settings.reservation_unit, settings.minimum_bookings,
                 settings.absence_threshold_bp, settings.additional_absences, settings.message_template, settings.period)
    with db.transaction(immediate=True) as conn:
        existing = conn.execute("""SELECT id FROM warning_batches
            WHERE date_from=? AND date_to=? AND reservation_unit=? AND minimum_bookings=?
              AND absence_threshold_bp=? AND additional_absences=? AND message_template=? AND period=?""", batch_key).fetchone()
        if existing:
            return existing["id"]
        recipients, skipped = warning_candidates(people, settings)
        if not recipients:
            raise ValueError("No eligible recipients with a usable mobile number match these settings.")
        states = warning_send_states(db, recipients)
        recipients = [row for row, state in zip(recipients, states) if state == "To send"]
        if not recipients:
            if "Test number" in states:
                raise ValueError("No staff recipients are eligible. The test number is added only to staff sends.")
            raise ValueError("Everyone eligible for this warning list has already been warned.")
        batch = conn.execute("""INSERT INTO warning_batches
            (date_from, date_to, reservation_unit, minimum_bookings, absence_threshold_bp,
             additional_absences, message_template, period, excluded_count, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)""", (*batch_key, skipped, now())).lastrowid
        conn.executemany("""INSERT INTO warning_recipients
            (batch_id, mobile, source_user_id, employee_code, name, absence_count, reserved_days, reserved_count)
            VALUES (?,?,?,?,?,?,?,?)""", (
            (batch, row["mobile"], row["source_user_id"], row["employee_code"], row["name"],
             row["absent_count"], row["reserved_days"], row["reserved_count"])
            for row in recipients
        ))
        return batch


def check_attendance_warnings(db: Database, run_id: int) -> bool:
    settings = warning_settings({})
    as_of = datetime.now(TEHRAN).isoformat(sep=" ", timespec="seconds")
    from .attendance_analytics import tomorrow_capacity_alert
    tomorrow = tomorrow_capacity_alert(db, datetime.now(TEHRAN).date())
    with db.transaction() as conn:
        follow_up = sum(needs_warning_review(row) for row in monitoring_recipients(db, as_of))
        people = people_performance_rows(db, settings.date_from, settings.date_to)
        candidates, _ = warning_candidates(people, settings)
        new_recipients = warning_send_states(db, candidates).count("To send")
        conn.execute("""INSERT INTO attendance_warning_checks
            (run_id,date_from,date_to,follow_up_count,new_recipient_count,tomorrow_open_shift_count,tomorrow_open_slot_count)
            VALUES (?,?,?,?,?,?,?)""",
            (run_id, settings.date_from, settings.date_to, follow_up, new_recipients,
             tomorrow["shift_count"], tomorrow["open_slots"]))
    return bool(follow_up or new_recipients or tomorrow["shift_count"])


def needs_warning_review(row: dict) -> bool:
    return (row["absences_left"] == 0 and row["is_active"] == 1
            and row["account_status"] not in {"manual_inactive", "verified_inactive"})


def update_warning_message(db: Database, batch_id: int, fields: dict) -> None:
    with db.transaction(immediate=True) as conn:
        batch = conn.execute("""SELECT date_from, date_to, EXISTS (
            SELECT 1 FROM warning_recipients WHERE batch_id=b.id AND sent_at IS NOT NULL
        ) sent FROM warning_batches b WHERE id=?""", (batch_id,)).fetchone()
        if batch is None:
            raise ValueError("This warning batch was not found.")
        if batch["sent"]:
            raise ValueError("The SMS template is locked after a send has been recorded.")
        message, period = warning_message(fields, batch["date_from"], batch["date_to"])
        try:
            conn.execute("UPDATE warning_batches SET message_template=?, period=? WHERE id=?", (message, period, batch_id))
        except sqlite3.IntegrityError:
            raise ValueError("A batch with these settings and this SMS template already exists.") from None


_ACCOUNT_ACTION_LOCK = threading.Lock()
_PENDING_ACCOUNTS: dict[tuple[int, int], tuple[str, str | None]] = {}


def update_warning_account(db: Database, batch_id: int, recipient_id: int, action: str, *, first_booking=False) -> None:
    statuses = {"mark_inactive": "manual_inactive", "deactivate": "verified_inactive", "activate": "verified_active"}
    if action not in statuses:
        raise ValueError("Choose an account action.")
    table = "first_booking_recipients" if first_booking else "warning_recipients"
    gender_column = "w.gender" if first_booking else "w.sms_gender"
    reason_columns = ("NULL AS absences_at_warning, w.deadline_at AS booking_deadline" if first_booking
                      else "w.absence_count AS absences_at_warning, NULL AS booking_deadline")
    key = (-batch_id if first_booking else batch_id, recipient_id)
    with _ACCOUNT_ACTION_LOCK:
        rows = db.rows(f"""SELECT w.employee_code, w.mobile, w.name, {reason_columns}, COALESCE({gender_column},u.gender) AS gender
            FROM {table} w LEFT JOIN users u ON u.source_user_id=w.source_user_id
            WHERE w.batch_id=? AND w.rowid=? AND w.sent_at IS NOT NULL""", (batch_id, recipient_id))
        if not rows:
            raise ValueError("Choose a monitored recipient in this warning list.")
        code = (rows[0]["employee_code"] or "").strip()
        mobile = mobile_for_sms(rows[0]["mobile"])
        if key in _PENDING_ACCOUNTS or any((code and code.upper() == other_code) or (mobile and mobile == other_mobile)
                                           for other_code, other_mobile in _PENDING_ACCOUNTS.values()):
            raise ValueError("An account change is already in progress for this person.")
        _PENDING_ACCOUNTS[key] = code.upper(), mobile
    try:
        if action != "mark_inactive":
            CdpClient().set_user_active(code, action == "activate")
        with db.transaction(immediate=True) as conn:
            conn.execute(f"""UPDATE {table} SET account_status=? WHERE sent_at IS NOT NULL
                AND (rowid=? OR report_mobile_for_sms(mobile)=?)""", (statuses[action], recipient_id, mobile))
            other = "warning_recipients" if first_booking else "first_booking_recipients"
            conn.execute(f"""UPDATE {other} SET account_status=? WHERE sent_at IS NOT NULL
                AND report_mobile_for_sms(mobile)=?""", (statuses[action], mobile))
            if mobile and action == "activate":
                conn.execute("UPDATE deactivation_notices SET closed=1 WHERE mobile=? AND closed=0", (mobile,))
            elif mobile:
                gender = rows[0]["gender"] if rows[0]["gender"] in {"male", "female", "unknown"} else "unknown"
                conn.execute("INSERT OR IGNORE INTO deactivation_notices(mobile,name,sms_gender) VALUES (?,?,?)",
                             (mobile, rows[0]["name"], gender))
                recorded_at = now()
                absences_after = None
                if not first_booking:
                    absences_after = conn.execute(WARNING_SHIFT_OUTCOMES_SQL +
                        " SELECT COUNT(*) FROM shifts_by_person WHERE status='absent'",
                        (batch_id, recipient_id, recorded_at)).fetchone()[0]
                conn.execute("""INSERT INTO deactivation_reasons
                    (notice_id,source,batch_id,action,recorded_at,absences_at_warning,absences_after_warning,booking_deadline)
                    SELECT id,?,?,?,?,?,?,? FROM deactivation_notices WHERE mobile=? AND closed=0
                    ON CONFLICT(notice_id,source,batch_id) DO NOTHING""",
                    ("first_booking" if first_booking else "attendance", batch_id, action, recorded_at,
                     rows[0]["absences_at_warning"], absences_after, rows[0]["booking_deadline"], mobile))
    finally:
        with _ACCOUNT_ACTION_LOCK:
            del _PENDING_ACCOUNTS[key]


def delete_warning_batch(db: Database, batch_id: int) -> dict:
    with _ACCOUNT_ACTION_LOCK, db.transaction(immediate=True) as conn:
        if any(batch == batch_id for batch, _ in _PENDING_ACCOUNTS):
            raise ValueError("An account change is in progress for this warning list.")
        batch = conn.execute(
            "SELECT id, date_from, date_to, COUNT(w.mobile) AS recipient_count "
            "FROM warning_batches b LEFT JOIN warning_recipients w ON w.batch_id=b.id "
            "WHERE b.id=? GROUP BY b.id",
            (batch_id,),
        ).fetchone()
        if batch is None:
            raise ValueError("This warning batch was not found.")
        conn.execute("DELETE FROM warning_recipients WHERE batch_id=?", (batch_id,))
        conn.execute("DELETE FROM warning_batches WHERE id=?", (batch_id,))
        return dict(batch)


def warning_workbook(rows: list[dict], test_contact: dict | None = None, *, batch: dict | None = None):
    workbook = load_workbook(WARNING_WORKBOOK, keep_links=False)
    sheet = workbook.active
    sheet.delete_rows(2, sheet.max_row - 1)
    if batch is None and rows:
        batch = rows[0]
    export_rows = with_warning_test_contacts(rows, batch, test_contact) if batch is not None else rows
    for row_index, row in enumerate(export_rows, 2):
        values = warning_sms_values(row)
        sheet.append([values[key] for key in SMS_COLUMNS])
        for column in range(1, len(SMS_COLUMNS) + 1):
            cell = sheet.cell(row_index, column)
            if cell.data_type == "f":
                cell.data_type = "s"
    return workbook


def update_warning_gender(db: Database, batch_id: int, mobile: str, gender: str) -> None:
    if gender not in SMS_NAME_TITLES and gender != "unknown":
        raise ValueError("Choose Male, Female, or Unknown.")
    with db.transaction(immediate=True) as conn:
        if not any(row["mobile"] == mobile and row["status"] == "To send" for row in warning_recipients(db, batch_id)):
            raise ValueError("This recipient is no longer available for editing.")
        conn.execute("UPDATE warning_recipients SET sms_gender=? WHERE batch_id=? AND mobile=?",
                     (gender, batch_id, mobile))


def record_warning_dispatch(db: Database, batch_id: int, mobiles: list[str], sent_value: str) -> int:
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2})?", sent_value):
            raise ValueError
        sent_at = datetime.fromisoformat(sent_value).replace(tzinfo=TEHRAN)
    except (TypeError, ValueError):
        raise ValueError("Enter the actual SMS send date and time.") from None
    if sent_at > datetime.now(TEHRAN):
        raise ValueError("The SMS send time cannot be in the future.")
    if not mobiles:
        raise ValueError("Select at least one recipient whose SMS was sent.")
    local_time = sent_at.replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")
    with db.transaction(immediate=True) as conn:
        selected = set(mobiles)
        rows = warning_recipients(db, batch_id)
        if selected - {row["mobile"] for row in rows}:
            raise ValueError("One or more selected recipients do not belong to this batch.")
        selected_rows = [row for row in rows if row["mobile"] in selected]
        sendable = [row for row in selected_rows if row["status"] == "To send"]
        if not sendable and any(row["status"] != "Sent" for row in selected_rows):
            if any(row["status"] == "Test number" for row in selected_rows):
                raise ValueError("The test number is included in the Excel and is not recorded as a staff warning.")
            raise ValueError("The selected recipients were previously warned or are duplicates.")
        conn.executemany("""UPDATE warning_recipients SET sent_at=?
            WHERE batch_id=? AND mobile=? AND sent_at IS NULL""",
            ((local_time, batch_id, row["mobile"]) for row in sendable))
        conn.executemany("""INSERT INTO warning_dispatch_history
            (batch_id, mobile, source_user_id, employee_code, sent_at) VALUES (?,?,?,?,?)""",
            ((batch_id, row["mobile"], row["source_user_id"], row["employee_code"], local_time) for row in sendable))
        return len(sendable)


def warning_recipients(db: Database, batch_id: int) -> list[dict]:
    rows = db.rows("""SELECT w.rowid AS recipient_id, w.mobile, w.name, w.source_user_id, w.employee_code, w.absence_count, w.sent_at,
        w.reserved_days, w.reserved_count, w.account_status, ROUND(100.0 * w.absence_count / w.reserved_count, 1) AS absence_rate,
        b.period, b.additional_absences, COALESCE(w.sms_gender, u.gender) AS gender
        FROM warning_recipients w
        JOIN warning_batches b ON b.id=w.batch_id
        LEFT JOIN users u ON u.source_user_id=w.source_user_id
        WHERE w.batch_id=? ORDER BY w.absence_count DESC, w.name, w.mobile""", (batch_id,))
    for row, status in zip(rows, warning_send_states(db, rows)):
        row["status"] = status
    return rows


WARNING_SHIFT_OUTCOMES_SQL = f"""WITH report_window AS (
        SELECT ? AS batch_id, ? AS recipient_id, report_tehran_wall_time(?) AS as_of
    ), monitored AS (
        SELECT w.rowid AS recipient_id, w.mobile, w.source_user_id, w.employee_code, report_tehran_wall_time(w.sent_at) AS sent_at
        FROM warning_recipients w CROSS JOIN report_window bounds
        WHERE (bounds.batch_id IS NULL OR w.batch_id=bounds.batch_id) AND w.sent_at IS NOT NULL
          AND (bounds.recipient_id IS NULL OR w.rowid=bounds.recipient_id)
    ), recipient_users AS (
        SELECT recipient_id, mobile, sent_at, source_user_id FROM monitored
        UNION ALL
        SELECT w.recipient_id, w.mobile, w.sent_at, u.source_user_id
        FROM monitored w JOIN users u ON u.employee_code=w.employee_code AND u.source_user_id<>w.source_user_id
          AND report_mobile_for_sms(u.mobile)=w.mobile
        WHERE w.employee_code<>''
    ), results AS (
        SELECT w.recipient_id, w.mobile, s.source_shift_id, report_tehran_wall_time(s.start_at) AS start_at,
               report_tehran_wall_time(s.end_at) AS end_at, s.title,
               {SHIFT_LOCATION_SQL} AS location, {attendance_outcome_sql("bounds.as_of")} AS outcome
        FROM recipient_users w
        JOIN shift_reservations r ON r.source_user_id=w.source_user_id
        JOIN reportable_shifts s ON s.source_shift_id=r.source_shift_id
        CROSS JOIN report_window bounds
        {ATTENDANCE_JOIN_SQL}
        WHERE report_tehran_wall_time(s.start_at) BETWEEN w.sent_at AND bounds.as_of
          AND NULLIF(trim(r.canceled_at),'') IS NULL AND {BOOKING_KIND_SQL}='booked' AND {REPORT_BOOKING_SQL}
    ), shifts_by_person AS (
        SELECT recipient_id, mobile, source_shift_id, start_at, end_at, title, location,
               CASE WHEN MAX(outcome IS 'present') THEN 'present'
                    WHEN MAX(outcome IS 'absent') THEN 'absent' ELSE 'unresolved' END AS status
        FROM results GROUP BY recipient_id, source_shift_id
    )"""


FOLLOW_UP_COUNTS = """SELECT recipient_id, mobile, COUNT(*) AS booked_after, SUM(status='present') AS present_after,
    SUM(status='absent') AS absent_after, SUM(status='unresolved') AS unresolved_after
    FROM shifts_by_person GROUP BY recipient_id"""


def monitoring_recipients(db: Database, as_of: str) -> list[dict]:
    rows = db.rows(WARNING_SHIFT_OUTCOMES_SQL + ", counts AS (" + FOLLOW_UP_COUNTS + """)
        SELECT w.rowid AS recipient_id,w.batch_id,w.name,w.employee_code,w.mobile,w.sent_at,w.account_status,
               b.additional_absences,u.is_active,COALESCE(c.booked_after,0) AS booked_after,COALESCE(c.present_after,0) AS present_after,
               COALESCE(c.absent_after,0) AS absent_after,COALESCE(c.unresolved_after,0) AS unresolved_after,
               CASE WHEN n.id IS NULL THEN NULL WHEN n.sent_at IS NULL THEN 'Pending' ELSE 'Sent' END AS notice_status
        FROM warning_recipients w JOIN warning_batches b ON b.id=w.batch_id
        LEFT JOIN users u ON u.source_user_id=w.source_user_id
        LEFT JOIN counts c ON c.recipient_id=w.rowid
        LEFT JOIN deactivation_notices n ON n.mobile=report_mobile_for_sms(w.mobile) AND n.closed=0
        WHERE w.sent_at IS NOT NULL ORDER BY w.sent_at DESC,w.rowid DESC""", (None,None,as_of))
    groups = defaultdict(list)
    for row in rows:
        row["absences_left"] = max(0, row["additional_absences"] - row["absent_after"])
        row["status"] = ("Threshold reached" if not row["absences_left"] else
                         "Watching" if row["booked_after"] else "No shifts yet")
        groups[mobile_for_sms(row["mobile"]) or row["mobile"]].append(row)
    result = []
    for group in groups.values():
        representative = min(group, key=lambda r: (r["absences_left"], -r["absent_after"], -r["booked_after"]))
        representative["account_status"] = next((r["account_status"] for r in group if r["account_status"]), None)
        result.append(representative)
    return sorted(result, key=lambda r: (not (r["absences_left"] == 0 and
                         r["account_status"] not in {"manual_inactive", "verified_inactive"}),
                         r["absences_left"], -r["absent_after"], r["name"], r["recipient_id"]))


def warning_follow_up(db: Database, batch_id: int, as_of: str | None = None) -> dict[str, dict]:
    as_of = as_of or datetime.now(TEHRAN).isoformat(sep=" ", timespec="seconds")
    rows = db.rows(WARNING_SHIFT_OUTCOMES_SQL + FOLLOW_UP_COUNTS, (batch_id, None, as_of))
    for row in rows:
        del row["recipient_id"]
    return {row.pop("mobile"): row for row in rows}


def warning_shift_history(db: Database, batch_id: int, recipient_id: int, as_of: str) -> list[dict]:
    return db.rows(WARNING_SHIFT_OUTCOMES_SQL + """
        SELECT start_at, end_at, title, location, status FROM shifts_by_person
        ORDER BY start_at DESC, source_shift_id""", (batch_id, recipient_id, as_of))
