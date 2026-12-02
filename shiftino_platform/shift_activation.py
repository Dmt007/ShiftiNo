from __future__ import annotations

from collections import defaultdict
from threading import Lock

from persiantools.jdatetime import JalaliDate

from .db import Database, now
from .report_dimensions import tehran_wall_time
from .sources import CdpClient, SourceError, flatten_pages


_ACTIVATING = Lock()


def _gregorian(template_stamp: str) -> str:
    day, clock = template_stamp.split(" ")
    date = JalaliDate(*(int(part) for part in day.split("/"))).to_gregorian()
    return f"{date.isoformat()} {clock}"


def save_batch(db: Database, rows_by_period: dict) -> int:
    with db.transaction() as conn:
        batch = conn.execute("INSERT INTO opening_batches(created_at) VALUES (?)", (now(),)).lastrowid
        conn.executemany("""INSERT INTO opening_shifts
            (batch_id,period,title,task,template_start,start_at,end_at) VALUES (?,?,?,?,?,?,?)""",
            ((batch, period, row[1], row[0], row[3], _gregorian(row[3]), _gregorian(row[4]))
             for period, rows in rows_by_period.items() for row in rows))
    return batch


def batches(db: Database) -> list[dict]:
    return db.rows("""SELECT b.id, COUNT(s.id) count, MIN(substr(template_start,1,10)) first_day,
        MAX(substr(template_start,1,10)) last_day FROM opening_batches b
        JOIN opening_shifts s ON s.batch_id=b.id GROUP BY b.id ORDER BY b.id DESC""")


def targets(db: Database, batch: int, period: str) -> list[dict]:
    if period not in {"all", "AM", "PM"}:
        raise ValueError("Choose AM, PM or both files.")
    if not db.scalar("SELECT COUNT(*) FROM opening_batches WHERE id=?", (batch,)):
        raise ValueError("This template batch was not found.")
    return db.rows("""SELECT * FROM opening_shifts WHERE batch_id=? AND (?='all' OR period=?)
        ORDER BY start_at,id""", (batch, period, period))


def activate(db: Database, batch: int, period: str, client: CdpClient) -> None:
    if not _ACTIVATING.acquire(blocking=False):
        raise SourceError("A shift activation is already running.", "ACTIVATION_BUSY")
    try:
        pending = [row for row in targets(db, batch, period) if row["status"] not in {"activated", "already_active"}]
        if not pending:
            return
        dates = [row["start_at"][:10] for row in pending]
        pages = client.pages("shifts", {"date_from": min(dates), "date_to": max(dates), "status": ""})
        matches = defaultdict(dict)
        for shift in flatten_pages(pages):
            if not isinstance(shift, dict) or not shift.get("id") or not shift.get("title") or not shift.get("start_date"):
                raise SourceError("Shiftino returned an incomplete shift list. Try the activation again.")
            key = (shift["title"], tehran_wall_time(shift["start_date"]))
            matches[key][str(shift["id"])] = shift
        for row in pending:
            candidates = matches[row["title"], row["start_at"]]
            sid = None
            if not candidates:
                status = "not_found"
            elif len(candidates) != 1:
                status = "ambiguous"
            else:
                sid, shift = next(iter(candidates.items()))
                if shift.get("task_name") != row["task"] or tehran_wall_time(shift.get("end_date")) != row["end_at"]:
                    status = "details_changed"
                else:
                    try:
                        status = client.activate_shift(shift)
                    except SourceError as exc:
                        with db.transaction() as conn:
                            conn.execute("UPDATE opening_shifts SET status='unconfirmed',message=?,shift_id=? WHERE id=?",
                                         (str(exc), sid, row["id"]))
                        raise
            with db.transaction() as conn:
                conn.execute("UPDATE opening_shifts SET status=?,message='',shift_id=? WHERE id=?",
                             (status, sid, row["id"]))
    finally:
        _ACTIVATING.release()
