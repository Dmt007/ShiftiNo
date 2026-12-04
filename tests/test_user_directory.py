from io import BytesIO
from unittest import TestCase
from unittest.mock import patch

from openpyxl import Workbook

from shiftino_platform.db import Database
from shiftino_platform.jobs import sync_user_directory
from shiftino_platform.sources import CdpClient


class DirectoryTests(TestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.db.init()
        self.client = CdpClient()

    def sync(self, rows, **params):
        book = Workbook()
        book.active.append(["کد پرسنلی", "نام", "نام خانوادگی", "موبایل", "فعال"])
        for row in rows:
            book.active.append(row)
        data = BytesIO()
        book.save(data)
        with patch.object(self.client, "user_export", return_value=data.getvalue()):
            return sync_user_directory(self.db, self.client, params)

    def test_import_status_changes_aliases_missing_code_and_retry(self):
        with self.db.transaction() as conn:
            for uid in ("C", "remote-id"):
                conn.execute("""INSERT INTO users(source_user_id,employee_code,mobile,gender,
                    first_seen_at,last_seen_at,source_payload) VALUES(?, 'C', '09120000001',
                    'male', 'before', 'before', '{}')""", (uid,))
        rows = [("C", "الف", "ب", "+989120000001", "خیر"), (None, "ج", "د", 9120000002, "بله")]
        self.sync(rows, dry_run=True)
        self.assertEqual(self.db.scalar("SELECT count(*) FROM users WHERE is_active IS NULL"), 2)
        result = self.sync(rows)
        self.assertEqual((result["status"], result["rows_written"]), ("succeeded", 2))
        rows[1] = ("D", "ج", "د", "۰۹۱۲۰۰۰۰۰۰۲", "خیر")
        for _ in range(2):
            self.assertEqual(self.sync(rows)["status"], "succeeded")
        self.assertEqual(self.db.scalar("SELECT count(*) FROM users WHERE is_active=0"), 3)
        self.assertEqual(self.db.scalar("SELECT count(*) FROM users WHERE name='الف ب' AND gender='male' AND first_seen_at='before'"), 2)
        self.assertEqual(self.db.scalar("SELECT employee_code FROM users WHERE mobile='09120000002'"), "D")
        rows[0] = ("C", "الف", "ب", "09120000003", "بله")
        self.assertEqual(self.sync(rows)["status"], "succeeded")
        self.assertEqual(self.db.scalar("SELECT count(*) FROM users WHERE employee_code='C' AND mobile='09120000003' AND is_active=1"), 2)

    def test_reassigned_phone_never_overwrites_legacy_directory_id(self):
        with self.db.transaction() as conn:
            conn.execute("""INSERT INTO users(source_user_id,name,employee_code,mobile,is_active,
                first_seen_at,last_seen_at,source_payload) VALUES
                ('directory:mobile:09120000001','Original','A','09120000002',1,'old','old','{}')""")
        rows = [(None, "New", "", "09120000001", False), ("A", "Original", "", "09120000002", True)]
        for records in (rows, list(reversed(rows))):
            self.assertEqual(self.sync(records)["status"], "succeeded")
            self.assertEqual(self.db.scalar("SELECT count(*) FROM users"), 2)
            self.assertEqual(self.db.scalar("SELECT mobile FROM users WHERE source_user_id='directory:mobile:09120000001'"), "09120000002")
            self.assertEqual(self.db.scalar("SELECT is_active FROM users WHERE name='New'"), 0)

    def test_phone_transfer_in_same_export_matches_personnel_codes_in_either_order(self):
        self.sync([("A", "Original", "", "09120000001", True)])
        updated = [("B", "Next", "", "09120000001", False), ("A", "Original", "", "09120000002", True)]
        for records in (updated, [("A", "Original", "", "09120000001", True), ("B", "Next", "", "09120000002", False)]):
            self.assertEqual(self.sync(records)["status"], "succeeded")
            for code, name, _, phone, active in records:
                self.assertEqual(tuple(self.db.conn.execute(
                    "SELECT name,mobile,is_active FROM users WHERE employee_code=?", (code,)).fetchone()),
                    (name, phone, active))
            self.assertEqual(self.db.scalar("SELECT count(*) FROM users"), 2)

    def test_conflicts_and_invalid_status_do_not_overwrite_accounts(self):
        rows = [("A", "A", "", "09120000001", True), ("B", "B", "", "09120000002", False)]
        self.sync(rows)
        conflict = self.sync([("A", "X", "", "09120000002", False)])
        self.assertEqual((conflict["status"], conflict["rows_written"]), ("partial", 0))
        self.assertEqual(self.sync([rows[1], ("A", "X", "", "09120000001", "unknown")])["status"], "failed")
        self.assertEqual(self.db.scalar("SELECT name FROM users WHERE is_active=1"), "A")
