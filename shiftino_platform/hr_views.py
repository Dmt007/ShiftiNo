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
            if section.rates:
                rate = section.rates[0]
                label_keys = [key for key in ("work_date", "week", "task", "location", "shift_name")
                              if section.rows and key in section.rows[0]]
                bars = []
                chart_rows = sorted(section.rows, key=lambda row: (row.get(rate) is None, row.get(rate) or 0, -(row.get("booked") or row.get("plan") or 0)))
                for row in chart_rows[:20]:
                    value = row.get(rate)
                    if value is None:
                        continue
                    count_key = {"absence_rate": "absent", "cancellation_rate": "canceled", "late_share": "late", "coverage": "opened_capacity"}.get(rate)
                    count = row.get(count_key) if count_key else None
                    display = f'{count} ({value:.1f}%)' if count is not None else f'{value:.1f}%'
                    label = escape(" · ".join(str(row.get(key, "—")) for key in label_keys) or "—")
                    bars.append(f'<div class="hr-chart-row"><div><span title="{label}">{label}</span><b>{display}</b></div><i><em style="width:{max(0,min(100,value))}%"></em></i></div>')
                if bars:
                    chart_label = "Lowest coverage first" if rate == "coverage" else "Lowest rate first"
                    content += f'<section class="panel surface hr-chart"><div class="chart-heading"><div><span class="eyebrow">VISUAL SUMMARY</span><h2>{escape(section.title)}</h2></div><span class="chart-note">{chart_label} · {min(20, len(chart_rows))} groups</span></div>{"".join(bars)}</section>'
            content += table(section.title, section.rows, section.columns, rates=section.rates, empty=section.empty,
                             actions='<span class="table-context">Detailed records</span>')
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
.hr-chart,.attendance-chart{padding:18px 20px 20px}.chart-heading{display:flex;align-items:end;justify-content:space-between;gap:16px;margin-bottom:18px}.chart-heading h2{margin:3px 0 0;font-size:16px}.eyebrow{font-size:10px;font-weight:800;letter-spacing:.12em;color:var(--accent-text)}.chart-note,.table-context{font-size:11px;color:var(--muted)}.hr-chart-row{margin:0 0 14px}.hr-chart-row>div{display:flex;justify-content:space-between;gap:16px;font-size:12px;line-height:18px}.hr-chart-row>div span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:78%}.hr-chart-row>div b{font-variant-numeric:tabular-nums;color:var(--ink)}.hr-chart-row i{display:block;height:10px;margin-top:5px;border-radius:8px;background:var(--track);overflow:hidden}.hr-chart-row em{display:block;height:100%;border-radius:8px;background:linear-gradient(90deg,var(--accent),var(--accent-text))}.data-panel{overflow:hidden}.data-panel .section-heading{padding:14px 18px}.data-panel .table-context{font-weight:500}
@media(max-width:640px){.chart-heading{align-items:flex-start;flex-direction:column;gap:5px}}
"""
