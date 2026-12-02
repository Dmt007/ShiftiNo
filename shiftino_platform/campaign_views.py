from __future__ import annotations

from html import escape

from .campaigns import BUDGET_PATH, DEFAULT_REWARD_TOMANS, EXPORT, LIFECYCLES, PARTICIPANTS, PATH, metric_groups
from .keys import normalize_key_value
from .panel_ui import PAGE_SIZE, layout, link, page_number, paging, table, with_query


_TONES = {"reached": "good", "in-progress": "info", "no-bookings": "neutral"}
_PEOPLE_COLUMNS = {
    "name": "Name", "employee_code": "Employee code", "mobile": "Mobile",
    "bookings": "Reserved shifts", "status": "Booking status",
    "attended_shifts": "Attended shifts", "bonus_status": "Bonus status",
}


def _badge(key: str, label: str) -> str:
    return f'<span class="tag {_TONES[key]}">{label}</span>'


def _date_range(campaign: dict) -> str:
    start, end = campaign["date_from"], campaign["date_to"]
    return f'<time datetime="{start}">{start}</time> – <time datetime="{end}">{end}</time>'


def _create_form(fields: dict, error: str) -> str:
    def value(key: str, default: str = "") -> str:
        return escape(fields.get(key, default))

    feedback = f'<p class="campaign-error" role="alert">{escape(error)}</p>' if error else ""
    return f"""<details class="campaign-create panel"{" open" if error else ""}>
<summary>New campaign</summary>{feedback}
<form class="campaign-form" action="{PATH}" method="post">
<label>Campaign name<input name="name" value="{value("name")}" maxlength="120" required></label>
<label>Start date<input type="date" name="date_from" value="{value("date_from")}" required></label>
<label>End date<input type="date" name="date_to" value="{value("date_to")}" required></label>
<label>Minimum attended shifts<input name="minimum_bookings" value="{value("minimum_bookings")}"
 inputmode="numeric" maxlength="9" required></label>
<label>Bonus per person (tomans)<input name="reward_tomans" value="{value("reward_tomans", f"{DEFAULT_REWARD_TOMANS:,}")}"
 inputmode="numeric" data-grouped-amount required></label>
<label>Budget (tomans, optional)<input name="budget_tomans" value="{value("budget_tomans")}"
 inputmode="numeric" data-grouped-amount></label>
<button class="primary">Create campaign</button>
</form></details>"""


def _campaign_list(items: list[dict], lifecycle: str, summaries: dict, selected: dict | None,
                   detail: str, create_form: str) -> str:
    counts = {key: sum(item["lifecycle"] == key for item in items) for key in LIFECYCLES}
    tabs = []
    for key, label in LIFECYCLES.items():
        current = ' aria-current="true"' if key == lifecycle else ""
        url = with_query(PATH, {"status": key})
        tabs.append(f'<a href="{escape(url)}"{current}>{label} <span>{counts[key]}</span></a>')
    cards = []
    for item in items:
        if item["lifecycle"] != lifecycle:
            continue
        campaign_id = item["id"]
        row_id = f"campaign-{campaign_id}"
        expanded = bool(detail and selected and campaign_id == selected["id"])
        url = with_query(PATH, {"campaign": campaign_id, "people": "" if expanded else "all"}) + f"#{row_id}"
        action = "Hide details" if expanded else "Details"
        counts = summaries[campaign_id]
        indicators = _campaign_stats(item, counts)
        cards.append(f"""<article class="campaign-item" id="{row_id}">
<div class="campaign-overview"><div class="campaign-identity">
<h2><bdi>{escape(item["name"])}</bdi></h2>
<p class="campaign-dates">{_date_range(item)}</p>
<p class="campaign-terms"><span>{item["minimum_bookings"]:,} attended shifts to qualify</span>
<span>{item["reward_tomans"]:,} tomans per person</span></p>
<a class="button campaign-toggle" href="{escape(url)}" aria-expanded="{str(expanded).lower()}">{action}</a>
</div>{indicators}</div>{detail if expanded else ""}</article>""")
    empty = f'<p class="panel muted campaign-empty">No campaigns in {LIFECYCLES[lifecycle]}.</p>'
    return ('<div class="campaign-workspace"><header class="campaign-workspace-toolbar">'
            f'<nav class="campaign-tabs lifecycle-tabs" aria-label="Campaign status">{"".join(tabs)}</nav>'
            f'{create_form}</header><section class="campaign-list" aria-label="Campaigns">'
            f'{"".join(cards) or empty}</section></div>')


