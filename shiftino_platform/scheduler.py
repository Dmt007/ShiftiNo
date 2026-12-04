from __future__ import annotations

import time
from datetime import date, datetime, timedelta
from typing import Any

from .db import Database
from .jobs import sync_attendance, sync_reservations, sync_shifts, sync_user_directory, sync_user_groups
from .report_dimensions import TEHRAN


DEFAULT_INTERVALS = {
    "shifts": 15 * 60,
    "user_groups": 30 * 60,
    "shift_reservations": 10 * 60,
    "attendance": 5 * 60,
    "user_directory": 24 * 60 * 60,
}


def default_params(source: str, today: date | None = None) -> dict[str, Any]:
    today = today or datetime.now(TEHRAN).date()
    if source == "shifts":
        return {"date_from": (today - timedelta(days=7)).isoformat(), "date_to": (today + timedelta(days=14)).isoformat()}
    if source == "attendance":
        return {"date_from": (today - timedelta(days=7)).isoformat(), "date_to": today.isoformat()}
    if source == "shift_reservations":
        return {"date_from": (today - timedelta(days=7)).isoformat(), "date_to": (today + timedelta(days=7)).isoformat()}
    return {}


def run_once(db: Database, client: Any, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    params = dict(params or {})
    result: list[dict[str, Any]] = []
    for source, function in (
        ("shifts", sync_shifts),
        ("user_groups", sync_user_groups),
        ("shift_reservations", sync_reservations),
        ("attendance", sync_attendance),
        ("user_directory", sync_user_directory),
    ):
        source_params = {**default_params(source), **params}
        result.append(function(db, client, source_params))
    return result


def run_scheduler(
    db: Database,
    client: Any,
    once: bool = False,
    sleep_seconds: int = 30,
    params: dict[str, Any] | None = None,
    max_cycles: int | None = None,
) -> None:
    if once:
        run_once(db, client, params)
        return
    last_run: dict[str, float] = {}
    cycles = 0
    while max_cycles is None or cycles < max_cycles:
        now = time.monotonic()
        for source, interval in DEFAULT_INTERVALS.items():
            if source in last_run and now - last_run[source] < interval:
                continue
            source_params = {**default_params(source), **(params or {})}
            function = {
                "shifts": sync_shifts,
                "user_groups": sync_user_groups,
                "shift_reservations": sync_reservations,
                "attendance": sync_attendance,
                "user_directory": sync_user_directory,
            }[source]
            function(db, client, source_params)
            last_run[source] = time.monotonic()
        cycles += 1
        if max_cycles is None or cycles < max_cycles:
            time.sleep(max(1, sleep_seconds))
