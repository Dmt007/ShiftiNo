from __future__ import annotations

import hashlib
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from .db import Database, dumps, now
from .keys import shift_core_key, shift_key
from .locations import known_location
from .report_dimensions import counts_as_booked
from .sources import SourceError, flatten_pages
from .user_directory import import_directory
from .quests import _apply_event_connection
from .quests import _apply_event_connection


PENDING_PAYMENT_STATUSES = {"pending_payment", "در انتظار پرداخت"}


def first(item: dict[str, Any], *names: str, default: Any = None) -> Any:
    for name in names:
        if name in item and item[name] is not None:
            return item[name]
    return default


def truth(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, str):
        return int(value.lower() in {"1", "true", "yes", "active", "فعال"})
    return int(bool(value))


def parse_datetime(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def stable_id(prefix: str, values: list[Any]) -> str:
    raw = "|".join("" if value is None else str(value) for value in values)
    return f"{prefix}:{hashlib.sha256(raw.encode('utf-8')).hexdigest()}"

def require(item: dict[str, Any], key: str, value: Any, db: Database, run_id: int, entity: str) -> bool:
    if value in (None, ""):
        db.issue(run_id, "blocking", f"{entity.upper()}_MISSING_{key.upper()}", entity, str(first(item, "id", "uuid", "code", default="")), item)
        return False
    return True


def resolve_shift_keys(db: Database, shift_id: Any, payload: dict[str, Any]) -> tuple[str | None, str | None]:
    """Resolve the full canonical key and address-free fallback for a source row."""
    source_id = str(shift_id) if shift_id not in (None, "") else None
    if source_id:
        row = db.conn.execute("SELECT shift_key,shift_core_key FROM shifts WHERE source_shift_id=?", (source_id,)).fetchone()
        if row and row[0]:
            return row[0], row[1]
    title = first(payload, "title", default="")
    start = first(payload, "start_date", "start_at", "start")
    end = first(payload, "end_date", "end_at", "end")
    task = first(payload, "task_name", "task_id", "task")
    address = first(payload, "location_address", "address", "place_address", default="")
    full = shift_key(title, start, end, address, task) if payload else None
    core = shift_core_key(title, start, end, task) if payload else None
    if core:
        matches = db.rows("SELECT shift_key,shift_core_key FROM shifts WHERE shift_core_key=?", (core,))
        if len(matches) == 1:
            return matches[0]["shift_key"], core
    return full, core


def start_run(db: Database, source: str, batch_id: str | None, params: dict[str, Any]) -> tuple[int, str]:
    run_id = db.create_run(source, batch_id or str(uuid.uuid4()), params.get("date_from"), params.get("date_to"))
    owner = f"{os.getpid()}:{run_id}:{uuid.uuid4().hex[:8]}"
    lock_key = f"{source}:{params.get('date_from','')}:{params.get('date_to','')}"
    if not db.acquire_lock(lock_key, source, owner):
        db.finish_run(run_id, "failed", 0, 0, 0, "An overlapping run is already active", "RUN_ALREADY_ACTIVE")
        raise SourceError(f"An overlapping run is already active for {source}", "RUN_ALREADY_ACTIVE")
    return run_id, owner


def load_pages(db: Database, run_id: int, source: str, client: Any, params: dict[str, Any]) -> tuple[list[dict[str, Any]], int, int | None, bool]:
    pages = client.pages(source, params)
    last_snapshot = None
    retry_count = 0
    complete = False
    for page in pages:
        if not isinstance(page, dict):
            page = {"data": page}
        retry_count = max(retry_count, int(page.get("retry_count", 0) or 0))
        last_snapshot = db.snapshot(
            run_id,
            source,
            str(page.get("request_url", f"fixture://{source}")),
            page.get("request_params", params),
            page.get("page"),
            page.get("raw_payload", page),
            str(page.get("payload_type", "json")),
            bool(page.get("source_complete", False)),
        )
        complete = bool(page.get("source_complete", False))
    db.conn.commit()
    if not complete and not (source == "shift_reservations" and not params.get("shift_ids") and not pages):
        raise SourceError("Shiftino returned an incomplete set of pages.", "INCOMPLETE_SOURCE", retry_count)
    return pages, retry_count, last_snapshot, complete


def finish(
    db: Database,
    run_id: int,
    owner: str,
    lock_key: str,
    source: str,
    pages: list[Any],
    rows: list[Any],
    written: int,
    error: str | None = None,
    error_code: str | None = None,
    retry_count: int = 0,
    last_snapshot_id: int | None = None,
) -> dict[str, Any]:
    blocking = int(db.scalar("SELECT COUNT(*) FROM data_quality_issues WHERE sync_run_id=? AND severity='blocking'", (run_id,)) or 0)
    status = "failed" if error else ("partial" if blocking else "succeeded")
    message = error or (f"{blocking} blocking data issues. See Quality issues for details." if blocking else None)
    db.finish_run(run_id, status, len(pages), len(rows), written, message, error_code, retry_count, last_snapshot_id if status == "succeeded" else None)
    db.release_lock(lock_key, owner)
    result = {"run_id": run_id, "source": source, "status": status, "pages": len(pages), "rows_read": len(rows), "rows_written": written, "blocking_issues": blocking, "retry_count": retry_count}
    if error_code:
        result.update(error_code=error_code, error=message)
    return result


def run_job(
    db: Database,
    source: str,
    client: Any,
    params: dict[str, Any] | None,
    batch_id: str | None,
    processor: Callable[[Database, int, list[Any], bool, bool], int],
) -> dict[str, Any]:
    params = dict(params or {})
    dry_run = bool(params.get("dry_run", False))
    try:
        run_id, owner = start_run(db, source, batch_id, params)
    except SourceError as exc:
        return {"source": source, "status": "failed", "error_code": exc.code, "error": str(exc)}
    lock_key = f"{source}:{params.get('date_from','')}:{params.get('date_to','')}"
    pages: list[dict[str, Any]] = []
    rows: list[Any] = []
    retry_count = 0
    last_snapshot_id = None
    complete = False
    try:
        source_params = {key: value for key, value in params.items() if key not in {"dry_run", "batch_id"}}
        pages, retry_count, last_snapshot_id, complete = load_pages(db, run_id, source, client, source_params)
        rows = flatten_pages(pages)
        written = processor(db, run_id, rows, complete, dry_run)
        db.conn.commit()
        return finish(db, run_id, owner, lock_key, source, pages, rows, written, retry_count=retry_count, last_snapshot_id=last_snapshot_id)
    except SourceError as exc:
        db.conn.rollback()
        db.issue(run_id, "blocking", exc.code, source, None, {"error": str(exc)})
        db.conn.commit()
        return finish(db, run_id, owner, lock_key, source, pages, rows, 0, str(exc), exc.code, max(retry_count, exc.retry_count), last_snapshot_id)
    except Exception as exc:
        db.conn.rollback()
        db.issue(run_id, "blocking", "JOB_FAILED", source, None, {"error": str(exc)})
        db.conn.commit()
        return finish(db, run_id, owner, lock_key, source, pages, rows, 0, str(exc), "JOB_FAILED", retry_count, last_snapshot_id)


def _write_history(db: Database, entity_type: str, key: str, payload: Any, run_id: int, dry_run: bool) -> None:
    if not dry_run:
        db.record_history(entity_type, key, payload, run_id)


def _parse_capacity(item: dict[str, Any], db: Database, run_id: int, sid: str) -> tuple[int, int] | None:
    try:
        capacity = int(first(item, "total_capacity", "capacity", default=0) or 0)
        booked = int(first(item, "booked_count", "booked", "reserved", default=0) or 0)
    except (TypeError, ValueError):
        db.issue(run_id, "blocking", "SHIFT_CAPACITY_NOT_INTEGER", "shift", sid, item)
        return None
    if capacity < 0 or booked < 0:
        db.issue(run_id, "blocking", "SHIFT_CAPACITY_INVALID", "shift", sid, {"capacity": capacity, "booked": booked})
        return None
    if booked > capacity:
        db.issue(run_id, "warning", "SHIFT_OVER_CAPACITY", "shift", sid, {"capacity": capacity, "booked": booked})
    return capacity, booked


def sync_shifts(db: Database, client: Any, params: dict[str, Any] | None = None, batch_id: str | None = None) -> dict[str, Any]:
    def process(db: Database, run_id: int, rows: list[Any], complete: bool, dry_run: bool) -> int:
        unique: dict[str, dict[str, Any]] = {}
        for item in rows:
            if isinstance(item, dict):
                sid = first(item, "id", "uuid", "shift_id")
                if sid is not None:
                    unique[str(sid)] = item
        written = 0
        for sid, item in unique.items():
            start = first(item, "start_date", "start", "start_at")
            end = first(item, "end_date", "end", "end_at")
            title = first(item, "title", default="")
            if not (require(item, "id", sid, db, run_id, "shift") and require(item, "start", start, db, run_id, "shift") and require(item, "end", end, db, run_id, "shift") and require(item, "title", title, db, run_id, "shift")):
                continue
            start_dt, end_dt = parse_datetime(start), parse_datetime(end)
            if not start_dt or not end_dt:
                db.issue(run_id, "blocking", "SHIFT_TIME_INVALID", "shift", sid, {"start": start, "end": end})
                continue
            if end_dt <= start_dt:
                db.issue(run_id, "blocking", "SHIFT_TIME_ORDER_INVALID", "shift", sid, {"start": start, "end": end})
                continue
            parsed = _parse_capacity(item, db, run_id, sid)
            if parsed is None:
                continue
            capacity, booked = parsed
            active = truth(first(item, "is_active", "active", default=False)) or 0
            canceled = first(item, "canceled_at", "canceled")
            address = first(item, "location_address", "address", "place_address")
            location = first(item, "location", "place", "hub", "location_name", "location_code")
            if isinstance(location, dict):
                location_name = first(location, "name", "title", "label")
                location_code = first(location, "code", "slug", "id")
            else:
                location_name, location_code = (str(location) if location else None), None
            address_text = str(address or "")
            task_value = first(item, "task_name", "task", "task_id")
            key = shift_key(title, start, end, address_text, task_value)
            core_key = shift_core_key(title, start, end, task_value)
            site = known_location(address)
            if not site and ("منطقه ۱۸" in address_text or "منطقه 18" in address_text):
                site = ("Zarand", "Z")
            site = site or known_location(location_name or title)
            if site:
                location_name, location_code = site
            if active and canceled:
                db.issue(run_id, "warning", "SHIFT_ACTIVE_AND_CANCELED", "shift", sid, item)
            payload = dict(item)
            _write_history(db, "shift", sid, payload, run_id, dry_run)
            if not dry_run:
                stamp = now()
                db.conn.execute(
                    """INSERT INTO shifts(source_shift_id,task_id,task_name,title,start_at,end_at,total_capacity,booked_count,is_active,canceled_at,first_seen_at,last_seen_at,sync_run_id,source_payload,location_code,location_name,shift_key,shift_core_key)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(source_shift_id) DO UPDATE SET task_id=excluded.task_id,task_name=excluded.task_name,title=excluded.title,start_at=excluded.start_at,end_at=excluded.end_at,total_capacity=excluded.total_capacity,booked_count=excluded.booked_count,is_active=excluded.is_active,canceled_at=excluded.canceled_at,last_seen_at=excluded.last_seen_at,sync_run_id=excluded.sync_run_id,source_payload=excluded.source_payload,location_code=excluded.location_code,location_name=excluded.location_name,shift_key=excluded.shift_key,shift_core_key=excluded.shift_core_key""",
                    (sid, first(item, "task_id"), first(item, "task_name", "task"), str(title), str(start), str(end), capacity, booked, active, canceled, stamp, stamp, run_id, dumps(item), location_code, location_name, key, core_key),
                )
            written += 1
        return written

    return run_job(db, "shifts", client, params, batch_id, process)


def sync_user_groups(db: Database, client: Any, params: dict[str, Any] | None = None, batch_id: str | None = None) -> dict[str, Any]:
    def process(db: Database, run_id: int, rows: list[Any], complete: bool, dry_run: bool) -> int:
        groups: dict[str, tuple[dict[str, Any], list[dict[str, Any]]]] = {}
        directory: dict[str, dict[str, Any]] = {}
        for item in rows:
            if not isinstance(item, dict):
                continue
            if "__users_directory" in item:
                for user in item["__users_directory"] or []:
                    if isinstance(user, dict):
                        key = first(user, "id", "user_id", "source_user_id", "mobile")
                        if key is not None:
                            directory[str(key)] = user
                continue
            group = first(item, "group", default=item)
            if not isinstance(group, dict):
                continue
            gid = first(group, "id", "group_id")
            if gid is None:
                db.issue(run_id, "blocking", "USER_GROUP_MISSING_ID", "user_group", None, item)
                continue
            members = first(item, "members", "assignedUsers", "users", default=[])
            groups[str(gid)] = (group, [m for m in members if isinstance(m, dict)])
        written = 0
        observed: dict[str, set[str]] = {}
        for gid, (group, members) in groups.items():
            name = first(group, "name", default="")
            if not require(group, "name", name, db, run_id, "user_group"):
                continue
            group_payload = dict(group)
            _write_history(db, "user_group", gid, group_payload, run_id, dry_run)
            if not dry_run:
                stamp = now()
                db.conn.execute("""INSERT INTO user_groups(source_group_id,name,is_active,first_seen_at,last_seen_at,sync_run_id,source_payload) VALUES(?,?,?,?,?,?,?)
                  ON CONFLICT(source_group_id) DO UPDATE SET name=excluded.name,is_active=excluded.is_active,last_seen_at=excluded.last_seen_at,sync_run_id=excluded.sync_run_id,source_payload=excluded.source_payload""", (gid, str(name), truth(first(group, "is_active", "active", default=True)) or 0, stamp, stamp, run_id, dumps(group_payload)))
            observed[gid] = set()
            for raw_user in members:
                user = dict(raw_user)
                directory_user = directory.get(str(first(user, "id", "user_id", "source_user_id", "mobile")), {})
                merged = {**directory_user, **user}
                uid = first(merged, "id", "user_id", "source_user_id", "mobile")
                if uid is None:
                    db.issue(run_id, "warning", "USER_ID_MISSING", "user_group_member", gid, user)
                    continue
                uid = str(uid)
                observed[gid].add(uid)
                _write_history(db, "user", uid, merged, run_id, dry_run)
                _write_history(db, "membership", f"{gid}:{uid}", {"group_id": gid, "user_id": uid, **merged}, run_id, dry_run)
                if not dry_run:
                    stamp = now()
                    db.conn.execute("""INSERT INTO users(source_user_id,name,mobile,employee_code,gender,is_active,first_seen_at,last_seen_at,sync_run_id,source_payload) VALUES(?,?,?,?,?,?,?,?,?,?)
                      ON CONFLICT(source_user_id) DO UPDATE SET name=COALESCE(excluded.name,users.name),
                        mobile=COALESCE(excluded.mobile,users.mobile),employee_code=COALESCE(excluded.employee_code,users.employee_code),
                        gender=COALESCE(excluded.gender,users.gender),is_active=COALESCE(excluded.is_active,users.is_active),
                        last_seen_at=excluded.last_seen_at,sync_run_id=excluded.sync_run_id,source_payload=excluded.source_payload""",
                        (uid, first(merged, "name"), first(merged, "mobile", "phone"), first(merged, "employee_code"),
                         first(merged, "gender", "gender_label"), truth(first(merged, "is_active", "active")), stamp, stamp, run_id, dumps(merged)))
                    db.conn.execute("""INSERT INTO user_group_memberships(source_group_id,source_user_id,assigned_at,is_current,observed_at,sync_run_id) VALUES(?,?,?,?,?,?)
                      ON CONFLICT(source_group_id,source_user_id) DO UPDATE SET is_current=1,removed_at=NULL,observed_at=excluded.observed_at,sync_run_id=excluded.sync_run_id""", (gid, uid, first(merged, "assigned_at", "added_at"), 1, stamp, run_id))
                written += 1
        if complete and not dry_run:
            for gid, user_ids in observed.items():
                current = db.rows("SELECT source_user_id FROM user_group_memberships WHERE source_group_id=? AND is_current=1", (gid,))
                for row in current:
                    if row["source_user_id"] not in user_ids:
                        db.conn.execute("UPDATE user_group_memberships SET is_current=0,removed_at=?,observed_at=?,sync_run_id=? WHERE source_group_id=? AND source_user_id=?", (now(), now(), run_id, gid, row["source_user_id"]))
        return written

    return run_job(db, "user_groups", client, params, batch_id, process)


def sync_attendance(db: Database, client: Any, params: dict[str, Any] | None = None, batch_id: str | None = None) -> dict[str, Any]:
    def process(db: Database, run_id: int, rows: list[Any], complete: bool, dry_run: bool) -> int:
        written = 0
        for item in rows:
            if not isinstance(item, dict):
                db.issue(run_id, "blocking", "ATTENDANCE_NOT_OBJECT", "attendance", None, {"value": item})
                continue
            uid = first(item, "user_id", "source_user_id", "employee_id", "user", default="")
            user_payload = item.get("user") if isinstance(item.get("user"), dict) else {}
            if isinstance(uid, dict):
                uid = first(uid, "id", "user_id", "source_user_id")
            shift_id = first(item, "shift_id", "source_shift_id")
            shift_payload = item.get("shift") if isinstance(item.get("shift"), dict) else {}
            attendance_shift_key, attendance_core_key = resolve_shift_keys(db, shift_id, shift_payload)
            event_type = str(first(item, "event_type", "type", "action", default="")).lower()
            event_at = first(item, "event_at", "timestamp", "created_at", "time")
            if not event_at and first(item, "checked_in_at"):
                event_type, event_at = "check_in", first(item, "checked_in_at")
            elif not event_at and first(item, "checked_out_at"):
                event_type, event_at = "check_out", first(item, "checked_out_at")
            if not event_type:
                event_type = "unknown"
            if not dry_run and user_payload and uid:
                stamp = now()
                db.conn.execute("""INSERT INTO users(source_user_id,name,mobile,employee_code,gender,is_active,first_seen_at,last_seen_at,sync_run_id,source_payload)
                    VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(source_user_id) DO UPDATE SET name=COALESCE(excluded.name,users.name),mobile=COALESCE(excluded.mobile,users.mobile),employee_code=COALESCE(excluded.employee_code,users.employee_code),last_seen_at=excluded.last_seen_at,sync_run_id=excluded.sync_run_id,source_payload=excluded.source_payload""",
                    (str(uid), first(user_payload, "name"), first(user_payload, "mobile", "phone"), first(user_payload, "employee_code", "personnel_code"), first(user_payload, "gender"), truth(first(user_payload, "is_active", "active")), stamp, stamp, run_id, dumps(user_payload)))
            if not (require(item, "user_id", uid, db, run_id, "attendance") and require(item, "event_at", event_at, db, run_id, "attendance")):
                continue
            if not parse_datetime(event_at):
                if first(item, "checked_in_at"):
                    event_type, event_at = "check_in", first(item, "checked_in_at")
                elif first(item, "checked_out_at"):
                    event_type, event_at = "check_out", first(item, "checked_out_at")
                else:
                    db.issue(run_id, "blocking", "ATTENDANCE_TIME_INVALID", "attendance", str(uid), item)
                    continue
            if event_type not in {"check_in", "check_out"}:
                db.issue(run_id, "warning", "ATTENDANCE_EVENT_TYPE_UNKNOWN", "attendance", str(uid), {"event_type": event_type, "payload": item})
            if db.scalar("SELECT COUNT(*) FROM users WHERE source_user_id=?", (str(uid),)) == 0:
                db.issue(run_id, "warning", "ATTENDANCE_USER_NOT_FOUND", "attendance", str(uid), item)
            if shift_id and db.scalar("SELECT COUNT(*) FROM shifts WHERE source_shift_id=?", (str(shift_id),)) == 0:
                db.issue(run_id, "warning", "ATTENDANCE_SHIFT_NOT_FOUND", "attendance", str(shift_id), item)
            eid = first(item, "id", "event_id", "attendance_id") or stable_id("attendance", [uid, shift_id, event_type, event_at])
            _write_history(db, "attendance", str(eid), item, run_id, dry_run)
            if not dry_run:
                if shift_id:
                    db.conn.execute("DELETE FROM attendance_events WHERE source_user_id=? AND source_shift_id=?", (str(uid), str(shift_id)))
                db.conn.execute("""INSERT INTO attendance_events(source_event_id,source_user_id,source_shift_id,event_type,event_at,status,observed_at,sync_run_id,source_payload,shift_key,shift_core_key) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                  ON CONFLICT(source_event_id) DO UPDATE SET source_user_id=excluded.source_user_id,source_shift_id=excluded.source_shift_id,event_type=excluded.event_type,event_at=excluded.event_at,status=excluded.status,observed_at=excluded.observed_at,sync_run_id=excluded.sync_run_id,source_payload=excluded.source_payload,shift_key=excluded.shift_key,shift_core_key=excluded.shift_core_key""", (str(eid), str(uid), str(shift_id) if shift_id else None, event_type, str(event_at), first(item, "attendance_status", "status"), now(), run_id, dumps(item), attendance_shift_key, attendance_core_key))
                _apply_event_connection(db.conn, source_event_id=str(eid), source_user_id=str(uid),
                                        event_type="attendance_confirmed", event_at=str(event_at),
                                        status=first(item, "attendance_status", "status"))
                if first(item, "attendance_status", "status") in {"present", "present_full", "present_partial"}:
                    _apply_event_connection(db.conn, source_event_id=f"completed:{eid}", source_user_id=str(uid),
                                            event_type="shift_completed", event_at=str(event_at), status="completed")
                if shift_id:
                    rid = first(item, "reservation_id", "booking_id", "id") or stable_id("reservation", [shift_id, uid])
                    db.conn.execute("""INSERT INTO shift_reservations(source_reservation_id,source_shift_id,source_user_id,status,reserved_at,canceled_at,observed_at,sync_run_id,source_payload,shift_key,shift_core_key)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(source_shift_id,source_user_id) DO UPDATE SET source_reservation_id=excluded.source_reservation_id,status=excluded.status,reserved_at=excluded.reserved_at,canceled_at=excluded.canceled_at,observed_at=excluded.observed_at,sync_run_id=excluded.sync_run_id,source_payload=excluded.source_payload,shift_key=excluded.shift_key,shift_core_key=excluded.shift_core_key""", (str(rid), str(shift_id), str(uid), str(first(item, "status", "reservation_status", default="reserved")), first(item, "booked_at", "reserved_at"), first(item, "canceled_at"), now(), run_id, dumps(item), attendance_shift_key, attendance_core_key))
            written += 1
        return written

    return run_job(db, "attendance", client, params, batch_id, process)


def sync_reservations(db: Database, client: Any, params: dict[str, Any] | None = None, batch_id: str | None = None) -> dict[str, Any]:
    params = dict(params or {})
    if "shift_ids" not in params:
        where, args = ["canceled_at IS NULL", "source_shift_id NOT LIKE 'excel-shift:%'"], []
        if params.get("date_from"):
            where.append("date(start_at) >= date(?)"); args.append(params["date_from"])
        if params.get("date_to"):
            where.append("date(start_at) <= date(?)"); args.append(params["date_to"])
        params["shift_ids"] = [row["source_shift_id"] for row in db.rows(f"SELECT source_shift_id FROM shifts WHERE {' AND '.join(where)} ORDER BY start_at", args)]

    def process(db: Database, run_id: int, rows: list[Any], complete: bool, dry_run: bool) -> int:
        observed: dict[str, set[str]] = {str(sid): set() for sid in params.get("shift_ids", [])}
        reservations: dict[tuple[str, str], tuple[str, Any, dict]] = {}
        invalid_shifts: set[str] = set()
        detail_counts = {
            str(row["requested_shift_id"]): (str(row["detail_shift_id"]), row["booked_count"], row["count_type"])
            for row in db.rows("""SELECT json_extract(request_params,'$.shift_id') requested_shift_id,
                    json_extract(payload_json,'$.shift.id') detail_shift_id,
                    json_extract(payload_json,'$.shift.booked_count') booked_count,
                    json_type(payload_json,'$.shift.booked_count') count_type
                FROM raw_source_snapshots WHERE sync_run_id=? AND is_complete=1
                    AND json_type(payload_json,'$.shift.booked_count') IS NOT NULL""", (run_id,))
        }
        for item in rows:
            if not isinstance(item, dict):
                continue
            sid = first(item, "shift_id", "source_shift_id")
            uid = first(item, "user_id", "source_user_id", "employee_id", "user")
            if not (require(item, "shift_id", sid, db, run_id, "reservation") and require(item, "user_id", uid, db, run_id, "reservation")):
                if sid is not None:
                    invalid_shifts.add(str(sid))
                continue
            sid, uid = str(sid), str(uid)
            status = str(first(item, "status", default="reserved")).strip().casefold()
            canceled_at = first(item, "canceled_at", "cancelled_at")
            if canceled_at or status in {"canceled", "cancelled", "لغو شده", "لغوشده"}:
                status = "canceled"
            key = (sid, uid)
            previous = reservations.get(key)
            # The source includes old canceled bookings alongside a person's current booking.
            if previous is None or (previous[0] == "canceled" and status != "canceled"):
                reservations[key] = (status, canceled_at, item)

        for (sid, uid), (status, canceled_at, item) in reservations.items():
            user_payload = item.get("user") if isinstance(item.get("user"), dict) else {}
            if not dry_run and user_payload:
                stamp = now()
                db.conn.execute("""INSERT INTO users(source_user_id,name,mobile,employee_code,gender,is_active,first_seen_at,last_seen_at,sync_run_id,source_payload)
                    VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(source_user_id) DO UPDATE SET
                    name=COALESCE(excluded.name,users.name),mobile=COALESCE(excluded.mobile,users.mobile),employee_code=COALESCE(excluded.employee_code,users.employee_code),gender=COALESCE(excluded.gender,users.gender),last_seen_at=excluded.last_seen_at,sync_run_id=excluded.sync_run_id,source_payload=excluded.source_payload""",
                    (uid, first(user_payload, "name"), first(user_payload, "mobile", "phone"), first(user_payload, "employee_code", "personnel_code"), first(user_payload, "gender"), truth(first(user_payload, "is_active", "active")), stamp, stamp, run_id, dumps(user_payload)))
            if db.scalar("SELECT COUNT(*) FROM shifts WHERE source_shift_id=?", (sid,)) == 0:
                db.issue(run_id, "warning", "RESERVATION_SHIFT_NOT_FOUND", "reservation", sid, item)
            if db.scalar("SELECT COUNT(*) FROM users WHERE source_user_id=?", (uid,)) == 0:
                db.issue(run_id, "warning", "RESERVATION_USER_NOT_FOUND", "reservation", uid, item)
            rid = first(item, "reservation_id", "source_reservation_id", "id") or stable_id("reservation", [sid, uid])
            if counts_as_booked(status) or (sid in detail_counts and status in PENDING_PAYMENT_STATUSES):
                observed.setdefault(sid, set()).add(uid)
            shift_row = db.conn.execute("SELECT shift_key,shift_core_key FROM shifts WHERE source_shift_id=?", (sid,)).fetchone()
            reservation_shift_key = shift_row[0] if shift_row else None
            reservation_core_key = shift_row[1] if shift_row else None
            payload = dict(item)
            _write_history(db, "reservation", f"{sid}:{uid}", payload, run_id, dry_run)
            if not dry_run:
                db.conn.execute("""INSERT INTO shift_reservations(source_reservation_id,source_shift_id,source_user_id,status,reserved_at,canceled_at,observed_at,sync_run_id,source_payload,shift_key,shift_core_key) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                  ON CONFLICT(source_shift_id,source_user_id) DO UPDATE SET source_reservation_id=excluded.source_reservation_id,status=excluded.status,reserved_at=excluded.reserved_at,canceled_at=excluded.canceled_at,observed_at=excluded.observed_at,sync_run_id=excluded.sync_run_id,source_payload=excluded.source_payload,shift_key=excluded.shift_key,shift_core_key=excluded.shift_core_key""", (str(rid), sid, uid, status, first(item, "reserved_at", "created_at"), canceled_at, now(), run_id, dumps(payload), reservation_shift_key, reservation_core_key))
                if counts_as_booked(status):
                    _apply_event_connection(db.conn, source_event_id=f"reservation:{rid}", source_user_id=uid,
                                            event_type="reservation_confirmed", event_at=str(first(item, "reserved_at", "created_at", default=now())), status=status)
        run_started_at = db.scalar("SELECT started_at FROM sync_runs WHERE id=?", (run_id,))
        for sid in map(str, params.get("shift_ids", [])):
            shift = db.conn.execute(
                "SELECT booked_count,total_capacity,last_seen_at FROM shifts WHERE source_shift_id=?",
                (sid,),
            ).fetchone()
            if shift is None:
                continue
            saved_count, capacity, last_seen_at = shift
            detail = detail_counts.get(sid)
            expected = saved_count
            if detail is not None:
                detail_shift_id, expected, count_type = detail
                if count_type == "text" and expected.isdecimal() and len(expected) <= 19:
                    expected = int(expected)
                if (detail_shift_id != sid or count_type not in {"integer", "text"}
                        or type(expected) is not int or expected < 0):
                    db.issue(run_id, "blocking", "RESERVATION_DETAIL_COUNT_INVALID", "shift", sid, {
                        "shift_id": sid, "detail_shift_id": detail_shift_id, "detail_booked_count": expected,
                        "stored_capacity": capacity,
                    })
                    continue
            actual = len(observed.get(sid, set()))
            if actual != expected:
                details = {
                    "shift_id": sid,
                    "booked_count": expected,
                    "count_source": "shift_detail" if detail is not None else "shift_summary",
                    "reservation_rows": actual,
                }
                db.issue(run_id, "blocking", "RESERVATION_COUNT_MISMATCH", "shift", sid, details)
                db.issue(run_id, "warning", "RESERVATION_COUNT_MISMATCH_RUN", "sync_run", str(run_id), details)
                continue
            if complete and not dry_run and sid not in invalid_shifts:
                # Leave a shift refreshed by another run during this crawl intact.
                if detail is not None and expected != saved_count and last_seen_at <= run_started_at:
                    db.conn.execute("UPDATE shifts SET booked_count=? WHERE source_shift_id=?", (expected, sid))
                    if saved_count <= capacity < expected:
                        db.issue(run_id, "warning", "SHIFT_OVER_CAPACITY", "shift", sid, {"capacity": capacity, "booked": expected})
                current = db.rows("SELECT source_user_id FROM shift_reservations WHERE source_shift_id=? AND status NOT IN ('canceled','cancelled')", (sid,))
                for row in current:
                    if (sid, row["source_user_id"]) not in reservations:
                        db.conn.execute("UPDATE shift_reservations SET status='canceled',canceled_at=?,observed_at=?,sync_run_id=? WHERE source_shift_id=? AND source_user_id=?", (now(), now(), run_id, sid, row["source_user_id"]))
        return len(reservations)

    return run_job(db, "shift_reservations", client, params, batch_id, process)


def sync_user_directory(db: Database, client: Any, params: dict[str, Any] | None = None, batch_id: str | None = None) -> dict:
    return run_job(db, "user_directory", client, {"dry_run": (params or {}).get("dry_run", False)},
                   batch_id, import_directory)


def sync_all(db: Database, client: Any, params: dict[str, Any] | None = None, batch_id: str | None = None) -> list[dict[str, Any]]:
    batch = batch_id or str(uuid.uuid4())
    params = dict(params or {})
    return [
        sync_shifts(db, client, params, batch),
        sync_user_groups(db, client, params, batch),
        sync_reservations(db, client, params, batch),
        sync_attendance(db, client, params, batch),
        sync_user_directory(db, client, params, batch),
    ]
