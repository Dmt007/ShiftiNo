from __future__ import annotations

from html import escape

from .panel_ui import PAGE_SIZE, filters, layout, link, page_number, paging, stats, table, with_query

PLAN_COLUMNS = {
    "work_date": "Date", "department": "Department", "location_code": "Location",
    "shift_code": "Shift period", "capacity_plan_value": "Capacity plan",
    "attendance_plan_value": "Attendance plan", "source": "Source",
}


def user_group_filter(groups: list[dict], selected: str) -> str:
    options = ['<option value="">All groups</option>']
    for group in groups:
        group_id = group["source_group_id"]
        current = " selected" if group_id == selected else ""
        options.append(f'<option value="{escape(group_id)}"{current}>{escape(group["name"])}</option>')
    return (
        '<form class="filters panel" method="get" action="/users" aria-label="Filter users">'
        f'<label>Group<select name="group">{"".join(options)}</select></label>'
        '<button class="primary">Apply filter</button></form>'
    )


def overview(data: dict) -> str:
    m = data["metrics"]
    attendance_rate = m["attendance_rate"]
    indicators = stats((
        ("Stored shifts", m["total"], ""),
        ("Active shifts", m["active_shifts"] or 0, ""),
        ("Booked", m["reserved"], ""),
        ("Open capacity", m["open"], "good"),
        ("Present", m["present"] or 0, "good"),
        ("Absent", m["absent"] or 0, "warn"),
        ("Attendance rate vs plan", f"{attendance_rate:.1f}%" if attendance_rate is not None else None, "good"),
    ))
    capacity = table(
        "Latest capacity by work date", data["latest"],
        {"work_date": "Date", "task_name": "Task", "location": "Location", "shift_name": "Shift period",
         "reserved": "Booked", "attendance_count": "Present", "open": "Open"},
        actions=link("/shift-performance", "Shift report"),
        empty="Update shift data to see capacity by work date.",
    )
    runs = table(
        "Recent synchronization", data["runs"],
        {"source_key": "Source", "status": "Status", "rows_written": "Rows", "retry_count": "Retries", "finished_at": "Finished"},
        actions=link("/sync-runs", "Sync history"),
    )
    issues = table(
        "Open data quality issues", data["issues"],
        {"severity": "Severity", "rule_code": "Rule", "entity_key": "Entity", "created_at": "Created"},
        actions=link("/issues", "All issues"),
        empty="No open data quality issues.",
    )
    exports = '<section class="panel surface"><h2>Exports</h2><div class="export-links">' + "".join((
        link("/api/export/daily-summary.xlsx", "Daily summary"),
        link("/api/export/shifts.xlsx", "Shift records"),
        link("/api/export/performance.xlsx", "People performance"),
        link("/api/export/attendance.csv", "Attendance CSV"),
    )) + "</div></section>"
    content = (
        indicators
        + '<p class="overview-notes">'
        + f'{m["over_capacity"] or 0:,} shifts above capacity'
        + '</p>' + f'<div class="overview-capacity">{capacity}</div>'
        + f'<div class="dashboard-split">{runs}{issues}</div>' + exports
    )
    return layout("/", "Operations overview", "Shift capacity, bookings and attendance across the stored data.", content,
                  actions=link("/sync", "Update data", primary=True))


def report(
    path: str,
    title: str,
    description: str,
    rows: list[dict],
    columns: dict[str, str],
    fields: dict,
    requested_page: str,
    *,
    label: str,
    unit: str,
    rates: tuple[str, ...] = (),
    cards: tuple[tuple[str, object, str], ...] = (),
    extra_fields: tuple[tuple[str, str, str], ...] = (),
    export: str = "",
    actions: str = "",
    note: str = "",
    total: int | None = None,
) -> str:
    count = len(rows) if total is None else total
    page = page_number(requested_page, count)
    visible = rows[(page - 1) * PAGE_SIZE:page * PAGE_SIZE] if total is None else rows
    hint = f'<p class="overview-notes">{note}</p>' if note else ""
    content = (
        filters(path, fields, extra_fields)
        + (stats(cards) if cards else "")
        + hint
        + table(label, visible, columns, rates=rates, footer=paging(path, fields, page, count, unit),
                empty="No results match the selected filters.")
    )
    if export:
        actions += link(with_query(export, fields), "Download Excel")
    return layout(path, title, description, content, actions=actions)


def plans(rows: list[dict], requested_page: str) -> str:
    form = """<section class="panel data-panel"><header class="section-heading"><h2>Set daily plans</h2></header>
<form class="plan-form" method="post" action="/plans">
<label>Date<input name="work_date" type="date" required></label>
<label>Department<input name="department" required></label>
<label>Location<input name="location_code" required></label>
<label>Shift period<select name="shift_code"><option value="AM">Day</option><option value="PM">Night</option></select></label>
<label>Capacity plan<input name="capacity_plan_value" type="number" min="0" step="1"></label>
<label>Attendance plan<input name="attendance_plan_value" type="number" min="0" step="1"></label>
<button class="primary">Save plan</button></form></section>"""
    page = page_number(requested_page, len(rows))
    visible = rows[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]
    saved = table(
        "Saved plans", visible, PLAN_COLUMNS,
        actions=link("/api/export/plans.xlsx", "Download Excel"),
        footer=paging("/plans", {}, page, len(rows), "plans"),
        empty="No daily plans have been saved yet.",
    )
    return layout("/plans", "Daily plans", "Set capacity and attendance targets by date, department, location and shift period. Fill in the targets you want to update.", form + saved)
