"""Generate the morning and night Shiftino imports from one capacity plan."""

from __future__ import annotations

import re
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile
from xml.etree.ElementTree import ParseError

from lxml import etree
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from persiantools.jdatetime import JalaliDate

from .keys import normalize_key_value, whole_toman_digits
from .plans import PLAN_DIMENSIONS, PLAN_VALUES, plan_entry


TEMPLATE = Path(__file__).resolve().parents[1] / "shifts-template (3).xlsx"
HEADERS = ("Date", "Department", "Performance", "Gender", "S1 attendance", "S1 capacity", "S1 start", "S1 end",
           "S2 attendance", "S2 capacity", "S2 start", "S2 end", "Location")
HEADER_ALIASES = {"s1t start": "s1 start", "s2t start": "s2 start"}
MONTH_ABBREVIATIONS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
GENDERS = {"all": "همه", "male": "ویژه آقایان", "female": "ویژه بانوان"}
XML = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
SHEET = "xl/worksheets/sheet1.xml"
PERIOD_NAMES = {"AM": "Morning", "PM": "Night"}
HOURLY_RATES_TOMANS = {"AM": 114_000, "PM": 136_800}
DEFAULT_PREPAYMENT_TOMANS = 100_000
GROUP_ALIASES = {"aftersales": "RTS", "rts": "RTS"}
GROUP_TITLE_CODES = {
    "RTS": "AS",
    "DispatchHighPerformer": "DHP",
    "DispatchLowPerformer": "DLP",
    "DispatchNewJoiner": "DNJ",
    "FCHighPerformer": "FCHP",
    "FCLowPerformer": "FCLP",
    "FCNewJoiner": "FCNJ",
    "NewJoiner": "NJ",
}
RESERVED_TITLE_CODES = frozenset(GROUP_TITLE_CODES.values())


def _sheet_date_anchors(sheet, first_row: int, date_column: int) -> set[date]:
    month_name, _, year = sheet.title.strip().casefold().partition(" ")
    if month_name not in MONTH_ABBREVIATIONS or not re.fullmatch(r"[0-9]{4}", year.strip()):
        return set()
    month = MONTH_ABBREVIATIONS.index(month_name) + 1
    year_number = int(year)
    values = sheet.iter_rows(min_row=first_row, min_col=date_column, max_col=date_column, values_only=True)
    return {value.date() if isinstance(value, datetime) else value for (value,) in values
            if isinstance(value, date) and (value.year, value.month) == (year_number, month)}


