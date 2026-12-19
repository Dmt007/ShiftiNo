from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date

from .db import Database
from .report_dimensions import ATTENDANCE_JOIN_SQL, ATTENDANCE_OUTCOME_SQL, BOOKING_KIND_SQL, REPORT_BOOKING_SQL, SHIFT_LOCATION_SQL, SHIFT_PERIOD_SQL


ANALYTICS_PATH = "/attendance-analytics"
DIMENSIONS = {
    "day": "Day of week",
    "location": "Location",
    "department": "Department",
    "shift": "Shift period",
    "shift_location": "Shift period + location",
    "department_location": "Department + location",
    "department_shift": "Department + shift period",
}


def tomorrow_capacity_alert(db: Database, today: date) -> dict:
    tomorrow = (today.fromordinal(today.toordinal() + 1)).isoformat()
    rows = db.rows("""SELECT COUNT(*) shift_count,
        COALESCE(SUM(MAX(0,total_capacity-booked_count)),0) open_slots
        FROM reportable_shifts WHERE is_active=1 AND date(start_at)=date(?)
        AND canceled_at IS NULL AND booked_count < total_capacity""", (tomorrow,))
    return {"shift_count": rows[0]["shift_count"], "open_slots": rows[0]["open_slots"]}


def _day_name(value: str) -> str:
    return ("Saturday", "Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday")[
        (date.fromisoformat(value).weekday() + 2) % 7
    ]


def attendance_distribution(db: Database, date_from: str, date_to: str, dimension: str) -> tuple[list[dict], dict]:
    dimension = dimension if dimension in DIMENSIONS else "day"
    rows = db.rows(f"""SELECT substr(s.start_at,1,10) work_date,s.task_name,{SHIFT_LOCATION_SQL} location,
        {SHIFT_PERIOD_SQL} shift_name,{BOOKING_KIND_SQL} booking_kind,{ATTENDANCE_OUTCOME_SQL} outcome
        FROM reportable_shifts s JOIN shift_reservations r ON r.source_shift_id=s.source_shift_id
        {ATTENDANCE_JOIN_SQL}
        WHERE s.start_at>=date(?) AND s.start_at<date(?, '+1 day') AND {REPORT_BOOKING_SQL}""", (date_from, date_to))
    groups = defaultdict(Counter)
    for row in rows:
        if row["booking_kind"] != "booked":
            continue
        task = row["task_name"] or "—"
        location = row["location"] or "—"
        shift = row["shift_name"] or "—"
        key = {
            "day": _day_name(row["work_date"]), "location": location, "department": task,
            "shift": shift, "shift_location": f"{shift} · {location}",
            "department_location": f"{task} · {location}", "department_shift": f"{task} · {shift}",
        }[dimension]
        groups[key]["booked"] += 1
        if row["outcome"] in {"present", "absent"}:
            groups[key][row["outcome"]] += 1
    result = []
    for key, counts in groups.items():
        booked = counts["booked"]
        result.append({"group": key, "booked": booked, "present": counts["present"],
                       "absent": counts["absent"], "attendance_ratio": round(100 * counts["present"] / booked, 1)})
    result.sort(key=lambda row: (-row["booked"], row["group"]))
    total = sum(row["booked"] for row in result)
    summary = {"booked": total, "present": sum(row["present"] for row in result),
               "absent": sum(row["absent"] for row in result),
               "attendance_ratio": round(100 * sum(row["present"] for row in result) / total, 1) if total else None}
    return result, summary


def analytics_page(fields: dict, rows: list[dict], summary: dict) -> str:
    from .panel_ui import layout, stats, table
    from html import escape
    dimension = fields["dimension"]
    options = "".join(
        f'<option value="{escape(key)}"{" selected" if key == dimension else ""}>{escape(label)}</option>'
        for key, label in DIMENSIONS.items()
    )
    controls = f'<form class="filters panel" method="get" action="{ANALYTICS_PATH}"><label>Group by<select name="dimension">{options}</select></label><label>From<input name="date_from" type="date" value="{escape(fields["date_from"])}"></label><label>To<input name="date_to" type="date" value="{escape(fields["date_to"])}"></label><button class="primary">Apply</button></form>'
    chart_rows = []
    for row in rows[:30]:
        chart_rows.append(
            f'<div class="attendance-chart-row"><div class="attendance-chart-label"><span>{escape(str(row["group"]))}</span>'
            f'<b>{row["attendance_ratio"]:.1f}%</b></div><div class="attendance-track" title="{row["present"]} present, {row["absent"]} absent">'
            f'<span class="attendance-present" style="width:{row["attendance_ratio"]}%"></span></div>'
            f'<small>{row["present"]} present · {row["absent"]} absent · {row["booked"]} booked</small></div>'
        )
    chart = '<section class="panel surface attendance-chart"><h2>Attendance ratio by ' + escape(DIMENSIONS[dimension]) + '</h2>' + ''.join(chart_rows or ['<p class="empty">No completed booked shifts match this range.</p>']) + '</section>'
    return layout(ANALYTICS_PATH, "Attendance analytics", "Compare attendance ratio and engagement across useful operating groups.",
                  controls + stats((("Eligible bookings", summary["booked"], ""), ("Present", summary["present"], "good"),
                                    ("Absent", summary["absent"], "warn"), ("Attendance ratio", f'{summary["attendance_ratio"]:.1f}%' if summary["attendance_ratio"] is not None else None, "good"))) +
                  chart + table(DIMENSIONS[dimension], rows, {"group": "Group", "booked": "Booked shifts", "present": "Present", "absent": "Absent", "attendance_ratio": "Attendance ratio"}, rates=("attendance_ratio",), empty="No booked shifts match the selected range."),
                  style=".attendance-chart-row{margin:0 0 16px}.attendance-chart-label{display:flex;justify-content:space-between;gap:12px;font-size:13px}.attendance-track{height:12px;background:var(--track);border-radius:8px;overflow:hidden;margin-top:6px}.attendance-present{display:block;height:100%;background:var(--good);border-radius:8px}.attendance-chart small{display:block;color:var(--muted);font-size:11px;margin-top:4px}")
