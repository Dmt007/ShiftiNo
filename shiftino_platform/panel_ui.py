from __future__ import annotations

from html import escape
from urllib.parse import urlencode


NAVIGATION = (
    ("Workspace", (("/", "Overview"), ("/sync", "Update data"), ("/plans", "Daily plans"))),
    ("Reports", (("/shift-performance", "Shift performance"), ("/performance", "People performance"), ("/attendance-audit", "Attendance audit"))),
    ("Records", (("/shifts", "Shifts"), ("/reservations", "Reservations"), ("/attendance", "Attendance"), ("/users", "Users"), ("/groups", "Groups"))),
    ("System", (("/sync-runs", "Sync runs"), ("/issues", "Data quality"), ("/snapshots", "Raw snapshots"), ("/history", "Entity history"), ("/audit", "Audit log"))),
)

PAGE_SIZE = 50
LOGO_URL = "/assets/shiftino-logo.png"


def link(href: str, label: str, *, primary: bool = False) -> str:
    kind = "button primary" if primary else "button"
    return f'<a class="{kind}" href="{escape(href)}">{escape(label)}</a>'


def with_query(path: str, fields: dict) -> str:
    query = urlencode({key: value for key, value in fields.items() if value not in ("", None)})
    return f"{path}?{query}" if query else path


def layout(path: str, title: str, description: str, content: str, *, actions: str = "", style: str = "", script: str = "") -> str:
    current = ' aria-current="page"'
    groups = "".join(
        f'<section class="nav-group"><p>{group}</p>'
        + "".join(f'<a href="{href}"{current if href == path else ""}>{label}</a>' for href, label in links)
        + '</section>'
        for group, links in NAVIGATION
    )
    intro = f'<p>{escape(description)}</p>' if description else ""
    tools = f'<div class="page-actions">{actions}</div>' if actions else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#b300ad"><link rel="icon" type="image/png" href="{LOGO_URL}">
