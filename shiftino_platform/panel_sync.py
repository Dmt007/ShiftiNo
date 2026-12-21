from __future__ import annotations

import ctypes
import os
import threading
from contextlib import closing
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from tools.import_shift_export import import_shift_export

from .db import Database, now
from .jobs import sync_attendance, sync_reservations, sync_shifts, sync_user_directory, sync_user_groups
from .sources import BROWSER_SESSION_ERRORS, CdpClient, SourceError


PANEL_UPDATE = "panel_update"
ATTENDANCE_WORKBOOK = "attendance_workbook"
SOURCES = {
    "shifts": sync_shifts,
    "shift_reservations": sync_reservations,
    "user_groups": sync_user_groups,
    "user_directory": sync_user_directory,
    "attendance": sync_attendance,
}
LIVE_SOURCES = ("shifts", "shift_reservations", ATTENDANCE_WORKBOOK, "user_groups", "user_directory")
MAX_WORKBOOK_SIZE = 32 * 1024 * 1024
RUN_COLUMNS = "id,source_key,requested_from,requested_to,status,started_at,finished_at,rows_written,error_code,error_message,cancel_requested,progress_current,progress_total,progress_message"
SOURCE_LABELS = {
    "shifts": "Shift capacity",
    "shift_reservations": "Reservations",
    "user_groups": "Users and groups",
    "user_directory": "User directory",
    "attendance_workbook": "Attendance workbook",
}


def default_range() -> tuple[str, str]:
    today = datetime.now(ZoneInfo("Asia/Tehran")).date()
    # Attendance updates cover the last 30 days and the next seven days.
    start = today - timedelta(days=29)
    end = today + timedelta(days=7)
    return start.isoformat(), end.isoformat()


def validate_range(date_from: object, date_to: object) -> tuple[str, str]:
    try:
        start = date.fromisoformat(date_from)
        end = date.fromisoformat(date_to)
    except (ValueError, TypeError) as exc:
        raise ValueError("Choose valid start and end dates.") from exc
    if start > end:
        raise ValueError("The end date must be on or after the start date.")
    return start.isoformat(), end.isoformat()


def _process_running(pid: int, started_at: str) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x00100000 | 0x1000, False, pid)  # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER for a missing PID
    try:
        if kernel.WaitForSingleObject(handle, 0) == 0:
            return False
        times = [wintypes.FILETIME() for _ in range(4)]
        if kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in times)):
            created = times[0]
            ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime
            process_start = ticks / 10_000_000 - 11_644_473_600
            try:
                run_start = datetime.fromisoformat(started_at).timestamp()
            except (TypeError, ValueError):
                return True
            return process_start <= run_start + 2
        return True
    finally:
        kernel.CloseHandle(handle)


def _dead_owner(owner: str, started_at: str) -> bool:
    prefix = owner.partition(":")[0]
    return prefix.isdecimal() and int(prefix) > 0 and not _process_running(int(prefix), started_at)


def recover_interrupted_runs(db: Database) -> None:
    """Close runs owned by exited processes and release their locks."""
    stale_batches = [
        row["batch_id"]
        for row in db.rows("SELECT batch_id,started_at FROM sync_runs WHERE source_key=? AND status='running'", (PANEL_UPDATE,))
        if row["batch_id"] and _dead_owner(row["batch_id"], row["started_at"])
    ]
    stale_locks = [
        row for row in db.rows("SELECT lock_key,owner,acquired_at FROM sync_locks")
        if _dead_owner(row["owner"], row["acquired_at"])
    ]
    if not stale_batches and not stale_locks:
        return
    update = """UPDATE sync_runs SET status='failed',finished_at=?,
        error_code='INTERRUPTED',error_message='The update was interrupted. Start it again to retry.'
        WHERE status IN ('queued','running') AND """
    stamp = now()
    with db.transaction() as conn:
        for batch in stale_batches:
            conn.execute(update + "batch_id=?", (stamp, batch))
        for row in stale_locks:
            parts = row["owner"].split(":")
            if len(parts) > 1 and parts[1].isdecimal():
                conn.execute(update + "id=?", (stamp, int(parts[1])))
            conn.execute("DELETE FROM sync_locks WHERE lock_key=? AND owner=?", (row["lock_key"], row["owner"]))


