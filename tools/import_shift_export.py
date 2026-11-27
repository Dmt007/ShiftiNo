"""Import the Shiftino shifts Excel export into the local normalized database."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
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
from shiftino_platform.locations import known_location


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
    tehran_now = datetime.now(ZoneInfo("Asia/Tehran")).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")
    if result == "pending" and shift_start and shift_start <= tehran_now:
        return "absent"
    return result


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
    stats = {"rows": 0, "matched_shifts": 0, "unmatched_shifts": 0, "reservations": 0, "attendance": 0, "present": 0, "absent": 0, "pending": 0}
    invalid_rows = 0
    unmatched: dict[str, dict[str, object]] = {}
    cached_shifts: dict[tuple[str, str, str, str], str] = {}
    for row in db.rows("""SELECT source_shift_id,task_name,title,start_at,end_at FROM shifts
        ORDER BY source_shift_id LIKE 'excel-shift:%',id"""):
        key = (text(row["task_name"]) or "", text(row["title"]) or "",
               parse_datetime(row["start_at"]) or "", parse_datetime(row["end_at"]) or "")
        cached_shifts.setdefault(key, row["source_shift_id"])

    with db.transaction():
        for values in rows[1:]:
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
                invalid_rows += 1
                continue
            stats["rows"] += 1
            shift_key = (task, title, start, end)
            sid = cached_shifts.get(shift_key)
            if sid:
                stats["matched_shifts"] += 1
            else:
                unmatched["|".join(shift_key)] = {"task": task, "title": title, "start": start, "end": end}
                stats["unmatched_shifts"] += 1
                sid = stable("excel-shift", list(shift_key))
                cached_shifts[shift_key] = sid
                capacity = int(float(text(get("ظرفیت کل")) or 0)) if "ظرفیت کل" in index else 0
                active = 1 if text(get("فعال")) in {"بله", "1", "true"} else 0
                address = text(get("آدرس"))
                location_name, location_code = known_location(address) or (address, None)
                payload = {"source": "shift_export", "task": task, "title": title, "location": address}
                db.conn.execute(
                    """INSERT OR IGNORE INTO shifts(source_shift_id,task_name,title,start_at,end_at,total_capacity,
                        booked_count,is_active,first_seen_at,last_seen_at,source_payload,location_name,location_code)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (sid, task, title, start, end, capacity, 0, active, stamp, stamp, dumps(payload), location_name, location_code),
                )
            existing_user = None
            if employee_value:
                existing_user = db.conn.execute("SELECT source_user_id FROM users WHERE employee_code=? ORDER BY id LIMIT 1", (employee_value,)).fetchone()
            if not existing_user and mobile_value:
                existing_user = db.conn.execute("SELECT source_user_id FROM users WHERE mobile=? ORDER BY id LIMIT 1", (mobile_value,)).fetchone()
            uid = existing_user[0] if existing_user else (employee_value or mobile_value or name)
            mobile, employee = mobile_value, employee_value
            db.conn.execute("""INSERT INTO users(source_user_id,name,mobile,employee_code,first_seen_at,last_seen_at,source_payload) VALUES(?,?,?,?,?,?,?) ON CONFLICT(source_user_id) DO UPDATE SET name=COALESCE(excluded.name,users.name),mobile=COALESCE(excluded.mobile,users.mobile),employee_code=COALESCE(excluded.employee_code,users.employee_code),last_seen_at=excluded.last_seen_at,source_payload=excluded.source_payload""", (uid, name, mobile, employee, stamp, stamp, dumps({"source": "shift_export", "name": name, "mobile": mobile, "employee_code": employee})))
            reservation_status = text(get("وضعیت رزرو")) or "unknown"
            normalized_reservation = "canceled" if reservation_status == "لغو شده" else ("pending_payment" if reservation_status == "در انتظار پرداخت" else reservation_status)
            rid = text(get("شماره رزرو")) or stable("reservation", [sid, uid])
            db.conn.execute("""INSERT INTO shift_reservations(source_reservation_id,source_shift_id,source_user_id,status,reserved_at,canceled_at,observed_at,source_payload) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(source_shift_id,source_user_id) DO UPDATE SET source_reservation_id=excluded.source_reservation_id,status=excluded.status,reserved_at=excluded.reserved_at,canceled_at=excluded.canceled_at,observed_at=excluded.observed_at,source_payload=excluded.source_payload""", (rid, sid, uid, normalized_reservation, text(get("تاریخ رزرو")), stamp if normalized_reservation == "canceled" else None, stamp, dumps({"reservation_status_raw": reservation_status, "row": dict(zip(headers, values))})))
            stats["reservations"] += 1
            attendance_raw = text(get("وضعیت حضور"))
            attendance = canonical_attendance(attendance_raw, start)
            if attendance_raw:
                # The Excel export is one row per person and shift. Replace older
                # endpoint events for this same person-shift pair before writing
                # the authoritative current status.
                db.conn.execute("DELETE FROM attendance_events WHERE source_user_id=? AND source_shift_id=?", (uid, sid))
                eid = stable("attendance", [sid, uid, attendance_raw, text(get("ساعات حضور"))])
                db.conn.execute("""INSERT INTO attendance_events(source_event_id,source_user_id,source_shift_id,event_type,event_at,status,observed_at,source_payload) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(source_event_id) DO UPDATE SET source_user_id=excluded.source_user_id,source_shift_id=excluded.source_shift_id,event_type=excluded.event_type,event_at=excluded.event_at,status=excluded.status,observed_at=excluded.observed_at,source_payload=excluded.source_payload""", (eid, uid, sid, "attendance_status", start, attendance, stamp, dumps({"attendance_status_raw": attendance_raw, "hours_present": text(get("ساعات حضور")), "row": dict(zip(headers, values))})))
                stats["attendance"] += 1
                if attendance in {"present_full", "present_partial", "in_progress"}:
                    stats["present"] += 1
                elif attendance == "absent":
                    stats["absent"] += 1
                else:
                    stats["pending"] += 1
        if not stats["reservations"]:
            raise ValueError("No usable reservation rows found in the selected date range.")
        if unmatched:
            db.issue(run_id, "warning", "EXCEL_SHIFT_UNMATCHED", "shift_export", None, {"count": len(unmatched), "keys": list(unmatched.values())[:50]})
        if invalid_rows:
            db.issue(run_id, "warning", "EXCEL_ROWS_INVALID", "shift_export", None, {"count": invalid_rows})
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
