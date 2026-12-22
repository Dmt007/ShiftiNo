from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

from .keys import mobile_for_sms, shift_core_key, shift_key
from .locations import known_location, report_location
from .report_dimensions import attendance_outcome, booking_kind, tehran_wall_time

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "data" / "shiftino.db"
SCHEMA = Path(__file__).with_name("schema.sql")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class Database:
    """SQLite persistence for current rows, immutable snapshots and history."""

    def __init__(self, path: str | Path = DEFAULT_DB):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.create_function("report_location", 2, report_location, deterministic=True)
        self.conn.create_function("report_booking_kind", 1, booking_kind, deterministic=True)
        self.conn.create_function("report_attendance_outcome", 5, attendance_outcome, deterministic=True)
        self.conn.create_function("report_tehran_wall_time", 1, tehran_wall_time, deterministic=True)
        self.conn.create_function("report_mobile_for_sms", 1, mobile_for_sms, deterministic=True)
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA cache_size = -65536")
        self._lock = threading.RLock()

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    def init(self) -> None:
        with self._lock:
            schema = SCHEMA.read_text(encoding="utf-8")
            # The schema creates an index on these columns.  Add them before
            # running the schema script so an older database can reach the
            # regular migration pass below without failing during CREATE INDEX.
            self._migrate_plan_columns_for_schema_index()
            self.conn.executescript(schema)
            self._migrate_warning_batches(schema)
            self._migrate_existing_schema()
            self.conn.execute("""INSERT OR IGNORE INTO deactivation_notices(mobile,name)
                SELECT report_mobile_for_sms(w.mobile),w.name FROM warning_recipients w
                WHERE w.sent_at IS NOT NULL AND w.account_status IN ('manual_inactive','verified_inactive')
                  AND report_mobile_for_sms(w.mobile) IS NOT NULL
                  AND NOT EXISTS (SELECT 1 FROM deactivation_notices n WHERE n.mobile=report_mobile_for_sms(w.mobile))
                ORDER BY w.sent_at DESC,w.rowid DESC""")
            self._backfill_deactivation_reasons()
            self.conn.execute("""UPDATE deactivation_notices AS n SET sms_gender=(
                SELECT COALESCE(w.sms_gender,u.gender) FROM warning_recipients w
                LEFT JOIN users u ON u.source_user_id=w.source_user_id
                WHERE report_mobile_for_sms(w.mobile)=n.mobile AND w.sent_at IS NOT NULL
                  AND COALESCE(w.sms_gender,u.gender) IN ('male','female','unknown')
                ORDER BY w.sent_at DESC,w.rowid DESC LIMIT 1)
                WHERE n.sms_gender IS NULL""")
            self.conn.execute("""INSERT OR IGNORE INTO warning_dispatch_history
                (batch_id, mobile, source_user_id, employee_code, sent_at)
                SELECT batch_id, mobile, source_user_id, employee_code, sent_at
                FROM warning_recipients WHERE sent_at IS NOT NULL""")
            self.conn.commit()

    def _migrate_plan_columns_for_schema_index(self) -> None:
        columns = {row[1] for row in self.conn.execute("PRAGMA table_info(plans)")}
        if not columns:
            return
        for name, definition in {
            "opening_batch_id": "INTEGER",
            "opening_period": "TEXT CHECK (opening_period IN ('AM', 'PM'))",
        }.items():
            if name not in columns:
                self.conn.execute(f"ALTER TABLE plans ADD COLUMN {name} {definition}")

    def _backfill_deactivation_reasons(self) -> None:
        # Older attendance actions identify the recipient and batch. Account status alone
        # is shared between workflows and cannot identify the cause of an episode.
        self.conn.execute("""WITH events AS (
            SELECT a.id, a.action, a.created_at, w.batch_id, w.absence_count, report_mobile_for_sms(w.mobile) AS mobile
            FROM audit_log a JOIN warning_recipients w
              ON w.batch_id=json_extract(a.details_json,'$.batch') AND w.rowid=json_extract(a.details_json,'$.recipient')
            WHERE a.action IN ('warning_account_mark_inactive','warning_account_deactivate','warning_account_activate')
        )
        INSERT OR IGNORE INTO deactivation_reasons
            (notice_id,source,batch_id,action,recorded_at,absences_at_warning)
        SELECT n.id,'attendance',e.batch_id,substr(e.action,17),e.created_at,e.absence_count
        FROM deactivation_notices n JOIN events e ON e.mobile=n.mobile
        WHERE n.closed=0 AND e.action<>'warning_account_activate'
          AND NOT EXISTS (SELECT 1 FROM deactivation_notices other WHERE other.mobile=n.mobile AND other.id<>n.id)
          AND NOT EXISTS (SELECT 1 FROM events a WHERE a.mobile=n.mobile AND a.id>e.id AND a.action='warning_account_activate')
          AND NOT EXISTS (SELECT 1 FROM deactivation_reasons r WHERE r.notice_id=n.id)
        ORDER BY e.id""")

    def _migrate_warning_batches(self, schema: str) -> None:
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(warning_batches)")}
        if "minimum_absences" not in columns:
            return

        recipient_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(warning_recipients)")}
        used_booked_days = ("EXISTS (SELECT 1 FROM warning_recipients w WHERE w.batch_id=b.id AND w.reserved_days IS NOT NULL)"
                            if "reserved_days" in recipient_columns else "0")
        original = "CREATE TABLE IF NOT EXISTS warning_batches ("
        definition = schema.split(original, 1)[1].split(";", 1)[0]
        # Rebuild the old UNIQUE constraint while keeping batch IDs and their recipients.
        self.conn.execute("PRAGMA foreign_keys = OFF")
        try:
            with self.transaction(immediate=True) as conn:
                sequence = conn.execute("SELECT seq FROM sqlite_sequence WHERE name='warning_batches'").fetchone()
                conn.execute("CREATE TABLE warning_batches_new (" + definition)
                conn.execute(f"""INSERT INTO warning_batches_new
                    (id, date_from, date_to, reservation_unit, minimum_bookings,
                     absence_threshold_bp, additional_absences, period, excluded_count, created_at)
                    SELECT id, date_from, date_to,
                        CASE WHEN use_days THEN 'days' ELSE 'absences' END,
                        CASE WHEN use_days THEN 7 ELSE minimum_absences END,
                        CASE WHEN use_days THEN 5000 END,
                        additional_absences, period, excluded_count, created_at
                    FROM (SELECT b.*, {used_booked_days} AS use_days FROM warning_batches b)""")
                conn.execute("DROP TABLE warning_batches")
                conn.execute("ALTER TABLE warning_batches_new RENAME TO warning_batches")
                if sequence:
                    conn.execute("DELETE FROM sqlite_sequence WHERE name='warning_batches'")
                    conn.execute("INSERT INTO sqlite_sequence(name,seq) VALUES ('warning_batches',?)", (sequence["seq"],))
                if conn.execute("PRAGMA foreign_key_check(warning_recipients)").fetchone():
                    raise sqlite3.IntegrityError("Warning recipients could not be linked to their saved batches.")
        finally:
            self.conn.execute("PRAGMA foreign_keys = ON")

    def _migrate_existing_schema(self) -> None:
        migrations = {
            "first_booking_batches": {"deleted_at": "TEXT"},
            "first_booking_recipients": {"exported_at": "TEXT", "received_at": "TEXT"},
            "sync_runs": {
                "last_successful_snapshot_id": "INTEGER",
                "retry_count": "INTEGER NOT NULL DEFAULT 0",
                "cancel_requested": "INTEGER NOT NULL DEFAULT 0",
                "progress_current": "INTEGER NOT NULL DEFAULT 0",
                "progress_total": "INTEGER NOT NULL DEFAULT 0",
                "progress_message": "TEXT",
            },
            "raw_source_snapshots": {
                "payload_type": "TEXT NOT NULL DEFAULT 'json'",
                "is_complete": "INTEGER NOT NULL DEFAULT 0",
            },
            "plans": {
                "created_at": "TEXT",
                "updated_at": "TEXT",
                "capacity_plan_value": "INTEGER CHECK (capacity_plan_value >= 0)",
                "attendance_plan_value": "INTEGER CHECK (attendance_plan_value >= 0)",
                "opening_batch_id": "INTEGER",
                "opening_period": "TEXT CHECK (opening_period IN ('AM', 'PM'))",
            },
            "attendance_warning_checks": {
                "tomorrow_open_shift_count": "INTEGER NOT NULL DEFAULT 0",
                "tomorrow_open_slot_count": "INTEGER NOT NULL DEFAULT 0",
            },
            "reservation_campaigns": {
                "budget_tomans": "INTEGER CHECK (budget_tomans > 0)",
            },
            "quests": {
                "progress_mode": "TEXT NOT NULL DEFAULT 'count'",
            },
            "shifts": {
                "location_code": "TEXT",
                "location_name": "TEXT",
                "shift_key": "TEXT",
                "shift_core_key": "TEXT",
            },
            "shift_reservations": {
                "workbook_reservation_id": "TEXT",
                "shift_key": "TEXT",
                "shift_core_key": "TEXT",
            },
            "attendance_events": {
                "shift_key": "TEXT",
                "shift_core_key": "TEXT",
            },
            "warning_recipients": {
                "reserved_days": "INTEGER",
                "reserved_count": "INTEGER",
                "sms_gender": "TEXT CHECK (sms_gender IN ('male', 'female', 'unknown'))",
                "account_status": "TEXT CHECK (account_status IN ('manual_inactive', 'verified_inactive', 'verified_active'))",
            },
            "deactivation_notices": {
                "sms_gender": "TEXT CHECK (sms_gender IN ('male', 'female', 'unknown'))",
            },
        }
        for table, columns in migrations.items():
            existing = {row[1] for row in self.conn.execute(f"PRAGMA table_info({table})")}
            for name, definition in columns.items():
                if name not in existing:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
            if table == "plans" and "attendance_plan_value" not in existing:
                self.conn.execute("UPDATE plans SET attendance_plan_value=plan_value")
        stamp = now()
        self.conn.execute("""UPDATE attendance_events
            SET status='pending'
            WHERE status='absent'
              AND CASE WHEN json_valid(source_payload)
                  THEN json_extract(source_payload,'$.attendance_status_raw') END IN ('در انتظار','pending')""")
        self.conn.execute("""UPDATE plans SET created_at=COALESCE(created_at,?), updated_at=COALESCE(updated_at,?)
                           WHERE created_at IS NULL OR updated_at IS NULL""", (stamp, stamp))
        for row in self.conn.execute("""SELECT id,title,start_at,end_at,task_name,task_id,source_payload,
            location_name,location_code,shift_key,shift_core_key FROM shifts"""):
            try:
                payload = json.loads(row["source_payload"] or "{}")
                if not isinstance(payload, dict):
                    continue
                address = payload.get("location_address") or payload.get("address") or ""
                task = row["task_name"] or row["task_id"] or ""
                parts = (row["title"], row["start_at"], row["end_at"])
                keys = (shift_key(*parts, address, task), shift_core_key(*parts, task))
                if keys != (row["shift_key"], row["shift_core_key"]):
                    self.conn.execute("UPDATE shifts SET shift_key=?,shift_core_key=? WHERE id=?", (*keys, row["id"]))
                location = known_location(row["location_name"])
                if location and location != (row["location_name"], row["location_code"]):
                    if row["location_name"] != location[0]:
                        payload.setdefault("location", row["location_name"])
                    self.conn.execute(
                        "UPDATE shifts SET location_name=?,location_code=?,source_payload=? WHERE id=?",
                        (*location, dumps(payload), row["id"]),
                    )
            except (TypeError, ValueError):
                continue
        for row in self.conn.execute("""SELECT a.id,a.source_shift_id,a.source_payload,a.shift_key,a.shift_core_key
            FROM attendance_events a LEFT JOIN shifts s ON s.source_shift_id=a.source_shift_id
            WHERE s.source_shift_id IS NULL"""):
            try:
                payload = json.loads(row["source_payload"] or "{}")
                if not isinstance(payload, dict):
                    continue
                shift = payload.get("shift")
                shift = shift if isinstance(shift, dict) else {}
                source_shift_id = row["source_shift_id"] or shift.get("id") or payload.get("shift_id")
                existing = None
                if source_shift_id:
                    existing = self.conn.execute("SELECT shift_key,shift_core_key FROM shifts WHERE source_shift_id=?", (str(source_shift_id),)).fetchone()
                if existing and existing["shift_key"]:
                    keys = tuple(existing)
                else:
                    title = shift.get("title")
                    start = shift.get("start_date") or shift.get("start_at")
                    end = shift.get("end_date") or shift.get("end_at")
                    task = shift.get("task_name") or shift.get("task_id") or shift.get("task") or ""
                    address = shift.get("location_address") or shift.get("address") or ""
                    keys = (shift_key(title, start, end, address, task), shift_core_key(title, start, end, task))
                if keys != (row["shift_key"], row["shift_core_key"]):
                    self.conn.execute("UPDATE attendance_events SET shift_key=?,shift_core_key=? WHERE id=?", (*keys, row["id"]))
            except (TypeError, ValueError):
                continue
        for table in ("attendance_events", "shift_reservations"):
            self.conn.execute(f"""UPDATE {table} AS record
                SET shift_key=s.shift_key, shift_core_key=s.shift_core_key
                FROM shifts s WHERE s.source_shift_id=record.source_shift_id
                  AND (record.shift_key IS NOT s.shift_key OR record.shift_core_key IS NOT s.shift_core_key)""")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_shifts_join_key ON shifts(shift_key)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_shifts_core_key ON shifts(shift_core_key)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_reservations_join_key ON shift_reservations(shift_key)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_reservations_workbook_id ON shift_reservations(workbook_reservation_id,source_user_id)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_attendance_join_key ON attendance_events(shift_key)")

    @contextmanager
    def transaction(self, *, immediate: bool = False) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                self.conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
                yield self.conn
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise

    def create_run(self, source_key: str, batch_id: str | None, date_from: str | None, date_to: str | None) -> int:
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO sync_runs(batch_id,source_key,requested_from,requested_to,status,started_at) VALUES(?,?,?,?,?,?)",
                (batch_id, source_key, date_from, date_to, "running", now()),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def finish_run(
        self,
        run_id: int,
        status: str,
        pages: int,
        rows_read: int,
        rows_written: int,
        error: str | None = None,
        error_code: str | None = None,
        retry_count: int = 0,
        last_snapshot_id: int | None = None,
    ) -> None:
        with self._lock:
            self.conn.execute(
                """UPDATE sync_runs
                   SET status=?,finished_at=?,pages_read=?,rows_read=?,rows_written=?,
                       last_successful_snapshot_id=?,retry_count=?,error_code=?,error_message=?
                   WHERE id=?""",
                (status, now(), pages, rows_read, rows_written, last_snapshot_id, retry_count, error_code, error, run_id),
            )
            self.conn.commit()

    def snapshot(
        self,
        run_id: int,
        source_key: str,
        url: str,
        params: dict[str, Any],
        page: int | None,
        payload: Any,
        payload_type: str = "json",
        is_complete: bool = False,
    ) -> int:
        raw = dumps(payload)
        digest = sha256_text(raw)
        with self._lock:
            cur = self.conn.execute(
                """INSERT INTO raw_source_snapshots(
                    sync_run_id,source_key,request_url,request_params,captured_at,page_number,
                    payload_type,payload_json,payload_sha256,is_complete
                ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (run_id, source_key, url, dumps(params), now(), page, payload_type, raw, digest, int(is_complete)),
            )
            return int(cur.lastrowid)

    def record_history(self, entity_type: str, entity_key: str, payload: Any, run_id: int) -> bool:
        raw = dumps(payload)
        digest = sha256_text(raw)
        with self._lock:
            previous = self.conn.execute(
                "SELECT id,payload_sha256 FROM entity_history WHERE entity_type=? AND entity_key=? AND valid_to IS NULL ORDER BY id DESC LIMIT 1",
                (entity_type, entity_key),
            ).fetchone()
            if previous and previous[1] == digest:
                return False
            stamp = now()
            self.conn.execute(
                "UPDATE entity_history SET valid_to=? WHERE entity_type=? AND entity_key=? AND valid_to IS NULL",
                (stamp, entity_type, entity_key),
            )
            self.conn.execute(
                "INSERT INTO entity_history(entity_type,entity_key,sync_run_id,valid_from,payload_json,payload_sha256) VALUES(?,?,?,?,?,?)",
                (entity_type, entity_key, run_id, stamp, raw, digest),
            )
            return True

    def issue(self, run_id: int | None, severity: str, code: str, entity_type: str, key: str | None, details: Any) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO data_quality_issues(sync_run_id,severity,rule_code,entity_type,entity_key,details_json,created_at) VALUES(?,?,?,?,?,?,?)",
                (run_id, severity, code, entity_type, key, dumps(details), now()),
            )

    def audit(self, action: str, actor: str | None, request_path: str | None, details: Any) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO audit_log(action,actor,request_path,details_json,created_at) VALUES(?,?,?,?,?)",
                (action, actor, request_path, dumps(details), now()),
            )
            self.conn.commit()

    def upsert_plan(self, row: dict[str, Any]) -> None:
        self.upsert_plans((row,))

    def upsert_plans(self, rows: Iterable[dict[str, Any]]) -> None:
        with self.transaction() as conn:
            self.write_plans(conn, rows)

    @staticmethod
    def write_plans(conn: sqlite3.Connection, rows: Iterable[dict[str, Any]], *,
                    opening_batch_id: int | None = None, opening_period: str | None = None) -> None:
        stamp = now()
        def values(row: dict[str, Any]) -> tuple[Any, ...]:
            attendance = row.get("attendance_plan_value", row.get("plan_value"))
            capacity = row.get("capacity_plan_value")
            return (
                row["work_date"], row["department"], row["location_code"], row["shift_code"],
                int(attendance) if attendance is not None else 0,
                int(capacity) if capacity is not None else None,
                int(attendance) if attendance is not None else None,
                row.get("source", "user"), stamp, stamp,
                opening_batch_id, opening_period,
            )

        conn.executemany(
            """INSERT INTO plans(work_date,department,location_code,shift_code,plan_value,capacity_plan_value,attendance_plan_value,source,created_at,updated_at,opening_batch_id,opening_period)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(work_date,department,location_code,shift_code) DO UPDATE SET
                 plan_value=COALESCE(excluded.attendance_plan_value,plans.plan_value),
                 capacity_plan_value=COALESCE(excluded.capacity_plan_value,plans.capacity_plan_value),
                 attendance_plan_value=COALESCE(excluded.attendance_plan_value,plans.attendance_plan_value),
                 source=excluded.source,updated_at=excluded.updated_at,
                 opening_batch_id=COALESCE(excluded.opening_batch_id,plans.opening_batch_id),
                 opening_period=COALESCE(excluded.opening_period,plans.opening_period)""",
            (values(row) for row in rows),
        )

    def acquire_lock(self, lock_key: str, source_key: str, owner: str) -> bool:
        with self.transaction() as conn:
            cursor = conn.execute("""INSERT INTO sync_locks(lock_key,source_key,acquired_at,owner)
                VALUES(?,?,?,?) ON CONFLICT(lock_key) DO NOTHING""", (lock_key, source_key, now(), owner))
            return cursor.rowcount == 1

    def release_lock(self, lock_key: str, owner: str) -> None:
        with self._lock:
            self.conn.execute("DELETE FROM sync_locks WHERE lock_key=? AND owner=?", (lock_key, owner))
            self.conn.commit()

    def purge_before(self, table: str, column: str, cutoff: str) -> int:
        allowed = {
            "raw_source_snapshots": "captured_at",
            "entity_history": "valid_from",
            "audit_log": "created_at",
            "data_quality_issues": "created_at",
        }
        if allowed.get(table) != column:
            raise ValueError("Unsupported retention target")
        with self._lock:
            cur = self.conn.execute(f"DELETE FROM {table} WHERE {column} < ?", (cutoff,))
            self.conn.commit()
            return cur.rowcount

    def rows(self, sql: str, args: Iterable[Any] = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(row) for row in self.conn.execute(sql, tuple(args)).fetchall()]

    def scalar(self, sql: str, args: Iterable[Any] = ()) -> Any:
        with self._lock:
            row = self.conn.execute(sql, tuple(args)).fetchone()
            return row[0] if row else None
