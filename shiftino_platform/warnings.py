from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from string import Formatter

from openpyxl import load_workbook

from .db import Database, now
from .panel_sync import validate_range
from .report_dimensions import (
    ATTENDANCE_JOIN_SQL, ATTENDANCE_OUTCOME_SQL, BOOKING_KIND_SQL, REPORT_BOOKING_SQL, TEHRAN,
)


WARNING_PATH = "/attendance-warnings"
WARNING_EXPORT = "/api/export/attendance-warnings.xlsx"
WARNING_TEMPLATE_EXPORT = "/api/export/attendance-warning-template.txt"
WARNING_WORKBOOK = Path(__file__).with_name("assets") / "shiftino-warning-sms-template.xlsx"
DEFAULT_MINIMUM_BOOKINGS = 7
DEFAULT_ABSENCE_PERCENT = 50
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


def mobile_for_sms(value: str | None) -> str | None:
    mobile = re.sub(r"[\s()-]", "", (value or "").translate(ASCII_DIGITS))
    if mobile.startswith(("+98", "0098")):
        mobile = "0" + mobile.partition("98")[2]
    elif re.fullmatch(r"9[0-9]{9}", mobile):
        mobile = "0" + mobile
    return mobile if re.fullmatch(r"09[0-9]{9}", mobile) else None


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


def warning_settings(fields: dict) -> WarningSettings:
    date_from, date_to = validate_range(fields.get("date_from"), fields.get("date_to"))
    unit = fields.get("reservation_unit", "days")
    if unit not in {"days", "shifts"}:
        raise ValueError("Choose booked days or booked shifts.")
    try:
        minimum = int(fields.get("minimum_bookings", DEFAULT_MINIMUM_BOOKINGS))
        additional = int(fields.get("additional_absences", "2"))
    except (ValueError, TypeError):
        raise ValueError("Enter whole numbers for bookings and further absences.") from None
    if not 1 <= minimum <= 999999:
        raise ValueError("Enter at least one booked day or shift, up to 999,999.")
    if not 1 <= additional <= 999:
        raise ValueError("Enter a further absence count from 1 to 999.")
    percent = str(fields.get("absence_percent", DEFAULT_ABSENCE_PERCENT)).strip().translate(ASCII_DIGITS)
    if not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,2})?", percent) or Decimal(percent) > 100:
        raise ValueError("Enter an absence rate from 0 to 100, with up to two decimal places.")
    message, period = warning_message(fields, date_from, date_to)
    return WarningSettings(date_from, date_to, unit, minimum, int(Decimal(percent) * 100), additional, message, period)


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


def delete_warning_batch(db: Database, batch_id: int) -> dict:
    with db.transaction(immediate=True) as conn:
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


def warning_workbook(rows: list[dict]):
    workbook = load_workbook(WARNING_WORKBOOK, keep_links=False)
    sheet = workbook.active
    sheet.delete_rows(2, sheet.max_row - 1)
    for row in rows:
        values = warning_sms_values(row)
        sheet.append([values[key] for key in SMS_COLUMNS])
        for cell in sheet[sheet.max_row]:
            if cell.data_type == "f":
                cell.data_type = "s"
    return workbook


def record_warning_dispatch(db: Database, batch_id: int, mobiles: list[str], sent_value: str) -> int:
    try:
        sent_at = datetime.strptime(sent_value, "%Y-%m-%dT%H:%M").replace(tzinfo=TEHRAN)
    except (TypeError, ValueError):
        raise ValueError("Enter the actual SMS send date and time.") from None
    if sent_at > datetime.now(TEHRAN):
        raise ValueError("The SMS send time cannot be in the future.")
    if not mobiles:
        raise ValueError("Select at least one recipient whose SMS was sent.")
    local_time = sent_at.replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")
    with db.transaction() as conn:
        known_mobiles = {row[0] for row in conn.execute(
            "SELECT mobile FROM warning_recipients WHERE batch_id=?", (batch_id,)
        )}
        if set(mobiles) - known_mobiles:
            raise ValueError("One or more selected recipients do not belong to this batch.")
        return conn.executemany("""UPDATE warning_recipients SET sent_at=?
            WHERE batch_id=? AND mobile=? AND sent_at IS NULL""",
            ((local_time, batch_id, mobile) for mobile in set(mobiles)),
        ).rowcount


def warning_recipients(db: Database, batch_id: int) -> list[dict]:
    return db.rows("""SELECT w.mobile, w.name, w.employee_code, w.absence_count, w.sent_at,
        w.reserved_days, w.reserved_count, ROUND(100.0 * w.absence_count / w.reserved_count, 1) AS absence_rate,
        b.period, b.additional_absences, u.gender
        FROM warning_recipients w
        JOIN warning_batches b ON b.id=w.batch_id
        LEFT JOIN users u ON u.source_user_id=w.source_user_id
        WHERE w.batch_id=? ORDER BY w.absence_count DESC, w.name, w.mobile""", (batch_id,))


def warning_follow_up(db: Database, batch_id: int) -> dict[str, dict]:
    rows = db.rows(f"""WITH results AS (
        SELECT w.mobile, s.source_shift_id, {ATTENDANCE_OUTCOME_SQL} AS outcome
        FROM warning_recipients w
        JOIN users u ON u.source_user_id=w.source_user_id
            OR (u.employee_code=w.employee_code AND u.mobile=w.mobile AND w.employee_code<>'')
        JOIN shift_reservations r ON r.source_user_id=u.source_user_id
        JOIN shifts s ON s.source_shift_id=r.source_shift_id
        {ATTENDANCE_JOIN_SQL}
        WHERE w.batch_id=? AND w.sent_at IS NOT NULL AND s.canceled_at IS NULL
          AND s.start_at>=date(w.sent_at) AND s.start_at<=?
          AND {BOOKING_KIND_SQL}='booked' AND {REPORT_BOOKING_SQL}
    ), shifts_by_person AS (
        SELECT mobile, source_shift_id, MAX(outcome IS 'present') AS present,
               MAX(outcome IS 'absent') AS absent
        FROM results GROUP BY mobile, source_shift_id
    )
    SELECT mobile, COUNT(*) AS booked_after, SUM(present) AS present_after,
           SUM(present=0 AND absent=1) AS absent_after,
           SUM(present=0 AND absent=0) AS unresolved_after
    FROM shifts_by_person GROUP BY mobile""",
    (batch_id, datetime.now(TEHRAN).strftime("%Y-%m-%d %H:%M:%S")))
    return {row.pop("mobile"): row for row in rows}
