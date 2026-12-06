from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from threading import Thread
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlencode
from urllib.request import urlopen

from shiftino_platform import first_booking as fb
from shiftino_platform.admin import Handler
from shiftino_platform.db import Database
from shiftino_platform.first_booking_views import page
from shiftino_platform.sms_recipients import SMS_TEST_CONTACT
from shiftino_platform.warnings import update_warning_account


class FirstBookingTests(TestCase):
    sent = datetime(2026, 12, 6, 12)
    phone = "09120000001"
    fields = {"minimum_weeks": "۲", "deadline_weeks": "۱", "message_template": fb.MESSAGE}

    def setUp(self):
        self.db = Database(":memory:")
        self.db.init()
        self.addCleanup(self.db.close)
        self.person = dict(id="live", mobile=self.phone, employee_code="EMP1", name="Member", gender="male",
                           is_active=True, created_at="2026-11-22 12:00:00", stats={"total_shifts": 0})

    def directory(self, people, captured=None):
        stamp = str(captured or self.sent)
        run = self.db.create_run("user_groups", None, None, None)
        self.db.snapshot(run, "user_groups", "https://example.test/admin/users?page=1", {}, 1, {"users": {"data": people}})
        self.db.finish_run(run, "succeeded", 1, len(people), len(people))
        with self.db.transaction() as conn:
            conn.execute("UPDATE raw_source_snapshots SET captured_at=? WHERE sync_run_id=?", (stamp, run))

    def booking(self, *, uid="live", booked="1405/09/21 12:00:00", canceled=None, status="booked"):
        with self.db.transaction() as conn:
            conn.execute("""INSERT INTO shifts(source_shift_id,title,start_at,end_at,total_capacity,canceled_at,
                first_seen_at,last_seen_at,source_payload) VALUES ('s','Night','2026-12-15 19:00:00',
                '2026-12-16 07:00:00',20,?,'now','now','{}')""", (canceled,))
            conn.execute("""INSERT INTO shift_reservations(source_shift_id,source_user_id,status,reserved_at,
                observed_at,source_payload) VALUES ('s',?,?,?,'now','{}')""", (uid, status, booked))

    def test_registration_boundary_and_lifetime_checks(self):
        variants = [dict(is_active=False), dict(created_at="2026-11-22 12:00:01"), dict(created_at=None),
                    dict(stats={"total_shifts": 1}), dict(stats={}), dict(mobile=SMS_TEST_CONTACT["mobile"])]
        people = [dict(self.person, id=str(i), mobile=f"0912111111{i}", employee_code=str(i))
                  for i in range(len(variants))]
        self.directory([self.person, *[p | change for p, change in zip(people, variants)]])
        self.booking(uid="alias", canceled="2026-12-05")
        with self.db.transaction() as conn:
            conn.execute("""INSERT INTO users(source_user_id,name,employee_code,mobile,first_seen_at,last_seen_at,source_payload)
                VALUES ('alias','Member','EMP1',?,'now','now','{}')""", (self.phone,))
        self.assertEqual(list(fb.eligible(self.db, 2, self.sent)), ["live"])
        with self.db.transaction() as conn:
            conn.execute("UPDATE shifts SET canceled_at=NULL")
        self.assertFalse(fb.eligible(self.db, 2, self.sent))
        with self.db.transaction() as conn:
            conn.execute("UPDATE shift_reservations SET status='canceled'")
        self.assertEqual(list(fb.eligible(self.db, 2, self.sent)), ["live"])

    def prepare(self):
        self.directory([self.person])
        batch_id = fb.prepare(self.db, self.fields, self.sent)
        self.assertEqual(fb.prepare(self.db, self.fields, self.sent), batch_id)
        return fb.batch_info(self.db, batch_id)

    def test_delete_selected_batch_preserves_sent_monitoring_and_allows_rebuild(self):
        other = dict(self.person, id="other", name="Other", employee_code="EMP2", mobile="09120000002")
        self.directory([self.person, other])
        first = fb.prepare(self.db, self.fields, self.sent)
        settings = {**self.fields, "deadline_weeks": "2"}
        selected = fb.prepare(self.db, settings, self.sent)
        person_id = self.db.scalar("SELECT id FROM first_booking_recipients WHERE batch_id=? AND mobile=?",
                                   (selected, self.phone))
        fb.record(self.db, selected, [str(person_id)], self.sent.isoformat(), self.sent)
        handler = type("LocalHandler", (Handler,), {"db": self.db})
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server, patch.object(fb, "local_now", return_value=self.sent):
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            url = f"http://127.0.0.1:{server.server_port}{fb.PATH}"
            try:
                body = urlencode({"action": "delete", "batch": selected}).encode()
                with urlopen(url, data=body, timeout=5) as response:
                    html = response.read().decode()
                self.assertIn("Warning list deleted.", html)
                self.assertIn(f"List #{first} ·", html)
                self.assertNotIn(f"#{selected} ·", html)
                body = urlencode({"action": "confirm_receipt", "batch": selected, "person": person_id,
                                  "received_at": self.sent.isoformat()}).encode()
                with urlopen(url, data=body, timeout=5) as response:
                    self.assertIn("Awaiting booking", response.read().decode())
            finally:
                server.shutdown()
                worker.join()
        with self.assertRaises(ValueError):
            fb.batch_info(self.db, selected)
        rebuilt = fb.prepare(self.db, settings, self.sent)
        self.assertNotEqual(rebuilt, selected)
        row, = fb.send_list(self.db, fb.batch_info(self.db, rebuilt), self.sent)
        self.assertEqual((row["source_user_id"], row["status"]), ("other", "To send"))
        fb.delete_batch(self.db, rebuilt, self.sent)
        fb.delete_batch(self.db, first, self.sent)
        self.assertNotIn("Delete list</button>", page(self.db, {}))
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM first_booking_recipients"), 1)

    def test_export_actual_send_and_late_recording(self):
        batch = self.prepare()
        rows = fb.send_list(self.db, batch, self.sent)
        ids = [str(rows[0]["id"])]
        book = fb.export_list(self.db, batch, self.sent)
        self.addCleanup(book.close)
        self.assertEqual(list(book.active.values), [
            ("mobile", "Name", "WeeksWithoutBooking", "DeadlineWeeks"),
            (self.phone, "آقای Member", 2, 1), (SMS_TEST_CONTACT["mobile"], SMS_TEST_CONTACT["name"], 2, 1)])
        self.booking()
        with self.assertRaises(ValueError):
            fb.export_list(self.db, batch, self.sent)
        later = self.sent + timedelta(days=8)
        fb.record(self.db, batch["id"], ids, self.sent.isoformat(), later, self.sent.isoformat())
        fb.record(self.db, batch["id"], ids, self.sent.isoformat(), later)
        row, = fb.monitoring(self.db, later)
        self.assertEqual(row["deadline_at"], "2026-12-13 12:00:00")
        self.assertEqual(row["status"], "Booked · awaiting attendance")
        with self.db.transaction() as conn:
            conn.execute("""INSERT INTO attendance_events(source_event_id,source_shift_id,source_user_id,event_type,status,
                event_at,observed_at,source_payload) VALUES('a','s','live','attendance','present_full',
                '2026-12-16','2026-12-16','{}')""")
        self.assertEqual(fb.monitoring(self.db, self.sent + timedelta(days=12))[0]["status"], "Booked and attended")
        with self.db.transaction() as conn:
            conn.execute("UPDATE shift_reservations SET reserved_at='2026-12-13 12:00:00'")
        self.assertEqual(fb.monitoring(self.db, self.sent + timedelta(days=12))[0]["status"], "Booked and attended")
        with self.db.transaction() as conn:
            conn.execute("UPDATE shift_reservations SET reserved_at='2026-12-13 12:00:01'")
        row, = fb.monitoring(self.db, self.sent + timedelta(days=12))
        self.assertEqual((row["status"], row["attended"]), ("Booked after deadline", True))
        self.assertFalse(row["deadline_missed"])
        self.directory([dict(self.person, stats={"total_shifts": 1})], self.sent + timedelta(days=12))
        self.assertTrue(fb.monitoring(self.db, self.sent + timedelta(days=12))[0]["deadline_missed"])
        self.directory([dict(self.person, stats={"total_shifts": 2})], self.sent + timedelta(days=12))
        self.assertFalse(fb.monitoring(self.db, self.sent + timedelta(days=12))[0]["deadline_missed"])

    def test_no_booking_overdue_only_with_synced_evidence(self):
        batch = self.prepare()
        row, = fb.send_list(self.db, batch, self.sent)
        later = self.sent + timedelta(days=8)
        fb.record(self.db, batch["id"], [str(row["id"])], self.sent.isoformat(), self.sent, self.sent.isoformat())
        self.assertEqual(fb.monitoring(self.db, self.sent)[0]["status"], "Awaiting booking")
        self.assertEqual(fb.monitoring(self.db, later)[0]["status"], "Refresh directory")
        self.directory([self.person], later)
        self.assertEqual(fb.monitoring(self.db, later)[0]["status"], "Deadline passed · no booking")
        with self.assertRaises(ValueError):
            fb.prepare(self.db, self.fields, later)
        with patch.object(fb, "local_now", return_value=later):
            self.assertIn("Mark as already deactivated", page(self.db, {"view": "monitor"}))
        update_warning_account(self.db, batch["id"], row["id"], "mark_inactive", first_booking=True)
        self.assertEqual(self.db.scalar("SELECT mobile FROM deactivation_notices"), self.phone)
        self.assertEqual(self.db.scalar("SELECT count(*) FROM warning_dispatch_history"), 0)

    def test_receipt_extends_deadline_and_unknown_booking_time_requires_review(self):
        batch = self.prepare()
        row, = fb.send_list(self.db, batch, self.sent)
        received = self.sent + timedelta(hours=5)
        fb.record(self.db, batch["id"], [str(row["id"])], self.sent.isoformat(), received, received.isoformat())
        self.booking(booked=None)
        result, = fb.monitoring(self.db, received + timedelta(days=8))
        self.assertEqual(result["deadline_at"], str(received + timedelta(weeks=1)))
        self.assertEqual(result["status"], "Check booking time")

    def test_attendance_needs_a_matching_booking_and_canceled_shifts_do_not_count(self):
        batch = self.prepare()
        row, = fb.send_list(self.db, batch, self.sent)
        fb.record(self.db, batch["id"], [str(row["id"])], self.sent.isoformat(), self.sent, self.sent.isoformat())
        later = self.sent + timedelta(days=12)
        self.directory([self.person], later)
        self.booking()
        with self.db.transaction() as conn:
            conn.execute("""INSERT INTO attendance_events(source_event_id,source_shift_id,source_user_id,event_type,status,
                event_at,observed_at,source_payload) VALUES('a','s','live','attendance','absent',
                '2026-12-16','2026-12-16','{}')""")
        self.assertEqual(fb.monitoring(self.db, later)[0]["status"], "Booked · absent")
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM shift_reservations")
            conn.execute("UPDATE attendance_events SET status='present_full'")
        result, = fb.monitoring(self.db, later)
        self.assertEqual((result["status"], result["deadline_missed"]), ("Check booking time", False))
        with self.db.transaction() as conn:
            conn.execute("UPDATE shifts SET canceled_at='2026-12-14'")
        self.assertEqual(fb.monitoring(self.db, later)[0]["status"], "Deadline passed · no booking")

    def test_deadline_requires_confirmed_receipt_and_test_contact_remains_visible(self):
        batch = self.prepare()
        row, = fb.send_list(self.db, batch, self.sent)
        later = self.sent + timedelta(days=12)
        fb.record(self.db, batch["id"], [str(row["id"])], self.sent.isoformat(), self.sent)
        self.directory([self.person], later)
        # Also cover a list saved by the version that assumed delivery at send time.
        with self.db.transaction() as conn:
            conn.execute("UPDATE first_booking_recipients SET deadline_at=?", (str(self.sent + timedelta(weeks=1)),))
        result, = fb.monitoring(self.db, later)
        self.assertEqual((result["status"], result["deadline_at"], result["deadline_missed"]),
                         ("Awaiting receipt confirmation", None, False))
        with patch.object(fb, "local_now", return_value=later):
            html = page(self.db, {"batch": str(batch["id"])})
            self.assertEqual(html.count(SMS_TEST_CONTACT["mobile"]), 1)
            self.assertGreater(html.index(SMS_TEST_CONTACT["mobile"]), html.index(self.phone))
            self.assertIn("Confirm receipt", page(self.db, {"view": "monitor"}))
        received = later - timedelta(days=1)
        for value in (later + timedelta(seconds=1), self.sent - timedelta(seconds=1)):
            with self.assertRaises(ValueError):
                fb.confirm_receipt(self.db, batch["id"], row["id"], value.isoformat(), later)
        for _ in range(2):
            fb.confirm_receipt(self.db, batch["id"], row["id"], received.isoformat(), later)
        result, = fb.monitoring(self.db, later)
        self.assertEqual((result["status"], result["deadline_at"]), ("Awaiting booking", str(received + timedelta(weeks=1))))
