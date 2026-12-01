from datetime import datetime
from html import escape

from .panel_ui import layout, link, stats, table, with_query
from .report_dimensions import TEHRAN
from .warnings import (
    DEFAULT_ABSENCE_PERCENT, DEFAULT_MINIMUM_BOOKINGS, LEGACY_SMS_MESSAGE, MAX_TEMPLATE_LENGTH, SMS_MESSAGE,
    WARNING_EXPORT, WARNING_PATH, WARNING_TEMPLATE_EXPORT, render_warning_message, warning_test_row,
)


RECIPIENT_COLUMNS = {
    "name": "Person", "gender": "Gender", "employee_code": "Employee code", "mobile": "Mobile",
    "reserved_days": "Booked days", "reserved_count": "Booked shifts",
    "absence_count": "Absent shifts", "absence_rate": "Absent rate of booked",
    "status": "SMS",
}
GENDER_LABELS = {"male": "Male", "female": "Female", "unknown": "Unknown"}
MONITOR_COLUMNS = {
    "person": "Person / employee code", "follow_up": "Follow-up status",
    "booked_after": "Booked", "present_after": "Present", "absent_after": "Absent", "unresolved_after": "Unresolved",
    "sent_at": "SMS sent (Tehran)", "account": "Shiftino account",
}
FOLLOW_UP_STATUSES = ("Threshold reached", "Watching", "No shifts yet")
SHIFT_HISTORY_COLUMNS = {
    "start_at": "Start (Tehran)", "end_at": "End (Tehran)", "title": "Shift",
    "location": "Location", "status": "Attendance",
}
ACCOUNT_STATUS_LABELS = {
    "manual_inactive": "Inactive · manually recorded",
    "verified_inactive": "Inactive · verified",
    "verified_active": "Active · verified",
}

