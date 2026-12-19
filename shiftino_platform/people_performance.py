from .db import Database
from .report_dimensions import ATTENDANCE_JOIN_SQL, ATTENDANCE_OUTCOME_SQL, BOOKING_KIND_SQL, REPORT_BOOKING_SQL


def people_performance_rows(db: Database, date_from: str = "", date_to: str = "") -> list[dict]:
    conditions = [REPORT_BOOKING_SQL]
    args = []
    if date_from:
        conditions.append("s.start_at >= date(?)"); args.append(date_from)
    if date_to:
        conditions.append("s.start_at < date(?, '+1 day')"); args.append(date_to)
    join = "JOIN" if date_from or date_to else "LEFT JOIN"
    rows = db.rows(f"""WITH facts AS (
        SELECT r.source_user_id, substr(s.start_at, 1, 10) work_date,
            {BOOKING_KIND_SQL} kind, {ATTENDANCE_OUTCOME_SQL} outcome
        FROM reportable_shifts s JOIN shift_reservations r ON r.source_shift_id=s.source_shift_id
        {ATTENDANCE_JOIN_SQL} WHERE {' AND '.join(conditions)}
    ), totals AS (
        SELECT source_user_id,
            SUM(kind IS 'booked') reserved_count, SUM(kind IS 'canceled') canceled_count,
            COUNT(DISTINCT CASE WHEN kind='booked' THEN work_date END) reserved_days,
            SUM(outcome IS 'present') attended_count, SUM(outcome IS 'absent') absent_count
        FROM facts GROUP BY source_user_id
    )
    SELECT u.source_user_id,u.name,u.mobile,u.employee_code,
        COALESCE(f.reserved_days,0) reserved_days,
        COALESCE(f.reserved_count,0) reserved_count, COALESCE(f.canceled_count,0) canceled_count,
        COALESCE(f.attended_count,0) attended_count, COALESCE(f.absent_count,0) absent_count
    FROM users u {join} totals f ON f.source_user_id=u.source_user_id""", args)
    for row in rows:
        booked = row["reserved_count"]
        row["absence_rate"] = round(100 * row["absent_count"] / booked, 1) if booked else None
    rows.sort(key=lambda row: (
        row["absence_rate"] is None,
        -(row["absence_rate"] or 0),
        -int(row["reserved_count"] or 0),
        str(row["name"] or ""),
        str(row["source_user_id"] or ""),
    ))
    return rows
