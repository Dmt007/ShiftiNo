from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from threading import Lock
from time import monotonic, sleep

from persiantools.jdatetime import JalaliDate

from .capacity_opening import PERIOD_NAMES
from .db import Database, now
from .report_dimensions import TEHRAN, tehran_wall_time
from .sources import CdpClient, SourceError


_ACTIVATING = Lock()
_progress = None
_CONFIRMED = {"activated", "already_active"}
_BATCH_SHIFTS_SQL = """WITH batch_shifts AS (
    SELECT o.id,o.batch_id,o.period,o.title,o.task,o.template_start,o.start_at,o.end_at,o.message,o.shift_id,
        CASE WHEN s.canceled_at IS NOT NULL THEN 'canceled' ELSE o.status END status
    FROM opening_shifts o LEFT JOIN shifts s ON s.source_shift_id=o.shift_id
)"""


def _gregorian(template_stamp: str) -> str:
    day, clock = template_stamp.split(" ")
    date = JalaliDate(*(int(part) for part in day.split("/"))).to_gregorian()
    return f"{date.isoformat()} {clock}"


def save_batch(db: Database, rows_by_period: dict, *, workbooks=None, plans=()) -> int:
    with db.transaction() as conn:
        batch = conn.execute("INSERT INTO opening_batches(created_at) VALUES (?)", (now(),)).lastrowid
        conn.executemany("""INSERT INTO opening_shifts
            (batch_id,period,title,task,template_start,start_at,end_at) VALUES (?,?,?,?,?,?,?)""",
            ((batch, period, row[1], row[0], row[3], _gregorian(row[3]), _gregorian(row[4]))
             for period, rows in rows_by_period.items() for row in rows))
        conn.executemany("INSERT INTO opening_workbooks(batch_id,period,workbook) VALUES (?,?,?)",
                         ((batch, period, content) for period, content in (workbooks or {}).items()
                          if rows_by_period[period]))
        plans = list(plans)
        plans_by_period = {
            period: [row for row in plans if row.get("shift_code") == period]
            for period in PERIOD_NAMES
        }
        for period, period_plans in plans_by_period.items():
            if period_plans:
                db.write_plans(conn, period_plans, opening_batch_id=batch, opening_period=period)
    return batch


def batches(db: Database) -> list[dict]:
    rows = db.rows(f"""{_BATCH_SHIFTS_SQL} SELECT b.id,b.created_at,s.period,COUNT(*) count,
        SUM(s.status IN ('activated','already_active')) active, SUM(s.status='unconfirmed') unconfirmed,
        w.batch_id IS NOT NULL downloadable
        FROM opening_batches b JOIN batch_shifts s ON s.batch_id=b.id
        LEFT JOIN opening_workbooks w ON w.batch_id=b.id AND w.period=s.period
        GROUP BY b.id,s.period ORDER BY b.id DESC,s.period""")
    for row in rows:
        created = datetime.fromisoformat(row["created_at"]).astimezone(TEHRAN)
        row["name"] = f"{JalaliDate(created.date()):%Y/%m/%d} {created:%H:%M:%S} Â· {PERIOD_NAMES[row['period']]} Â· #{row['id']}"
        if row["unconfirmed"]:
            row["status"] = "Activation unconfirmed"
        elif row["active"] == row["count"]:
            row["status"] = "Active"
        else:
            row["status"] = "Partially active" if row["active"] else "Not activated"
    return rows


def delete_batch(db: Database, batch: int, period: str) -> None:
    if period not in PERIOD_NAMES:
        raise ValueError("Choose a Morning or Night batch.")
    if not _ACTIVATING.acquire(blocking=False):
        raise SourceError("A shift activation is already running.", "ACTIVATION_BUSY")
    try:
        with db.transaction() as conn:
            deleted = conn.execute("DELETE FROM opening_shifts WHERE batch_id=? AND period=?", (batch, period))
            if not deleted.rowcount:
                raise ValueError("This batch was not found.")
            conn.execute("DELETE FROM opening_workbooks WHERE batch_id=? AND period=?", (batch, period))
            conn.execute("DELETE FROM plans WHERE opening_batch_id=? AND opening_period=?", (batch, period))
            # Keep the generation ID reserved so stale tabs cannot act on a future batch.
    finally:
        _ACTIVATING.release()


def targets(db: Database, batch: int, period: str) -> list[dict]:
    if period not in {"all", "AM", "PM"}:
        raise ValueError("Choose Morning, Night or both files.")
    if not db.scalar("SELECT COUNT(*) FROM opening_batches WHERE id=?", (batch,)):
        raise ValueError("This template batch was not found.")
    return db.rows(f"""{_BATCH_SHIFTS_SQL} SELECT * FROM batch_shifts WHERE batch_id=? AND (?='all' OR period=?)
        ORDER BY start_at,id""", (batch, period, period))