STYLE = """
.warning-builder,.warning-message{margin-bottom:12px;overflow:hidden}
.warning-builder > summary,.warning-message > summary{padding:14px 16px;cursor:pointer;font-weight:700;letter-spacing:-.01em}
.warning-builder > summary{display:flex;align-items:center;gap:12px;min-height:48px}
.warning-builder > summary::after{content:"";width:8px;height:8px;margin-left:auto;margin-right:4px;
 border-right:2px solid currentColor;border-bottom:2px solid currentColor;transform:rotate(45deg)}
.warning-builder > summary:hover{background:var(--accent-tint)}
.warning-builder[open] > summary,.warning-message[open] > summary{border-bottom:1px solid var(--line)}
.warning-builder[open] > summary{background:var(--accent-tint)}
.warning-builder[open] > summary::after{transform:rotate(225deg)}
.warning-builder-body{display:grid;grid-template-columns:minmax(0,1.02fr) minmax(320px,.98fr);gap:0}
.warning-builder-section{padding:20px}
.warning-builder-section + .warning-builder-section{border-left:1px solid var(--line);background:color-mix(in srgb,var(--field) 42%,var(--surface))}
.warning-builder-section h2{margin:0 0 16px;color:var(--ink);font-size:16px;letter-spacing:-.02em}
.warning-builder-section > .warning-hint{margin:10px 0 0}
.warning-builder-actions{display:flex;justify-content:flex-end;padding:12px 20px;border-top:1px solid var(--line)}
.warning-editor{display:grid;grid-template-columns:minmax(0,1fr);gap:12px;padding:0 14px 14px}
.warning-message .warning-editor{padding-top:12px}
.warning-editor label{display:grid;gap:4px;color:var(--sidebar-ink);font-size:12px;font-weight:650}
.warning-editor textarea,.warning-editor input{width:100%;padding:10px 12px;border:1px solid var(--field-border);
 border-radius:8px;color:var(--ink);background:var(--field);font:inherit;font-weight:500}
.warning-editor textarea{min-height:132px;resize:vertical;font-size:14px;line-height:1.7}
.warning-editor input{max-width:270px}
.warning-builder-section .warning-editor{padding:0}
.warning-builder-section .warning-editor textarea{min-height:176px;max-height:420px;field-sizing:content}
.warning-preview{border-top:1px solid var(--line);padding-top:12px}
.warning-preview > summary{cursor:pointer;font-weight:650;font-size:13px;color:var(--accent-text)}
.warning-editor :is(.button,.warning-template-links){justify-self:start}
.warning-hint{margin:0;color:var(--muted);font-size:12px;font-weight:450}
.warning-sample{min-width:0;margin:4px 0 0;padding:10px 12px;white-space:pre-wrap;overflow-wrap:anywhere;
 background:var(--field);border:1px solid var(--field-border);border-radius:8px;font:inherit;line-height:1.7}
.warning-submit{margin-bottom:12px}
.warning-submit input[type=datetime-local]{width:220px}
.warning-submit-actions{display:flex;flex-wrap:wrap;gap:8px}
.warning-submit [hidden]{display:none}
.warning-tabs{display:flex;gap:5px;border-bottom:1px solid var(--line);margin-bottom:15px}
.warning-tabs a{padding:10px 11px;color:var(--sidebar-ink);text-decoration:none;font-size:13px;font-weight:650;border-bottom:2px solid transparent}
.warning-tabs a:hover{color:var(--accent-text);background:var(--accent-tint)}
.warning-tabs a[aria-current]{color:var(--accent-text);border-color:var(--accent)}
.main:has(.monitor-view) h1{letter-spacing:normal}
.monitor-view{line-height:1.55}
.monitor-view .warning-tabs{margin-bottom:16px}
.monitor-batch{margin-bottom:12px}
.monitor-batch > summary{cursor:pointer;padding:9px 16px;color:var(--sidebar-ink);font-size:13px}
.monitor-batch > summary bdi{display:inline-block;margin:0 10px;color:var(--muted);font-variant-numeric:tabular-nums}
.monitor-batch .warning-history-wrap{margin:0;border:0;border-top:1px solid var(--line);border-radius:0;background:transparent}
.monitor-batch .warning-history label,.monitor-batch .warning-history select{max-width:100%;min-width:0}
.monitor-view .stat-grid{grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
.monitor-view .stat{padding:12px 16px}
.monitor-view .stat dd{margin-top:5px;font-size:28px}
.monitor-view .stat:last-child{border-inline-start:3px solid var(--warn-fill);background:color-mix(in srgb,var(--warn-bg) 24%,var(--surface))}
.monitor-list .section-heading{display:grid;justify-content:stretch;gap:10px;padding:14px 18px}
.monitor-list .section-heading h2{font-size:18px;letter-spacing:normal}
.monitor-toolbar{display:flex;align-items:end;justify-content:space-between;gap:10px;flex-wrap:wrap}
.monitor-toolbar .filters{padding:0;margin:0;gap:8px}
.monitor-result,.monitor-meta,.warning-account-output{color:var(--muted);font-size:12px}
.monitor-list table,.monitor-view #monitored-shifts table{text-align:start}
.monitor-list :is(td,th){padding:9px 10px}
.monitor-list th{font-size:12px}
.monitor-list th.text,.monitor-view #monitored-shifts th.text{text-align:start}
.monitor-list :is(td,th):first-child{padding-inline-start:18px}
.monitor-list :is(td,th).number{text-align:center}
.monitor-list tbody tr:nth-child(even){background:transparent}
.monitor-list tbody tr:hover{background:var(--table-hover)}
.monitor-list tr:has(.tag.warn) td:first-child{box-shadow:inset 3px 0 var(--warn-fill)}
.monitor-person,.monitor-follow,.monitor-stamp,.warning-account{display:grid;gap:3px;justify-items:start}
.monitor-person strong{font-size:14px;white-space:normal}
.monitor-person .monitor-meta{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.monitor-person bdi,.monitor-stamp{font-variant-numeric:tabular-nums}
.warning-shifts-link{color:var(--accent-text);text-underline-offset:3px}
.monitor-list .tag{border-radius:20px;padding:2px 10px;line-height:1.65}
.monitor-metric-label{display:none}
.monitor-metric{font-variant-numeric:tabular-nums}
.monitor-metric[data-zero]{color:var(--muted)}
.monitor-metric[data-absent]{color:var(--bad);font-weight:750}
.warning-account{margin:0}
.warning-account details > summary{color:var(--accent-text);font-size:12px;cursor:pointer;padding:4px 0;font-weight:650}
.warning-account details[open] > summary{margin-bottom:4px}
.warning-account-actions{display:grid;gap:4px}
.warning-account-actions .button{min-height:34px;padding:4px 10px;white-space:normal}
.warning-account button[value=deactivate]{color:var(--bad)}
.warning-account output[data-state=verified_active]{color:var(--good)}
.warning-account[aria-busy=true] button{opacity:.55;cursor:wait}
#monitored-shifts{margin-top:16px}
@media(max-width:1050px){
 .monitor-list .table-wrap{max-height:none;overflow:visible}
 .monitor-list table,.monitor-list tbody{display:block;white-space:normal}
 .monitor-list thead{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
 .monitor-list tr{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:9px 8px;padding:14px;border-bottom:1px solid var(--line)}
 .monitor-list tr:last-child{border-bottom:0}
 .monitor-list td,.monitor-list td:first-child{padding:0;border:0}
 .monitor-list td.text{grid-column:span 2}
 .monitor-list td.empty{grid-column:1/-1}
 .monitor-list tr:has(.tag.warn){border-inline-start:3px solid var(--warn-fill)}
 .monitor-list tr:has(.tag.warn) td:first-child{box-shadow:none}
 .monitor-list td:has(.monitor-metric){background:var(--field);border-radius:6px;text-align:center;padding:4px}
 .monitor-metric-label{display:block;color:var(--muted);font-size:11px}
 .monitor-list .monitor-stamp{font-size:12px}
 .monitor-stamp::before{content:"SMS sent (Tehran)";color:var(--muted)}
}
@media(max-width:540px){
 .monitor-view .stat{padding:8px}
 .monitor-view .stat-grid{gap:5px}
 .monitor-view .stat dd{font-size:23px}
 .monitor-toolbar .filters{width:100%}
 .monitor-toolbar .filters label{min-width:0;flex:1 1 43%}
}
.warning-gender{display:flex;align-items:center;gap:6px;margin:0}
.warning-gender select,.warning-gender button{min-height:30px;padding:3px 7px;font-size:12px}
.warning-gender select{min-width:86px;border:1px solid var(--field-border);border-radius:6px;color:var(--ink);background:var(--field)}
.warning-gender button:disabled{visibility:hidden}
.warning-rules{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;padding:0}
.warning-rules > label,.warning-rules .date-picker-field label{min-width:0}
.warning-rules .date-picker-field label{flex:1}
.warning-rules input[type=date],.warning-rules input[type=number]{width:100%}
.warning-history select{max-width:100%}
.warning-history label{min-width:0}
.warning-history-wrap{display:flex;align-items:end;gap:8px;flex-wrap:wrap;padding:12px 14px}
.warning-history-wrap .warning-history{flex:1 1 290px;margin:0;padding:0}
.warning-delete{margin:0}
.warning-delete .button{border-color:var(--bad);color:var(--bad)}
.warning-delete .button:hover{background:var(--bad-bg);border-color:var(--bad)}
.selection{width:48px;text-align:center}
.selection input{width:17px;height:17px;accent-color:var(--accent);margin:0;vertical-align:middle}
@media(max-width:1150px){
 .warning-builder-body{grid-template-columns:1fr}
 .warning-builder-section + .warning-builder-section{border-left:0;border-top:1px solid var(--line)}
}
@media(max-width:620px){
 .warning-builder-section{padding:16px}
 .warning-builder-actions{padding:12px 16px}
 .warning-builder-actions .button{width:100%}
 .warning-rules .date-picker-field,.warning-rules label:has(input[type=date]),.warning-rules label:has(select){grid-column:1/-1}
 .warning-builder-section .warning-editor textarea{min-height:224px}
 .warning-submit label{flex:1 1 100%}
 .warning-submit input[type=datetime-local]{width:100%}
}
"""