def _plan_date(value: object, sheet_dates: set[date]) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    month_first = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", text)
    if month_first:
        month, day, year = map(int, month_first.groups())
        if month > 12:
            # Copies of this plan can use the original Excel date's day as the middle field.
            for anchor in sheet_dates:
                if anchor.year == year and day in (anchor.day, anchor.month):
                    return date(year, anchor.month, month)
            raise ValueError(f"Invalid month in Date {text!r}. Use an Excel date or YYYY-MM-DD.")
        return date(year, month, day)
    match = re.fullmatch(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", text)
    if not match:
        raise ValueError("Date must be an Excel date, M/D/YYYY or YYYY/MM/DD.")
    year, month, day = map(int, match.groups())
    if 1300 <= year < 1500:
        return JalaliDate(year, month, day).to_gregorian()
    return date(year, month, day)


def _clock(value: object) -> time:
    if isinstance(value, datetime):
        value = value.time()
    if isinstance(value, time):
        return value.replace(microsecond=0)
    if type(value) in (int, float) and 0 <= value < 1:
        seconds = round(value * 86400) % 86400
        return time(seconds // 3600, seconds // 60 % 60, seconds % 60)
    match = re.fullmatch(r"(\d{1,2})(?::(\d{2})(?::(\d{2}))?)?", normalize_key_value(value))
    if match:
        return time(*(int(part or 0) for part in match.groups()))
    raise ValueError("Enter an Excel time or HH:MM for the shift start and end.")


def _slot_value(value: object) -> object:
    if isinstance(value, str) and value.strip() in {"-", "–", "—", r"\-"}:
        return None
    return value


def _add_row(totals: dict, daily: dict, row: dict, sheet_dates: set[date]) -> None:
    day = _plan_date(row["Date"], sheet_dates)
    site = next((name for name, label in SITE_LABELS.items() if label == row["Location"]), row["Location"])
    for slot, period in (("S1", "AM"), ("S2", "PM")):
        capacity, attendance, start, end = (
            _slot_value(row[f"{slot} {field}"]) for field in ("capacity", "attendance", "start", "end")
        )
        if capacity in (None, "") and attendance in (None, "", 0) and start in (None, "") and end in (None, ""):
            continue
        try:
            plan = plan_entry((day, row["Department"], site, period), capacity, attendance)
            if "capacity_plan_value" not in plan:
                raise ValueError("Capacity is required for a populated shift.")
            if plan["department"] == "AS":
                plan["department"] = "RTS"
            key = tuple(plan[field] for field in PLAN_DIMENSIONS)
            targets = daily.setdefault(key, {})
            for field in PLAN_VALUES:
                if field in plan:
                    targets[field] = targets.get(field, 0) + plan[field]
            if not plan["capacity_plan_value"]:
                continue
            dep = plan["department"]
            location = plan["location_code"]
            if (dep, location, period) not in PROFILES:
                raise ValueError(f"No opening template for {dep} / {location} / {PERIOD_NAMES[period]}.")
            gender = PROFILES[dep, location, period][2]
            if "Gender" in row:
                label = normalize_key_value(row["Gender"])
                gender = GENDERS.get(label, label)
                if gender not in GENDERS.values():
                    raise ValueError("Gender must be All, Male or Female.")
            opening, closing_time = _clock(start), _clock(end)
            if opening == closing_time:
                raise ValueError("Start and end times must be distinct.")
            groups = (group.strip() for group in str(row["Performance"] or "").split("|"))
            groups = tuple(sorted({GROUP_ALIASES.get(group.casefold(), group) for group in groups if group}))
            key = (period, day, dep, location, opening, closing_time, groups, gender)
            totals[key] += plan["capacity_plan_value"]
        except ValueError as exc:
            raise ValueError(f"{slot}: {exc}") from exc


def _read_plan(payload: bytes) -> tuple[dict, list[dict]]:
    totals = defaultdict(int)
    daily = {}
    found_sheet = False
    has_rows = False
    try:
        with closing(load_workbook(BytesIO(payload), read_only=True, data_only=True)) as book:
            for sheet in book.worksheets:
                rows = enumerate(sheet.values, 1)
                header_row, header = next(((number, values) for number, values in rows
                                           if any(v is not None for v in values)), (0, ()))
                names = [normalize_key_value(v) for v in header]
                names = [HEADER_ALIASES.get(name, name) for name in names]
                columns = [name for name in HEADERS if name != "Gender" or "gender" in names]
                missing = [name for name in columns if name.lower() not in names]
                if missing and "date" in names and any(n in names for n in ("s1 capacity", "s2 capacity")):
                    raise ValueError(f"{sheet.title}: missing plan columns: {', '.join(missing)}.")
                if missing:
                    continue
                if any(names.count(name.lower()) != 1 for name in columns):
                    raise ValueError(f"{sheet.title}: duplicate plan column.")
                found_sheet = True
                indices = [names.index(name.lower()) for name in columns]
                sheet_dates = _sheet_date_anchors(sheet, header_row + 1, names.index("date") + 1)
                for number, values in rows:
                    cells = [values[i] if i < len(values) else None for i in indices]
                    if all(v in (None, "") for v in cells):
                        continue
                    has_rows = True
                    try:
                        _add_row(totals, daily, dict(zip(columns, cells)), sheet_dates)
                    except (ValueError, OverflowError) as exc:
                        raise ValueError(f"{sheet.title}, row {number}: {exc}") from exc
    except (BadZipFile, KeyError, OSError, InvalidFileException, ParseError, etree.XMLSyntaxError) as exc:
        raise ValueError("Choose a readable .xlsx or .xlsm plan workbook.") from exc
    if not found_sheet:
        raise ValueError("Expected plan columns: " + ", ".join(HEADERS) + ".")
    if not has_rows:
        raise ValueError("The plan workbook contains no rows.")
    return totals, [plan_entry(key, values.get(PLAN_VALUES[0]), values.get(PLAN_VALUES[1]), "Shift openning")
                    for key, values in daily.items()]


# Task name, title and default gender for each supported shift.
PROFILES = {
    ("FC", "Mehrabad", "AM"): ("Fulfillment Center (FC)", "اف سی صبح", "همه"),
    ("FC", "Mehrabad", "PM"): ("Fulfillment Center (FC)", "اف سی شب", "همه"),
    ("Dispatch", "Mehrabad", "AM"): ("Dispatch", "دیسپچ مرکز مهرآباد صبح", "ویژه آقایان"),
    ("Dispatch", "Mehrabad", "PM"): ("Dispatch", "دیسپچ مرکز مهرآباد شب", "ویژه آقایان"),
    ("Dispatch", "Zarand", "AM"): ("Dispatch", "دیسپچ مرکز زرند صبح", "ویژه آقایان"),
    ("Dispatch", "Zarand", "PM"): ("Dispatch", "دیسپچ مرکز زرند شب", "ویژه آقایان"),
    ("HUB", "Mehrabad", "AM"): ("HUB", "هاب صبح", "ویژه آقایان"),
    ("RTS", "Mehrabad", "AM"): ("RTS", "آر تی اس صبح", "همه"),
}
SITE_LABELS = {"Mehrabad": "مرکز پردازش", "Zarand": "مرکز لجستیک"}


def _shift_rows(totals: dict, addresses: dict, deposit: int) -> dict[str, list]:
    result = {"AM": [], "PM": []}
    used_shift_keys: set[tuple[str, str, date, time]] = set()
    for (period, day, dep, site, start, end, groups, gender), capacity in sorted(totals.items()):
        task, title, default_gender = PROFILES[dep, site, period]
        if groups:
            # The Shiftino importer identifies a shift by task, title and start time.
            codes = []
            for group in groups:
                # Keep literal group names distinct from the abbreviations.
                literal = f"={group}" if group in RESERVED_TITLE_CODES or group.startswith("=") else group
                codes.append(GROUP_TITLE_CODES.get(group, literal))
            title += " (" + "|".join(codes) + ")"
        if gender != default_gender:
            title += " · " + gender
        base_title = title
        shift_key = (task, title, day, start)
        suffix = 0
        while shift_key in used_shift_keys:
            suffix += 1
            title = f"{base_title} ({suffix})"
            shift_key = (task, title, day, start)
        used_shift_keys.add(shift_key)
        end_day = day + timedelta(days=int(end <= start))
        duration = datetime.combine(end_day, end) - datetime.combine(day, start)
        # Round the prorated price to the nearest whole toman, with halves rounded up.
        price = (HOURLY_RATES_TOMANS[period] * duration.seconds + 1800) // 3600
        location = SITE_LABELS[site]
        result[period].append((
            task, title, gender, f"{JalaliDate(day):%Y/%m/%d} {start:%H:%M:%S}",
            f"{JalaliDate(end_day):%Y/%m/%d} {end:%H:%M:%S}", location, addresses[location],
            capacity, price, deposit, None, "|".join(groups),
        ))
    return result


def _import_workbook(template: ZipFile, rows: list) -> bytes:
    # Keep Excel's x14 dropdowns, cached address formulas and the allowed-values sheet.
    sheet = etree.fromstring(template.read(SHEET))
    data = sheet.find(XML + "sheetData")
    styles = {cell.get("r")[0]: cell.get("s") for cell in data[1] if cell.get("s")}
    del data[1:]
    last = len(rows) + 1
    sheet.find(XML + "dimension").set("ref", f"A1:L{last}")
    for number, values in enumerate(rows, 2):
        row = etree.SubElement(data, XML + "row", r=str(number))
        for column, value in zip("ABCDEFGHIJKL", values):
            cell = etree.SubElement(row, XML + "c", r=f"{column}{number}")
            if column in styles:
                cell.set("s", styles[column])
            if value is None:
                continue
            if column == "G":
                cell.set("t", "str")
                etree.SubElement(cell, XML + "f").text = (
                    f"""IF(F{number}="","",IFERROR(VLOOKUP(F{number},'مقادیر مجاز'!$B$2:$C$3,2,FALSE),""))"""
                )
                etree.SubElement(cell, XML + "v").text = value
            elif isinstance(value, int):
                etree.SubElement(cell, XML + "v").text = str(value)
            else:
                cell.set("t", "inlineStr")
                etree.SubElement(etree.SubElement(cell, XML + "is"), XML + "t").text = value
    for node in sheet.xpath('//*[local-name()="sqref" or @sqref]'):
        reference = node.get("sqref") or node.text or ""
        if last > 98 and reference in {"A2:A98", "C2:C98", "F2:F98", "L2:L98"}:
            extended = reference[:-2] + str(last)
            if "sqref" in node.attrib:
                node.set("sqref", extended)
            else:
                node.text = extended
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as output:
        for path in template.namelist():
            if path == "xl/calcChain.xml":
                continue
            content = template.read(path)
            if path == SHEET:
                content = etree.tostring(sheet, encoding="utf-8")
            elif path in ("[Content_Types].xml", "xl/_rels/workbook.xml.rels"):
                manifest = etree.fromstring(content)
                for item in list(manifest):
                    if (item.get("Target") or item.get("PartName") or "").endswith("calcChain.xml"):
                        manifest.remove(item)
                content = etree.tostring(manifest, encoding="utf-8")
            output.writestr(path, content)
    return buffer.getvalue()


@dataclass
class OpeningFiles:
    rows: dict[str, list]
    workbooks: dict[str, bytes]
    plans: list[dict]

    def archive(self) -> bytes:
        buffer = BytesIO()
        with ZipFile(buffer, "w", ZIP_DEFLATED) as files:
            for period, workbook in self.workbooks.items():
                files.writestr(f"shift-opening-{PERIOD_NAMES[period]}.xlsx", workbook)
        return buffer.getvalue()


def prepare_opening(payload: bytes, deposit_amount: object) -> OpeningFiles:
    amount = whole_toman_digits(deposit_amount)
    if not amount:
        raise ValueError("Enter the prepayment in whole tomans, zero or greater.")
    deposit = int(amount)
    totals, plans = _read_plan(payload)
    with closing(load_workbook(TEMPLATE, read_only=True, data_only=True)) as book:
        addresses = {row[1]: row[2] for row in book["مقادیر مجاز"].values if row[2]}
    rows_by_period = _shift_rows(totals, addresses, deposit)
    with ZipFile(TEMPLATE) as template:
        workbooks = {period: _import_workbook(template, rows) for period, rows in rows_by_period.items()}
    return OpeningFiles(rows_by_period, workbooks, plans)


def build_opening_files(payload: bytes, deposit_amount: object) -> tuple[bytes, dict[str, list]]:
    opening = prepare_opening(payload, deposit_amount)
    return opening.archive(), opening.rows


def opening_files(payload: bytes, deposit_amount: object) -> bytes:
    return build_opening_files(payload, deposit_amount)[0]
