from unittest import TestCase

from shiftino_platform.db import Database
from shiftino_platform.warnings import (
    delete_warning_batch, prepare_warning_batch, record_warning_dispatch, warning_recipients, warning_settings,
    warning_test_contact, warning_workbook,
)


class WarningRepeatPreventionTests(TestCase):
    sent_at = "2026-11-10T16:30:00"

    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.db.init()
        self.alex = self.person("alex", "09120000001", "EMP1", "Alex")
        self.bahar = self.person("bahar", "09120000002", "EMP2", "Bahar")

    @staticmethod
    def person(source_user_id, mobile, employee_code, name):
        return dict(source_user_id=source_user_id, mobile=mobile, employee_code=employee_code, name=name,
                    reserved_days=8, reserved_count=8, absent_count=6)

    def prepare(self, day, *people):
        settings = warning_settings({"date_from": "2026-11-01", "date_to": f"2026-11-{day:02d}"})
        return prepare_warning_batch(self.db, settings, list(people))

    def record(self, batch, *mobiles):
        return record_warning_dispatch(self.db, batch, list(mobiles), self.sent_at)

    def test_saved_lists_recheck_history_and_record_only_eligible_rows(self):
        original = self.prepare(5, self.alex)
        pending = self.prepare(6, self.alex, self.bahar)
        self.assertEqual(self.record(original, self.alex["mobile"]), 1)
        self.assertEqual(self.record(original, self.alex["mobile"]), 0)
        self.assertEqual([row["status"] for row in warning_recipients(self.db, pending)],
                         ["Previously warned", "To send"])
        with self.assertRaisesRegex(ValueError, "previously warned"):
            self.record(pending, self.alex["mobile"])
        self.assertEqual(self.record(pending, self.alex["mobile"], self.bahar["mobile"]), 1)
        self.assertEqual([row["status"] for row in warning_recipients(self.db, pending)],
                         ["Previously warned", "Sent"])
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM warning_dispatch_history"), 2)

    def test_legacy_sends_remain_excluded_after_deleting_their_list(self):
        original = self.prepare(5, self.alex)
        self.db.conn.execute("UPDATE warning_recipients SET sent_at=? WHERE batch_id=?", (self.sent_at, original))
        self.db.conn.commit()
        self.db.init()
        self.db.init()
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM warning_dispatch_history"), 1)
        delete_warning_batch(self.db, original)

        same_phone = self.person("new-id", "+98 (912) 000-0001", "NEW", "Same mobile")
        same_id = {**self.alex, "mobile": "09120000003", "employee_code": "NEW"}
        same_code = self.person("new-id", "09120000004", " emp1 ", "Same employee code")
        for alias in (same_phone, same_id, same_code):
            with self.subTest(alias=alias["name"]), self.assertRaisesRegex(ValueError, "already been warned"):
                self.prepare(6, alias)
        batch = self.prepare(7, same_code, self.bahar)
        self.assertEqual([row["name"] for row in warning_recipients(self.db, batch)], ["Bahar"])

    def test_one_recipient_per_employee_even_with_multiple_numbers(self):
        other_number = {**self.alex, "mobile": "09120000003", "source_user_id": "alternate"}
        batch = self.prepare(5, self.alex, other_number)
        rows = warning_recipients(self.db, batch)
        self.assertEqual([row["mobile"] for row in rows], [self.alex["mobile"]])
        self.assertEqual(self.record(batch, self.alex["mobile"]), 1)

    def test_test_contact_is_last_in_every_export_and_never_recorded(self):
        queued = self.prepare(5, self.alex, self.bahar)
        contact = {"name": "Test contact", "mobile": self.alex["mobile"]}
        with self.db.transaction() as conn:
            conn.execute("INSERT INTO warning_test_contact(id, name, mobile) VALUES (1, ?, ?)",
                         (contact["name"], contact["mobile"]))
        self.assertEqual(warning_test_contact(self.db), contact)
        self.assertEqual([row["status"] for row in warning_recipients(self.db, queued)],
                         ["Test number", "To send"])
        with self.assertRaisesRegex(ValueError, "test number"):
            self.record(queued, contact["mobile"])

        later = self.prepare(6, self.alex, self.person("cyrus", "09120000003", "EMP3", "Cyrus"))
        for batch, staff_phone in ((queued, self.bahar["mobile"]), (later, "09120000003")):
            recipients = [row for row in warning_recipients(self.db, batch) if row["status"] == "To send"]
            workbook = warning_workbook(recipients, contact)
            rows = list(workbook.active.values)
            workbook.close()
            self.assertEqual(rows[0], ("mobile", "Name", "Period", "CountOfAbsence", "n"))
            self.assertEqual([row[0] for row in rows[1:]], [staff_phone, contact["mobile"]])
            self.assertEqual(rows[-1], (contact["mobile"], contact["name"], recipients[0]["period"],
                                        0, recipients[0]["additional_absences"]))
            self.assertEqual(self.record(batch, staff_phone), 1)
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM warning_dispatch_history WHERE mobile=?",
                                        (contact["mobile"],)), 0)
