from unittest import TestCase
from unittest.mock import patch

from shiftino_platform.db import Database
from shiftino_platform.sources import SourceError
from shiftino_platform.warning_views import warning_monitoring
from shiftino_platform.warnings import update_warning_account, warning_follow_up, warning_recipients, warning_shift_history


class WarningMonitoringTests(TestCase):
    mobile = "09120000001"
    sent_at = "2026-11-10 16:30:00"

    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.db.init()
        with self.db.transaction() as conn:
            conn.execute("""INSERT INTO warning_batches
                (id, date_from, date_to, reservation_unit, minimum_bookings,
                 absence_threshold_bp, additional_absences, period, created_at)
                VALUES (1, '2026-11-01', '2026-11-07', 'days', 7, 5000, 2, '1', '2026-11-10')""")
            conn.execute("""INSERT INTO warning_recipients
                (batch_id, mobile, source_user_id, employee_code, name, absence_count, sent_at)
                VALUES (1, ?, 'original', 'EMP1', 'Test recipient', 4, ?)""",
                         (self.mobile, self.sent_at))

    def add_user(self, user_id, mobile, employee_code):
        with self.db.transaction() as conn:
            conn.execute("""INSERT INTO users
                (source_user_id, mobile, employee_code, first_seen_at, last_seen_at, source_payload)
                VALUES (?, ?, ?, '2026-11-10', '2026-11-10', '{}')""",
                         (user_id, mobile, employee_code))

    def add_shift(self, shift_id, start, end="2026-11-11 14:00:00", *, canceled=False):
        with self.db.transaction() as conn:
            conn.execute("""INSERT INTO shifts
                (source_shift_id, title, start_at, end_at, total_capacity, canceled_at,
                 first_seen_at, last_seen_at, source_payload)
                VALUES (?, ?, ?, ?, 10, ?, '2026-11-10', '2026-11-10', '{}')""",
                         (shift_id, shift_id, start, end, "2026-11-10" if canceled else None))

    def book(self, shift_id, user_id, outcome, *, observed="2026-11-12", canceled=False):
        with self.db.transaction() as conn:
            conn.execute("""INSERT INTO shift_reservations
                (source_shift_id, source_user_id, status, observed_at, source_payload)
                VALUES (?, ?, ?, ?, '{}')""", (shift_id, user_id, "canceled" if canceled else "booked", observed))
            conn.execute("""INSERT INTO attendance_events
                (source_event_id, source_shift_id, source_user_id, event_type, event_at,
                 status, observed_at, source_payload)
                VALUES (?, ?, ?, 'attendance', ?, ?, ?, '{}')""",
                         (f"{shift_id}:{user_id}", shift_id, user_id, observed, outcome, observed))

    def history(self, as_of):
        recipient = warning_recipients(self.db, 1)[0]
        return warning_shift_history(self.db, 1, recipient["recipient_id"], as_of)

    def test_monitor_filters_and_history_links(self):
        examples = (("Threshold reached", "manual_inactive"), ("Threshold reached", "verified_inactive"),
                    ("Watching", "verified_active"), ("No shifts yet", None))
        rows = [dict(name=f"Person {i}", recipient_id=i, status=status, account_status=account,
                     employee_code=f"EMP{i}", absent_after=int(status == "Threshold reached"),
                     absences_left=int(status != "Threshold reached")) for i, (status, account) in enumerate(examples, 1)]
        for fields, expected in (({}, [1, 2, 3, 4]), ({"threshold": "1"}, [1, 2]),
                                 ({"status": "Threshold reached", "account": "inactive"}, [1, 2]),
                                 ({"account": "manual_inactive"}, [1]), ({"account": "verified_inactive"}, [2]),
                                 ({"status": "Watching", "account": "verified_active"}, [3]),
                                 ({"status": "No shifts yet", "account": "unrecorded"}, [4]),
                                 ({"status": "Watching", "account": "inactive"}, [])):
            with self.subTest(fields=fields):
                page = warning_monitoring({"id": 7, "additional_absences": 1}, rows, fields, None, [])
                displayed = [i for i in range(1, 5) if f'id="warning-account-{i}"' in page]
                self.assertEqual(displayed, expected)
                self.assertEqual("No recipients match the selected filters." in page, not expected)
        history = warning_monitoring({"id": 7, "additional_absences": 1}, rows,
                                     {"status": "Watching", "account": "verified_active"}, rows[2], [])
        self.assertIn("status=Watching&amp;account=verified_active&amp;recipient=3#monitored-shifts", history)
        self.assertIn('name="account" value="verified_active"', history)

    @patch("shiftino_platform.warnings.CdpClient")
    def test_account_actions_for_monitored_recipient(self, client):
        def recipient():
            return warning_recipients(self.db, 1)[0]

        identity = recipient()["recipient_id"]
        update_warning_account(self.db, 1, identity, "mark_inactive")
        self.assertEqual(recipient()["account_status"], "manual_inactive")
        client.assert_not_called()
        change = client.return_value.set_user_active
        change.side_effect = SourceError("Timed out")
        with self.assertRaises(SourceError):
            update_warning_account(self.db, 1, identity, "activate")
        self.assertEqual(recipient()["account_status"], "manual_inactive")
        change.side_effect = None
        for action, active, status in (("deactivate", False, "verified_inactive"), ("activate", True, "verified_active")):
            update_warning_account(self.db, 1, identity, action)
            change.assert_called_with("EMP1", active)
            self.assertEqual(recipient()["account_status"], status)
        change.reset_mock()
        with self.assertRaises(ValueError):
            update_warning_account(self.db, 2, identity, "deactivate")
        with self.db.transaction() as conn:
            conn.execute("UPDATE warning_recipients SET sent_at=NULL")
        with self.assertRaises(ValueError):
            update_warning_account(self.db, 1, identity, "deactivate")
        change.assert_not_called()

    def test_exact_send_cutoff_and_timezone(self):
        self.add_user("original", self.mobile, "EMP1")
        cases = (
            ("before", "2026-11-10 16:29:59", False, False),
            ("at", "2026-11-10T13:00:00Z", False, False),
            ("after", "2026-11-10T16:30:01+03:30", False, False),
            ("future", "2026-11-11 14:00:01", False, False),
            ("canceled shift", "2026-11-10 18:00:00", True, False),
            ("canceled booking", "2026-11-10 18:00:00", False, True),
        )
        for shift_id, start, canceled_shift, canceled_booking in cases:
            self.add_shift(shift_id, start, "2026-11-11 16:00:00", canceled=canceled_shift)
            self.book(shift_id, "original", "absent", canceled=canceled_booking)

        as_of = "2026-11-11 14:00:00"
        self.assertEqual(
            [(row["title"], row["start_at"]) for row in self.history(as_of)],
            [("after", "2026-11-10 16:30:01"), ("at", "2026-11-10 16:30:00")],
        )
        self.assertEqual(warning_follow_up(self.db, 1, as_of)[self.mobile]["absent_after"], 2)

    def test_pending_uses_report_time_and_updates_with_new_attendance(self):
        self.add_user("original", self.mobile, "EMP1")
        self.add_shift("morning", "2026-11-11 07:00:00")
        self.book("morning", "original", "pending")

        before_end = "2026-11-11 13:59:59"
        after_end = "2026-11-11 14:00:00"
        self.assertEqual(self.history(before_end)[0]["status"], "unresolved")
        self.assertEqual(warning_follow_up(self.db, 1, before_end)[self.mobile]["absent_after"], 0)
        self.assertEqual(self.history(after_end)[0]["status"], "absent")
        self.assertEqual(warning_follow_up(self.db, 1, after_end)[self.mobile]["absent_after"], 1)

        with self.db.transaction() as conn:
            conn.execute("UPDATE attendance_events SET status='present_full' WHERE source_shift_id='morning'")
        self.assertEqual(self.history(after_end)[0]["status"], "present")
        self.assertEqual(warning_follow_up(self.db, 1, after_end)[self.mobile]["absent_after"], 0)

    def test_matches_original_and_normalized_alias_once_per_shift(self):
        self.add_user("new-id", "+98 (912) 000-0001", "EMP1")
        self.add_user("other-code", self.mobile, "EMP2")
        self.add_user("other-phone", "09120000002", "EMP1")

        for shift_id, user_id in (("original only", "original"), ("alias only", "new-id"), ("shared", "original"),
                                  ("wrong code", "other-code"), ("wrong phone", "other-phone")):
            self.add_shift(shift_id, "2026-11-11 07:00:00")
            self.book(shift_id, user_id, "absent")
        self.book("shared", "new-id", "present_full")

        as_of = "2026-11-12 18:00:00"
        self.assertEqual({row["title"]: row["status"] for row in self.history(as_of)},
                         {"original only": "absent", "alias only": "absent", "shared": "present"})
        self.assertEqual(warning_follow_up(self.db, 1, as_of)[self.mobile],
                         {"booked_after": 3, "present_after": 1, "absent_after": 2, "unresolved_after": 0})