def activation_progress(batch: int, period: str) -> dict | None:
    job = _progress
    if job is None or job["batch"] != batch or job["period"] not in (period, "all"):
        return None
    snapshot = job.copy()
    retry_at = snapshot.pop("retry_at")
    snapshot["retry_after"] = max(0, int(retry_at - monotonic() + 0.999))
    return snapshot


def _activate_pending(db: Database, client: CdpClient, pending: list[dict], job: dict) -> None:
    remaining = {row["id"]: row for row in pending}
    changed = {}
    canceled = {}
    wait_left = 180
    retries_left = 3

    def call(operation, *args):
        nonlocal wait_left, retries_left
        while True:
            try:
                return operation(*args)
            except SourceError as exc:
                delay = exc.retry_after
                if exc.code != "RATE_LIMITED" or not delay or delay > wait_left or not retries_left:
                    raise
                wait_left -= delay
                retries_left -= 1
                job["retry_at"] = monotonic() + delay
                try:
                    sleep(delay)
                finally:
                    job["retry_at"] = 0

    def save(row_id, status, sid=None, message=""):
        with db.transaction() as conn:
            conn.execute("UPDATE opening_shifts SET status=?,message=?,shift_id=? WHERE id=?",
                         (status, message, sid, row_id))
        remaining.pop(row_id)
        job["processed"] += 1
        if status in _CONFIRMED:
            job["active"] += 1

    def scan(first_day, last_day, *, recheck=False):
        params = {"date_from": first_day, "date_to": last_day, "status": ""}
        next_url = None
        for page in range(1, 501):
            job.update(page=page, pages=None, recheck=recheck)
            result = call(client.shift_page, params, page, next_url)
            last = result["last_page"]
            job["pages"] = last
            for row_id, matches in _page_matches(result["data"], remaining, first_day, last_day):
                row = remaining[row_id]
                candidates = {}
                for sid, shift in matches.items():
                    if shift.get("canceled_at"):
                        canceled[row_id] = sid
                    else:
                        candidates[sid] = shift
                if not candidates:
                    continue
                if len(candidates) != 1:
                    save(row_id, "ambiguous")
                    continue
                sid, shift = next(iter(candidates.items()))
                if shift.get("task_name") != row["task"] or tehran_wall_time(shift.get("end_date")) != row["end_at"]:
                    changed[row_id] = sid
                    continue
                try:
                    status = call(client.activate_shift, shift)
                except SourceError as exc:
                    save(row_id, "unconfirmed", sid, str(exc))
                    raise
                if status == "canceled":
                    canceled[row_id] = sid
                else:
                    save(row_id, status, sid)
            if not any(first_day <= row["start_at"][:10] <= last_day for row in remaining.values()) or page >= last:
                return page
            next_url = result.get("next_url")

    dates = [row["start_at"][:10] for row in pending]
    pages = scan(min(dates), max(dates))
    if pages > 1 or min(dates) != max(dates):
        for day in sorted({row["start_at"][:10] for row in remaining.values()}):
            scan(day, day, recheck=True)
    for row_id, row in list(remaining.items()):
        if row_id in changed:
            save(row_id, "details_changed", changed[row_id])
        elif row_id in canceled:
            save(row_id, "canceled", canceled[row_id])
        elif row["status"] == "unconfirmed":
            save(row_id, "unconfirmed", row["shift_id"], row["message"])
        else:
            save(row_id, "not_found")


def _page_matches(shifts: list, remaining: dict, first_day: str, last_day: str):
    matches = defaultdict(dict)
    for shift in shifts:
        if not isinstance(shift, dict) or not shift.get("id") or not shift.get("title") or not shift.get("start_date"):
            raise SourceError("Shiftino returned an incomplete shift list. Try the activation again.")
        start = tehran_wall_time(shift["start_date"])
        if start is None:
            raise SourceError("Shiftino returned a shift with an invalid start time.", "INCOMPLETE_SOURCE")
        key = (shift["title"], start)
        matches[key][str(shift["id"])] = shift
    for row_id, row in list(remaining.items()):
        if first_day <= row["start_at"][:10] <= last_day:
            candidates = matches.get((row["title"], row["start_at"]))
            if candidates:
                yield row_id, candidates


def activate(db: Database, batch: int, period: str, client: CdpClient) -> None:
    global _progress
    if not _ACTIVATING.acquire(blocking=False):
        raise SourceError("A shift activation is already running.", "ACTIVATION_BUSY")
    try:
        rows = targets(db, batch, period)
        if not rows:
            raise ValueError("This batch has no saved shifts to activate.")
        pending = [row for row in rows if row["status"] not in _CONFIRMED]
        if pending:
            active = len(rows) - len(pending)
            _progress = {"batch": batch, "period": period, "active": active, "processed": active, "total": len(rows),
                         "page": 1, "pages": None, "recheck": False, "retry_at": 0}
            _activate_pending(db, client, pending, _progress)
    finally:
        _progress = None
        _ACTIVATING.release()

