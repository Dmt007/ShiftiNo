import io
import sqlite3
import threading
from contextlib import closing, redirect_stdout
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from openpyxl import Workbook

from shiftino_platform import cli, scheduler
from shiftino_platform.admin import Handler
from shiftino_platform.db import Database
from shiftino_platform.panel_sync import PANEL_UPDATE, PanelSync, default_range
from shiftino_platform.xlsx_export import write_sheet


class PanelReliabilityTests(TestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.db.init()

    def test_repeated_startup_does_not_rewrite_unchanged_rows(self):
        with self.db.transaction() as conn:
            conn.execute("""INSERT INTO shifts(source_shift_id,title,start_at,end_at,total_capacity,
                first_seen_at,last_seen_at,source_payload)
                VALUES ('shift','Shift','2026-11-10 08:00:00','2026-11-10 16:00:00',10,'now','now','{}')""")
            conn.execute("""INSERT INTO attendance_events(source_event_id,source_user_id,source_shift_id,
                event_type,event_at,status,observed_at,source_payload)
                VALUES ('event','user','shift','attendance','now','absent','now','legacy invalid JSON')""")
        self.db.init()
        self.assertEqual(self.db.scalar("SELECT shift_key FROM attendance_events"),
                         self.db.scalar("SELECT shift_key FROM shifts"))
        self.assertIsNotNone(self.db.scalar("SELECT shift_key FROM shifts"))
        before = self.db.conn.total_changes
        self.db.init()
        self.assertEqual(self.db.conn.total_changes, before)

    def test_default_update_range_includes_next_seven_days(self):
        start, end = default_range()
        today = datetime.now(ZoneInfo("Asia/Tehran")).date()
        self.assertEqual(date.fromisoformat(start), today - timedelta(days=29))
        self.assertEqual(date.fromisoformat(end), today + timedelta(days=7))

    def test_running_update_can_be_stopped_cooperatively(self):
        with TemporaryDirectory() as directory, closing(Database(Path(directory) / "test.db")) as db:
            db.init()
            run_id = db.create_run(PANEL_UPDATE, "batch", "2026-12-01", "2026-12-02")
            panel = PanelSync(db)
            self.assertEqual(panel.cancel(run_id), run_id)
            self.assertEqual(db.scalar("SELECT cancel_requested FROM sync_runs WHERE id=?", (run_id,)), 1)
            panel._run(run_id, "batch", "2026-12-01", "2026-12-02", (), None)
            run = panel.status(run_id)
            self.assertEqual((run["status"], run["error_code"], run["error_message"]),
                             ("failed", "CANCELED", "Update stopped by user."))

    def test_cancel_closes_the_active_browser_connection(self):
        from unittest.mock import Mock
        from shiftino_platform.sources import CdpClient

        with TemporaryDirectory() as directory, closing(Database(Path(directory) / "test.db")) as db:
            db.init()
            run_id = db.create_run(PANEL_UPDATE, "batch", "2026-12-01", "2026-12-02")
            client = CdpClient()
            socket = Mock()
            client._active_ws = socket
            PanelSync._active_clients[run_id] = client
            try:
                self.assertEqual(PanelSync(db).cancel(run_id), run_id)
                socket.close.assert_called_once_with(timeout=0)
            finally:
                PanelSync._active_clients.pop(run_id, None)

    def test_scheduler_runs_sources_in_order_at_first_start(self):
        run = []
        with (
            patch.object(scheduler.time, "monotonic", return_value=5),
            patch.object(scheduler.time, "sleep") as sleep,
            patch.object(scheduler, "sync_shifts", side_effect=lambda *_: run.append("shifts")),
            patch.object(scheduler, "sync_user_groups", side_effect=lambda *_: run.append("groups")),
            patch.object(scheduler, "sync_reservations", side_effect=lambda *_: run.append("reservations")),
            patch.object(scheduler, "sync_attendance", side_effect=lambda *_: run.append("attendance")),
            patch.object(scheduler, "sync_user_directory", side_effect=lambda *_: run.append("directory")),
        ):
            scheduler.run_scheduler(self.db, None, max_cycles=1)
        self.assertEqual(run, ["shifts", "groups", "reservations", "attendance", "directory"])
        sleep.assert_not_called()

    def test_dry_run_with_plan_file_does_not_save_targets(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            plan = path / "plan.json"
            plan.write_text('[{"date":"2026-11-10","task":"FC","location":"Z","shift":"AM","plan":7}]', encoding="utf-8")
            db_path = path / "test.db"
            args = ["shiftino", "--db", str(db_path), "sync", "shifts", "--dry-run", "--plan-file", str(plan)]
            with (
                patch("sys.argv", args),
                patch.object(cli, "build_client"),
                patch.object(cli, "sync_shifts", return_value={}),
                redirect_stdout(io.StringIO()),
            ):
                cli.main()
            with closing(sqlite3.connect(db_path)) as connection:
                self.assertEqual(connection.execute("SELECT count(*) FROM plans").fetchone()[0], 0)

    def test_xlsx_keeps_percentage_and_text_cell_types(self):
        with closing(Workbook()) as workbook:
            sheet = workbook.active
            write_sheet(sheet, {"label": "Name", "rate": "Rate"}, [
                {"label": "=1+1", "rate": 50}, {"label": "Second", "rate": None},
            ], ("rate",))
            self.assertEqual((sheet["A2"].value, sheet["A2"].data_type), ("=1+1", "s"))
            self.assertEqual((sheet["B2"].value, sheet["B2"].number_format), (.5, "0.0%"))
            self.assertIsNone(sheet["B3"].value)

    def test_http_boundary_preserves_same_origin_forms_and_rejects_invalid_ids(self):
        class FixtureHandler(Handler):
            db = self.db

        with ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            body = urlencode(dict(work_date="2026-11-10", department="FC", location_code="Z",
                                  shift_code="AM", capacity_plan_value=7)).encode()
            try:
                blocked = Request(base + "/plans", data=body, headers={"Origin": "https://example.invalid"})
                with self.assertRaises(HTTPError) as error:
                    urlopen(blocked, timeout=4)
                self.assertEqual(error.exception.code, 403)
                error.exception.close()
                self.assertEqual(self.db.scalar("SELECT count(*) FROM plans"), 0)

                valid = Request(base + "/plans", data=body, headers={"Origin": base})
                with urlopen(valid, timeout=4) as response:
                    self.assertEqual(response.status, 200)
                self.assertEqual(self.db.scalar("SELECT capacity_plan_value FROM plans"), 7)
                for path in ("/api/sync/status?id=9223372036854775808",
                             "/api/export/attendance-warnings.xlsx?batch=9223372036854775808"):
                    with self.assertRaises(HTTPError) as error:
                        urlopen(base + path, timeout=4)
                    self.assertEqual(error.exception.code, 400)
                    error.exception.close()
                with urlopen(base + "/api/export/plans.xlsx", timeout=4) as response:
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
            finally:
                server.shutdown()
                thread.join(timeout=4)

    def test_sync_cancel_endpoint_marks_the_active_run(self):
        class FixtureHandler(Handler):
            db = self.db

        run_id = self.db.create_run(PANEL_UPDATE, "batch", "2026-12-01", "2026-12-02")
        with ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                request = Request(f"http://127.0.0.1:{server.server_port}/api/sync/cancel?id={run_id}",
                                  data=b"", method="POST")
                with urlopen(request, timeout=4) as response:
                    self.assertEqual(response.status, 200)
                self.assertEqual(self.db.scalar("SELECT cancel_requested FROM sync_runs WHERE id=?", (run_id,)), 1)
            finally:
                server.shutdown()
                thread.join(timeout=4)
