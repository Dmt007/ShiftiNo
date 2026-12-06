from dataclasses import replace
from datetime import datetime
from html.parser import HTMLParser
from unittest import TestCase
from unittest.mock import patch

from shiftino_platform.db import Database
from shiftino_platform.sms_recipients import SMS_TEST_CONTACT
from shiftino_platform.warning_views import warning_page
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

    def test_analysis_defaults_and_saved_batch_do_not_override_new_list(self):
        fixed_time = datetime.fromisoformat("2026-12-01T20:00:00+03:30")
        with patch("shiftino_platform.warnings.datetime") as clock:
            clock.now.return_value = fixed_time
            settings = warning_settings({})
            self.assertEqual((settings.date_from, settings.date_to), ("2026-11-10", "2026-11-30"))
            self.assertEqual((settings.reservation_unit, settings.minimum_bookings,
                              settings.absence_threshold_bp, settings.additional_absences), ("shifts", 3, 4000, 1))
            self.assertEqual(warning_settings({"additional_absences": "2"}).additional_absences, 1)
            old = warning_settings({"date_from": "2026-11-01", "date_to": "2026-11-07",
                                    "reservation_unit": "days", "minimum_bookings": "7",
                                    "absence_percent": "50"})
            batch_id = prepare_warning_batch(self.db, replace(old, additional_absences=2), [self.alex])
            batch = self.db.rows("SELECT *,1 AS recipient_count,0 AS sent_count FROM warning_batches WHERE id=?", (batch_id,))[0]
            page = warning_page({}, [batch], batch, warning_recipients(self.db, batch_id))

        class Inputs(HTMLParser):
            def __init__(self):
                super().__init__()
                self.values = {}

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if tag == "input" and attrs.get("name"):
                    self.values[attrs["name"]] = attrs.get("value")
        inputs = Inputs()
        inputs.feed(page)
        self.assertEqual({key: inputs.values[key] for key in
                         ("date_from", "date_to", "minimum_bookings", "absence_percent", "additional_absences")},
                         {"date_from": "2026-11-10", "date_to": "2026-11-30", "minimum_bookings": "3",
                          "absence_percent": "40", "additional_absences": "1"})
        self.assertIn('value="shifts" selected', page)
        self.assertIn('name="additional_absences" type="number" value="1" readonly', page)
        self.assertEqual(self.db.scalar("SELECT additional_absences FROM warning_batches WHERE id=?", (batch_id,)), 2)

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

    def test_default_test_number_in_roster_appears_only_as_final_test_row(self):
        mobile = SMS_TEST_CONTACT["mobile"]
        person = self.person("tester", "+98" + mobile[1:], "EMP9", "Directory name")
        batch = self.prepare(5, self.alex, person)
        recipients = warning_recipients(self.db, batch)
        self.assertEqual([row["mobile"] for row in recipients], [self.alex["mobile"]])
        workbook = warning_workbook([row for row in recipients if row["status"] == "To send"])
        self.addCleanup(workbook.close)
        rows = list(workbook.active.values)[1:]
        self.assertEqual([row[0] for row in rows], [self.alex["mobile"], mobile])
        self.assertEqual(rows[-1][1], SMS_TEST_CONTACT["name"])
        with self.assertRaisesRegex(ValueError, "do not belong"):
            self.record(batch, mobile)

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
            self.assertEqual([row[0] for row in rows[1:]], [staff_phone, contact["mobile"], SMS_TEST_CONTACT["mobile"]])
            self.assertEqual(rows[-1], (SMS_TEST_CONTACT["mobile"], SMS_TEST_CONTACT["name"], recipients[0]["period"],
                                        0, recipients[0]["additional_absences"]))
            self.assertEqual(self.record(batch, staff_phone), 1)
        self.assertEqual(self.db.scalar("SELECT COUNT(*) FROM warning_dispatch_history WHERE mobile=?",
                                        (contact["mobile"],)), 0)

    def test_completed_batch_still_lists_and_exports_the_test_contact(self):
        batch_id = self.prepare(5, self.alex, self.bahar)
        self.record(batch_id, self.alex["mobile"], self.bahar["mobile"])
        batch, = self.db.rows("SELECT *,2 AS recipient_count,2 AS sent_count FROM warning_batches WHERE id=?", (batch_id,))
        recipients = warning_recipients(self.db, batch_id)
        page = warning_page({}, [batch], batch, recipients)
        table_body = page.split('id="warning-recipients"', 1)[1].split("<tbody>", 1)[1].split("</tbody>", 1)[0]
        self.assertEqual(table_body.count("<tr>"), 3)
        self.assertEqual(table_body.count(SMS_TEST_CONTACT["mobile"]), 1)
        last = table_body.rsplit("<tr>", 1)[1]
        for value in (SMS_TEST_CONTACT["name"], SMS_TEST_CONTACT["mobile"], "Test SMS"):
            self.assertIn(value, last)
        self.assertIn("Download test SMS Excel", page)
        workbook = warning_workbook([], batch=batch)
        self.addCleanup(workbook.close)
        self.assertEqual(list(workbook.active.values)[1:], [
            (SMS_TEST_CONTACT["mobile"], SMS_TEST_CONTACT["name"], batch["period"], 0, batch["additional_absences"])])