SCRIPT = r"""
for (const form of document.querySelectorAll('.warning-account')) {
    form.addEventListener('submit', event => {
        const button = event.submitter;
        if (!button || form.getAttribute('aria-busy') === 'true' ||
            (button.value !== 'mark_inactive' && !confirm(button.textContent + ' the Shiftino account for ' + form.dataset.person + '?'))) {
            event.preventDefault();
            return;
        }
        form.setAttribute('aria-busy', 'true');
        const output = form.querySelector('output');
        output.value = button.value === 'mark_inactive' ? 'Saving…' : 'Checking Shiftino account…';
    });
    window.addEventListener('pageshow', () => {
        form.removeAttribute('aria-busy');
        form.querySelector('output').value = form.querySelector('output').defaultValue;
    });
}
const warningBuilder = document.querySelector('.warning-builder-form');
if (warningBuilder) {
    const fields = warningBuilder.elements;
    const preview = warningBuilder.querySelector('.warning-preview');
    const example = preview.querySelector('pre');
    const formatWeeks = new Intl.NumberFormat("fa-IR", {useGrouping: false});
    const updatePreview = () => {
        const from = fields.date_from.valueAsNumber;
        const to = fields.date_to.valueAsNumber;
        const day = 86400000;
        const defaultPeriod = to >= from ? formatWeeks.format(Math.ceil((to - from + day) / (7 * day))) : "…";
        const values = {Name: "آقای رضایی", Period: fields.sms_period.value.trim() || defaultPeriod,
                        CountOfAbsence: "4", n: fields.additional_absences.value || "…"};
        example.textContent = fields.message_template.value.trim().replace(
            /\{\{|\}\}|\{(Name|Period|CountOfAbsence|n)\}/g,
            (token, key) => key ? values[key] : token[0]
        );
    };
    warningBuilder.addEventListener('input', updatePreview);
    warningBuilder.addEventListener('change', updatePreview);
    updatePreview();
    preview.hidden = false;
}
const warningSelection = document.querySelector('input[data-select-all]');
if (warningSelection) {
    const people = [...warningSelection.form.elements].filter(field => field.name === "recipient");
    warningSelection.addEventListener('change', () => {
        warningSelection.indeterminate = false;
        for (const person of people) person.checked = warningSelection.checked;
    });
    const syncSelection = () => {
        const selected = people.filter(person => person.checked).length;
        warningSelection.checked = selected === people.length;
        warningSelection.indeterminate = selected > 0 && selected < people.length;
    };
    for (const person of people) person.addEventListener('change', syncSelection);
    syncSelection();
}
const useCurrentTime = document.querySelector('[data-warning-current-time]');
if (useCurrentTime) {
    const input = useCurrentTime.form.elements.sent_at;
    const tehranTime = new Intl.DateTimeFormat("en-CA", {
        timeZone: "Asia/Tehran", hourCycle: "h23", year: "numeric",
        month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit"
    });
    useCurrentTime.addEventListener('click', () => {
        const time = Object.fromEntries(tehranTime.formatToParts().map(part => [part.type, part.value]));
        input.value = `${time.year}-${time.month}-${time.day}T${time.hour}:${time.minute}:${time.second}`;
    });
    useCurrentTime.hidden = false;
}
for (const editor of document.querySelectorAll('.warning-gender')) {
    const select = editor.elements.gender;
    const save = editor.querySelector('button');
    const initial = select.value;
    const syncSave = () => { save.disabled = select.value === initial; };
    select.addEventListener('change', syncSave);
    syncSave();
}
const warningBatchSelect = document.querySelector('select[data-warning-batch]');
const deleteBatchInput = document.querySelector('input[data-delete-batch]');
if (warningBatchSelect && deleteBatchInput) {
    const syncDeleteBatch = () => { deleteBatchInput.value = warningBatchSelect.value; };
    warningBatchSelect.addEventListener('change', syncDeleteBatch);
    syncDeleteBatch();
}
"""


