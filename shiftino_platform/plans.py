from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .db import Database


def _first(row: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if row.get(key) is not None:
            return row[key]
    return None


def load_plan_file(db: Database, path: str | Path, source: str = "user") -> int:
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = value.get("plans", value) if isinstance(value, dict) else value
    if not isinstance(rows, list):
        raise ValueError("Plan file must contain a JSON list or an object with a plans list")
    count = 0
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
        db.upsert_plan(row)
        count += 1
    return count