class UpdateInProgress(Exception):
    def __init__(self, run_id: int):
        super().__init__("An update is already running.")
        self.run_id = run_id


class PanelSync:
    _active_clients: dict[int, CdpClient] = {}
    _active_clients_lock = threading.Lock()

    def __init__(self, db: Database):
        self.db = db

    def status(self, run_id: int | None = None) -> dict | None:
        where = "source_key=?"
        args = [PANEL_UPDATE]
        if run_id is not None:
            where += " AND id=?"
            args.append(run_id)
        batch = self.db.rows(f"SELECT {RUN_COLUMNS},batch_id FROM sync_runs WHERE {where} ORDER BY id DESC LIMIT 1", args)
        if not batch:
            return None
        run = batch[0]
        check = self.db.rows("""SELECT date_from,date_to,follow_up_count,new_recipient_count,
            tomorrow_open_shift_count,tomorrow_open_slot_count
            FROM attendance_warning_checks WHERE run_id=?""", (run["id"],))
        run["warning_check"] = check[0] if check else None
        run["steps"] = self.db.rows(
            f"SELECT {RUN_COLUMNS} FROM sync_runs WHERE batch_id=? AND id<>? ORDER BY id",
            (run.pop("batch_id"), run["id"]),
        )
        total = int(run.get("progress_total") or 0)
        current = int(run.get("progress_current") or 0)
        if total <= 0:
            total = max(len(run["steps"]), 1)
            current = sum(step["status"] != "running" for step in run["steps"])
        run["progress_total"] = total
        run["progress_current"] = min(current, total)
        run["progress_percent"] = 100 if run["status"] != "running" else min(99, round(100 * current / total))
        if not run.get("progress_message"):
            run["progress_message"] = run.get("error_message") or "Preparing update."
        return run

    def start(
        self,
        date_from: str,
        date_to: str,
        sources: tuple[str, ...],
        workbook: bytes | Path | None = None,
    ) -> int:
        if not sources and workbook is None:
            raise ValueError("Select at least one source or choose an Excel file.")
        batch = f"{os.getpid()}:{uuid4().hex}"
        progress_total = len(sources) + int(workbook is not None and ATTENDANCE_WORKBOOK not in sources)
        canceled_id = None
        with self.db.transaction() as conn:
            cursor = conn.execute(
                """INSERT INTO sync_runs(
                       batch_id,source_key,requested_from,requested_to,status,started_at,progress_total,progress_message)
                   SELECT ?,?,?,?,'running',?,?,'Preparing update.' WHERE NOT EXISTS (
                   SELECT 1 FROM sync_runs WHERE source_key=? AND status='running')""",
                (batch, PANEL_UPDATE, date_from, date_to, now(), progress_total, PANEL_UPDATE),
            )
            if not cursor.rowcount:
                row = conn.execute("SELECT id FROM sync_runs WHERE source_key=? AND status='running' LIMIT 1", (PANEL_UPDATE,)).fetchone()
                raise UpdateInProgress(row[0])
            run_id = int(cursor.lastrowid)
        try:
            threading.Thread(
                target=self._run, args=(run_id, batch, date_from, date_to, sources, workbook), daemon=True,
            ).start()
        except RuntimeError as exc:
            self.db.finish_run(run_id, "failed", 0, 0, 0, str(exc), "START_FAILED")
            raise
        return run_id

    def cancel(self, run_id: int | None = None) -> int | None:
        """Request a cooperative stop for the current panel update."""

        with self.db.transaction() as conn:
            if run_id is None:
                row = conn.execute(
                    "SELECT id FROM sync_runs WHERE source_key=? AND status='running' ORDER BY id DESC LIMIT 1",
                    (PANEL_UPDATE,),
                ).fetchone()
                if not row:
                    return None
                run_id = int(row[0])
            cursor = conn.execute(
                """UPDATE sync_runs
                   SET cancel_requested=1,error_code='CANCEL_REQUESTED',
                       error_message='Stopping update after the current request.'
                   WHERE id=? AND source_key=? AND status='running'""",
                (run_id, PANEL_UPDATE),
            )
            if not cursor.rowcount:
                return None
            canceled_id = run_id
        with self._active_clients_lock:
            client = self._active_clients.get(canceled_id)
        if client is not None:
            client.cancel()
        return canceled_id

    @staticmethod
    def _cancel_requested(db: Database, run_id: int) -> bool:
        return bool(db.scalar("SELECT cancel_requested FROM sync_runs WHERE id=?", (run_id,)))

    @staticmethod
    def _set_progress(db: Database, run_id: int, current: int | None = None, total: int | None = None,
                      message: str | None = None) -> None:
        values = []
        assignments = []
        if current is not None:
            assignments.append("progress_current=?")
            values.append(current)
        if total is not None:
            assignments.append("progress_total=?")
            values.append(total)
        if message is not None:
            assignments.append("progress_message=?")
            values.append(message)
        if not assignments:
            return
        values.append(run_id)
        with db.transaction() as conn:
            conn.execute(f"UPDATE sync_runs SET {','.join(assignments)} WHERE id=?", values)

    @staticmethod
    def _finish_canceled(db: Database, run_id: int) -> None:
        steps = db.rows(
            "SELECT pages_read,rows_read,rows_written FROM sync_runs WHERE batch_id=(SELECT batch_id FROM sync_runs WHERE id=?) AND id<>?",
            (run_id, run_id),
        )
        db.finish_run(
            run_id, "failed",
            *(sum(int(step[key] or 0) for step in steps) for key in ("pages_read", "rows_read", "rows_written")),
            error="Update stopped by user.", error_code="CANCELED",
        )
        PanelSync._set_progress(db, run_id, message="Update stopped by user.")

    def _run(
        self, run_id: int, batch: str, date_from: str, date_to: str, sources: tuple[str, ...],
        workbook: bytes | Path | None,
    ) -> None:
        params = {"date_from": date_from, "date_to": date_to}
        client: CdpClient | None = None
        try:
            with closing(Database(self.db.path)) as db:
                progress_total = int(db.scalar("SELECT progress_total FROM sync_runs WHERE id=?", (run_id,)) or 0)

                def show_browser_progress(message: str | None) -> None:
                    with db.transaction() as conn:
                        if message is None:
                            conn.execute("UPDATE sync_runs SET error_message=NULL WHERE id=?", (run_id,))
                        else:
                            conn.execute(
                                "UPDATE sync_runs SET error_message=?,progress_message=? WHERE id=?",
                                (message, message, run_id),
                            )

                if self._cancel_requested(db, run_id):
                    self._finish_canceled(db, run_id)
                    return
                client = CdpClient(on_progress=show_browser_progress)
                with self._active_clients_lock:
                    self._active_clients[run_id] = client
                self._set_progress(db, run_id, message="Connecting to Shiftino.")
                shift_data_ready = True
                shift_ids = None
                connection_error = None
                if sources:
                    try:
                        client.wait_for_session()
                    except SourceError as exc:
                        connection_error = exc
                for index, source in enumerate(sources, 1):
                    if self._cancel_requested(db, run_id):
                        self._finish_canceled(db, run_id)
                        return
                    self._set_progress(db, run_id, current=index, total=progress_total,
                                       message=f"Updating {SOURCE_LABELS.get(source, source)}.")
                    error = connection_error
                    if not error and source == "shift_reservations" and not shift_data_ready:
                        error = SourceError("Reservations were skipped because the shift update was incomplete.", "SHIFTS_INCOMPLETE")
                    if error:
                        step_id = db.create_run(source, batch, date_from, date_to)
                        db.finish_run(step_id, "failed", 0, 0, 0, str(error), error.code)
                        continue
                    if source == ATTENDANCE_WORKBOOK:
                        show_browser_progress("Downloading the Shiftino attendance workbook…")
                        try:
                            download_error = self._import_workbook(db, batch, date_from, date_to, client=client)
                            if download_error and download_error.code == "RATE_LIMITED":
                                connection_error = download_error
                        finally:
                            show_browser_progress(None)
                        continue
                    source_params = {**params, "shift_ids": shift_ids} if source == "shift_reservations" and shift_ids is not None else params
                    result = SOURCES[source](db, client, source_params, batch)
                    if result.get("error_code") in BROWSER_SESSION_ERRORS or result.get("error_code") == "RATE_LIMITED":
                        connection_error = SourceError(result["error"], result["error_code"])
                    if source == "shifts":
                        # A malformed shift does not prevent syncing reservations for saved shifts.
                        shift_data_ready = result["status"] == "succeeded" or (
                            result["status"] == "partial" and result["rows_written"] > 0
                        )
                        if shift_data_ready:
                            shift_ids = [
                                row["source_shift_id"] for row in db.rows(
                                    """SELECT source_shift_id FROM shifts
                                      WHERE sync_run_id=? AND canceled_at IS NULL ORDER BY start_at""",
                                    (result["run_id"],),
                                )
                            ]
                if workbook is not None:
                    if self._cancel_requested(db, run_id):
                        self._finish_canceled(db, run_id)
                        return
                    current = len(sources) + 1
                    self._set_progress(db, run_id, current=current, total=progress_total,
                                       message="Importing attendance workbook.")
                    self._import_workbook(db, batch, date_from, date_to, workbook)
                if self._cancel_requested(db, run_id):
                    self._finish_canceled(db, run_id)
                    return
                steps = db.rows(
                    "SELECT status,pages_read,rows_read,rows_written FROM sync_runs WHERE batch_id=? AND id<>?",
                    (batch, run_id),
                )
                states = {step["status"] for step in steps}
                status = "succeeded" if states == {"succeeded"} else "failed" if states == {"failed"} else "partial"
                play_alert = False
                warning_error = None
                if states & {"succeeded", "partial"}:
                    try:
                        from .warnings import check_attendance_warnings

                        play_alert = check_attendance_warnings(db, run_id)
                    except Exception as exc:
                        warning_error = f"Attendance warning check failed: {exc}"
                        status = "partial"
                db.finish_run(
                    run_id, status, *(sum(step[key] for step in steps) for key in ("pages_read", "rows_read", "rows_written")),
                    error=warning_error or ("Review each source below." if status != "succeeded" else None),
                    error_code="WARNING_CHECK_FAILED" if warning_error else None,
                )
                self._set_progress(db, run_id, current=progress_total, total=progress_total,
                                   message="Update complete." if status == "succeeded" else "Update finished with issues.")
                if play_alert and os.name == "nt":
                    import winsound

                    try:
                        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                    except RuntimeError:
                        pass
        except Exception as exc:
            self.db.finish_run(run_id, "failed", 0, 0, 0, str(exc), "UPDATE_FAILED")
            self._set_progress(self.db, run_id, message="Update failed.")
        finally:
            with self._active_clients_lock:
                self._active_clients.pop(run_id, None)

    @staticmethod
    def _import_workbook(
        db: Database, batch: str, date_from: str, date_to: str,
        workbook: bytes | Path | None = None, *, client: CdpClient | None = None,
    ) -> SourceError | None:
        step_id = db.create_run(ATTENDANCE_WORKBOOK, batch, date_from, date_to)
        try:
            if client is not None:
                workbook = client.shift_export(MAX_WORKBOOK_SIZE)
            file = BytesIO(workbook) if isinstance(workbook, bytes) else workbook
            stats = import_shift_export(file, db, date_from, date_to, step_id)["stats"]
        except SourceError as exc:
            db.finish_run(step_id, "failed", 0, 0, 0, str(exc), exc.code, retry_count=exc.retry_count)
            return exc
        except Exception as exc:
            db.finish_run(step_id, "failed", 0, 0, 0, str(exc), "WORKBOOK_IMPORT_FAILED")
            return
        message = None
        if stats["unmatched_shifts"] or stats["invalid_rows"] or stats["ambiguous_shifts"]:
            details = [f'Imported {stats["reservations"]} reservations.']
            if stats["unmatched_shifts"]:
                details.append(f'Created {stats["unmatched_shifts"]} missing shift records from the workbook.')
            if stats["invalid_rows"] or stats["ambiguous_shifts"]:
                details.append(f'Skipped {stats["invalid_rows"]} invalid and {stats["ambiguous_shifts"]} ambiguous rows.')
            message = " ".join([*details, "See Data quality for details."])
        elif not stats["attendance"] and stats["rows"]:
            message = "Reservations were imported. The workbook has no attendance statuses in this range."
        attempted = stats["rows"] + stats["invalid_rows"] + stats["ambiguous_shifts"] + stats["canceled_shift_rows"]
        db.finish_run(step_id, "partial" if message else "succeeded", 1, attempted, stats["reservations"], message)