def template_fields(message: str, period: str) -> str:
    return f"""<label>SMS message template
<textarea name="message_template" dir="auto" maxlength="{MAX_TEMPLATE_LENGTH}" required>{escape(message)}</textarea>
<span class="warning-hint">Use <code>{{Name}}</code>, <code>{{Period}}</code>, <code>{{CountOfAbsence}}</code> and <code>{{n}}</code> for values from the SMS Excel.</span></label>
<label><span>SMS period <code>{{Period}}</code></span>
<input name="sms_period" dir="auto" maxlength="100" value="{escape(period)}" placeholder="Weeks in the selected dates">
<span class="warning-hint">Leave blank to use the number of weeks in the selected dates, rounded up.</span></label>"""


def criteria_label(batch: dict) -> str:
    if batch["reservation_unit"] == "absences":
        return f'At least {batch["minimum_bookings"]} absences'
    unit = {"days": "days", "shifts": "shifts"}[batch["reservation_unit"]]
    return (f'At least {batch["minimum_bookings"]} booked {unit}, '
            f'above {batch["absence_threshold_bp"] / 100:g}% absent')


def warning_gender_cell(row: dict, batch_id: int) -> str:
    if row["status"] == "Test SMS":
        return '<span class="muted">—</span>'
    current = row["gender"] if row["gender"] in GENDER_LABELS else "unknown"
    if row["status"] != "To send":
        return GENDER_LABELS[current]
    options = "".join(
        f'<option value="{value}"{" selected" if current == value else ""}>{label}</option>'
        for value, label in GENDER_LABELS.items()
    )
    name = escape(row["name"])
    return f"""<form class="warning-gender" method="post" action="{WARNING_PATH}#warning-recipients">
<input type="hidden" name="action" value="update_gender"><input type="hidden" name="batch" value="{batch_id}">
<input type="hidden" name="mobile" value="{escape(row['mobile'])}">
<select name="gender" aria-label="Gender for {name}">{options}</select>
<button type="submit" aria-label="Save gender for {name}">Save</button></form>"""


