from __future__ import annotations

import json
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from .db import Database
from .keys import normalize_key_value
from .locations import report_location


DEPARTMENTS = {
    "fc": "FC",
    "fulfillment center": "FC",
    "fulfillment center (fc)": "FC",
    "dispatch": "Dispatch",
    "hub": "HUB",
    "as": "AS",
    "rts": "RTS",
}
SHIFT_CODES = {
    "am": "AM", "day": "AM", "morning": "AM", "صبح": "AM", "روز": "AM",
    "pm": "PM", "night": "PM", "evening": "PM", "شب": "PM", "عصر": "PM",
}

PLAN_DIMENSIONS = ("work_date", "department", "location_code", "shift_code")
PLAN_VALUES = ("capacity_plan_value", "attendance_plan_value")


def plan_key(work_date: object, department: object, location: object, shift: object) -> tuple[str, str, str, str]:
    if isinstance(work_date, datetime):
        work_date = work_date.date()
    task = normalize_key_value(department)
    site = report_location(str(location) if location else None, None)
    period = normalize_key_value(shift)
    return (
        normalize_key_value(work_date),
        DEPARTMENTS.get(task, task),
        site,
        SHIFT_CODES.get(period, period),
    )


def plan_targets(db: Database, plan_type: str = "attendance") -> dict[tuple[str, str, str, str], int]:
    # A later entry takes precedence when equivalent keys use different labels.
    column = "capacity_plan_value" if plan_type == "capacity" else "attendance_plan_value"
    rows = db.rows(f"""SELECT work_date,department,location_code,shift_code,{column} plan_value
        FROM plans WHERE {column} IS NOT NULL ORDER BY updated_at,id""")
    return {
        plan_key(row["work_date"], row["department"], row["location_code"], row["shift_code"]): row["plan_value"]
        for row in rows
    }


def plan_entry(dimensions: tuple, capacity: object, attendance: object, source: str = "user") -> dict:
    key = plan_key(*dimensions)
    date.fromisoformat(key[0])
    if not all(normalize_key_value(value) for value in dimensions) or key[3] not in {"AM", "PM"}:
        raise ValueError("Enter a date, department, location and a valid shift period.")
    row = dict(zip(PLAN_DIMENSIONS, key))
    row["source"] = source
    for field, value in zip(PLAN_VALUES, (capacity, attendance)):
        text = normalize_key_value(value)
        if not text:
            continue
        try:
            target = Decimal(text)
            if not target.is_finite() or target < 0 or target > 2**63 - 1 or target != target.to_integral_value():
                raise ValueError
        except (InvalidOperation, ValueError) as exc:
            raise ValueError("Plan targets must be nonnegative whole numbers.") from exc
        row[field] = int(target)
    if not any(field in row for field in PLAN_VALUES):
        raise ValueError("Enter a capacity target or an attendance target.")
    return row


def _excel_targets(path: Path, source: str) -> list[dict]:
    required = ("تاریخ شیفت", "دپارتمان", "مکان", "شیفت")
    counts: dict[tuple[str, str, str, str], dict[str, int]] = {}
    with closing(load_workbook(path, read_only=True, data_only=True)) as workbook:
        sheet = workbook["پلن"] if "پلن" in workbook.sheetnames else workbook.active
        rows = sheet.iter_rows(values_only=True)
        headers = {normalize_key_value(value): index for index, value in enumerate(next(rows, ()))}
        missing = [header for header in required if header not in headers]
        if missing:
            raise ValueError(f"Missing plan columns: {', '.join(missing)}")
        capacity_header = next((headers[key] for key in ("پلن ظرفیت", "ظرفیت باز", "ظرفیت") if key in headers), None)
        attendance_header = headers.get("حضور")
        if capacity_header is None and attendance_header is None:
            raise ValueError("Missing plan columns: attendance or capacity")
        for number, values in enumerate(rows, 2):
            if not any(value not in (None, "") for value in values):
                continue
            dimensions = tuple(values[headers[key]] for key in required)
            capacity = values[capacity_header] if capacity_header is not None else None
            attendance = values[attendance_header] if attendance_header is not None else None
            try:
                row = plan_entry(dimensions, capacity, attendance, source)
            except ValueError as exc:
                raise ValueError(f"Invalid plan on row {number}: {exc}") from exc
            key = tuple(row[field] for field in PLAN_DIMENSIONS)
            totals = counts.setdefault(key, {})
            for field in PLAN_VALUES:
                if field in row:
                    totals[field] = totals.get(field, 0) + row[field]
    if not counts:
        raise ValueError("The workbook contains no plans")
    return [
        plan_entry(key, totals.get(PLAN_VALUES[0]), totals.get(PLAN_VALUES[1]), source)
        for key, totals in counts.items()
    ]


def _first(row: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if row.get(key) is not None:
            return row[key]
    return None


def load_plan_file(db: Database, path: str | Path, source: str = "user", *, dry_run: bool = False) -> int:
    path = Path(path)
    if path.suffix.casefold() == ".xlsx":
        targets = _excel_targets(path, f"xlsx:{path.name}" if source == "user" else source)
        if not dry_run:
            db.upsert_plans(targets)
        return len(targets)
    value = json.loads(path.read_text(encoding="utf-8"))
    rows = value.get("plans", value) if isinstance(value, dict) else value
    if not isinstance(rows, list):
        raise ValueError("Plan file must contain a JSON list or an object with a plans list")
    targets = []
    for raw in rows:
        if not isinstance(raw, dict):
            raise ValueError("Every plan row must be an object")
        dimensions = (
            _first(raw, "work_date", "date"), _first(raw, "department", "task"),
            _first(raw, "location_code", "location"), _first(raw, "shift_code", "shift"),
        )
        capacity = _first(raw, "capacity_plan_value", "capacity_plan", "open_capacity_plan")
        attendance = _first(raw, "attendance_plan_value", "attendance_plan", "plan_value", "plan")
        try:
            targets.append(plan_entry(dimensions, capacity, attendance, raw.get("source", source)))
        except ValueError as exc:
            raise ValueError(f"Invalid plan for {dimensions[0]}: {exc}") from exc
    if not dry_run:
        db.upsert_plans(targets)
    return len(targets)