def _shift_progress(row: dict, key: str, label: str) -> str:
    goal = row["minimum_bookings"]
    count = row[key]
    tone = " reached" if count >= goal else ""
    return (f'<div class="person-progress{tone}"><progress max="{goal}" value="{min(count, goal)}" '
            f'aria-label="{count} of {goal} {label} shifts"></progress><span>{count:,} / {goal:,}</span></div>')


def _campaign_stats(campaign: dict, counts: dict) -> str:
    campaign_id = campaign["id"]
    active = counts["active_people"]
    budget = campaign["budget_tomans"]
    budget_label = f"{budget:,} tomans" if budget else "No budget set"
    budget_url = with_query(PATH, {"campaign": campaign_id, "people": "all"}) + "#campaign-budget"
    closed = campaign["lifecycle"] == "passed"
    potential, actual = metric_groups(campaign, counts)

    def rate(value: float | None) -> str:
        return "—" if value is None else f"{value:.1%}"

    def group(basis: str, result: str, values: dict, filter_key: str, qualifier: str, note: str = "") -> str:
        target_url = with_query(PATH, {"campaign": campaign_id, "people": filter_key}) + "#campaign-people"
        reached, people = values["reached"], values["people"]
        over = " over-budget" if budget and values["bonus"] > budget else ""
        used = values["budget_usage"]
        meter = f'<span class="campaign-budget-track" aria-hidden="true"><span style="width:{min(used, 1):.1%}"></span></span>' if used is not None else ""
        return f"""<section class="campaign-metric-group {result.lower()}" aria-label="{basis} / {result}">
<header><h3>{result}</h3><span>{basis}</span>{f"<small>{note}</small>" if note else ""}</header>
<dl class="campaign-metrics">
<div class="campaign-metric campaign-drilldown"><dt>At target</dt>
<dd><a href="{escape(target_url)}" aria-label="At target, {reached:,} people">{reached:,}</a>
<small>{people - reached:,} below target</small></dd></div>
<div class="campaign-metric"><dt>Engagement rate</dt><dd>{rate(values["engagement_rate"])}
<small>{values["active_participants"]:,} / {active:,} active</small></dd></div>
<div class="campaign-metric"><dt>Reach rate</dt><dd>{rate(values["reach_rate"])}
<small>{reached:,} / {people:,} {qualifier}</small></dd></div>
<div class="campaign-metric"><dt>Bonus (tomans)</dt><dd>{values["bonus"]:,}</dd></div>
<div class="campaign-metric campaign-drilldown{over}"><dt>Budget usage</dt>
<dd><a href="{escape(budget_url)}" aria-label="Budget usage, {rate(used)}. Edit budget">{rate(used)}</a>
{meter}<small>{budget_label}</small></dd></div>
</dl></section>"""

    return ("""<div class="campaign-metric-groups">
<div class="campaign-metric-head" aria-hidden="true"><span>Basis</span><span>At target</span><span>Engagement rate</span>
<span>Reach rate</span><span>Bonus (tomans)</span><span>Budget usage</span></div>"""
            + group("Reservations", "Potential", potential, "eligible" if closed else "reached",
                    "attendees" if closed else "bookers", "Closed on attendance" if closed else "")
            + group("Attendance", "Actual", actual, "eligible", "attendees") + '</div>')