def warning_tabs(batch_id: int, monitoring: bool) -> str:
    send_url = with_query(WARNING_PATH, {"batch": batch_id})
    monitor_url = escape(with_query(WARNING_PATH, {"batch": batch_id, "view": "monitor"}))
    current = ' aria-current="page"'
    return (
        '<nav class="warning-tabs" aria-label="Warning list">'
        f'<a href="{send_url}"{"" if monitoring else current}>Send list</a>'
        f'<a href="{monitor_url}"{current if monitoring else ""}>Monitoring</a></nav>'
    )


def warning_monitoring(batch: dict, rows: list[dict], fields: dict,
                       recipient: dict | None, shifts: list[dict]) -> str:
    summary = stats((
        ("Monitored recipients", len(rows), "info"),
        ("With absences since warning", sum(row["absent_after"] > 0 for row in rows), "neutral"),
        ("Threshold reached", sum(row["absences_left"] == 0 for row in rows), "warn"),
    ))
    threshold = batch["additional_absences"]
    unit = "absence" if threshold == 1 else "absences"
    criteria = (f'<p class="overview-notes">Counts booked shifts starting at or after the SMS send time. '
                f'This batch reaches its threshold at {threshold} {unit}.</p>')
    query = {"batch": batch["id"], "view": "monitor"}
    accounts = {"inactive": "All inactive accounts", **ACCOUNT_STATUS_LABELS, "unrecorded": "Not recorded"}
    status = fields.get("status", "Threshold reached" if fields.get("threshold") == "1" else "")
    status = status if status in FOLLOW_UP_STATUSES else ""
    account = fields.get("account", "")
    account = account if account in accounts else ""
    selected_query = {**query, "status": status, "account": account}
    account_states = {"manual_inactive", "verified_inactive"} if account == "inactive" else {account}
    visible_rows = [row for row in rows if (not status or row["status"] == status)
                    and (not account or (row.get("account_status") or "unrecorded") in account_states)]

    def options(choices, selected: str) -> str:
        return '<option value="">All</option>' + "".join(
            f'<option value="{value}"{" selected" if value == selected else ""}>{label}</option>'
            for value, label in choices
        )

    reset = link(with_query(WARNING_PATH, query), "Clear filters") if status or account else ""
    filters = (
        f'<div class="monitor-toolbar"><form class="filters warning-monitor-filters" method="get" action="{WARNING_PATH}" aria-label="Filter recipients">'
        f'<input type="hidden" name="batch" value="{batch["id"]}"><input type="hidden" name="view" value="monitor">'
        f'<label>Follow-up status<select name="status">{options(((s, s) for s in FOLLOW_UP_STATUSES), status)}</select></label>'
        f'<label>Account status<select name="account">{options(accounts.items(), account)}</select></label>'
        f'<button class="button primary">Apply filters</button>{reset}</form>'
        f'<span class="monitor-result">Showing {len(visible_rows)} of {len(rows)}</span></div>'
    )

    def person_cell(row: dict) -> str:
        url = escape(with_query(WARNING_PATH, {**selected_query, "recipient": row["recipient_id"]}))
        name = escape(row["name"])
        code = escape(row.get("employee_code") or "—")
        return (f'<div class="monitor-person"><strong><bdi>{name}</bdi></strong><div class="monitor-meta"><bdi>{code}</bdi>'
                f'<a class="warning-shifts-link" href="{url}#monitored-shifts" aria-label="Shift history for {name}">Shift history</a></div></div>')

    def follow_up_cell(row: dict) -> str:
        state = row["status"]
        tone = {"Watching": "info", "Threshold reached": "warn"}.get(state, "neutral")
        return (f'<div class="monitor-follow"><span class="tag {tone}">{escape(state)}</span>'
                f'<span class="monitor-meta">Absences left: {row["absences_left"]}</span></div>')

    def metric_cell(row: dict, key: str) -> str:
        value = row.get(key, 0)
        tone = " data-zero" if value == 0 else " data-absent" if key == "absent_after" else ""
        return f'<span class="monitor-metric-label">{MONITOR_COLUMNS[key]}</span><span class="monitor-metric"{tone}>{value}</span>'

    def send_time(row: dict) -> str:
        day, _, clock = (row.get("sent_at") or "—").partition(" ")
        return (f'<span class="monitor-stamp"><bdi>{escape(day)}</bdi>'
                f'<bdi class="monitor-meta">{escape(clock)}</bdi></span>')

    def account_actions(row: dict) -> str:
        identity = row["recipient_id"]
        status = row.get("account_status")
        code = (row["employee_code"] or "").strip()
        person = escape(f'{row["name"]} ({code})')
        label = ACCOUNT_STATUS_LABELS.get(status, "Not recorded")
        buttons = []
        if code:
            if status != "verified_inactive":
                buttons.append('<button class="button" name="action" value="deactivate">Deactivate</button>')
            if status != "verified_active":
                buttons.append('<button class="button" name="action" value="activate">Activate</button>')
        else:
            label = (label + " · " if label else "") + "Missing employee code"
        if status not in {"manual_inactive", "verified_inactive"}:
            buttons.append('<button class="button" name="action" value="mark_inactive">Mark as already deactivated</button>')
        hidden = {**selected_query, "account_recipient": identity, "recipient": fields.get("recipient")}
        inputs = "".join(f'<input type="hidden" name="{key}" value="{escape(str(value))}">'
                         for key, value in hidden.items() if value)
        menu = (f'<details><summary aria-label="Account actions for {person}">Account actions</summary>'
                f'<div class="warning-account-actions">{"".join(buttons)}</div></details>') if buttons else ""
        return (f'<form id="warning-account-{identity}" class="warning-account" method="post" '
                f'action="{WARNING_PATH}" data-person="{person}" aria-label="Account for {person}">{inputs}'
                f'<output class="warning-account-output" data-state="{escape(status or "")}">{label}</output>{menu}</form>')

    empty = "No recipients match the selected filters." if rows else "Record an SMS send in the Send list to start monitoring."
    cells = {key: (lambda row, k=key: metric_cell(row, k)) for key in ("booked_after", "present_after", "absent_after", "unresolved_after")}
    listing = '<div class="monitor-list">' + table("Monitored recipients", visible_rows, MONITOR_COLUMNS,
                    actions=filters if rows else "", empty=empty, render_cells={
                        **cells, "person": person_cell, "follow_up": follow_up_cell, "account": account_actions, "sent_at": send_time,
                    }) + "</div>"
    if recipient and recipient in visible_rows:
        shift_table = table(f'Shifts since the warning for {recipient["name"]}', shifts, SHIFT_HISTORY_COLUMNS,
                            actions=link(with_query(WARNING_PATH, selected_query), "Close history"),
                            empty="No booked shifts since this warning.")
        listing += f'<div id="monitored-shifts">{shift_table}</div>'
    return summary + criteria + listing


