from io import BytesIO
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import urlencode

from openpyxl import Workbook, load_workbook

from shiftino_platform import bulk_sms
from shiftino_platform.admin import Handler
from shiftino_platform.db import Database
from shiftino_platform.sources import SourceError
from shiftino_platform.sms_recipients import SMS_TEST_CONTACT


class BulkSmsTests(TestCase):
    fields = {"campaign": "black-friday-bonus", "bonus_value": "۳٫۶", "period_start": "۸",
              "period_end": "۱۴", "shift_presence_count": "۴", "reservation_day": "پنجشنبه ۵ آذر",
              "reservation_start_hour": "۱۷:۰۰", "reservation_end_hour": "۲۰:۰۰"}

    def directory(self, rows):
        wb = Workbook()
        wb.active.append(["فعال", "موبایل"])
        for row in rows:
            wb.active.append(row)
        out = BytesIO()
        wb.save(out)
        return out.getvalue()

    def test_active_only_and_excel_import_contract(self):
        source = self.directory([("بله", "۰۹۱۲۰۰۰۰۰۰۱"), ("خیر", "09120000002"), (True, "+989120000001"),
                                 ("yes", 9120000003), ("بله", None)])
        numbers, invalid, duplicates = bulk_sms.active_recipients(source)
        self.assertEqual((numbers, invalid, duplicates), (["09120000001", "09120000003"], 1, 1))
        all_numbers, invalid, duplicates = bulk_sms.directory_recipients(source, active_only=False)
        self.assertEqual((all_numbers, invalid, duplicates), (["09120000001", "09120000002", "09120000003"], 1, 1))
        for campaign in ("black-friday-bonus", "black-friday-reminder"):
            parameters = bulk_sms.campaign_parameters({**self.fields, "campaign": campaign})
            international = "+98" + SMS_TEST_CONTACT["mobile"][1:]
            wb = bulk_sms.campaign_workbook([international, *numbers, SMS_TEST_CONTACT["mobile"]], parameters)
            data = BytesIO()
            wb.save(data)
            data.seek(0)
            sheet = load_workbook(data).active
            self.assertEqual(sheet.title, "Worksheet")
            keys = bulk_sms.RESERVATION_PARAMETERS if campaign == "black-friday-bonus" else ()
            values = [self.fields[k] for k in keys]
            self.assertEqual(list(sheet.values), [("mobile", *bulk_sms.PARAMETERS, *keys),
                             ("09120000001", 3.6, "۸", "۱۴", 4, *values), ("09120000003", 3.6, "۸", "۱۴", 4, *values),
                             (SMS_TEST_CONTACT["mobile"], 3.6, "۸", "۱۴", 4, *values)])
            self.assertEqual(sheet["A2"].data_type, "s")

    def test_invalid_parameters_and_unknown_source_status(self):
        for field, value in (("campaign", "other"), ("bonus_value", "NaN"), ("period_start", "۱۵"),
                             ("period_end", "۳۱"), ("shift_presence_count", "0")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                bulk_sms.campaign_parameters({**self.fields, field: value})
        with self.assertRaises(SourceError):
            bulk_sms.active_recipients(self.directory([("unknown", "09120000001")]))

    def test_export_handler_respects_checkbox_and_keeps_notice_audience(self):
        source = self.directory([("بله", "09120000001"), ("خیر", "09120000002")])
        handler = Mock()
        handler.db = Database(":memory:")
        self.addCleanup(handler.db.close)
        handler.db.init()
        with patch("shiftino_platform.admin.CdpClient") as factory:
            client = factory.return_value
            client.active_user_export.return_value = client.user_export.return_value = source
            for selection, expected in ((["1", "0"], 1), (["0"], 2), ([], 1)):
                handler.read_request_text.return_value = urlencode({**self.fields, "active_only": selection}, doseq=True)
                Handler.export_bulk_sms(handler)
                workbook, _, audit = handler.send_workbook.call_args.args
                self.assertEqual(len(list(workbook.active.values)) - 1, expected + 1)
                self.assertEqual(audit["rows"], expected + 1)
                self.assertEqual(audit["active_only"], expected == 1)
            self.assertEqual(client.active_user_export.call_count, 2)
            self.assertEqual(client.user_export.call_count, 1)
            with handler.db.transaction() as conn:
                conn.execute("INSERT INTO deactivation_notices(mobile,name) VALUES ('09120000002','B')")
            factory.reset_mock()
            handler.read_request_text.return_value = urlencode({"campaign": bulk_sms.NOTICE, "active_only": "1"})
            Handler.export_bulk_sms(handler)
            workbook = handler.send_workbook.call_args.args[0]
            self.assertEqual(list(workbook.active.values)[1][0], "09120000002")
            self.assertEqual(list(workbook.active.values)[-1], (SMS_TEST_CONTACT["mobile"], SMS_TEST_CONTACT["name"]))
            factory.assert_not_called()

    def test_templates_are_independent_and_use_campaign_fields(self):
        db = Database(":memory:")
        self.addCleanup(db.close)
        db.init()
        defaults = bulk_sms.campaign_templates(db)
        self.assertIn("{reservation_day}", defaults["black-friday-bonus"])
        self.assertNotIn("{reservation_day}", defaults["black-friday-reminder"])
        bulk_sms.save_template(db, "black-friday-reminder", "یادآوری {bonus_value}")
        saved = bulk_sms.campaign_templates(db)
        self.assertEqual(saved["black-friday-bonus"], defaults["black-friday-bonus"])
        self.assertEqual(saved["black-friday-reminder"], "یادآوری {bonus_value}")
        with self.assertRaises(ValueError):
            bulk_sms.save_template(db, "black-friday-reminder", "{reservation_day}")
        for value in ("", "25:00", "12:64"):
            with self.assertRaises(ValueError):
                bulk_sms.campaign_parameters({**self.fields, "reservation_start_hour": value})

    def test_deactivation_notice_has_pending_and_sent_status(self):
        db = Database(":memory:")
        self.addCleanup(db.close)
        db.init()
        with db.transaction() as conn:
            conn.execute("INSERT INTO deactivation_notices(mobile,name) VALUES ('09120000001','A')")
            conn.execute("INSERT INTO deactivation_notices(mobile,name,sent_at) VALUES ('09120000002','B','2026-12-01 10:00:00')")
        rows = bulk_sms.notice_rows(db)
        self.assertEqual([row["status"] for row in rows], ["Pending", "Sent"])
        bulk_sms.record_notices(db, [rows[0]["id"]])
        self.assertEqual(bulk_sms.notice_rows(db)[0]["status"], "Sent")
        with self.assertRaises(ValueError):
            bulk_sms.record_notices(db, [])

    def test_pool_shows_test_contact_last_with_and_without_pending_notices(self):
        db = Database(":memory:")
        self.addCleanup(db.close)
        db.init()
        templates = bulk_sms.campaign_templates(db)
        with db.transaction() as conn:
            conn.execute("INSERT INTO deactivation_notices(mobile,name) VALUES (?, 'Alias')",
                         ("+98" + SMS_TEST_CONTACT["mobile"][1:],))
            conn.execute("INSERT INTO deactivation_notices(mobile,name) VALUES ('09120000001','Staff')")
        for expected in (1, 0):
            page = bulk_sms.bulk_sms_page(templates, {"campaign": bulk_sms.NOTICE}, notices=bulk_sms.notice_rows(db))
            pool = page.split('<div class="sms-pool">')[1].split("</tbody>")[0]
            self.assertIn(f"Deactivation SMS pool · {expected} pending", pool)
            self.assertEqual(pool.count(SMS_TEST_CONTACT["mobile"]), 1)
            last_row = pool.rsplit("<tr>", 1)[1]
            for value in (SMS_TEST_CONTACT["name"], SMS_TEST_CONTACT["mobile"], "Test SMS"):
                self.assertIn(value, last_row)
            self.assertNotIn("<input", last_row)
            self.assertNotIn("<select", last_row)
            with db.transaction() as conn:
                conn.execute("UPDATE deactivation_notices SET sent_at='2026-12-06 11:10:40'")
        handler = Mock(db=db)
        handler.read_request_text.return_value = urlencode({"campaign": bulk_sms.NOTICE})
        Handler.export_bulk_sms(handler)
        workbook = handler.send_workbook.call_args.args[0]
        self.addCleanup(workbook.close)
        self.assertEqual(list(workbook.active.values),
                         [("mobile", "Name"), (SMS_TEST_CONTACT["mobile"], SMS_TEST_CONTACT["name"])])

    def test_notice_sms_name_uses_gender_once_and_pending_gender_is_editable(self):
        db = Database(":memory:")
        self.addCleanup(db.close)
        db.init()
        with db.transaction() as conn:
            conn.executemany("INSERT INTO deactivation_notices(mobile,name,sms_gender) VALUES (?,?,?)",
                             [("09120000001", "خانم بهار", "female"), ("09120000002", "علی", "male"),
                              ("09120000003", "ناشناس", "unknown")])
        rows = bulk_sms.notice_rows(db)
        self.assertEqual({r["name"] for r in rows}, {"خانم بهار", "آقای علی", "ناشناس"})
        unknown = next(r for r in rows if r["gender"] == "unknown")
        saved = bulk_sms.update_notice_gender(db, unknown["id"], "female")
        self.assertEqual(saved, {"gender": "female", "name": "خانم ناشناس"})
        rows = bulk_sms.notice_rows(db, pending_only=True)
        self.assertIn("خانم ناشناس", [r["name"] for r in rows])
        self.assertIn(("09120000003", "خانم ناشناس"), list(bulk_sms.notice_workbook(rows).active.values))
        bulk_sms.record_notices(db, [unknown["id"]])
        with self.assertRaises(ValueError):
            bulk_sms.update_notice_gender(db, unknown["id"], "male")
