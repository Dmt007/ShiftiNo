from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta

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
    rows = db.rows(f"""SELECT r.source_user_id, substr(s.start_at,1,10) work_date,s.task_name,{SHIFT_LOCATION_SQL} location,
        {SHIFT_PERIOD_SQL} shift_name,{BOOKING_KIND_SQL} booking_kind,{ATTENDANCE_OUTCOME_SQL} outcome
        FROM reportable_shifts s JOIN shift_reservations r ON r.source_shift_id=s.source_shift_id
        {ATTENDANCE_JOIN_SQL}
        WHERE s.start_at>=date(?) AND s.start_at<date(?, '+1 day') AND {REPORT_BOOKING_SQL}""", (date_from, date_to))
    groups = defaultdict(lambda: {"counts": Counter(), "people": set()})
    people_counts = defaultdict(Counter)
    weekly_counts = defaultdict(Counter)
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
        groups[key]["counts"]["booked"] += 1
        groups[key]["people"].add(row["source_user_id"])
        people_counts[row["source_user_id"]]["booked"] += 1
        week = date.fromisoformat(row["work_date"])
        week_key = (week - timedelta(days=(week.weekday() + 2) % 7)).isoformat()
        weekly_counts[week_key]["booked"] += 1
        if row["outcome"] in {"present", "absent"}:
            groups[key]["counts"][row["outcome"]] += 1
            people_counts[row["source_user_id"]][row["outcome"]] += 1
            weekly_counts[week_key][row["outcome"]] += 1
    result = []
    for key, group in groups.items():
        counts = group["counts"]
        booked = counts["booked"]
        result.append({"group": key, "people": len(group["people"]), "booked": booked, "present": counts["present"],
                       "absent": counts["absent"], "unresolved": max(0, booked - counts["present"] - counts["absent"]),
                       "attendance_ratio": round(100 * counts["present"] / booked, 1),
                       "absence_rate": round(100 * counts["absent"] / booked, 1),
                       "engagement": round(booked / len(group["people"]), 1) if group["people"] else None})
    result.sort(key=lambda row: (-row["booked"], row["group"]))
    total = sum(row["booked"] for row in result)
    present = sum(row["present"] for row in result)
    absent = sum(row["absent"] for row in result)
    people = len({row["source_user_id"] for row in rows if row["booking_kind"] == "booked"})
    summary = {"people": people, "booked": total, "present": present, "absent": absent,
               "unresolved": max(0, total - present - absent),
               "attendance_ratio": round(100 * present / total, 1) if total else None,
               "absence_rate": round(100 * absent / total, 1) if total else None,
               "engagement": round(total / people, 1) if people else None}
    buckets = tuple(
        (f"{start}–{start + 9}%", start, 101 if start == 90 else start + 10)
        for start in range(0, 100, 10)
    )
    person_ratios = [100 * counts["present"] / counts["booked"] for counts in people_counts.values() if counts["booked"]]
    distribution = [{"bucket": label, "people": sum(1 for ratio in person_ratios if low <= ratio < high)}
                   for label, low, high in buckets]
    summary["ratio_distribution"] = distribution
    summary["people_with_presence"] = sum(1 for counts in people_counts.values() if counts["present"])
    summary["people_zero_presence"] = sum(1 for counts in people_counts.values() if not counts["present"])
    summary["repeat_participants"] = sum(1 for counts in people_counts.values() if counts["booked"] >= 2)
    summary["repeat_participation_rate"] = round(100 * summary["repeat_participants"] / people, 1) if people else None
    summary["weekly"] = [{"week": week, "attendance_ratio": round(100 * counts["present"] / counts["booked"], 1) if counts["booked"] else None,
                          "booked": counts["booked"], "present": counts["present"], "absent": counts["absent"]}
                         for week, counts in sorted(weekly_counts.items())]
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
    chart_rows_data = sorted(rows, key=lambda row: (row["attendance_ratio"], -row["booked"]))[:20]
    for row in chart_rows_data:
        chart_rows.append(
            f'<div class="attendance-chart-row"><div class="attendance-chart-label"><span>{escape(str(row["group"]))}</span>'
            f'<b>{row["present"]} ({row["attendance_ratio"]:.1f}%)</b></div><div class="attendance-track" title="{row["present"]} present, {row["absent"]} absent">'
            f'<span class="attendance-present" style="width:{row["attendance_ratio"]}%"></span></div>'
            f'<small>{row["present"]} present · {row["absent"]} absent · {row["booked"]} booked</small></div>'
        )
    ratio_chart = '<section class="panel surface attendance-chart"><div class="chart-heading"><div><span class="eyebrow">PEOPLE DISTRIBUTION</span><h2>People by attendance ratio</h2></div></div>' + ''.join(f'<div class="attendance-chart-row"><div class="attendance-chart-label"><span>{escape(row["bucket"])}</span><b>{row["people"]} ({(100 * row["people"] / summary["people"] if summary["people"] else 0):.1f}%)</b></div><div class="attendance-track"><span class="attendance-present" style="width:{(100 * row["people"] / summary["people"] if summary["people"] else 0):.1f}%"></span></div></div>' for row in summary["ratio_distribution"]) + '</section>'
    profile = '<section class="panel surface attendance-chart"><div class="chart-heading"><div><span class="eyebrow">PARTICIPATION PROFILE</span><h2>Participation quality</h2></div></div>' + ''.join(f'<div class="attendance-chart-row"><div class="attendance-chart-label"><span>{escape(label)}</span><b>{value} ({(100 * value / summary["people"] if summary["people"] else 0):.1f}%)</b></div><div class="attendance-track"><span class="attendance-present" style="width:{(100 * value / summary["people"] if summary["people"] else 0):.1f}%"></span></div></div>' for label, value in (("People with at least one presence", summary["people_with_presence"]), ("People with zero presence", summary["people_zero_presence"]), ("Repeat participants", summary["repeat_participants"]))) + '</section>'
    trend = '<section class="panel surface attendance-chart"><div class="chart-heading"><div><span class="eyebrow">TREND</span><h2>Weekly attendance ratio</h2></div></div>' + ''.join(f'<div class="attendance-chart-row"><div class="attendance-chart-label"><span>{escape(row["week"])}</span><b>{row["present"]} ({row["attendance_ratio"]:.1f}%)</b></div><div class="attendance-track"><span class="attendance-present" style="width:{row["attendance_ratio"]}%"></span></div><small>{row["present"]} present · {row["absent"]} absent ({(100 * row["absent"] / row["booked"]):.1f}%) · {row["booked"]} booked</small></div>' for row in summary["weekly"] if row["attendance_ratio"] is not None) + '</section>'
    chart = '<section class="panel surface attendance-chart"><div class="chart-heading"><div><span class="eyebrow">GROUP COMPARISON</span><h2>Attendance ratio by ' + escape(DIMENSIONS[dimension]) + '</h2></div><span class="chart-note">Lowest ratio first · ' + str(min(20, len(rows))) + ' groups</span></div>' + ''.join(chart_rows or ['<p class="empty">No booked shifts match this range.</p>']) + '</section>'
    columns = {"group": "Group", "people": "People", "booked": "Booked shifts", "engagement": "Engagement", "present": "Present", "absent": "Absent", "unresolved": "Unresolved", "attendance_ratio": "Attendance ratio", "absence_rate": "Absence rate"}
    return layout(ANALYTICS_PATH, "Attendance analytics", "Compare attendance ratio and engagement across useful operating groups.",
                  controls + stats((("People", summary["people"], ""), ("Booked shifts", summary["booked"], ""), ("Engagement", summary["engagement"], "good"), ("Attendance ratio", f'{summary["attendance_ratio"]:.1f}%' if summary["attendance_ratio"] is not None else None, "good"), ("Absence rate", f'{summary["absence_rate"]:.1f}%' if summary["absence_rate"] is not None else None, "warn"), ("Unresolved", summary["unresolved"], ""), ("Repeat participation", f'{summary["repeat_participation_rate"]:.1f}%' if summary["repeat_participation_rate"] is not None else None, "good"))) +
                  ratio_chart + profile + trend + chart + table(DIMENSIONS[dimension], rows, columns, rates=("attendance_ratio", "absence_rate"), actions='<span class="table-context">Detailed records</span>', empty="No booked shifts match the selected range."),
                  style=".attendance-chart{padding:18px 20px 20px}.chart-heading{display:flex;align-items:end;justify-content:space-between;gap:16px;margin-bottom:18px}.chart-heading h2{margin:3px 0 0;font-size:16px}.eyebrow{font-size:10px;font-weight:800;letter-spacing:.12em;color:var(--accent-text)}.chart-note,.table-context{font-size:11px;color:var(--muted)}.attendance-chart-row{margin:0 0 14px}.attendance-chart-label{display:flex;justify-content:space-between;gap:16px;font-size:12px;line-height:18px}.attendance-chart-label span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:78%}.attendance-chart-label b{font-variant-numeric:tabular-nums}.attendance-track{height:10px;background:var(--track);border-radius:8px;overflow:hidden;margin-top:5px}.attendance-present{display:block;height:100%;background:linear-gradient(90deg,var(--accent),var(--accent-text));border-radius:8px}.attendance-chart small{display:block;color:var(--muted);font-size:11px;margin-top:4px}.data-panel{overflow:hidden}.data-panel .section-heading{padding:14px 18px}.data-panel .table-context{font-weight:500}@media(max-width:640px){.chart-heading{align-items:flex-start;flex-direction:column;gap:5px}}")