def warning_page(fields: dict, batches: list[dict], batch: dict | None, rows: list[dict],
                 *, error: str = "", recorded: str = "", monitored_recipient: dict | None = None,
                 shift_history: list[dict] | None = None, test_contact: dict | None = None) -> str:
    monitoring = fields.get("view") == "monitor"
    saved_settings = batch or {}
    natural_unit = saved_settings.get("reservation_unit", "days")
    minimum = saved_settings.get("minimum_bookings", DEFAULT_MINIMUM_BOOKINGS)
    threshold = saved_settings.get("absence_threshold_bp")
    if natural_unit == "absences":
        natural_unit, minimum = "days", DEFAULT_MINIMUM_BOOKINGS

    def field(key: str, default: str = "") -> str:
        return escape(str(fields.get(key, default)))

    unit = fields.get("reservation_unit", natural_unit)
    build_error = bool(error and fields.get("action") == "prepare")
    builder_open = " open" if not batch or build_error else ""
    builder_message = fields.get("message_template", SMS_MESSAGE) if build_error else (
        saved_settings.get("message_template") or SMS_MESSAGE
    )
    builder_period = fields.get("sms_period", "") if build_error else ""
    form = f"""<details class="panel warning-builder"{builder_open}>
<summary>Create a warning list</summary>
<form class="warning-builder-form" method="post" action="{WARNING_PATH}">
<div class="warning-builder-body">
<section class="warning-builder-section">
<h2>Eligibility</h2>
<div class="filters warning-rules">
<input type="hidden" name="action" value="prepare">
<label>From<input name="date_from" type="date" value="{field('date_from', saved_settings.get('date_from', ''))}" required></label>
<label>To<input name="date_to" type="date" value="{field('date_to', saved_settings.get('date_to', ''))}" required></label>
<label>Count reservations by<select name="reservation_unit">
<option value="days"{' selected' if unit == 'days' else ''}>Distinct booked days</option>
<option value="shifts"{' selected' if unit == 'shifts' else ''}>Booked shifts</option>
</select></label>
<label>Minimum booked<input name="minimum_bookings" type="number" value="{field('minimum_bookings', minimum)}" min="1" max="999999" required></label>
<label>Absence rate above (%)<input name="absence_percent" type="number" value="{field('absence_percent', DEFAULT_ABSENCE_PERCENT if threshold is None else f'{threshold / 100:g}')}" min="0" max="100" step="0.01" required></label>
<label>Further absences (n)<input name="additional_absences" type="number" value="{field('additional_absences', saved_settings.get('additional_absences', 2))}" min="1" max="999" required></label>
</div>
<p class="warning-hint">Absence rate is the share of booked shifts marked absent.</p>
</section>
<section class="warning-builder-section">
<h2>Message</h2>
<div class="warning-editor">
{template_fields(builder_message, builder_period)}
<details class="warning-preview" hidden>
<summary>Preview with sample data</summary>
<pre class="warning-sample" dir="auto"></pre>
</details>
</div>
</section>
</div>
<div class="warning-builder-actions">
<button class="button primary">Build warning list</button>
</div>
</form></details>"""
    history = ""
    if batches:
        options = []
        for item in batches:
            selected = " selected" if batch and item["id"] == batch["id"] else ""
            label = (f'{item["date_from"]} to {item["date_to"]} | '
                     f'{criteria_label(item)} | '
                     f'{item["sent_count"]}/{item["recipient_count"]} sent | '
                     f'n={item["additional_absences"]}')
            options.append(f'<option value="{item["id"]}"{selected}>{escape(label)}</option>')
        selected_batch = str(batch["id"]) if batch else str(batches[0]["id"])
        view_field = '<input type="hidden" name="view" value="monitor">' if monitoring else ""
        history = (f'<div class="panel warning-history-wrap">'
                   f'<form id="warning-open" class="filters warning-history" method="get" action="{WARNING_PATH}">'
                   f'{view_field}'
                   '<label>Saved batches<select name="batch" data-warning-batch form="warning-open">'
                   + "".join(options) + '</select></label><button class="button">Open batch</button></form>'
                   f'<form class="warning-delete" method="post" action="{WARNING_PATH}" '
                   f'onsubmit="return confirm(\'Delete this warning list and its recipients?\');">'
                   '<input type="hidden" name="action" value="delete">'
                   f'<input type="hidden" name="batch" data-delete-batch value="{escape(selected_batch)}">'
                   '<button class="button" type="submit">Delete list</button></form></div>')

    gender_error = bool(batch and error and fields.get("action") == "update_gender")
    notice = f'<p class="overview-notes" role="alert">{escape(error)}</p>' if error and not gender_error else ""
    if recorded.isdigit():
        notice += f'<p class="overview-notes" role="status">Recorded {int(recorded):,} SMS sends.</p>'
    if fields.get("template_saved") == "1":
        notice += '<p class="overview-notes" role="status">SMS template saved.</p>'
    if fields.get("deleted") == "1":
        notice += '<p class="overview-notes" role="status">Warning list deleted.</p>'
    if monitoring and batch:
        batch_control = (f'<details class="panel monitor-batch"><summary>Select batch · Batch {batch["id"]}'
                        f' <bdi dir="ltr">{escape(batch["date_from"])} — {escape(batch["date_to"])}</bdi></summary>{history}</details>')
        content = '<section class="monitor-view">' + notice + warning_tabs(batch["id"], monitoring) + batch_control
        content += warning_monitoring(batch, rows, fields, monitored_recipient, shift_history or [])
        content += "</section>"
        sync_url = "/sync"
        if rows:
            first_send = min(row["sent_at"][:10] for row in rows)
            today = datetime.now(TEHRAN).date().isoformat()
            sync_url = with_query(sync_url, {"date_from": first_send, "date_to": today})
        return layout(WARNING_PATH, "Attendance warning monitoring", "", content, actions=link(sync_url, "Update data"),
                      style=STYLE, script=SCRIPT)

    content = notice + form + history
    actions = ""
    if batch:
        content += warning_tabs(batch["id"], monitoring)
        unsent = sum(row["status"] == "To send" for row in rows)
        sent = sum(row["status"] == "Sent" for row in rows)
        cards = stats((("To send", unsent, "warn"), ("Sent", sent, "good")))
        batch_note = f'<p class="overview-notes">{batch["date_from"]} to {batch["date_to"]} · {criteria_label(batch)}.</p>'
        if len(rows) > unsent + sent:
            batch_note += '<p class="overview-notes">Only rows marked To send and Test SMS appear in the SMS Excel.</p>'
        if batch["excluded_count"]:
            batch_note += (f'<p class="overview-notes">{batch["excluded_count"]} user records were skipped '
                           'because their name or mobile number was missing, invalid, or conflicting.</p>')
        columns = {**RECIPIENT_COLUMNS, "sent_at": "Sent at (Tehran)"} if sent else RECIPIENT_COLUMNS
        display_rows = [row for row in rows if row["status"] != "Test number"]
        if unsent and test_contact:
            display_rows.append(warning_test_row(test_contact, batch))
        listing = table("Warning recipients", display_rows, columns, rates=("absence_rate",),
                        selection="recipient" if unsent else "", selection_form="warning-dispatch",
                        render_cells={"gender": lambda row: warning_gender_cell(row, batch["id"])})
        gender_notice = ""
        if gender_error:
            gender_notice = f'<p class="overview-notes" role="alert">{escape(error)}</p>'
        elif fields.get("gender_saved") == "1":
            gender_notice = '<p class="overview-notes" role="status">Gender saved for this warning list.</p>'
        listing = f'<div id="warning-recipients">{gender_notice}{listing}</div>'
        template = batch["message_template"] or LEGACY_SMS_MESSAGE
        template_url = with_query(WARNING_TEMPLATE_EXPORT, {"batch": batch["id"]})
        example = next((row for row in rows if row["status"] == "To send"), rows[0])
        preview = f'<div>Example SMS<pre class="warning-sample" dir="auto">{escape(render_warning_message(template, example))}</pre></div>'
        update_error = bool(error and fields.get("action") == "update_template")
        editor_open = " open" if update_error or fields.get("template_saved") == "1" else ""
        heading = "Saved SMS template" if sent else "Edit SMS template"
        if sent:
            editor = f'<div class="warning-editor"><pre class="warning-sample" dir="auto">{escape(template)}</pre>{preview}</div>'
        else:
            message_value = fields.get("message_template", template) if update_error else template
            period_value = fields.get("sms_period", batch["period"]) if update_error else batch["period"]
            editor = f"""<form class="warning-editor" method="post" action="{WARNING_PATH}">
<input type="hidden" name="action" value="update_template"><input type="hidden" name="batch" value="{batch['id']}">
{template_fields(message_value, period_value)}
<button class="button">Save SMS template</button>
{preview}</form>"""
        message_section = f'<details class="panel warning-message"{editor_open}><summary>{heading}</summary>{editor}</details>'
        actions = link(template_url, "Download SMS text")
        actions += (f'<form class="warning-delete" method="post" action="{WARNING_PATH}" '
                    f'onsubmit="return confirm(\'Delete this warning list and its recipients?\');">'
                    '<input type="hidden" name="action" value="delete">'
                    f'<input type="hidden" name="batch" value="{batch["id"]}">'
                    '<button class="button" type="submit">Delete list</button></form>')
        if unsent:
            actions = link(with_query(WARNING_EXPORT, {"batch": batch["id"]}), "Download SMS Excel", primary=True) + actions
            sent_value = field("sent_at")
            listing = f"""<form id="warning-dispatch" class="warning-form" method="post" action="{WARNING_PATH}">
<input type="hidden" name="action" value="record"><input type="hidden" name="batch" value="{batch['id']}">
<div class="panel filters warning-submit">
<label>Actual send time (Tehran)<input name="sent_at" type="datetime-local" step="1" value="{sent_value}" required></label>
<div class="warning-submit-actions">
<button type="button" data-warning-current-time hidden>Use current time</button>
<button class="button">Record selected as sent</button>
</div>
</div></form>{listing}"""
        content += cards + batch_note + message_section + listing
    return layout(WARNING_PATH, "Attendance warnings",
                  "Prepare an SMS list, record who was sent a warning, and track attendance after sending.",
                  content, actions=actions, style=STYLE, script=SCRIPT)