def _campaign_detail(campaign: dict, people: list[dict], participant_filter: str, requested_page: str,
                     search: str, budget_form: dict | None, budget_error: str) -> str:
    campaign_id = campaign["id"]
    export = ""
    if any(row["bonus_eligible"] for row in people):
        export = link(with_query(EXPORT, {"campaign": campaign_id}), "Export eligible", primary=True)
    controls = []
    for key, label in PARTICIPANTS.items():
        url = with_query(PATH, {"campaign": campaign_id, "people": key, "q": search}) + "#campaign-people"
        current = ' aria-current="true"' if key == participant_filter else ""
        controls.append(f'<a href="{escape(url)}"{current}>{label}</a>')
    visible = people
    if participant_filter == "eligible":
        visible = [row for row in people if row["bonus_eligible"]]
    elif participant_filter != "all":
        visible = [row for row in people if row["progress_status"] == participant_filter]
    if search:
        term = normalize_key_value(search)
        visible = [row for row in visible if any(term in normalize_key_value(row[key])
                                                 for key in ("name", "employee_code", "mobile"))]
    search_form = f"""<form class="campaign-search" role="search" action="{PATH}#campaign-people">
<input type="hidden" name="campaign" value="{campaign_id}"><input type="hidden" name="people" value="{participant_filter}">
<input type="search" name="q" value="{escape(search)}" placeholder="Name, code or mobile"
 aria-label="Find a person" maxlength="120"><button>Search</button></form>"""
    page = page_number(requested_page, len(visible))
    result = table("People", visible[(page - 1) * PAGE_SIZE:page * PAGE_SIZE], _PEOPLE_COLUMNS, show_heading=False,
                   render_cells={"bookings": lambda row: _shift_progress(row, "bookings", "reserved"),
                                 "attended_shifts": lambda row: _shift_progress(row, "attended_shifts", "attended"),
                                 "status": lambda row: _badge(row["progress_status"], row["status"]),
                                 "bonus_status": lambda row: _badge("reached" if row["bonus_eligible"] else "no-bookings",
                                                                    row["bonus_status"])},
                   footer=paging(PATH, {"campaign": campaign_id, "people": participant_filter, "q": search},
                                 page, len(visible), "people"),
                   empty="No people match this filter.")
    budget = campaign["budget_tomans"]
    entered_budget = budget_form.get("budget_tomans", "") if budget_form is not None else (f"{budget:,}" if budget else "")
    feedback = f'<p class="campaign-error" role="alert">{escape(budget_error)}</p>' if budget_error else ""
    budget_editor = f"""<form id="campaign-budget" class="campaign-budget" action="{BUDGET_PATH}" method="post">
<input type="hidden" name="campaign" value="{campaign_id}">
<input type="hidden" name="people" value="{participant_filter}">
<input type="hidden" name="q" value="{escape(search)}">
<label>Budget (tomans)<input name="budget_tomans" value="{escape(entered_budget)}" inputmode="numeric"
 data-grouped-amount aria-describedby="campaign-budget-note"></label><button>Save budget</button>
<p id="campaign-budget-note">Budget usage compares each bonus total with the planned budget.</p>{feedback}
</form>"""
    return ('<section class="campaign-people" id="campaign-people" aria-label="Campaign details">'
            f'{budget_editor}<div class="campaign-toolbar">'
            f'<nav class="campaign-tabs people-filters" aria-label="Participant status">{"".join(controls)}</nav>'
            f'<div class="campaign-actions">{search_form}{export}</div></div>{result}'
            '<p class="overview-notes">Only people who meet the attendance target qualify for the bonus.</p>'
            '</section>')


def render_campaigns(items: list[dict], lifecycle: str, summaries: dict, selected: dict | None, people: list[dict] | None,
                     participant_filter: str, requested_page: str, search: str, fields: dict, error: str = "", *,
                     budget_form: dict | None = None) -> str:
    budget_error = error if budget_form is not None else ""
    detail = (_campaign_detail(selected, people, participant_filter, requested_page, search, budget_form, budget_error)
              if people is not None else "")
    create_form = _create_form(fields, "" if budget_error else error)
    content = _campaign_list(items, lifecycle, summaries, selected, detail, create_form)
    return layout(PATH, "Campaigns", "", content, style=STYLE)


