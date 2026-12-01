from io import BytesIO
from unittest import TestCase

from openpyxl import Workbook, load_workbook

from shiftino_platform import bulk_sms
from shiftino_platform.db import Database
from shiftino_platform.sources import SourceError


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
        for campaign in ("black-friday-bonus", "black-friday-reminder"):
            parameters = bulk_sms.campaign_parameters({**self.fields, "campaign": campaign})
            wb = bulk_sms.campaign_workbook(numbers, parameters)
            data = BytesIO()
            wb.save(data)
            data.seek(0)
            sheet = load_workbook(data).active
            self.assertEqual(sheet.title, "Worksheet")
            keys = bulk_sms.RESERVATION_PARAMETERS if campaign == "black-friday-bonus" else ()
            values = [self.fields[k] for k in keys]
            self.assertEqual(list(sheet.values), [("mobile", *bulk_sms.PARAMETERS, *keys),
                             ("09120000001", 3.6, "۸", "۱۴", 4, *values), ("09120000003", 3.6, "۸", "۱۴", 4, *values)])
            self.assertEqual(sheet["A2"].data_type, "s")

    def test_invalid_parameters_and_unknown_source_status(self):
        for field, value in (("campaign", "other"), ("bonus_value", "NaN"), ("period_start", "۱۵"),
                             ("period_end", "۳۱"), ("shift_presence_count", "0")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                bulk_sms.campaign_parameters({**self.fields, field: value})
        with self.assertRaises(SourceError):
            bulk_sms.active_recipients(self.directory([("unknown", "09120000001")]))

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
        bulk_sms.update_notice_gender(db, unknown["id"], "female")
        rows = bulk_sms.notice_rows(db, pending_only=True)
        self.assertIn("خانم ناشناس", [r["name"] for r in rows])
        self.assertIn(("09120000003", "خانم ناشناس"), list(bulk_sms.notice_workbook(rows).active.values))
        bulk_sms.record_notices(db, [unknown["id"]])
        with self.assertRaises(ValueError):
            bulk_sms.update_notice_gender(db, unknown["id"], "male")
