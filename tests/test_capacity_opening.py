import io
import json
import threading
from contextlib import closing
from datetime import date, time
from http.server import ThreadingHTTPServer
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile

from lxml import etree
from openpyxl import Workbook, load_workbook

from shiftino_platform.admin import Handler
from shiftino_platform.capacity_opening import TEMPLATE, opening_files
from shiftino_platform.db import Database


HEADERS = ("Performance", "Location", "Date", "Department", "S1 capacity", "S1 attendance", "S1t start",
           "S1 end", "S2 capacity", "S2 attendance", "S2t start", "S2 end")


def plan_bytes(*rows, headers=HEADERS, sheet_name="Plan"):
    with closing(Workbook()) as book:
        book.active.title = "Summary"
        sheet = book.create_sheet(sheet_name)
        for row in (headers, *rows):
            sheet.append(row)
        stream = io.BytesIO()
        book.save(stream)
        return stream.getvalue()


class CapacityOpeningTests(TestCase):
    real_headers = ("Date", "Department", "Performance", "Gender", "S1 attendance", "S1 capacity",
                    "S1 start", "S1 end", "S2 attendance", "S2 capacity", "S2 start", "S2 end", "Location")

    def test_monthly_plan_resolves_text_dates_using_excel_dates_on_the_same_sheet(self):
        def row(work_date):
            return ("NewJoiner", "M", work_date, "FC", 1, 1, "07:00", "17:00")

        body = plan_bytes(row("13/6/2026"), row("14/12/2026"), row(date(2026, 12, 6)),
                          row("12/15/2026"), sheet_name="Dec 2026")
        with ZipFile(io.BytesIO(opening_files(body, 0))) as files, closing(load_workbook(
                io.BytesIO(files.read("shift-opening-Morning.xlsx")), read_only=True)) as book:
            self.assertEqual([r[3] for r in list(book.active.values)[1:]], [
                "1405/09/15 07:00:00", "1405/09/22 07:00:00", "1405/09/23 07:00:00", "1405/09/24 07:00:00",
            ])

        for text, anchor in (("13/6/2026", date(2026, 6, 13)), ("13/7/2026", date(2026, 12, 6)),
                             ("13/6/2025", date(2026, 12, 6))):
            with self.subTest(text=text, anchor=anchor), self.assertRaisesRegex(ValueError, "row 2.*Invalid month"):
                opening_files(plan_bytes(row(text), row(anchor), sheet_name="Dec 2026"), 0)

    def test_real_plan_totals_and_night_rollover(self):
        sample = plan_bytes(
            ("12/6/2026", "FC", "FCLowPerformer", "All", 36, 36, 7, 19, 34, 34, 19, 7, "Mehrabad"),
            ("12/6/2026", "FC", "FCLowPerformer", "All", 4, 4, 7, 19, 3, 3, 19, 7, "Mehrabad"),
            ("12/6/2026", "FC", "FCHighPerformer", "All", 36, 36, 7, 19, 34, 34, 19, 7, "Mehrabad"),
            ("12/6/2026", "Hub", "FCHighPerformer", "Male", 8, 9, 8, 20, "-", "-", "-", "-", "Mehrabad"),
            headers=self.real_headers,
        )
        with ZipFile(io.BytesIO(opening_files(sample, 50000))) as files:
            for period in ("Morning", "Night"):
                with closing(load_workbook(io.BytesIO(files.read(f"shift-opening-{period}.xlsx")),
                                           read_only=True, data_only=True)) as book:
                    rows = list(book.active.values)[1:]
                    self.assertTrue(all(r[3].startswith("1405/09/15 ") for r in rows))
                    self.assertTrue(all(r[2] == ("ویژه آقایان" if r[0] == "HUB" else "همه") for r in rows))
                    values = [(r[0], r[11], r[7]) for r in rows]
                    expected = [("Fulfillment Center (FC)", "FCLowPerformer", 40 if period == "Morning" else 37),
                                ("Fulfillment Center (FC)", "FCHighPerformer", 36 if period == "Morning" else 34)]
                    if period == "Morning":
                        expected.append(("HUB", "FCHighPerformer", 9))
                    else:
                        self.assertTrue(all(r[4] == "1405/09/16 07:00:00" for r in rows))
                    self.assertCountEqual(values, expected)

    def test_gender_specific_capacities_keep_distinct_activation_titles(self):
        def row(gender):
            return (date(2026, 12, 6), "FC", "FCLowPerformer", gender, 1, 2, 7, 19, "-", "-", "-", "-", "M")

        sample = plan_bytes(row("All"), row("Female"), row("Male"), headers=self.real_headers)
        with ZipFile(io.BytesIO(opening_files(sample, 0))) as files:
            with closing(load_workbook(io.BytesIO(files.read("shift-opening-Morning.xlsx")), read_only=True)) as book:
                rows = list(book.active.values)[1:]
                self.assertEqual({r[2] for r in rows}, {"همه", "ویژه آقایان", "ویژه بانوان"})
                self.assertEqual(len({(r[1], r[3]) for r in rows}), 3)
                self.assertEqual([r[7] for r in rows], [2, 2, 2])
        with self.assertRaisesRegex(ValueError, "row 2.*Gender"):
            opening_files(plan_bytes(row("unknown"), headers=self.real_headers), 0)

    def test_one_file_per_period_all_dates_and_groups(self):
        body = plan_bytes(
            ("FCNewJoiner", "Mehrabad", "۱۴۰۵/۰۹/۰۱", "FC", 4, 99, time(7, 45), 0.75, 2, 1, "22:15", "6:30"),
            ("FCHighPerformer", "M", date(2026, 11, 22), "FC", 7, 6, "07:45", "18:00"),
            ("FCNewJoiner", "M", date(2026, 11, 22), "FC", 2, 8, "07:45", "18:00"),
            ("NewJoiner", "مرکز پردازش", "1405/09/02", "AS", 3, 9, 7, 17),
            ("DispatchNewJoiner|NewJoiner", "Z", "1405/09/30", "Dispatch", 0, 3, None, None, 11, 1, "19:00", "07:00"),
        )
        with ZipFile(io.BytesIO(opening_files(body, "۷۵۰۰۰"))) as files, ZipFile(TEMPLATE) as template:
            self.assertEqual(files.namelist(), ["shift-opening-Morning.xlsx", "shift-opening-Night.xlsx"])
            for name in files.namelist():
                workbook = files.read(name)
                with ZipFile(io.BytesIO(workbook)) as archive:
                    self.assertIsNone(archive.testzip())
                    self.assertEqual(archive.read("xl/worksheets/sheet2.xml"), template.read("xl/worksheets/sheet2.xml"))
                with closing(load_workbook(io.BytesIO(workbook), read_only=True, data_only=True)) as book:
                    header, *rows = book.active.values
                    self.assertTrue(all(row[10] is None for row in rows))
                    self.assertEqual(header[7:10], ("ظرفیت کل", "قیمت پایه", "مبلغ پیش‌پرداخت"))
                    self.assertTrue(all(row[9] == 75000 and row[6] for row in rows))
                    if "Morning" in name:
                        self.assertEqual([r[7] for r in rows], [7, 6, 3])
                        self.assertEqual([r[8] for r in rows], [1_168_500, 1_168_500, 1_140_000])
                        self.assertEqual(rows[1][11], "FCNewJoiner")
                        self.assertTrue(rows[1][1].endswith(" (FCNJ)"))
                        self.assertEqual(rows[1][3:5], ("1405/09/01 07:45:00", "1405/09/01 18:00:00"))
                        self.assertNotEqual(rows[0][1], rows[1][1])
                        self.assertEqual(rows[2][0], "RTS")
                        self.assertEqual(rows[2][4], "1405/09/02 17:00:00")
                    else:
                        self.assertEqual(len(rows), 2)
                        self.assertEqual(rows[0][3:5], ("1405/09/01 22:15:00", "1405/09/02 06:30:00"))
                        self.assertEqual(rows[0][8], 1_128_600)
                        self.assertEqual(rows[1][3:6], ("1405/09/30 19:00:00", "1405/10/01 07:00:00", "مرکز لجستیک"))
                        self.assertEqual(rows[1][7:10], (11, 1641600, 75000))
                        self.assertEqual(rows[1][11], "DispatchNewJoiner|NewJoiner")
                        self.assertEqual(rows[1][1], "دیسپچ مرکز زرند شب (DNJ|NJ)")

    def test_aftersales_and_rts_use_the_same_import_group_and_shift_title(self):
        rows = [(group, "M", "1405/09/01", department, 2, 1, "07:00", "17:00")
                for group, department in (("AfterSales", "AS"), (" RTS | aftersales ", "RTS"))]
        with ZipFile(io.BytesIO(opening_files(plan_bytes(*rows), 0))) as files, closing(load_workbook(
                io.BytesIO(files.read("shift-opening-Morning.xlsx")), read_only=True)) as book:
            _, row = list(book.active.values)
            self.assertEqual(row[0], "RTS")
            self.assertTrue(row[1].endswith(" (AS)"))
            self.assertEqual(row[7], 4)
            self.assertEqual(row[11], "RTS")

    def test_large_plan_extends_template_validations_and_empty_period_is_header_only(self):
        rows = [(f"Group{i}", "M", "1405/09/01", "FC", 1, 0, "07:00", "19:00") for i in range(101)]
        with ZipFile(io.BytesIO(opening_files(plan_bytes(*rows), 0))) as files:
            with ZipFile(io.BytesIO(files.read("shift-opening-Morning.xlsx"))) as am:
                sheet = etree.fromstring(am.read("xl/worksheets/sheet1.xml"))
                self.assertEqual(sheet.xpath('//*[local-name()="sqref"]/text()'), ["A2:A102", "F2:F102", "L2:L102"])
                self.assertEqual(sheet.xpath('//*[local-name()="dimension"]/@ref'), ["A1:L102"])
                self.assertIn("VLOOKUP(F102,", sheet.xpath('//*[@r="G102"]/*[local-name()="f"]/text()')[0])
            with closing(load_workbook(io.BytesIO(files.read("shift-opening-Night.xlsx")), read_only=True)) as pm:
                self.assertEqual(len(list(pm.active.values)), 1)

    def test_literal_group_code_keeps_its_own_shift_title(self):
        body = plan_bytes(*[(group, "M", "2026-11-22", "FC", 1, 0, "07:00", "19:00")
                            for group in ("FCNewJoiner", "FCNJ")])
        with ZipFile(io.BytesIO(opening_files(body, 0))) as files, closing(load_workbook(
                io.BytesIO(files.read("shift-opening-Morning.xlsx")), read_only=True)) as book:
            titles = {r[11]: r[1] for r in list(book.active.values)[1:]}
        self.assertTrue(titles["FCNewJoiner"].endswith(" (FCNJ)"))
        self.assertTrue(titles["FCNJ"].endswith(" (=FCNJ)"))

    def test_repeated_shift_title_on_same_day_gets_numeric_suffix(self):
        rows = [
            ("FCLowPerformer", "M", date(2026, 12, 6), "FC", 1, 1, "07:00", "17:00"),
            ("FCLowPerformer", "M", date(2026, 12, 6), "FC", 1, 1, "08:00", "18:00"),
        ]
        with ZipFile(io.BytesIO(opening_files(plan_bytes(*rows), 0))) as files, closing(load_workbook(
                io.BytesIO(files.read("shift-opening-Morning.xlsx")), read_only=True)) as book:
            generated = list(book.active.values)[1:]
        self.assertEqual(len(generated), 2)
        self.assertEqual(generated[1][1], f"{generated[0][1]} (1)")
        self.assertEqual({row[3] for row in generated}, {"1405/09/15 07:00:00", "1405/09/15 08:00:00"})

    def test_http_upload_and_errors(self):
        with closing(Database(":memory:")) as db:
            db.init()
            handler = type("FixtureHandler", (Handler,), {"db": db})
            with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                base = f"http://127.0.0.1:{server.server_port}"
                url = base + "/api/shift-opening"
                row = ("NewJoiner", "M", "2026-11-22", "FC", 9, 8, "07:00", "19:00")
                try:
                    with urlopen(base + "/plans") as page:
                        self.assertNotIn(b'name="deposit"', page.read())
                    with urlopen(base + "/shift-opening") as page:
                        document = etree.HTML(page.read())
                        deposit, = document.xpath('//input[@name="deposit"]')
                        self.assertEqual(deposit.get("value"), "100,000")
                        self.assertEqual(document.xpath('//input[@name="plan"]/@accept'), [".xlsx,.xlsm"])
                    night = (*row[:4], 0, 0, None, None, 2, 1, "19:00", "07:00")
                    second = ("Experienced", *row[1:])
                    short_day = (*row[:6], "08:00", "18:00")
                    short_night = (*night[:-2], "20:00", "06:00")
                    with patch("shiftino_platform.shift_activation.now", return_value="2026-12-01T22:00:00+00:00"), urlopen(
                            Request(url, data=plan_bytes(row, second, night, short_day, short_night))) as result:
                        self.assertEqual(result.headers.get_content_type(), "application/zip")
                        batch = result.headers["X-Opening-Batch"]
                        with ZipFile(io.BytesIO(result.read())) as archive:
                            self.assertEqual(len(archive.namelist()), 2)
                            original = archive.read("shift-opening-Morning.xlsx")
                            for name in archive.namelist():
                                with closing(load_workbook(io.BytesIO(archive.read(name)), read_only=True)) as book:
                                    rows = list(book.active.values)[1:]
                                    expected = ([1_368_000, 1_368_000, 1_140_000] if "Morning" in name
                                                else [1_641_600, 1_368_000])
                                    self.assertEqual([r[8] for r in rows], expected)
                                    self.assertTrue(all(r[9] == 100_000 for r in rows))
                    plans = db.rows("SELECT capacity_plan_value,attendance_plan_value FROM plans ORDER BY shift_code")
                    self.assertEqual([(r["capacity_plan_value"], r["attendance_plan_value"]) for r in plans],
                                     [(27, 24), (4, 2)])
                    with urlopen(url + "/batches") as response:
                        morning, night = json.load(response)["batches"]
                        self.assertRegex(morning["name"], rf"^1405/09/11 \d{{2}}:\d{{2}}:\d{{2}} .* Morning .* #{batch}$")
                        self.assertIn("Night", night["name"])
                        self.assertEqual(morning["status"], "Not activated")
                    with urlopen(url + "/workbook?batch=" + batch + "&period=AM") as response:
                        self.assertEqual(response.read(), original)
                    with urlopen(url + "/status?batch=" + batch + "&period=AM") as response:
                        target = json.load(response)["rows"][0]
                        self.assertEqual(target["template_start"], "1405/09/01 07:00:00")
                        self.assertEqual(target["status"], "pending")
                    with patch("shiftino_platform.admin.CdpClient") as source:
                        source.return_value.shift_page.return_value = {"data": [], "last_page": 1}
                        with urlopen(Request(url + "/activate", data=f"batch={batch}&period=AM".encode())) as response:
                            self.assertEqual(json.load(response)["rows"][0]["status"], "not_found")
                        source.return_value.activate_shift.assert_not_called()
                    with urlopen(Request(url + "/delete", data=f"batch={batch}&period=AM".encode())) as response:
                        self.assertTrue(json.load(response)["deleted"])
                    with self.assertRaises(HTTPError) as deleted_batch:
                        urlopen(Request(url + "/activate", data=f"batch={batch}&period=AM".encode()))
                    with deleted_batch.exception as response:
                        self.assertEqual(response.code, 400)
                        self.assertIn("no saved shifts", json.load(response)["error"])
                    with urlopen(url + "/batches") as response:
                        remaining, = json.load(response)["batches"]
                        self.assertEqual(remaining["name"], night["name"])
                    with self.assertRaises(HTTPError) as deleted_file:
                        urlopen(url + "/workbook?batch=" + batch + "&period=AM")
                    self.assertEqual(deleted_file.exception.code, 404)
                    deleted_file.exception.close()
                    self.assertEqual(db.scalar("SELECT COUNT(*) FROM plans"), 1)
                    self.assertEqual(db.scalar("SELECT COUNT(*) FROM plans WHERE opening_period='PM'"), 1)
                    for amount, expected in (("0", 0), ("250%2C000", 250_000)):
                        with urlopen(Request(url + "?deposit=" + amount, data=plan_bytes(row))) as response:
                            with ZipFile(io.BytesIO(response.read())) as archive, closing(load_workbook(
                                    io.BytesIO(archive.read("shift-opening-Morning.xlsx")), read_only=True)) as book:
                                self.assertEqual(book.active["J2"].value, expected)
                    for query, body, message in [
                        ("?deposit=", plan_bytes(row), "prepayment"),
                        ("?deposit=2.5", plan_bytes(row), "prepayment"),
                        ("?deposit=1%2C2", plan_bytes(row), "prepayment"),
                        ("?deposit=1", b"bad", ".xlsx"),
                        ("?deposit=1", plan_bytes((*row[:4], -1, *row[5:])), "row 2"),
                        ("?deposit=1", plan_bytes((*row[:6], "bad", "19:00")), "S1"),
                        ("?deposit=1", plan_bytes((*row[:2], "1405/12/31", *row[3:])), "row 2"),
                        ("?deposit=1", plan_bytes((*row[:2], "13/6/2026", *row[3:])), "Invalid month in Date"),
                    ]:
                        with self.assertRaises(HTTPError) as error:
                            urlopen(Request(url + query, data=body))
                        with error.exception as response:
                            self.assertEqual(response.code, 400)
                            self.assertIn(message, json.load(response)["error"])
                finally:
                    server.shutdown()
                    thread.join(3)
