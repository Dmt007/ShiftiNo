from html import escape

from .hr_analytics import HR_EXPORT, HR_PATH, HR_VIEWS, HrReport
from .panel_ui import filters, layout, link, stats, table, with_query


def render_hr_report(view: str, fields: dict[str, str], result: HrReport | None, error: str = "") -> str:
    scope = {key: fields[key] for key in ("task", "location")}
    tabs = '<nav class="hr-tabs" aria-label="HR reports">'
    for key, title in HR_VIEWS.items():
        href = escape(with_query(HR_PATH, {"view": key, **scope}))
        current = ' aria-current="true"' if key == view else ""
        tabs += f'<a href="{href}"{current}>{title}</a>'
    tabs += '</nav>'
    controls = filters(
        HR_PATH, fields, (("task", "Task", "e.g. Dispatch"), ("location", "Location", "e.g. Zarand")),
        fixed={"view": view},
    )
    content = tabs + controls
    actions = ""
    if result is None:
        content += f'<p class="hr-error" role="alert">{escape(error)}</p>'
        description = "Choose the date range to analyze."
    else:
        description = result.description
        actions = link(with_query(HR_EXPORT, {"view": view, **fields}), "Download Excel")
        content += stats(result.cards)
        for section in result.tables:
            content += table(section.title, section.rows, section.columns, rates=section.rates, empty=section.empty)
        content += '<details class="panel surface hr-definitions"><summary>Metric definitions</summary><ul>'
        content += "".join(f"<li>{escape(note)}</li>" for note in result.notes)
        content += '</ul></details>'
    return layout(HR_PATH, HR_VIEWS[view], description, content, actions=actions, style=HR_STYLE)


HR_STYLE = """
.hr-tabs{display:flex;flex-wrap:wrap;gap:5px;border-bottom:1px solid var(--line);margin:0 0 15px}
.hr-tabs a{display:inline-flex;align-items:center;min-height:40px;padding:6px 11px;color:var(--sidebar-ink);
text-decoration:none;font-size:13px;font-weight:650;border-bottom:2px solid transparent}
.hr-tabs a:hover{color:var(--accent-text);background:var(--accent-tint)}
.hr-tabs a[aria-current]{color:var(--accent-text);border-color:var(--accent)}
.hr-definitions{font-size:13px;color:var(--muted)}
.hr-definitions summary{cursor:pointer;color:var(--ink);font-weight:650}
.hr-definitions ul{margin:10px 0 0;padding-left:19px}
.hr-definitions li+li{margin-top:5px}
.hr-error{color:var(--bad)}
"""
