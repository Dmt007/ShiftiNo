from contextlib import closing
from io import BytesIO
from unittest import TestCase

from openpyxl import Workbook

from shiftino_platform.admin import dashboard, people_performance_rows, shift_performance_rows
from shiftino_platform.db import Database
from shiftino_platform.panel_sync import PanelSync
from tools.import_shift_export import import_shift_export


class ShiftExportImportTests(TestCase):
    start = "2026-11-11 07:00:00"
    end = "2026-11-11 14:00:00"
    headers = ("وظیفه", "عنوان", "تاریخ و زمان شروع", "تاریخ و زمان پایان", "نام کامل",
               "موبایل", "کد پرسنلی", "شماره رزرو", "وضعیت رزرو", "وضعیت حضور", "ساعات حضور",
               "آدرس", "ظرفیت کل")

    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.db.init()

    def add_shift(self, source_id, address, booking_id):
        with self.db.transaction() as conn:
            conn.execute("""INSERT INTO shifts(source_shift_id, task_name, title, start_at, end_at, total_capacity,
                first_seen_at, last_seen_at, source_payload, shift_key, shift_core_key)
                VALUES (?, 'FC', 'Morning', ?, ?, 25, '2026-11-10', '2026-11-10', json_object('address', ?), ?, 'core')""",
                         (source_id, self.start, self.end, address, source_id + "-key"))
            if booking_id:
                conn.execute("""INSERT INTO shift_reservations(source_shift_id, source_user_id, source_reservation_id,
                    status, observed_at, source_payload)
                    VALUES (?, 'existing-user', ?, 'booked', '2026-11-11', '{}')""", (source_id, booking_id))

    def make_workbook(self, *rows):
        stream = BytesIO()
        self.addCleanup(stream.close)
        with closing(Workbook()) as workbook:
            workbook.active.append(self.headers)
            for title, booking_id, person, address, capacity in rows:
                workbook.active.append(("FC", title, self.start, self.end, person, None, person,
                                        booking_id, "تایید شده", "حضور کامل", 7, address, capacity))
            workbook.save(stream)
        return stream

    def test_reservation_id_resolves_duplicate_shift_and_identifies_existing_user(self):
        self.add_shift("first", "Same address", None)
        self.add_shift("second", "Same address", "booking-7")
        workbook = self.make_workbook(("Morning", "booking-7", "EMP7", "Same address", 25))
        import_shift_export(workbook, self.db)
        import_shift_export(workbook, self.db)
        linked = self.db.rows("SELECT source_shift_id, source_user_id, shift_key FROM attendance_events")
        self.assertEqual(linked, [{"source_shift_id": "second", "source_user_id": "existing-user",
                                  "shift_key": "second-key"}])
        self.assertEqual(self.db.scalar("SELECT count(*) FROM shift_reservations"), 1)

    def test_known_address_resolves_one_row_and_ambiguity_is_reported_as_partial(self):
        self.add_shift("first", "South dock", None)
        self.add_shift("second", "North dock", None)
        workbook = self.make_workbook(("Morning", "booking-1", "EMP1", "North dock", 25),
                                      ("Morning", "booking-2", "EMP2", None, 25))
        PanelSync._import_workbook(self.db, "batch", "2026-11-11", "2026-11-11", workbook.getvalue())
        self.assertEqual(self.db.rows("SELECT status, rows_read, rows_written FROM sync_runs"),
                         [{"status": "partial", "rows_read": 2, "rows_written": 1}])
        self.assertEqual(self.db.scalar("SELECT source_shift_id FROM attendance_events"), "second")
        self.assertEqual(self.db.scalar("SELECT rule_code FROM data_quality_issues"), "EXCEL_SHIFT_AMBIGUOUS")

    def test_invalid_fallback_capacity_does_not_discard_valid_rows(self):
        workbook = self.make_workbook(("Malformed", "booking-1", "EMP1", None, "bad"),
                                      ("Good", "booking-2", "EMP2", None, 20))
        result = import_shift_export(workbook, self.db)
        self.assertEqual(result["stats"]["invalid_rows"], 1)
        self.assertEqual(result["stats"]["reservations"], 1)
        self.assertEqual(self.db.scalar("SELECT total_capacity FROM shifts"), 20)
        self.assertEqual(self.db.scalar("SELECT shift_key FROM attendance_events"),
                         self.db.scalar("SELECT shift_key FROM shifts"))

    def test_live_cancellation_excludes_older_workbook_and_reimport(self):
        workbook = self.make_workbook(("Morning", "booking-1", "EMP1", "Mehrabad", 34))
        import_shift_export(workbook, self.db)
        self.assertEqual(dashboard(self.db)["metrics"]["present"], 1)
        self.add_shift("live", "Mehrabad", None)
        with self.db.transaction() as conn:
            conn.execute("""UPDATE shifts SET (shift_key,shift_core_key)=
                (SELECT shift_key,shift_core_key FROM shifts WHERE source_shift_id LIKE 'excel-shift:%'),
                canceled_at='2026-11-10',is_active=1,booked_count=7 WHERE source_shift_id='live'""")
        self.assertEqual(shift_performance_rows(self.db), [])
        totals = dashboard(self.db)["metrics"]
        self.assertEqual([totals[k] for k in ("total", "reserved", "open", "present", "absent")], [0]*5)
        self.assertEqual(people_performance_rows(self.db, self.start[:10], self.start[:10]), [])
        stats = import_shift_export(workbook, self.db)["stats"]
        self.assertEqual((stats["canceled_shift_rows"], stats["reservations"], stats["present"]), (1, 0, 0))
        self.add_shift("replacement", "Mehrabad", None)
        with self.db.transaction() as conn:
            conn.execute("""UPDATE shifts SET (shift_key,shift_core_key)=
                (SELECT shift_key,shift_core_key FROM shifts WHERE source_shift_id='live')
                WHERE source_shift_id='replacement'""")
        row, = shift_performance_rows(self.db)
        self.assertEqual((row["shift_count"], row["total_capacity"], row["present_count"]), (1, 25, 0))
