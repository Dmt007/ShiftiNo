from __future__ import annotations

from collections.abc import Callable
from html import escape
from urllib.parse import urlencode


NAVIGATION = (
    ("Workspace", (
        ("/", "Overview", "layout-dashboard"), ("/sync", "Update data", "refresh-cw"),
        ("/plans", "Daily plans", "calendar-days"), ("/shift-opening", "Shift openning", "calendar-plus"),
        ("/campaigns", "Campaigns", "trophy"), ("/quests", "Quests", "target"), ("/bulk-sms", "Bulk SMS", "message-square"),
        ("/group-management", "Group management", "users-round"),
    )),
    ("Reports", (
        ("/reports", "Reports", "chart-no-axes-column-increasing"),
    )),
    ("Records", (
        ("/shifts", "Shifts", "calendar-clock"), ("/reservations", "Reservations", "ticket-check"),
        ("/attendance", "Attendance", "user-round-check"), ("/users", "Users", "user-round"),
        ("/groups", "Groups", "contact-round"),
    )),
    ("System", (
        ("/sync-runs", "Sync runs", "list-restart"), ("/issues", "Data quality", "shield-check"),
        ("/snapshots", "Raw snapshots", "database"), ("/history", "Entity history", "history"),
        ("/audit", "Audit log", "scroll-text"),
    )),
)

PAGE_SIZE = 50
LOGO_URL = "/assets/shiftino-logo.png"
NAV_ICONS_URL = "/assets/navigation.svg"
DATA_UPDATE_SLOT = "<!-- last-data-update -->"


def data_update_badge(update: dict[str, str] | None) -> str:
    value = "No updates yet"
    if update:
        value = f'<time datetime="{escape(update["datetime"])}">{escape(update["label"])}</time>'
    return (
        '<p class="page-update"><span>Last data update</span>'
        f'<span id="last-data-update" aria-live="polite">{value}</span></p>'
    )


def link(href: str, label: str, *, primary: bool = False) -> str:
    kind = "button primary" if primary else "button"
    return f'<a class="{kind}" href="{escape(href)}">{escape(label)}</a>'


def with_query(path: str, fields: dict) -> str:
    query = urlencode({key: value for key, value in fields.items() if value not in ("", None)})
    return f"{path}?{query}" if query else path


def nav_icon(name: str) -> str:
    return (f'<svg class="nav-icon" width="17" height="17" aria-hidden="true" focusable="false">'
            f'<use href="{NAV_ICONS_URL}#{name}"></use></svg>')


