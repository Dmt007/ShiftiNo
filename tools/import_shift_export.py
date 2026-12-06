"""Import the Shiftino shifts Excel export into the local normalized database."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree
from zipfile import ZipFile
from contextlib import closing
from datetime import date, datetime, timezone
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shiftino_platform.db import Database, dumps, now
from shiftino_platform.keys import normalize_key_value, shift_core_key, shift_key
from shiftino_platform.locations import known_location
from shiftino_platform.report_dimensions import ATTENDANCE_OBSERVED_SQL, attendance_outcome, counts_as_booked


PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")


def text(value: object) -> str | None:
    if value is None:
        return None
    value = str(value).translate(PERSIAN_DIGITS).strip()
    return value or None


def jalali_to_gregorian(jy: int, jm: int, jd: int) -> date:
    jy -= 979
    if jm <= 6:
        days = 365 * jy + jy // 33 * 8 + (jy % 33 + 3) // 4 + (jm - 1) * 31 + jd - 1
    else:
        days = 365 * jy + jy // 33 * 8 + (jy % 33 + 3) // 4 + 186 + (jm - 7) * 30 + jd - 1
    days += 79
    gy = 1600 + 400 * (days // 146097)
    days %= 146097
    leap = True
    if days >= 36525:
        days -= 1
        gy += 100 * (days // 36524)
        days %= 36524
        if days >= 365:
            days += 1
        else:
            leap = False
    gy += 4 * (days // 1461)
    days %= 1461
    if days >= 366:
        leap = False
        days -= 1
        gy += days // 365
        days %= 365
    gd = days + 1
    month_days = [31, 29 if leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    gm = 1
    while gd > month_days[gm - 1]:
        gd -= month_days[gm - 1]
        gm += 1
    return date(gy, gm, gd)


def parse_datetime(value: object) -> str | None:
    raw = text(value)
    if not raw:
        return None
    match = re.match(r"^(\d{4})[/-](\d{1,2})[/-](\d{1,2})(?:\s+|T)(\d{1,2}):(\d{2})(?::(\d{2}))?", raw)
    if not match:
        return None
    year, month, day, hour, minute, second = (int(x or 0) for x in match.groups())
    try:
        if not (hour < 24 and minute < 60 and second < 60):
            return None
        converted = jalali_to_gregorian(year, month, day) if 1300 <= year <= 1499 else date(year, month, day)
    except ValueError:
        return None
    return f"{converted.isoformat()} {hour:02d}:{minute:02d}:{second:02d}"


def stable(prefix: str, values: list[object]) -> str:
    raw = "|".join("" if v is None else str(v) for v in values)
    return f"{prefix}:{hashlib.sha256(raw.encode()).hexdigest()}"


def canonical_attendance(value: str | None, shift_start: str | None = None) -> str:
    mapping = {
        "حضور کامل": "present_full",
        "حضور ناقص": "present_partial",
        "در حال حضور": "in_progress",
        "عدم حضور": "absent",
        "در انتظار": "pending",
    }
    result = mapping.get(value or "", "unknown")
    return result


def workbook_exported_at(workbook_path: Path | BytesIO) -> str | None:
    try:
        with ZipFile(workbook_path) as archive:
            properties = ElementTree.fromstring(archive.read("docProps/core.xml"))
        created = properties.findtext("{http://purl.org/dc/terms/}created")
        stamp = datetime.fromisoformat(created)
    except (KeyError, ElementTree.ParseError, TypeError, ValueError):
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=ZoneInfo("Asia/Tehran"))
    return stamp.astimezone(timezone.utc).isoformat()


def match_workbook_shift(db: Database, candidates: list[dict], workbook_id: str | None, address: str | None) -> dict | None:
    live = [row for row in candidates if not row["source_shift_id"].startswith("excel-shift:")]
    candidates = live or candidates
    if len(candidates) <= 1:
        return candidates[0] if candidates else None
    if workbook_id:
        matches = {row["source_shift_id"] for row in db.rows("""SELECT source_shift_id FROM shift_reservations
            WHERE source_reservation_id=? OR workbook_reservation_id=?""", (workbook_id, workbook_id))}
        exact = [row for row in candidates if row["source_shift_id"] in matches]
        if exact:
            candidates = exact
    if address:
        normalized_address = normalize_key_value(address)
        same_address = [row for row in candidates if normalize_key_value(row["address"]) == normalized_address]
        site = known_location(address)
        same_site = [row for row in candidates if site and
                     (known_location(row["location_name"]) or known_location(row["location_code"])) == site]
        candidates = same_address or same_site or candidates
    if len(candidates) == 1:
        return candidates[0]
    return None


def import_shift_export(
    workbook_path: Path | BytesIO,
    db: Database,
    date_from: str = "",
    date_to: str = "",
    run_id: int | None = None,
) -> dict:
    with closing(load_workbook(workbook_path, read_only=True, data_only=True)) as workbook:
        rows = list(workbook.active.iter_rows(values_only=True))
    if not rows:
        raise ValueError("The workbook is empty.")
    headers = [text(value) or "" for value in rows[0]]
    index = {name: i for i, name in enumerate(headers)}
    required = ["وظیفه", "عنوان", "تاریخ و زمان شروع", "تاریخ و زمان پایان", "نام کامل", "موبایل", "کد پرسنلی", "شماره رزرو", "وضعیت رزرو", "وضعیت حضور", "ساعات حضور"]
    missing = [name for name in required if name not in index]
    if missing:
        raise ValueError(f"Missing workbook columns: {missing}")

    stamp = now()
    exported_at = workbook_exported_at(workbook_path)
    stats = {"rows": 0, "matched_shifts": 0, "unmatched_shifts": 0, "ambiguous_shifts": 0,
             "canceled_shift_rows": 0, "reservations": 0, "attendance": 0, "present": 0, "absent": 0, "pending": 0}
    invalid_rows = 0
    unmatched: dict[str, dict[str, object]] = {}
    ambiguous: dict[tuple[str, str, str, str], dict] = {}
    cached_shifts = defaultdict(list)

    status_column = index["وضعیت رزرو"]
    ordered_rows = sorted(
        rows[1:], key=lambda values: counts_as_booked(values[status_column]) if status_column < len(values) else False,
        reverse=True,
    )
    booked_pairs: set[tuple[str, str]] = set()
    with db.transaction(immediate=True):
        for row in db.rows("""SELECT source_shift_id, task_name, title, start_at, end_at, location_name,
            location_code, shift_key, shift_core_key, canceled_at,
            CASE WHEN json_valid(source_payload)
                THEN COALESCE(json_extract(source_payload,'$.location_address'),json_extract(source_payload,'$.address'))
            END AS address
            FROM shifts"""):
            key = (text(row["task_name"]) or "", text(row["title"]) or "",
                   parse_datetime(row["start_at"]) or "", parse_datetime(row["end_at"]) or "")
            cached_shifts[key].append(row)
        for values in ordered_rows:
            if not values or all(value is None for value in values):
                continue
            get = lambda name: values[index[name]] if name in index and index[name] < len(values) else None
            task, title = text(get("وظیفه")) or "", text(get("عنوان")) or ""
            start, end = parse_datetime(get("تاریخ و زمان شروع")), parse_datetime(get("تاریخ و زمان پایان"))
            if not start or not end or end <= start:
                invalid_rows += 1
                continue
            work_date = start[:10]
            if (date_from and work_date < date_from) or (date_to and work_date > date_to):
                continue
            employee_value = text(get("کد پرسنلی"))
            mobile_value = text(get("موبایل"))
            name = text(get("نام کامل"))
            if not (employee_value or mobile_value or name):
                if text(get("شماره رزرو")) or text(get("وضعیت رزرو")):
                    invalid_rows += 1
                continue
            workbook_id = text(get("شماره رزرو"))
            address = text(get("آدرس"))
            key = (task, title, start, end)
            candidates = cached_shifts[key]
            shift = match_workbook_shift(db, candidates, workbook_id, address)
            if shift:
                if shift.get("canceled_at") is not None:
                    stats["canceled_shift_rows"] += 1
                    continue
                sid = shift["source_shift_id"]
                stats["matched_shifts"] += 1
            elif candidates:
                stats["ambiguous_shifts"] += 1
                ambiguous[key] = {"task": task, "title": title, "start": start, "end": end,
                                  "candidate_count": len(candidates)}
                continue
            else:
                try:
                    value = Decimal(text(get("ظرفیت کل")) or "0")
                    if not value.is_finite() or not 0 <= value <= 2**63 - 1 or value != value.to_integral_value():
                        raise ValueError
                    capacity = int(value)
                except (InvalidOperation, ValueError):
                    invalid_rows += 1
                    continue
                unmatched["|".join(key)] = {"task": task, "title": title, "start": start, "end": end}
                stats["unmatched_shifts"] += 1
                sid = stable("excel-shift", list(key))
                active = 1 if text(get("فعال")) in {"بله", "1", "true"} else 0
                location_name, location_code = known_location(address) or (address, None)
                shift = dict(source_shift_id=sid, address=address, location_name=location_name, location_code=location_code,
                             shift_key=shift_key(title, start, end, address, task),
                             shift_core_key=shift_core_key(title, start, end, task))
                candidates.append(shift)
                payload = {"source": "shift_export", "task": task, "title": title, "location": address, "address": address}
                db.conn.execute(
                    """INSERT OR IGNORE INTO shifts(source_shift_id,task_name,title,start_at,end_at,total_capacity,
                        booked_count,is_active,first_seen_at,last_seen_at,source_payload,location_name,location_code,shift_key,shift_core_key)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (sid, task, title, start, end, capacity, 0, active, stamp, stamp, dumps(payload), location_name,
                     location_code, shift["shift_key"], shift["shift_core_key"]),
                )
            stats["rows"] += 1
            existing_user = db.conn.execute("""SELECT source_user_id FROM shift_reservations
                WHERE source_shift_id=? AND (workbook_reservation_id=? OR source_reservation_id=?) ORDER BY id LIMIT 1""",
                (sid, workbook_id, workbook_id)).fetchone() if workbook_id else None
            if not existing_user and employee_value:
                existing_user = db.conn.execute("SELECT source_user_id FROM users WHERE employee_code=? ORDER BY id LIMIT 1", (employee_value,)).fetchone()
            if not existing_user and mobile_value:
                existing_user = db.conn.execute("SELECT source_user_id FROM users WHERE mobile=? ORDER BY id LIMIT 1", (mobile_value,)).fetchone()
            uid = existing_user[0] if existing_user else (employee_value or mobile_value or name)
            reservation_status = text(get("وضعیت رزرو")) or "unknown"
            if counts_as_booked(reservation_status):
                booked_pairs.add((sid, uid))
            elif (sid, uid) in booked_pairs:
                # An older cancellation can appear alongside this person's valid booking.
                continue
            mobile, employee = mobile_value, employee_value
            db.conn.execute("""INSERT INTO users(source_user_id,name,mobile,employee_code,first_seen_at,last_seen_at,source_payload) VALUES(?,?,?,?,?,?,?) ON CONFLICT(source_user_id) DO UPDATE SET name=COALESCE(excluded.name,users.name),mobile=COALESCE(excluded.mobile,users.mobile),employee_code=COALESCE(excluded.employee_code,users.employee_code),last_seen_at=excluded.last_seen_at,source_payload=excluded.source_payload""", (uid, name, mobile, employee, stamp, stamp, dumps({"source": "shift_export", "name": name, "mobile": mobile, "employee_code": employee})))
            normalized_reservation = "canceled" if reservation_status == "لغو شده" else ("pending_payment" if reservation_status == "در انتظار پرداخت" else reservation_status)
            rid = workbook_id or stable("reservation", [sid, uid])
            booking_payload = dumps({"reservation_status_raw": reservation_status, "reservation_exported_at": exported_at,
                                     "row": dict(zip(headers, values))})
            saved_booking = db.conn.execute("""
                INSERT INTO shift_reservations(source_reservation_id,workbook_reservation_id,source_shift_id,
                    source_user_id,status,reserved_at,canceled_at,observed_at,source_payload,shift_key,shift_core_key)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(source_shift_id,source_user_id) DO UPDATE SET
                    source_reservation_id=excluded.source_reservation_id,
                    workbook_reservation_id=COALESCE(excluded.workbook_reservation_id,shift_reservations.workbook_reservation_id),
                    status=excluded.status,reserved_at=excluded.reserved_at,canceled_at=excluded.canceled_at,
                    observed_at=excluded.observed_at,source_payload=excluded.source_payload,
                    shift_key=excluded.shift_key,shift_core_key=excluded.shift_core_key
                WHERE json_extract(shift_reservations.source_payload,'$.reservation_exported_at') IS NULL
                   OR julianday(json_extract(shift_reservations.source_payload,'$.reservation_exported_at')) <= julianday(?)
                """, (rid, workbook_id, sid, uid, normalized_reservation, text(get("تاریخ رزرو")),
                      stamp if normalized_reservation == "canceled" else None, stamp, booking_payload,
                      shift["shift_key"], shift["shift_core_key"], exported_at))
            stats["reservations"] += saved_booking.rowcount
            attendance_raw = text(get("وضعیت حضور"))
            attendance = canonical_attendance(attendance_raw, start)
            if attendance_raw:
                newer_record = db.conn.execute(f"""SELECT 1 FROM attendance_events a
                    WHERE a.source_user_id=? AND a.source_shift_id=?
                    AND ({ATTENDANCE_OBSERVED_SQL}) IS NOT NULL
                    AND (? IS NULL OR julianday({ATTENDANCE_OBSERVED_SQL}) > julianday(?))
                    """, (uid, sid, exported_at, exported_at)).fetchone()
                if newer_record:
                    continue
                # The Excel export is one row per person and shift. Replace older
                # endpoint events for this same person-shift pair before writing
                # the authoritative current status.
                db.conn.execute("DELETE FROM attendance_events WHERE source_user_id=? AND source_shift_id=?", (uid, sid))
                eid = stable("attendance", [sid, uid, attendance_raw, text(get("ساعات حضور"))])
                db.conn.execute("""INSERT INTO attendance_events(source_event_id,source_user_id,source_shift_id,event_type,
                    event_at,status,observed_at,sync_run_id,source_payload,shift_key,shift_core_key)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(source_event_id) DO UPDATE SET
                    source_user_id=excluded.source_user_id,source_shift_id=excluded.source_shift_id,
                    event_type=excluded.event_type,event_at=excluded.event_at,status=excluded.status,
                    observed_at=excluded.observed_at,sync_run_id=excluded.sync_run_id,
                    source_payload=excluded.source_payload,shift_key=excluded.shift_key,shift_core_key=excluded.shift_core_key
                    """, (eid, uid, sid, "attendance_status", start, attendance, stamp, run_id,
                    dumps({"attendance_status_raw": attendance_raw, "attendance_exported_at": exported_at,
                           "hours_present": text(get("ساعات حضور")), "row": dict(zip(headers, values))}),
                    shift["shift_key"], shift["shift_core_key"]))
                stats["attendance"] += 1
                if not counts_as_booked(reservation_status):
                    continue
                outcome = attendance_outcome(attendance, attendance_raw, end, stamp, exported_at)
                if outcome == "present":
                    stats["present"] += 1
                elif outcome == "absent":
                    stats["absent"] += 1
                else:
                    stats["pending"] += 1
        if ambiguous:
            db.issue(run_id, "blocking", "EXCEL_SHIFT_AMBIGUOUS", "shift_export", None,
                     {"count": stats["ambiguous_shifts"], "keys": list(ambiguous.values())[:50]})
        if unmatched:
            db.issue(run_id, "warning", "EXCEL_SHIFT_UNMATCHED", "shift_export", None, {"count": len(unmatched), "keys": list(unmatched.values())[:50]})
        if invalid_rows:
            db.issue(run_id, "warning", "EXCEL_ROWS_INVALID", "shift_export", None, {"count": invalid_rows})
    if not stats["rows"] and not stats["canceled_shift_rows"]:
        if ambiguous:
            raise ValueError("No reservation rows could be matched unambiguously. See Data quality for the conflicting shifts.")
        raise ValueError("No usable reservation rows found in the selected date range.")
    stats["invalid_rows"] = invalid_rows
    return {"observed_at": stamp, "stats": stats, "unmatched": list(unmatched.values())}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("workbook", type=Path)
    parser.add_argument("--db", type=Path, default=Path("data/shiftino.db"))
    args = parser.parse_args()
    with closing(Database(args.db)) as db:
        db.init()
        result = import_shift_export(args.workbook, db)
    summary = {"workbook": str(args.workbook), **result}
    (args.db.parent / "last-shift-export-import.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result["stats"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