STYLE = """
.campaign-workspace-toolbar{display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:start;gap:12px;margin-bottom:16px}
.campaign-create{margin:0}
.campaign-create summary{display:flex;align-items:center;gap:7px;min-height:44px;padding:8px 14px;
 font-size:13px;font-weight:700;cursor:pointer;list-style:none}
.campaign-create summary::-webkit-details-marker{display:none}
.campaign-create summary::before{content:"+";font-size:19px;font-weight:500;line-height:1}
.campaign-create:not([open]){background:var(--primary);border-color:var(--primary);color:var(--primary-foreground);
 border-radius:8px}
.campaign-create:not([open]):hover{background:var(--primary-hover);border-color:var(--primary-hover)}
.campaign-create[open]{grid-column:1/-1}
.campaign-create[open] summary{border-bottom:1px solid var(--line)}
.campaign-create[open] summary::before{content:"−"}
.campaign-form{display:grid;grid-template-columns:minmax(150px,1.3fr) repeat(2,minmax(192px,1fr)) repeat(3,minmax(140px,.8fr)) auto;
 align-items:end;gap:12px;padding:16px}
.campaign-form label,.campaign-budget label{display:grid;gap:6px;min-width:0;color:var(--sidebar-ink);font-size:13px;font-weight:650}
.campaign-form .date-picker-field label{flex:1}
.campaign-form .date-picker-trigger{height:44px}
.campaign-form input,.campaign-search input,.campaign-budget input{width:100%;height:44px;min-width:0;padding:8px 11px;border:1px solid var(--field-border);
 border-radius:8px;background:var(--field);color:var(--ink);font-size:14px;font-weight:500}
.campaign-form button{min-height:44px}
.campaign-error{margin:12px 16px 0;color:var(--bad);font-size:13px}
.campaign-tabs{display:flex;gap:4px;padding:7px;flex-wrap:wrap}
.lifecycle-tabs{width:max-content;max-width:100%;padding:3px;border:1px solid var(--line);
 border-radius:10px;background:var(--surface)}
.campaign-tabs a{display:flex;gap:5px;align-items:center;padding:6px 9px;min-height:40px;border-radius:7px;
 text-decoration:none;color:var(--sidebar-ink);font-size:13px;font-weight:650;white-space:nowrap}
.campaign-tabs a span{min-width:1.55em;padding:1px 5px;border-radius:4px;background:var(--field);
 color:var(--muted);text-align:center;font-size:11px;font-weight:650;font-variant-numeric:tabular-nums}
.campaign-tabs a:hover,.campaign-tabs a[aria-current]{background:var(--accent-tint);color:var(--accent-text)}
.lifecycle-tabs a[aria-current] span{background:var(--surface);color:var(--accent-text)}
.campaign-list{display:grid;gap:12px}
.campaign-item{min-width:0;border:1px solid var(--line);border-radius:12px;background:var(--surface);scroll-margin-top:12px}
.campaign-item:has(.campaign-people){border-color:var(--accent-border)}
.campaign-empty{margin:0;padding:20px;font-size:13px}
.campaign-overview{display:grid;grid-template-columns:minmax(185px,.85fr) minmax(575px,2.4fr);align-items:center;
 gap:20px;padding:20px}
.campaign-identity{min-width:0}
.campaign-overview h2{margin:0;color:var(--ink);font-size:20px;line-height:1.2;letter-spacing:-.025em;overflow-wrap:anywhere}
.campaign-overview p{margin:5px 0 0;color:var(--muted);font-size:12px;font-variant-numeric:tabular-nums}
.campaign-terms{display:flex;gap:2px 10px;flex-wrap:wrap}
.campaign-toggle{gap:9px;margin-top:12px;min-height:40px}
.campaign-toggle::after{content:"";width:6px;height:6px;border-inline-end:1.5px solid currentColor;
 border-block-end:1.5px solid currentColor;transform:rotate(45deg);margin-top:-3px}
.campaign-toggle[aria-expanded=true]::after{transform:rotate(225deg);margin-top:3px}
.campaign-metric-groups{--basis:minmax(102px,.9fr);--values:minmax(63px,.65fr) minmax(95px,.95fr)
 minmax(83px,.8fr) minmax(130px,1.22fr) minmax(98px,1fr);min-width:0;
 overflow:hidden;border:1px solid var(--line);border-radius:9px;background:var(--field)}
.campaign-metric-head,.campaign-metric-group{display:grid;grid-template-columns:var(--basis) var(--values)}
.campaign-metric-head{align-items:center;background:var(--table-header);color:var(--muted);font-size:11px;font-weight:700}
.campaign-metric-head span{padding:8px 9px}
.campaign-metric-group{border-top:1px solid var(--line)}
.campaign-metric-group.actual{background:color-mix(in srgb,var(--accent-tint) 62%,var(--surface))}
.campaign-metric-group header{min-width:0;padding:10px 9px 10px 11px;border-inline-start:2px solid transparent}
.campaign-metric-group.actual header{border-inline-start-color:var(--accent)}
.campaign-metric-group h3{margin:0;color:var(--ink);font-size:13px;font-weight:750}
.campaign-metric-group header span,.campaign-metric-group header small{display:block;color:var(--muted);font-size:11px}
.campaign-metric-group header small{margin-top:2px}
.campaign-metrics{display:grid;grid-column:2/-1;grid-template-columns:var(--values);grid-template-columns:subgrid;margin:0}
.campaign-metric{position:relative;min-width:0;padding:10px 9px}
.campaign-metric dt{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
.campaign-metric dd{margin:0;color:var(--ink);font-size:16px;line-height:1.25;font-variant-numeric:tabular-nums;
 font-weight:720;overflow-wrap:anywhere}
.campaign-metric.over-budget dd>a{color:var(--bad)}
.campaign-metric small{display:block;margin-top:3px;color:var(--muted);font-size:11px;line-height:1.3;font-weight:500}
.campaign-drilldown{position:relative}
.campaign-drilldown:hover,.campaign-drilldown:focus-within{background:var(--table-hover)}
.campaign-drilldown a{color:inherit;text-decoration:underline;text-decoration-color:var(--accent-border);text-underline-offset:3px}
.campaign-drilldown a::after{content:"";position:absolute;inset:0}
.campaign-budget-track{display:block;height:3px;width:min(100%,108px);margin-top:5px;overflow:hidden;
 border-radius:4px;background:var(--track)}
.campaign-budget-track span{display:block;height:100%;border-radius:inherit;background:var(--accent)}
.over-budget .campaign-budget-track span{background:var(--bad-fill)}
.campaign-people{border-top:1px solid var(--line)}
.campaign-budget{display:flex;align-items:end;gap:8px 12px;flex-wrap:wrap;padding:14px 20px;
 border-bottom:1px solid var(--line);background:var(--table-stripe)}
.campaign-budget label{width:min(224px,100%)}
.campaign-budget button{min-height:44px}
.campaign-budget p{margin:0;color:var(--muted);font-size:12px}
.campaign-budget .campaign-error{flex-basis:100%;color:var(--bad)}
.campaign-people .data-panel{border:0;border-block:1px solid var(--line);border-radius:0;margin:0}
.campaign-people .overview-notes{margin:0;padding:10px 14px}
.campaign-toolbar{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;padding:12px 16px}
.campaign-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap;max-width:100%}
.people-filters{padding:0}
.campaign-search{display:flex;align-items:center;gap:6px;max-width:100%}
.campaign-search input{height:40px;width:232px}
.person-progress{display:flex;align-items:center;gap:8px;font-variant-numeric:tabular-nums}
.person-progress progress{width:64px;height:7px;border:0;border-radius:4px;overflow:hidden;
 background:var(--track);accent-color:var(--accent)}
.person-progress progress::-webkit-progress-bar{background:var(--track)}
.person-progress progress::-webkit-progress-value{background:var(--accent)}
.person-progress progress::-moz-progress-bar{background:var(--accent)}
.person-progress.reached progress::-webkit-progress-value{background:var(--good)}
.person-progress.reached progress::-moz-progress-bar{background:var(--good)}
@media(max-width:1530px){.campaign-form{grid-template-columns:repeat(4,minmax(0,1fr))}}
@media(max-width:1180px){
 .campaign-form{grid-template-columns:repeat(3,minmax(0,1fr))}
 .campaign-overview{grid-template-columns:minmax(0,1fr);gap:14px}
 .campaign-identity{display:grid;grid-template-columns:minmax(0,1fr) auto;column-gap:12px}
 .campaign-toggle{grid-column:2;grid-row:1/4;align-self:start;margin:0}
}
@media(max-width:990px){
 .campaign-form{grid-template-columns:repeat(2,minmax(0,1fr))}
}
@media(max-width:940px){
 .campaign-overview{padding:14px}
 .campaign-metric-head{display:none}
 .campaign-metric-group{display:block}
 .campaign-metric-group:first-of-type{border-top:0}
 .campaign-metric-group header{display:flex;align-items:baseline;gap:5px 8px;flex-wrap:wrap;border-bottom:1px solid var(--line)}
 .campaign-metric-group header small{margin:0}
 .campaign-metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr))}
 .campaign-metric{padding:8px 11px}
 .campaign-metric:nth-child(n+4){border-top:1px solid var(--line)}
 .campaign-metric:last-child{grid-column:span 2}
 .campaign-metric dt{position:static;width:auto;height:auto;clip-path:none;white-space:normal;
  margin-bottom:3px;color:var(--muted);font-size:11px;font-weight:650}
}
@media(max-width:560px){
 .campaign-metrics{grid-template-columns:repeat(2,minmax(0,1fr))}
 .campaign-metric:nth-child(n+3){border-top:1px solid var(--line)}
}
@media(max-width:500px){
 .campaign-form,.campaign-workspace-toolbar{grid-template-columns:minmax(0,1fr)}
 .campaign-create:not([open]){justify-self:start}
}
"""
