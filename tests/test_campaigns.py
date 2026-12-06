import io
import threading
from contextlib import closing
from datetime import date
from http.server import ThreadingHTTPServer
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from openpyxl import load_workbook

from shiftino_platform import campaigns
from shiftino_platform.admin import Handler
from shiftino_platform.db import Database


class CampaignTests(TestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.db.init()
        with self.db.transaction() as conn:
            conn.executemany("""INSERT INTO users
                (source_user_id,name,employee_code,mobile,is_active,first_seen_at,last_seen_at,source_payload)
                VALUES (?,?,?,?,?,'2026-11-20','2026-11-22','{}')""",
                [("a-old", "Old account", "1", "+989120000001", 0), ("a", "Ada", "1", "09120000001", 1),
                 ("b", "Ben", "2", "09120000002", 1), ("c", "Cleo", "3", "09120000003", 0)])
            conn.executemany("""INSERT INTO shifts
                (source_shift_id,title,start_at,end_at,total_capacity,canceled_at,shift_core_key,
                 first_seen_at,last_seen_at,source_payload)
                VALUES (?,'Shift',?,'2026-11-23 23:59:59',12,?,?,'2026-11-20','2026-11-22','{}')""",
                [("before", "2026-11-21 19:00:00", None, "outside"),
                 ("s1", "2026-11-22 07:00:00", None, "first"),
                 ("excel-shift:s1", "2026-11-22 07:00:00", None, "first"),
                 ("s2", "2026-11-22 19:00:00", None, "second"),
                 ("excel-shift:s2", "2026-11-22 19:00:00", None, "second"),
                 ("canceled", "2026-11-23 07:00:00", "2026-11-21 11:00:00", "canceled"),
                 ("end", "2026-11-23 19:00:00", None, "end"),
                 ("after", "2026-11-24 07:00:00", None, "after")])
            conn.executemany("""INSERT INTO shift_reservations
                (source_shift_id,source_user_id,status,canceled_at,observed_at,source_payload)
                VALUES (?,?,?,?,'2026-11-22','{}')""",
                [("before", "a", "confirmed", None), ("s1", "a", "reserved", None),
                 ("s1", "a-old", "reserved", None), ("s2", "a-old", "تکمیل شده", None),
                 ("excel-shift:s2", "a-old", "completed", None), ("after", "a", "confirmed", None),
                 ("end", "b", "booked", None), ("canceled", "b", "reserved", None),
                 ("s1", "c", "canceled", None), ("s2", "c", "confirmed", "2026-11-22")])
            conn.execute("UPDATE shift_reservations SET reserved_at='1405/08/29 09:00:00' WHERE source_shift_id='s1'")
            conn.execute("UPDATE shift_reservations SET reserved_at='1405/09/01 09:00:00' WHERE source_shift_id='after'")
            conn.executemany("""INSERT INTO attendance_events
                (source_event_id,source_user_id,source_shift_id,event_type,event_at,status,observed_at,source_payload)
                VALUES (?,?,?,'attendance_status','2026-11-23',?,'2026-11-25','{}')""",
                [("1", "a-old", "s1", "present_full"), ("2", "a", "end", "present_partial"),
                 ("3", "c", "s1", "present_full"), ("4", "b", "canceled", "present_full"),
                 ("5", "b", "before", "present_full"), ("6", "b", "end", "pending"),
                 ("7", "a", "excel-shift:s1", "present_full")])
        self.fields = {"name": "Reservation reward", "date_from": "۱۴۰۵/۰۹/۰۱",
                       "date_to": "۱۴۰۵/۰۹/۰۲", "minimum_bookings": "۲"}

    def test_calendar_and_progress(self):
        campaigns.create(self.db, self.fields)
        for day, expected in ((21, "upcoming"), (22, "current"), (23, "current"), (24, "passed")):
            campaign, = campaigns.index(self.db, date(2026, 11, day))
            self.assertEqual(campaign["lifecycle"], expected)
        summary = [(r["name"], r["bookings"], r["status"], r["reward_tomans"])
                   for r in campaigns.participants(self.db, campaign)]
        self.assertEqual(summary, [("Ada", 2, "Enough reservations", 3_000_000),
                                   ("Ben", 1, "Reservations below target", 0), ("Cleo", 0, "No bookings", 0)])
        stricter = campaigns.create(self.db, {**self.fields, "minimum_bookings": "3"})
        counts = campaigns.summaries(self.db, [campaign["id"], stricter])
        self.assertEqual(counts, {
            campaign["id"]: {"id": campaign["id"], "reached": 1, "in_progress": 1, "attended_people": 1,
                             "active_people": 2, "all_attendees": 2, "reached_attendance": 1, "booked_active_people": 2},
            stricter: {"id": stricter, "reached": 0, "in_progress": 2, "attended_people": 1,
                       "active_people": 2, "all_attendees": 2, "reached_attendance": 0, "booked_active_people": 2},
        })
        potential, actual = campaigns.metric_groups({**campaign, "lifecycle": "current"}, counts[campaign["id"]])
        self.assertEqual((potential["engagement_rate"], actual["engagement_rate"]), (1, 0.5))
        potential, actual = campaigns.metric_groups(campaign, counts[campaign["id"]])
        self.assertEqual(potential, actual)
        with self.db.transaction() as conn:
            conn.execute("UPDATE shift_reservations SET status='canceled' WHERE source_shift_id='s2'")
        ada = campaigns.participants(self.db, campaign)[0]
        self.assertEqual((ada["status"], ada["bonus_eligible"]), ("Reservations below target", True))

    def test_live_cancellation_excludes_workbook_copies_from_reward(self):
        campaign_id = campaigns.create(self.db, self.fields)
        with self.db.transaction() as conn:
            conn.execute("UPDATE shifts SET canceled_at='2026-11-21' WHERE source_shift_id IN ('s1','s2')")
        campaign, = campaigns.index(self.db, date(2026, 11, 24))
        ada = next(row for row in campaigns.participants(self.db, campaign) if row["name"] == "Ada")
        self.assertEqual((ada["bookings"], ada["attended_shifts"], ada["reward_tomans"]), (0, 1, 0))
        counts = campaigns.summaries(self.db, [campaign_id])[campaign_id]
        self.assertEqual((counts["reached"], counts["reached_attendance"], counts["all_attendees"]), (0, 0, 1))

    def test_create_and_download_attendance_eligible_only(self):
        with self.db.transaction() as conn:
            conn.execute("""INSERT INTO shift_reservations
                (source_shift_id,source_user_id,status,observed_at,source_payload)
                VALUES ('s2','b','reserved','2026-11-22','{}')""")
        handler = type("CampaignHandler", (Handler,), {"db": self.db})
        index = campaigns.index
        with (ThreadingHTTPServer(("127.0.0.1", 0), handler) as server,
              patch.object(campaigns, "index", side_effect=lambda db: index(db, date(2026, 11, 22)))):
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                with urlopen(base + campaigns.PATH, timeout=5) as response:
                    page = response.read()
                    self.assertIn(b'type="date" name="date_from"', page)
                    self.assertIn(b'type="date" name="date_to"', page)
                    self.assertIn(b'id="shiftino-calendar"', page)
                    self.assertIn(b'name="reward_tomans" value="3,000,000"', page)
                    self.assertIn(b'Minimum attended shifts', page)
                body = urlencode({**self.fields, "date_from": "2026-11-22", "date_to": "2026-11-23",
                                  "reward_tomans": "۴٬۵۰۰٬۰۰۰", "budget_tomans": "۶٬۰۰۰٬۰۰۰"}).encode()
                with urlopen(Request(base + campaigns.PATH, data=body), timeout=5) as response:
                    self.assertTrue(response.url.endswith("/campaigns?campaign=1"))
                    page = response.read()
                    self.assertIn(b"4,500,000 tomans per person", page)
                    self.assertIn(b'aria-expanded="false">Details</a>', page)
                    self.assertNotIn(b'id="campaign-people"', page)
                    self.assertIn(b'people=reached#campaign-people', page)
                    self.assertIn(b'people=eligible#campaign-people', page)
                    self.assertIn(b'<dt>Engagement rate</dt><dd>50.0%', page)
                    self.assertIn(b'<small>1 / 2 attendees</small>', page)
                    self.assertIn(b'aria-label="Attendance / Actual"', page)
                    self.assertIn(b'aria-label="Reservations / Potential"', page)
                    self.assertIn(b'Edit budget">75.0%</a>', page)
                    self.assertIn(b'Edit budget">150.0%</a>', page)
                with urlopen(base + campaigns.PATH, timeout=5) as response:
                    page = response.read()
                    self.assertIn(b"Reservation reward", page)
                    self.assertIn(b'class="campaign-metrics"', page)
                    self.assertIn(b'<dt>Bonus (tomans)</dt><dd>4,500,000</dd>', page)
                    self.assertIn(b'<dt>Bonus (tomans)</dt><dd>9,000,000</dd>', page)
                    self.assertNotIn(b'id="campaign-people"', page)
                with urlopen(base + "/campaigns?campaign=1&people=reached", timeout=5) as response:
                    self.assertIn(b">Ben<", response.read())
                with urlopen(base + "/campaigns?campaign=1&people=eligible", timeout=5) as response:
                    page = response.read()
                    self.assertIn(b'id="campaign-people" aria-label="Campaign details"', page)
                    self.assertIn(b"Export eligible", page)
                    self.assertIn(b"Ada", page)
                    self.assertNotIn(b">Ben<", page)
                budget_update = urlencode({"campaign": 1, "budget_tomans": "3,000,000", "people": "reached"}).encode()
                with urlopen(Request(base + campaigns.BUDGET_PATH, data=budget_update), timeout=5) as response:
                    self.assertIn(b'Edit budget">150.0%</a>', response.read())
                invalid_budget = urlencode({"campaign": 1, "budget_tomans": "0"}).encode()
                with self.assertRaises(HTTPError) as error:
                    urlopen(Request(base + campaigns.BUDGET_PATH, data=invalid_budget), timeout=5)
                with error.exception as response:
                    self.assertEqual(response.code, 400)
                    self.assertIn(b"Enter a positive budget", response.read())
                with urlopen(base + campaigns.EXPORT + "?campaign=1", timeout=5) as response:
                    with closing(load_workbook(io.BytesIO(response.read()), read_only=True)) as book:
                        _, winner = book["Eligible"].values
                        self.assertEqual(winner, ("Ada", "1", "09120000001", "a", 2, 2, 2, "Eligible", 4_500_000))
                        self.assertEqual(book["Campaign"]["B3"].value, "2026-11-22")
                        self.assertEqual(book["Campaign"]["B6"].value, 4_500_000)
                        self.assertEqual(book["Campaign"]["B8"].value, 4_500_000)
                        self.assertEqual((book["Campaign"]["B11"].value, book["Campaign"]["B11"].number_format), (0.5, "0.0%"))
                        self.assertEqual(book["Campaign"]["B12"].value, 3_000_000)
                        self.assertEqual(book["Campaign"]["B13"].value, 1.5)
                        self.assertEqual((book["Campaign"]["B16"].value, book["Campaign"]["B16"].number_format), (0.5, "0.0%"))
                        self.assertEqual(book["Campaign"]["B17"].value, 2)
                        self.assertEqual(book["Campaign"]["B18"].value, 9_000_000)
                        self.assertEqual(book["Campaign"]["B19"].value, 3.0)
                for fields, message in (
                    ({"minimum_bookings": "0"}, b"positive whole number"),
                    ({"reward_tomans": ""}, b"positive bonus"),
                    ({"reward_tomans": "10.5"}, b"positive bonus"),
                ):
                    invalid = urlencode({**self.fields, **fields}).encode()
                    with self.assertRaises(HTTPError) as error:
                        urlopen(Request(base + campaigns.PATH, data=invalid), timeout=5)
                    with error.exception as response:
                        self.assertEqual(response.code, 400)
                        self.assertIn(message, response.read())
                self.assertEqual(len(campaigns.index(self.db)), 1)
            finally:
                server.shutdown()
                thread.join(5)
