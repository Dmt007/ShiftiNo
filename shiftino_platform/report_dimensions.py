from datetime import datetime
from zoneinfo import ZoneInfo

from .keys import normalize_key_value

# Shiftino records shift starts in local wall time. Keep reporting periods consistent across views.
SHIFT_PERIOD_SQL = """
    CASE
        WHEN substr(s.start_at, 12, 5) BETWEEN '06:00' AND '08:59' THEN 'Day'
        WHEN substr(s.start_at, 12, 5) BETWEEN '15:00' AND '20:59' THEN 'Night'
        ELSE 'Other'
    END
"""
SHIFT_LOCATION_SQL = "report_location(s.location_name, s.location_code)"

PRESENT_STATUSES = {
    "present_full", "present_partial", "confirmed_full", "confirmed_partial",
    "in_progress", "partial", "full",
    "حضور جزئی", "حضور ناقص", "درحال حضور", "در حال حضور", "حضور کامل",
}
BOOKED_RESERVATION_STATUSES = {
    "reserved", "booked", "confirmed", "completed", "approved",
    "رزرو شده", "تایید شده", "تأیید شده", "تکمیل شده",
}
CANCELED_RESERVATION_STATUSES = {"canceled", "cancelled", "لغو شده", "لغوشده"}
ABSENT_STATUSES = {"absent", "عدم حضور", "غیبت"}
PENDING_STATUSES = {"pending", "در انتظار"}
TEHRAN = ZoneInfo("Asia/Tehran")


def tehran_wall_time(value: str | None) -> str | None:
    try:
        timestamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if timestamp.tzinfo is not None:
        timestamp = timestamp.astimezone(TEHRAN).replace(tzinfo=None)
    return timestamp.isoformat(sep=" ")


def booking_kind(status: object) -> str | None:
    status = normalize_key_value(status)
    if status in BOOKED_RESERVATION_STATUSES:
        return "booked"
    if status in CANCELED_RESERVATION_STATUSES:
        return "canceled"
    return None


def counts_as_booked(status: object) -> bool:
    return booking_kind(status) == "booked"


def attendance_outcome(status: str | None, raw: str | None, end_at: str | None,
                       now: datetime | str, observed_at: str | None) -> str | None:
    status = normalize_key_value(raw or status)
    if status in PRESENT_STATUSES:
        return "present"
    if status in ABSENT_STATUSES:
        return "absent"
    if status in PENDING_STATUSES and end_at and observed_at:
        try:
            end = datetime.fromisoformat(end_at)
            observed = datetime.fromisoformat(observed_at)
        except (TypeError, ValueError):
            return None
        if end.tzinfo is None:
            end = end.replace(tzinfo=TEHRAN)
        if observed.tzinfo is None:
            observed = observed.replace(tzinfo=TEHRAN)
        current = datetime.fromisoformat(now) if isinstance(now, str) else now
        if current.tzinfo is None:
            current = current.replace(tzinfo=TEHRAN)
        if end <= min(observed, current):
            return "absent"
    return None


BOOKING_KIND_SQL = "report_booking_kind(r.status)"
ATTENDANCE_RAW_SQL = "CASE WHEN json_valid(a.source_payload) THEN json_extract(a.source_payload,'$.attendance_status_raw') END"
ATTENDANCE_OBSERVED_SQL = """CASE
    WHEN json_valid(a.source_payload) THEN CASE
        WHEN json_type(a.source_payload,'$.attendance_exported_at') IS NOT NULL
        THEN json_extract(a.source_payload,'$.attendance_exported_at')
        ELSE a.observed_at END
    ELSE a.observed_at END"""
def attendance_outcome_sql(as_of: str) -> str:
    return f"""CASE WHEN {BOOKING_KIND_SQL}='booked' THEN
        report_attendance_outcome(a.status, {ATTENDANCE_RAW_SQL}, s.end_at, {as_of}, {ATTENDANCE_OBSERVED_SQL})
    END"""


ATTENDANCE_OUTCOME_SQL = attendance_outcome_sql("strftime('%Y-%m-%dT%H:%M:%SZ','now')")
UNIQUE_REAL_SHIFT_SQL = """(SELECT COUNT(*) FROM shifts other
    WHERE other.shift_core_key={shift}.shift_core_key AND other.canceled_at IS NULL
      AND other.source_shift_id NOT LIKE 'excel-shift:%')=1"""

