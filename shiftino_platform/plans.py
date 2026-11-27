from __future__ import annotations

import json
from collections import defaultdict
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


def plan_targets(db: Database) -> dict[tuple[str, str, str, str], int]:
    # A later entry takes precedence when equivalent keys use different labels.
    rows = db.rows("SELECT work_date,department,location_code,shift_code,plan_value FROM plans ORDER BY updated_at,id")
    return {
        plan_key(row["work_date"], row["department"], row["location_code"], row["shift_code"]): row["plan_value"]
        for row in rows
    }


def _excel_targets(path: Path, source: str) -> list[dict]:
    required = ("تاریخ شیفت", "دپارتمان", "مکان", "شیفت", "حضور")
    counts: dict[tuple[str, str, str, str], int] = defaultdict(int)
    with closing(load_workbook(path, read_only=True, data_only=True)) as workbook:
        sheet = workbook["پلن"] if "پلن" in workbook.sheetnames else workbook.active
        rows = sheet.iter_rows(values_only=True)
        headers = {normalize_key_value(value): index for index, value in enumerate(next(rows, ()))}
        missing = [header for header in required if header not in headers]
        if missing:
            raise ValueError(f"Missing plan columns: {', '.join(missing)}")
        for number, values in enumerate(rows, 2):
            if not any(value not in (None, "") for value in values):
                continue
            work_date, department, location, shift, attendance = (values[headers[key]] for key in required)
            key = plan_key(work_date, department, location, shift)
            try:
                date.fromisoformat(key[0])
                if not all(normalize_key_value(value) for value in (department, location, shift)):
                    raise ValueError("Missing department, location or shift period")
                if key[3] not in {"AM", "PM"}:
                    raise ValueError("Unknown shift period")
                target = Decimal(normalize_key_value(attendance))
                if not target.is_finite() or target < 0 or target != target.to_integral_value():
                    raise ValueError("Attendance must be a nonnegative whole number")
            except (ValueError, InvalidOperation) as exc:
                raise ValueError(f"Invalid plan on row {number}: {exc}") from exc
            counts[key] += int(target)
    if not counts:
        raise ValueError("The workbook contains no attendance plans")
    return [
        {"work_date": day, "department": department, "location_code": location,
         "shift_code": shift, "plan_value": total, "source": source}
        for (day, department, location, shift), total in counts.items()
    ]


def _first(row: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if row.get(key) is not None:
            return row[key]
    return None


def load_plan_file(db: Database, path: str | Path, source: str = "user") -> int:
    path = Path(path)
    if path.suffix.casefold() == ".xlsx":
        targets = _excel_targets(path, f"xlsx:{path.name}" if source == "user" else source)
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
        row = {
            "work_date": _first(raw, "work_date", "date"),
            "department": _first(raw, "department", "task"),
            "location_code": _first(raw, "location_code", "location"),
            "shift_code": _first(raw, "shift_code", "shift"),
            "plan_value": _first(raw, "plan_value", "plan"),
            "source": raw.get("source", source),
        }
        missing = [key for key in ("work_date", "department", "location_code", "shift_code", "plan_value") if row[key] in (None, "")]
        if missing:
            raise ValueError(f"Missing plan fields: {', '.join(missing)}")
        try:
            row["plan_value"] = int(row["plan_value"])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid plan value for {row['work_date']}") from exc
        if row["plan_value"] < 0:
            raise ValueError(f"Plan value cannot be negative for {row['work_date']}")
        targets.append(row)
    db.upsert_plans(targets)
    return len(targets)