def layout(path: str, title: str, description: str, content: str, *, actions: str = "", style: str = "", script: str = "") -> str:
    current = ' aria-current="page"'
    groups = "".join(
        f'<section class="nav-group" aria-labelledby="nav-{group}"><h2 id="nav-{group}">{group}</h2>'
        + "".join(f'<a href="{href}"{current if href == path else ""}>{nav_icon(icon)}{label}</a>'
                  for href, label, icon in links)
        + '</section>'
        for group, links in NAVIGATION
    )
    intro = f'<p>{escape(description)}</p>' if description else ""
    amount_script = GROUPED_AMOUNT_SCRIPT if "data-grouped-amount" in content else ""
    tools = f"""<div class="page-actions">{actions}
<button class="theme-toggle" type="button" aria-pressed="false" hidden>Dark mode<span class="theme-track" aria-hidden="true"></span></button>
</div>"""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#b300ad"><link rel="icon" type="image/png" href="{LOGO_URL}">
<title>{escape(title)} · Shiftino</title><script>{THEME_SCRIPT}</script><style>{STYLE}{style}</style></head><body>
<a class="skip" href="#main">Skip to content</a>
<div class="app">
<aside class="app-nav"><div class="nav-head"><a class="brand" href="/"><img src="{LOGO_URL}" width="40" height="40" alt="">Shiftino</a>
<button class="menu-toggle" type="button" aria-controls="workspace-nav" aria-expanded="false">{nav_icon("menu")}Menu</button></div>
<nav id="workspace-nav" aria-label="Workspace">{groups}</nav></aside>
<main id="main" class="main">
<header class="page-head"><div><h1>{escape(title)}</h1>{intro}{DATA_UPDATE_SLOT}</div>{tools}</header>
{content}
</main></div><script>{MENU_SCRIPT}{amount_script}{script}</script></body></html>"""


def stats(items: tuple[tuple, ...]) -> str:
    cards = []
    for item in items:
        label, value, tone = item[:3]
        definition = item[3] if len(item) > 3 else ""
        display = f"{value:,}" if isinstance(value, int) else "?" if value is None else str(value)
        definition_attr = f' data-definition="{escape(str(definition))}"' if definition else ""
        focus_attr = ' tabindex="0"' if definition else ""
        cards.append(f'<div class="stat {escape(tone)}"{definition_attr}{focus_attr}><dt>{escape(label)}</dt><dd>{escape(display)}</dd></div>')
    return '<dl class="stat-grid">' + "".join(cards) + '</dl>'


def filters(
    path: str, fields: dict, extra_fields: tuple[tuple[str, str, str], ...] = (), *, fixed: dict[str, str] | None = None,
) -> str:
    controls = [
        f'<input type="hidden" name="{escape(key)}" value="{escape(value)}">'
        for key, value in (fixed or {}).items()
    ]
    for key, label in (("date_from", "From"), ("date_to", "To")):
        controls.append(f'<label>{label}<input type="date" name="{key}" value="{escape(fields.get(key, ""))}"></label>')
    for key, label, placeholder in extra_fields:
        controls.append(
            f'<label>{escape(label)}<input name="{escape(key)}" value="{escape(fields.get(key, ""))}" placeholder="{escape(placeholder)}"></label>'
        )
    reset = link(with_query(path, fixed or {}), "Reset filters" if fixed else "Clear filters") if any(fields.values()) else ""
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
    "To send": ("To send", "warn"), "Sent": ("Sent", "good"),
    "Previously warned": ("Previously warned", "neutral"), "Duplicate recipient": ("Duplicate recipient", "neutral"),
    "Test SMS": ("Test SMS", "info"), "Test number": ("Test number", "neutral"),
    "No shifts yet": ("No shifts yet", "neutral"), "Watching": ("Watching", "info"),
    "Threshold reached": ("Threshold reached", "warn"),
    "present": ("Present", "good"), "unresolved": ("Unresolved", "neutral"),
    "Target booked": ("Target booked", "good"), "No shift listed": ("No shift listed", "bad"),
    "Insufficient open slots": ("Insufficient open slots", "warn"), "Recruit for open slots": ("Recruit for open slots", "info"),
    "Capacity opened": ("Capacity opened", "good"), "Open more capacity": ("Open more capacity", "warn"),
}
PERIODS = {"Day": "day", "Night": "night", "Other": "neutral", "AM": "day", "PM": "night"}


def _cell(key: str, value: object, rates: tuple[str, ...]) -> str:
    if value in (None, ""):
        return '<span class="muted">—</span>'
    if key in rates:
        rate = float(value)
        tone = "bad" if key == "fulfillment_rate" and rate > 100 else ("warn" if key in {"absence_rate", "cancellation_rate", "late_share"} else "good")
        width = max(0, min(rate, 100))
        return (
            f'<span class="rate {tone}"><span class="track" aria-hidden="true"><span style="width:{width}%"></span></span>'
            f'<span>{rate:.1f}%</span></span>'
        )
    if key in {"shift_name", "shift_code"} and value in PERIODS:
        label = {"AM": "Morning", "PM": "Night"}.get(value, value)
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
    selection: str = "",
    selection_form: str = "",
    render_cells: dict[str, Callable[[dict], str]] | None = None,
) -> str:
    numeric = {key for key in columns if key in rates or (rows and isinstance(rows[0].get(key), (int, float)) and key != "is_active")}
    form_attr = f' form="{escape(selection_form)}"' if selection_form else ""
    renderers = render_cells or {}
    cells = []
    for row in rows:
        checkbox = ""
        if selection:
            value = row.get(selection)
            control = (
                f'<input type="checkbox" name="{escape(selection)}" value="{escape(str(value))}" '
                f'aria-label="{escape(str(row.get("name", value)))}"{form_attr}>' if value else ""
            )
            checkbox = f'<td class="selection">{control}</td>'
        row_cells = []
        for key in columns:
            value = renderers[key](row) if key in renderers else _cell(key, row.get(key), rates)
            kind = "number" if key in numeric else "text"
            extra = " task-name" if key == "task_name" else ""
            row_cells.append(f'<td class="{kind}{extra}">{value}</td>')
        cells.append("<tr>" + checkbox + "".join(row_cells) + "</tr>")
    head = "".join(
        f'<th scope="col" class="{"number" if key in numeric else "text"}">{escape(title)}</th>'
        for key, title in columns.items()
    )
    if selection:
        head = ('<th scope="col" class="selection"><input type="checkbox" data-select-all '
                f'aria-label="Select all unsent recipients"{form_attr}></th>') + head
    body = "".join(cells) or f'<tr><td colspan="{len(columns) + bool(selection)}" class="empty">{escape(empty)}</td></tr>'
    heading = f'<header class="section-heading"><h2>{escape(label)}</h2>{actions}</header>' if show_heading else ""
    return (
        '<section class="panel data-panel">' + heading
        + f'<div class="table-wrap" tabindex="0" role="region" aria-label="{escape(label)}">'
        + f'<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>{footer}</section>'
    )


THEME_SCRIPT = """
(() => {
    const key = 'shiftino-theme';
    const system = matchMedia('(prefers-color-scheme: dark)');
    const root = document.documentElement;
    let selected;
    let button;

    function apply() {
        const preferred = selected === 'light' || selected === 'dark' ? selected : (system.matches ? 'dark' : 'light');
        root.dataset.theme = preferred;
        if (button) button.setAttribute('aria-pressed', String(preferred === 'dark'));
    }

    try {
        selected = localStorage.getItem(key);
    } catch {}
    apply();
    system.addEventListener('change', apply);
    window.addEventListener('storage', event => {
        if (event.key === key || event.key === null) {
            selected = event.newValue;
            apply();
        }
    });

    document.addEventListener('DOMContentLoaded', () => {
        button = document.querySelector('.theme-toggle');
        button.hidden = false;
        apply();
        button.addEventListener('click', () => {
            selected = root.dataset.theme === 'dark' ? 'light' : 'dark';
            apply();
            try {
                localStorage.setItem(key, selected);
            } catch {}
        });
    });
})();
"""


MENU_SCRIPT = """
(() => {
    const toggle = document.querySelector('.menu-toggle');
    const nav = document.querySelector('.app-nav');
    const links = document.getElementById('workspace-nav');
    toggle.addEventListener('click', () => {
        const expanded = nav.toggleAttribute('data-expanded');
        toggle.setAttribute('aria-expanded', String(expanded));
    });
    nav.addEventListener('keydown', event => {
        if (event.key === 'Escape' && toggle.offsetWidth && nav.hasAttribute('data-expanded')) {
            nav.removeAttribute('data-expanded');
            toggle.setAttribute('aria-expanded', 'false');
            toggle.focus();
        }
    });
    const current = links.querySelector('[aria-current="page"]');
    if (current && !toggle.offsetWidth) {
        const bottom = current.getBoundingClientRect().bottom - links.getBoundingClientRect().bottom;
        if (bottom > 0) links.scrollTop += bottom + 12;
    }
})();
"""


GROUPED_AMOUNT_SCRIPT = r"""
(() => {
    const normalize = value => value.replace(/[۰-۹٠-٩]/g, digit =>
        (digit >= '۰' ? '۰۱۲۳۴۵۶۷۸۹' : '٠١٢٣٤٥٦٧٨٩').indexOf(digit)).replace(/٬/g, ',');
    function format(event) {
        if (event.isComposing) return;
        const field = event.currentTarget;
        const value = normalize(field.value);
        if (!/^[0-9,]*$/.test(value)) return;
        if (['insertFromPaste', 'insertFromDrop'].includes(event.inputType)
            && !/^(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)$/.test(value)) return;
        const before = value.slice(0, field.selectionStart).replace(/,/g, '').length;
        const formatted = value.replace(/,/g, '').replace(/\B(?=(\d{3})+(?!\d))/g, ',');
        if (formatted === field.value) return;
        field.value = formatted;
        let caret = 0, digits = 0;
        while (digits < before && caret < formatted.length) {
            if (formatted[caret++] !== ',') digits++;
        }
        if (event.inputType === 'deleteContentForward' && formatted[caret] === ',') caret++;
        field.setSelectionRange(caret, caret);
    }
    for (const field of document.querySelectorAll('[data-grouped-amount]')) {
        field.addEventListener('keydown', event => {
            if (event.shiftKey || event.ctrlKey || event.metaKey || event.altKey || field.selectionStart !== field.selectionEnd) return;
            const caret = field.selectionStart;
            if (event.key === 'Delete' && field.value[caret] === ',') field.setSelectionRange(caret + 1, caret + 1);
            if (event.key === 'Backspace' && field.value[caret - 1] === ',') field.setSelectionRange(caret - 1, caret - 1);
        });
        field.addEventListener('input', format);
        field.addEventListener('compositionend', format);
    }
})();
"""


STYLE = """
:root{font-family:Inter,"Segoe UI",Arial,sans-serif;color:var(--ink);background:var(--canvas);line-height:1.45;color-scheme:light;
--canvas:#fafafa;--ink:#0a0a0a;--muted:#65656c;--line:#ededed;--surface:#fff;--accent:#b300ad;--accent-text:#8a0086;
--accent-tint:#fff0fe;--accent-border:#edc9ed;--primary:#b300ad;--primary-hover:#8a0086;--primary-foreground:#fafafa;
--sidebar:#fafafa;--sidebar-ink:#3f3f46;--sidebar-border:#e8e8e8;--focus:#b300ad;
--field:#fafafa;--field-border:#dedee2;--table-header:#f5f3f5;--table-stripe:#fcfbfc;--table-hover:#fff7fe;--track:#edebee;
--good:#17634f;--warn:#80500c;--bad:#9d3344;--info:#35579d;
--good-bg:#e1f2e8;--good-tag:#175941;--warn-bg:#f9edd6;--warn-tag:#7b4d0d;
--bad-bg:#f8e5e8;--bad-tag:#913145;--info-bg:#e9ecf9;--info-tag:#454d86;--neutral-bg:#ededed;
--warn-fill:#a67435;--bad-fill:#a74b5b;--dialog-backdrop:#15223855;--dialog-shadow:#15223830}
:root[data-theme="dark"]{color-scheme:dark;
--canvas:#151318;--ink:#f5f0f6;--muted:#beb3c1;--line:#413847;--surface:#211d25;--accent:#ef86e8;--accent-text:#f7aaf1;
--accent-tint:#40213d;--accent-border:#80507d;--primary-hover:#980093;
--sidebar:#1b171e;--sidebar-ink:#ddd4df;--sidebar-border:#3e3444;--focus:#f18bea;
--field:#19161d;--field-border:#514657;--table-header:#2d2633;--table-stripe:#261f2a;--table-hover:#342539;--track:#4b3c50;
--good:#89ddb6;--warn:#f0c786;--bad:#ffa9b7;--info:#b6c4ff;
--good-bg:#19392f;--good-tag:#a1e2bf;--warn-bg:#493623;--warn-tag:#f3d398;
--bad-bg:#442832;--bad-tag:#ffb3c0;--info-bg:#303454;--info-tag:#c9d0ff;--neutral-bg:#38303e;
--warn-fill:#e7b165;--bad-fill:#f08ca3;--dialog-backdrop:#08060ab3;--dialog-shadow:#07050980}
*{box-sizing:border-box}
body{margin:0}
a{color:var(--accent)}
button,input,select{font:inherit}
:focus-visible{outline:2px solid var(--focus);outline-offset:3px}
.skip{position:fixed;top:8px;left:8px;z-index:10;background:var(--surface);padding:10px;transform:translateY(-160%)}
.skip:focus{transform:none}
.app{display:grid;grid-template-columns:236px minmax(0,1fr);min-height:100vh}
.app-nav{position:sticky;top:0;height:100dvh;display:flex;flex-direction:column;min-width:0;background:var(--sidebar);
 color:var(--sidebar-ink);border-inline-end:1px solid var(--sidebar-border)}
.nav-head{flex:none;display:flex;align-items:center;justify-content:space-between;padding:12px 20px;border-bottom:1px solid var(--sidebar-border)}
.brand{display:inline-flex;align-items:center;gap:7px;color:var(--ink);text-decoration:none;font-size:22px;font-weight:750;letter-spacing:-.045em;line-height:1}
.brand img{display:block;object-fit:contain;flex:none}
#workspace-nav{min-height:0;overflow-y:auto;overscroll-behavior:contain;padding:16px 12px 20px;scrollbar-width:thin;
 scrollbar-color:var(--field-border) transparent}
.nav-group+.nav-group{margin-top:16px}
.nav-group h2{display:flex;align-items:center;gap:10px;margin:0 10px 6px;font-size:11px;line-height:16px;
 font-weight:700;letter-spacing:.1em;text-transform:uppercase;color:var(--muted)}
.nav-group h2::after{content:"";flex:1;height:1px;background:var(--sidebar-border)}
.nav-group a{position:relative;display:flex;align-items:center;gap:11px;min-height:34px;padding:5px 11px;border-radius:7px;
 color:var(--sidebar-ink);font-size:14px;line-height:20px;font-weight:500;text-decoration:none}
.nav-icon{display:block;flex:none;fill:none;stroke:currentColor;stroke-width:1.75;stroke-linecap:round;stroke-linejoin:round}
.nav-group a .nav-icon{color:var(--muted)}
.nav-group a:hover{background:var(--table-header);color:var(--ink)}
.nav-group a:hover .nav-icon,.nav-group a[aria-current] .nav-icon{color:inherit}
.nav-group a[aria-current]{background:var(--accent-tint);color:var(--accent-text);font-weight:650;
 box-shadow:inset 0 0 0 1px var(--accent-border)}
.nav-group a[aria-current]::before{content:"";position:absolute;inset-inline-start:0;top:8px;bottom:8px;width:3px;
 border-radius:3px;background:var(--accent)}
.app-nav .menu-toggle{display:none}
.main{width:100%;max-width:1640px;min-width:0;padding:28px clamp(18px,3vw,42px) 44px}
.page-head{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;margin:0 0 20px}
.page-head h1{margin:0;color:var(--ink);font-size:clamp(24px,3vw,32px);line-height:1.15;letter-spacing:-.04em;text-wrap:balance}
.page-head p{margin:6px 0 0;color:var(--muted);font-size:14px;text-wrap:pretty}
.page-head .page-update{display:flex;flex-wrap:wrap;column-gap:8px;margin-top:8px;font-size:12px}
.page-update time{color:var(--ink);font-weight:650;font-variant-numeric:tabular-nums}
.overview-notes{margin:-4px 0 13px;color:var(--muted);font-size:12px}
.page-actions,.filter-actions,.pagination div,.export-links{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.button,button{display:inline-flex;align-items:center;justify-content:center;min-height:40px;padding:7px 12px;border:1px solid var(--line);
border-radius:8px;background:var(--surface);color:var(--accent-text);font-size:13px;font-weight:650;text-decoration:none;cursor:pointer;white-space:nowrap}
.button:hover,button:hover{background:var(--accent-tint);border-color:var(--accent-border)}
.primary{border-color:var(--primary);background:var(--primary);color:var(--primary-foreground)}
.primary:hover{border-color:var(--primary-hover);background:var(--primary-hover);color:var(--primary-foreground)}
.theme-toggle{gap:8px;color:var(--sidebar-ink)}
.theme-toggle[hidden]{display:none}
.theme-track{display:flex;align-items:center;width:27px;height:16px;padding:2px;border-radius:9px;background:var(--field-border)}
.theme-track::after{content:"";width:12px;height:12px;border-radius:50%;background:var(--surface)}
.theme-toggle[aria-pressed="true"] .theme-track{justify-content:flex-end;background:var(--accent)}
button:disabled{opacity:.55;cursor:default}
.panel{background:var(--surface);border:1px solid var(--line);border-radius:12px;min-width:0;margin:0 0 16px}
.surface{padding:16px}
.section-heading{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:13px 15px;border-bottom:1px solid var(--line)}
.section-heading h2,.surface h2{font-size:15px;margin:0;font-weight:730;letter-spacing:-.015em}
.surface h2{margin-bottom:12px}
.stat-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(132px,1fr));gap:8px;margin:0 0 16px}
.stat{position:relative;padding:11px 12px;background:var(--surface);border:1px solid var(--line);border-radius:10px;min-width:0}.stat[data-definition]{cursor:help}.stat[data-definition]:hover,.stat[data-definition]:focus-visible{border-color:var(--accent-border);box-shadow:0 7px 18px color-mix(in srgb,var(--accent) 12%,transparent);outline:none}.stat[data-definition]::after{content:attr(data-definition);position:absolute;z-index:5;left:10px;right:10px;top:calc(100% + 7px);padding:9px 10px;border:1px solid var(--accent-border);border-radius:8px;background:var(--ink);color:var(--surface);font-size:11px;font-weight:500;line-height:1.45;opacity:0;pointer-events:none;transform:translateY(-3px);transition:opacity .12s ease,transform .12s ease}.stat[data-definition]:hover::after,.stat[data-definition]:focus-visible::after{opacity:1;transform:translateY(0)}
.stat dt{font-size:12px;color:var(--muted);font-weight:630}
.stat dd{margin:4px 0 0;font-size:25px;line-height:1.2;font-weight:740;letter-spacing:-.035em;font-variant-numeric:tabular-nums}
.stat.good dd{color:var(--good)}.stat.warn dd{color:var(--warn)}.stat.bad dd{color:var(--bad)}
.dashboard-split{display:grid;grid-template-columns:1fr 1fr;gap:14px;align-items:start}
.overview-capacity .table-wrap{max-height:335px}
.kpi-trend{margin:14px 0 0;padding:14px 0 4px;border-top:1px solid var(--line)}.kpi-trend-head{display:flex;align-items:end;justify-content:space-between;gap:12px}.kpi-trend h3{margin:4px 0 0;font-size:14px}.kpi-grain{display:flex;align-items:center;gap:7px}.kpi-grain label{font-size:11px;color:var(--muted)}.kpi-grain select{height:30px;padding:3px 8px;border:1px solid var(--field-border);border-radius:7px;background:var(--field);color:var(--ink);font-size:12px}.kpi-grain button{height:30px;padding:3px 10px;border:1px solid var(--accent-border);border-radius:7px;background:var(--accent);color:#fff;font-size:12px;font-weight:700}.kpi-trend-chart{display:grid;grid-template-columns:repeat(12,minmax(28px,1fr));align-items:stretch;gap:8px;height:174px;margin-top:14px;padding:10px 4px 0;border-bottom:1px solid var(--line)}.kpi-trend-point{height:100%;display:grid;grid-template-rows:auto 1fr auto;align-items:end;justify-items:center;gap:5px;min-width:0}.kpi-trend-bar{width:100%;max-width:30px;min-height:8px;align-self:end;border-radius:6px 6px 0 0;background:linear-gradient(180deg,var(--accent),#f39bea);box-shadow:0 0 14px color-mix(in srgb,var(--accent) 24%,transparent)}.kpi-trend-point span{font-size:10px;color:var(--muted);white-space:nowrap}.kpi-trend-point b{font-size:10px;font-variant-numeric:tabular-nums}.kpi-section{margin:0 0 18px}.kpi-section .section-heading{padding:14px 0 10px;border:0}.kpi-section .stat-grid{margin-bottom:0}.kpi-definition{margin:10px 0 0;color:var(--muted);font-size:11px;line-height:1.5}.eyebrow{font-size:10px;font-weight:800;letter-spacing:.12em;color:var(--accent-text)}
.filters,.plan-form{display:flex;align-items:end;gap:10px;flex-wrap:wrap;padding:13px 14px}
.filters label,.plan-form label{display:grid;gap:4px;font-size:12px;color:var(--sidebar-ink);font-weight:650}
.filters input,.filters select,.plan-form input,.plan-form select{height:40px;min-width:0;width:100%;padding:6px 8px;border-radius:8px;border:1px solid var(--field-border);color:var(--ink);background:var(--field);font-size:13px;font-weight:500}
.filters input::placeholder{color:var(--muted);opacity:1}
.filters input[type="date"]{width:124px}
.filters input:not([type="date"]){width:140px}
.plan-form label{flex:1;min-width:126px}
.table-wrap{overflow:auto;max-height:68vh;overscroll-behavior:contain}
.table-wrap:focus-visible{outline-offset:-2px}
table{width:100%;border-spacing:0;text-align:left;font-size:13px;white-space:nowrap;font-variant-numeric:tabular-nums}
th,td{padding:9px;border-bottom:1px solid var(--line)}
th{position:sticky;top:0;z-index:1;background:var(--table-header);color:var(--sidebar-ink);font-size:11px;font-weight:750}
th.number,td.number{text-align:right}
tbody tr:nth-child(even){background:var(--table-stripe)}
tbody tr:hover{background:var(--table-hover)}
td.text bdi{vertical-align:bottom}
td.text .long-value{display:block;min-width:210px;max-width:26rem;white-space:normal;overflow-wrap:anywhere}
td.task-name bdi{display:block;min-width:75px;max-width:140px;white-space:normal}
.empty{text-align:center;color:var(--muted);padding:24px 12px}
.muted{color:var(--muted)}
.tag{display:inline-block;border-radius:6px;padding:2px 7px;font-size:11px;font-weight:650}
.tag.good{background:var(--good-bg);color:var(--good-tag)}.tag.warn,.tag.day{background:var(--warn-bg);color:var(--warn-tag)}
.tag.bad{background:var(--bad-bg);color:var(--bad-tag)}.tag.info,.tag.night{background:var(--info-bg);color:var(--info-tag)}
.tag.neutral{background:var(--neutral-bg);color:var(--sidebar-ink)}
.rate{display:inline-flex;align-items:center;gap:7px;color:var(--sidebar-ink);min-width:98px;justify-content:space-between}
.track{width:42px;height:5px;background:var(--track);border-radius:4px;overflow:hidden}
.track span{display:block;height:100%;background:var(--accent);border-radius:inherit}
.rate.warn .track span{background:var(--warn-fill)}.rate.bad .track span{background:var(--bad-fill)}
.payload summary{cursor:pointer;color:var(--accent);font-weight:600}
.payload pre{max-width:min(42vw,460px);max-height:18rem;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere}
.pagination{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:10px 14px;color:var(--muted);font-size:12px}
.export-links{margin-top:10px}
@media(max-width:1060px){.dashboard-split{grid-template-columns:1fr}}
@media(min-width:801px) and (max-height:820px){
 #workspace-nav{padding-block:12px}.nav-group+.nav-group{margin-top:12px}.nav-group a{min-height:30px}
}
@media(max-width:800px){
 .app{grid-template-columns:minmax(0,1fr)}
 .app-nav{position:static;height:auto;border-inline-end:0}
 .nav-head{padding:9px 14px}.brand img{width:34px;height:34px}
 .app-nav .menu-toggle{display:inline-flex;gap:8px;min-height:44px;color:var(--sidebar-ink);border-color:var(--field-border)}
 .app-nav .menu-toggle[aria-expanded="true"]{color:var(--accent-text);background:var(--accent-tint);border-color:var(--accent-border)}
 #workspace-nav{display:none;max-height:calc(100dvh - 64px)}
 .app-nav[data-expanded] #workspace-nav{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px;
  border-bottom:1px solid var(--sidebar-border)}
 .nav-group+.nav-group{margin-top:0}.nav-group a{min-height:44px}
 .main{padding:19px 14px 32px}.page-head{align-items:flex-start}
}
@media(max-width:540px){
 .app-nav[data-expanded] #workspace-nav{grid-template-columns:minmax(0,1fr)}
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