WORKBOOK_BOOKING_ID_SQL = "COALESCE(r.workbook_reservation_id,r.source_reservation_id)"

REPORT_BOOKING_SQL = f"""(r.source_shift_id NOT LIKE 'excel-shift:%' OR NOT EXISTS (
    SELECT 1 FROM shift_reservations canonical
    JOIN shifts real ON real.source_shift_id=canonical.source_shift_id
    WHERE canonical.workbook_reservation_id={WORKBOOK_BOOKING_ID_SQL}
      AND canonical.source_user_id=r.source_user_id
      AND real.source_shift_id NOT LIKE 'excel-shift:%' AND real.canceled_at IS NULL
    UNION ALL
    SELECT 1 FROM shift_reservations canonical
    JOIN shifts real ON real.source_shift_id=canonical.source_shift_id
    WHERE canonical.source_reservation_id={WORKBOOK_BOOKING_ID_SQL}
      AND canonical.source_user_id=r.source_user_id
      AND real.source_shift_id NOT LIKE 'excel-shift:%' AND real.canceled_at IS NULL
    UNION ALL
    SELECT 1 FROM shifts real
    CROSS JOIN shift_reservations canonical ON canonical.source_shift_id=real.source_shift_id
    WHERE real.shift_core_key=s.shift_core_key AND canonical.source_user_id=r.source_user_id
      AND real.source_shift_id NOT LIKE 'excel-shift:%' AND real.canceled_at IS NULL
      AND {UNIQUE_REAL_SHIFT_SQL.format(shift="real")}
)) AND (r.workbook_reservation_id IS NOT NULL OR NOT EXISTS (
    SELECT 1 FROM shift_reservations verified
    JOIN users person ON person.source_user_id=verified.source_user_id
    JOIN users alias ON alias.source_user_id=r.source_user_id
    WHERE verified.source_shift_id=r.source_shift_id
      AND verified.source_user_id<>r.source_user_id
      AND verified.workbook_reservation_id IS NOT NULL
      AND report_booking_kind(verified.status)='booked'
      AND person.employee_code<>'' AND person.mobile<>''
      AND person.employee_code=COALESCE(json_extract(r.source_payload,'$.user_employee_code'),alias.employee_code)
      AND person.mobile=COALESCE(json_extract(r.source_payload,'$.user_mobile'),alias.mobile)
))"""
ATTENDANCE_JOIN_SQL = f"""LEFT JOIN attendance_events a ON a.id=COALESCE(
    (SELECT ae.id FROM attendance_events ae
        WHERE ae.source_shift_id=r.source_shift_id AND ae.source_user_id=r.source_user_id),
    (SELECT MIN(ae.id) FROM shifts legacy JOIN attendance_events ae ON ae.source_shift_id=legacy.source_shift_id
        JOIN shift_reservations legacy_booking ON legacy_booking.source_shift_id=legacy.source_shift_id
          AND legacy_booking.source_user_id=ae.source_user_id AND report_booking_kind(legacy_booking.status)='booked'
        WHERE s.source_shift_id NOT LIKE 'excel-shift:%' AND legacy.source_shift_id LIKE 'excel-shift:%'
          AND legacy.canceled_at IS NULL AND legacy.shift_core_key=s.shift_core_key
          AND ae.source_user_id=r.source_user_id AND {UNIQUE_REAL_SHIFT_SQL.format(shift="s")}
        HAVING COUNT(*)=1),
    (SELECT MIN(ae.id) FROM attendance_events ae
        WHERE ae.shift_key=s.shift_key AND ae.source_user_id=r.source_user_id
          AND ae.source_shift_id IS NULL
          AND NOT EXISTS (SELECT 1 FROM shifts other WHERE other.shift_key=s.shift_key
              AND other.source_shift_id<>s.source_shift_id AND other.canceled_at IS NULL)
        HAVING COUNT(*)=1),
    (SELECT MIN(ae.id) FROM attendance_events ae
        WHERE ae.shift_core_key=s.shift_core_key AND ae.source_user_id=r.source_user_id
          AND ae.source_shift_id IS NULL
          AND NOT EXISTS (SELECT 1 FROM shifts other WHERE other.shift_core_key=s.shift_core_key
              AND other.source_shift_id<>s.source_shift_id AND other.canceled_at IS NULL)
        HAVING COUNT(*)=1)
)"""
