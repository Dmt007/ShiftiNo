from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from threading import Lock

from persiantools.jdatetime import JalaliDate

from .capacity_opening import PERIOD_NAMES
from .db import Database, now
from .report_dimensions import TEHRAN, tehran_wall_time
from .sources import CdpClient, SourceError, flatten_pages


_ACTIVATING = Lock()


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
        db.write_plans(conn, plans)
    return batch


def batches(db: Database) -> list[dict]:
    rows = db.rows("""SELECT b.id,b.created_at,s.period,COUNT(*) count,
        SUM(s.status IN ('activated','already_active')) active, SUM(s.status='unconfirmed') unconfirmed,
        w.batch_id IS NOT NULL downloadable
        FROM opening_batches b JOIN opening_shifts s ON s.batch_id=b.id
        LEFT JOIN opening_workbooks w ON w.batch_id=b.id AND w.period=s.period
        GROUP BY b.id,s.period ORDER BY b.id DESC,s.period""")
    for row in rows:
        created = datetime.fromisoformat(row["created_at"]).astimezone(TEHRAN)
        row["name"] = f"{JalaliDate(created.date()):%Y/%m/%d} · {PERIOD_NAMES[row['period']]} · #{row['id']}"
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
            # Keep the generation ID reserved so stale tabs cannot act on a future batch.
    finally:
        _ACTIVATING.release()


def targets(db: Database, batch: int, period: str) -> list[dict]:
    if period not in {"all", "AM", "PM"}:
        raise ValueError("Choose Morning, Night or both files.")
    if not db.scalar("SELECT COUNT(*) FROM opening_batches WHERE id=?", (batch,)):
        raise ValueError("This template batch was not found.")
    return db.rows("""SELECT * FROM opening_shifts WHERE batch_id=? AND (?='all' OR period=?)
        ORDER BY start_at,id""", (batch, period, period))


def activate(db: Database, batch: int, period: str, client: CdpClient) -> None:
    if not _ACTIVATING.acquire(blocking=False):
        raise SourceError("A shift activation is already running.", "ACTIVATION_BUSY")
    try:
        rows = targets(db, batch, period)
        if not rows:
            raise ValueError("This batch has no saved shifts to activate.")
        pending = [row for row in rows if row["status"] not in {"activated", "already_active"}]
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
