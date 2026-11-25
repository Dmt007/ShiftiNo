from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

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
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self._lock = threading.RLock()

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    def init(self) -> None:
        with self._lock:
            self.conn.executescript(SCHEMA.read_text(encoding="utf-8"))
            self._migrate_existing_schema()
            self.conn.commit()

    def _migrate_existing_schema(self) -> None:
        migrations = {
            "sync_runs": {
                "last_successful_snapshot_id": "INTEGER",
                "retry_count": "INTEGER NOT NULL DEFAULT 0",
            },
            "raw_source_snapshots": {
                "payload_type": "TEXT NOT NULL DEFAULT 'json'",
                "is_complete": "INTEGER NOT NULL DEFAULT 0",
            },
            "plans": {
                "created_at": "TEXT",
                "updated_at": "TEXT",
            },
        }
        for table, columns in migrations.items():
            existing = {row[1] for row in self.conn.execute(f"PRAGMA table_info({table})")}
            for name, definition in columns.items():
                if name not in existing:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
        stamp = now()
        self.conn.execute("UPDATE plans SET created_at=COALESCE(created_at,?), updated_at=COALESCE(updated_at,?)", (stamp, stamp))

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                self.conn.execute("BEGIN")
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
        stamp = now()
        with self._lock:
            self.conn.execute(
                """INSERT INTO plans(work_date,department,location_code,shift_code,plan_value,source,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?)
                   ON CONFLICT(work_date,department,location_code,shift_code) DO UPDATE SET
                     plan_value=excluded.plan_value,source=excluded.source,updated_at=excluded.updated_at""",
                (row["work_date"], row["department"], row["location_code"], row["shift_code"], int(row["plan_value"]), row.get("source", "user"), stamp, stamp),
            )
            self.conn.commit()

    def acquire_lock(self, lock_key: str, source_key: str, owner: str) -> bool:
        with self._lock:
            try:
                self.conn.execute("INSERT INTO sync_locks(lock_key,source_key,acquired_at,owner) VALUES(?,?,?,?)", (lock_key, source_key, now(), owner))
                self.conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False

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