<title>{escape(title)} · Shiftino</title><style>{STYLE}{style}</style></head><body>
<a class="skip" href="#main">Skip to content</a>
<div class="app">
<aside class="app-nav"><a class="brand" href="/"><img src="{LOGO_URL}" width="40" height="40" alt="">Shiftino</a>
<button class="menu-toggle" type="button" aria-controls="workspace-nav" aria-expanded="false">Menu</button>
<nav id="workspace-nav" aria-label="Workspace">{groups}</nav></aside>
<main id="main" class="main">
<header class="page-head"><div><h1>{escape(title)}</h1>{intro}</div>{tools}</header>
{content}
</main></div><script>{MENU_SCRIPT}{script}</script></body></html>"""


def stats(items: tuple[tuple[str, object, str], ...]) -> str:
    cards = []
    for label, value, tone in items:
        display = f"{value:,}" if isinstance(value, int) else "—" if value is None else str(value)
        cards.append(f'<div class="stat {escape(tone)}"><dt>{escape(label)}</dt><dd>{escape(display)}</dd></div>')
    return '<dl class="stat-grid">' + "".join(cards) + '</dl>'


def filters(path: str, fields: dict, extra_fields: tuple[tuple[str, str, str], ...] = ()) -> str:
    controls = []
    for key, label in (("date_from", "From"), ("date_to", "To")):
        controls.append(f'<label>{label}<input type="date" name="{key}" value="{escape(fields.get(key, ""))}"></label>')
    for key, label, placeholder in extra_fields:
        controls.append(
            f'<label>{escape(label)}<input name="{escape(key)}" value="{escape(fields.get(key, ""))}" placeholder="{escape(placeholder)}"></label>'
        )
    reset = link(path, "Clear filters") if any(fields.values()) else ""
    return (
        f'<form class="filters panel" method="get" action="{escape(path)}" aria-label="Report filters">'
        + "".join(controls) + f'<div class="filter-actions"><button class="primary">Apply filters</button>{reset}</div></form>'
    )


def page_number(value: str, total: int) -> int:
    try:
        requested = int(value)
    except ValueError:
        requested = 1
    return max(1, min(requested, max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)))


def paging(path: str, fields: dict, page: int, total: int, unit: str) -> str:
    if not total:
        return ""
    start, end = (page - 1) * PAGE_SIZE + 1, min(page * PAGE_SIZE, total)
    label = f'{start:,}–{end:,} of {total:,} {escape(unit)}'
    steps = []
    if page > 1:
        steps.append(link(with_query(path, {**fields, "page": page - 1}), "Previous"))
    if end < total:
        steps.append(link(with_query(path, {**fields, "page": page + 1}), "Next"))
    return f'<nav class="pagination" aria-label="Table pages"><span>{label}</span><div>{"".join(steps)}</div></nav>'


STATUS = {
    "succeeded": ("Succeeded", "good"), "running": ("Running", "info"), "queued": ("Queued", "info"),
    "failed": ("Failed", "bad"), "partial": ("Partial", "warn"),
    "blocking": ("Blocking", "bad"), "warning": ("Warning", "warn"), "info": ("Info", "info"),
    "present_full": ("Present", "good"), "present_partial": ("Partial presence", "good"), "in_progress": ("In progress", "info"),
    "absent": ("Absent", "bad"), "pending": ("Pending", "warn"), "unknown": ("Unknown", "neutral"),
    "canceled": ("Canceled", "neutral"), "cancelled": ("Canceled", "neutral"),
    "reserved": ("Reserved", "info"), "confirmed": ("Confirmed", "good"), "completed": ("Completed", "good"),
}
PERIODS = {"Day": "day", "Night": "night", "Other": "neutral", "AM": "day", "PM": "night"}


def _cell(key: str, value: object, rates: tuple[str, ...]) -> str:
    if value in (None, ""):
        return '<span class="muted">—</span>'
    if key in rates:
        rate = float(value)
        tone = "bad" if key == "fulfillment_rate" and rate > 100 else ("warn" if key == "absence_rate" else "good")
        width = max(0, min(rate, 100))
        return (
            f'<span class="rate {tone}"><span class="track" aria-hidden="true"><span style="width:{width}%"></span></span>'
            f'<span>{rate:.1f}%</span></span>'
        )
    if key in {"shift_name", "shift_code"} and value in PERIODS:
        label = {"AM": "Day", "PM": "Night"}.get(value, value)
        return f'<span class="tag {PERIODS[value]}">{label}</span>'
    if key in {"status", "reservation_status", "attendance_status", "severity"} and value in STATUS:
        label, tone = STATUS[value]
        return f'<span class="tag {tone}">{label}</span>'
    if key == "is_active" and value in (0, 1):
        return '<span class="tag good">Active</span>' if value else '<span class="tag neutral">Inactive</span>'
    if key.endswith(("_json", "_payload", "_params")):
        return f'<details class="payload"><summary>View data</summary><pre>{escape(str(value))}</pre></details>'
    if isinstance(value, (int, float)):
        return f"{value:,}"
    text = str(value)
    kind = ' class="long-value"' if len(text) > 54 else ""
    return f'<bdi{kind}>{escape(text)}</bdi>'


def table(
    label: str,
    rows: list[dict],
    columns: dict[str, str],
    *,
    rates: tuple[str, ...] = (),
    footer: str = "",
    actions: str = "",
    empty: str = "No records found.",
    show_heading: bool = True,
) -> str:
    numeric = {key for key in columns if key in rates or (rows and isinstance(rows[0].get(key), (int, float)) and key != "is_active")}
    cells = []
    for row in rows:
        cells.append("<tr>" + "".join(
            f'<td class="{"number" if key in numeric else "text"}{" task-name" if key == "task_name" else ""}">'
            f'{_cell(key, row.get(key), rates)}</td>' for key in columns
        ) + "</tr>")
    head = "".join(
        f'<th scope="col" class="{"number" if key in numeric else "text"}">{escape(title)}</th>'
        for key, title in columns.items()
    )
    body = "".join(cells) or f'<tr><td colspan="{len(columns)}" class="empty">{escape(empty)}</td></tr>'
    heading = f'<header class="section-heading"><h2>{escape(label)}</h2>{actions}</header>' if show_heading else ""
    return (
        '<section class="panel data-panel">' + heading
        + f'<div class="table-wrap" tabindex="0" role="region" aria-label="{escape(label)}">'
        + f'<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>{footer}</section>'
    )


MENU_SCRIPT = """
(() => {
    const toggle = document.querySelector('.menu-toggle');
    const nav = document.querySelector('.app-nav');
    toggle.addEventListener('click', () => {
        const expanded = nav.toggleAttribute('data-expanded');
        toggle.setAttribute('aria-expanded', String(expanded));
    });
})();
"""


STYLE = """
:root{font-family:Inter,"Segoe UI",Arial,sans-serif;color:#0a0a0a;background:#fafafa;line-height:1.45;
--ink:#0a0a0a;--muted:#65656c;--line:#ededed;--surface:#fff;--accent:#b300ad;--accent-dark:#8a0086;
--accent-tint:#fff0fe;--primary-foreground:#fafafa;--sidebar:#fafafa;--sidebar-ink:#3f3f46;--sidebar-border:#e8e8e8;--focus:#b300ad}
*{box-sizing:border-box}
body{margin:0}
a{color:var(--accent)}
button,input,select{font:inherit}
:focus-visible{outline:2px solid var(--focus);outline-offset:3px}
.skip{position:fixed;top:8px;left:8px;z-index:10;background:white;padding:10px;transform:translateY(-160%)}
.skip:focus{transform:none}
.app{display:grid;grid-template-columns:218px minmax(0,1fr);min-height:100vh}
.app-nav{position:sticky;top:0;height:100dvh;overflow:auto;padding:18px 14px;background:var(--sidebar);color:var(--sidebar-ink);border-right:1px solid var(--sidebar-border)}
.brand{display:flex;align-items:center;gap:5px;color:var(--ink);text-decoration:none;font-size:21px;font-weight:750;letter-spacing:-.04em;margin:0 4px 20px}
.brand img{display:block;object-fit:contain;flex:none}
.nav-group{margin:0 0 13px}
.nav-group p{margin:0 10px 4px;color:var(--muted);font-size:11px;font-weight:650}
.nav-group a{display:flex;align-items:center;min-height:35px;margin:1px 0;padding:6px 10px;border-radius:7px;color:var(--sidebar-ink);text-decoration:none;white-space:nowrap;font-size:13px}
.nav-group a:hover{background:var(--accent-tint);color:var(--accent-dark)}
.nav-group a[aria-current]{font-weight:700;background:var(--accent-tint);color:var(--accent);box-shadow:inset 2px 0 var(--accent)}
.menu-toggle{display:none}
.main{width:100%;max-width:1640px;min-width:0;padding:28px clamp(18px,3vw,42px) 44px}
.page-head{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;margin:0 0 20px}
.page-head h1{margin:0;color:var(--ink);font-size:clamp(24px,3vw,32px);line-height:1.15;letter-spacing:-.04em;text-wrap:balance}
.page-head p{margin:6px 0 0;color:var(--muted);font-size:14px;text-wrap:pretty}
.overview-notes{margin:-4px 0 13px;color:var(--muted);font-size:12px}
.page-actions,.filter-actions,.pagination div,.export-links{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.button,button{display:inline-flex;align-items:center;justify-content:center;min-height:40px;padding:7px 12px;border:1px solid var(--line);
border-radius:8px;background:var(--surface);color:var(--accent-dark);font-size:13px;font-weight:650;text-decoration:none;cursor:pointer;white-space:nowrap}
.button:hover,button:hover{background:var(--accent-tint);border-color:#edc9ed}
.primary{border-color:var(--accent);background:var(--accent);color:var(--primary-foreground)}
.primary:hover{border-color:var(--accent-dark);background:var(--accent-dark);color:var(--primary-foreground)}
button:disabled{opacity:.55;cursor:default}
.panel{background:var(--surface);border:1px solid var(--line);border-radius:12px;min-width:0;margin:0 0 16px}
.surface{padding:16px}
.section-heading{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:13px 15px;border-bottom:1px solid var(--line)}
.section-heading h2,.surface h2{font-size:15px;margin:0;font-weight:730;letter-spacing:-.015em}
.surface h2{margin-bottom:12px}
.stat-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(132px,1fr));gap:8px;margin:0 0 16px}
.stat{padding:11px 12px;background:#fff;border:1px solid var(--line);border-radius:10px;min-width:0}
.stat dt{font-size:12px;color:var(--muted);font-weight:630}
.stat dd{margin:4px 0 0;font-size:25px;line-height:1.2;font-weight:740;letter-spacing:-.035em;font-variant-numeric:tabular-nums}
.stat.good dd{color:#17634f}.stat.warn dd{color:#80500c}.stat.bad dd{color:#9d3344}
.dashboard-split{display:grid;grid-template-columns:1fr 1fr;gap:14px;align-items:start}
.overview-capacity .table-wrap{max-height:335px}
.filters,.plan-form{display:flex;align-items:end;gap:10px;flex-wrap:wrap;padding:13px 14px}
.filters label,.plan-form label{display:grid;gap:4px;font-size:12px;color:var(--sidebar-ink);font-weight:650}
.filters input,.plan-form input,.plan-form select{height:40px;min-width:0;width:100%;padding:6px 8px;border-radius:8px;border:1px solid #dedee2;color:var(--ink);background:#fafafa;font-size:13px;font-weight:500}
.filters input[type="date"]{width:124px}
.filters input:not([type="date"]){width:140px}
.plan-form label{flex:1;min-width:126px}
.table-wrap{overflow:auto;max-height:68vh;overscroll-behavior:contain}
.table-wrap:focus-visible{outline-offset:-2px}
table{width:100%;border-spacing:0;text-align:left;font-size:13px;white-space:nowrap;font-variant-numeric:tabular-nums}
th,td{padding:9px;border-bottom:1px solid var(--line)}
th{position:sticky;top:0;z-index:1;background:#f5f3f5;color:var(--sidebar-ink);font-size:11px;font-weight:750}
th.number,td.number{text-align:right}
tbody tr:nth-child(even){background:#fcfbfc}
tbody tr:hover{background:#fff7fe}
td.text bdi{vertical-align:bottom}
td.text .long-value{display:block;min-width:210px;max-width:26rem;white-space:normal;overflow-wrap:anywhere}
td.task-name bdi{display:block;min-width:75px;max-width:140px;white-space:normal}
.empty{text-align:center;color:var(--muted);padding:24px 12px}
.muted{color:var(--muted)}
.tag{display:inline-block;border-radius:6px;padding:2px 7px;font-size:11px;font-weight:650}
.tag.good{background:#e1f2e8;color:#175941}.tag.warn,.tag.day{background:#f9edd6;color:#7b4d0d}
.tag.bad{background:#f8e5e8;color:#913145}.tag.info,.tag.night{background:#e9ecf9;color:#454d86}
.tag.neutral{background:#ededed;color:var(--sidebar-ink)}
.rate{display:inline-flex;align-items:center;gap:7px;color:var(--sidebar-ink);min-width:98px;justify-content:space-between}
.track{width:42px;height:5px;background:#edebee;border-radius:4px;overflow:hidden}
.track span{display:block;height:100%;background:var(--accent);border-radius:inherit}
.rate.warn .track span{background:#a67435}.rate.bad .track span{background:#a74b5b}
.payload summary{cursor:pointer;color:var(--accent);font-weight:600}
.payload pre{max-width:min(42vw,460px);max-height:18rem;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere}
.pagination{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:10px 14px;color:var(--muted);font-size:12px}
.export-links{margin-top:10px}
@media(max-width:1060px){.dashboard-split{grid-template-columns:1fr}}
@media(max-width:800px){
 .app{grid-template-columns:minmax(0,1fr)}
 .app-nav{position:static;height:auto;padding:10px 14px;display:grid;grid-template-columns:1fr auto;align-items:center;border-right:0;border-bottom:1px solid var(--sidebar-border)}
 .brand{margin:0}.brand img{width:34px;height:34px}
 .app-nav .menu-toggle{display:inline-flex}
 .app-nav nav{display:none;grid-column:1/-1}
 .app-nav[data-expanded] nav{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:14px}
 .nav-group{margin:0}.nav-group a{min-height:40px;padding:6px 8px}
 .main{padding:19px 14px 32px}.page-head{align-items:flex-start}
}
@media(max-width:540px){
 .page-head{flex-direction:column;gap:10px;margin-bottom:14px}
 .stat-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
 .filters{align-items:stretch}.filters label{flex:1;min-width:134px}
 .filters .date-picker-field{flex:1 1 100%}
 .filters .date-picker-field label{min-width:0}
 .filters .date-picker-field input{width:100%}
 .filters input:not([type="date"]){width:100%}
 .table-wrap{max-height:62vh}
 .pagination{align-items:flex-start}
}
"""
