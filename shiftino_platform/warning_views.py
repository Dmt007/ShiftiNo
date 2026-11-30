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
    "name": "Person", "employee_code": "Employee code", "sent_at": "Sent at (Tehran)",
    "booked_after": "Booked shifts", "present_after": "Present", "absent_after": "Absent",
    "unresolved_after": "Unresolved", "absences_left": "Absences left", "status": "Status",
    "shifts": "Shift history",
}
SHIFT_HISTORY_COLUMNS = {
    "start_at": "Start (Tehran)", "end_at": "End (Tehran)", "title": "Shift",
    "location": "Location", "status": "Attendance",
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
.warning-monitor-filters{display:flex;flex-wrap:wrap;gap:6px}
.warning-monitor-filters .button{min-height:32px;padding:3px 8px}
.warning-monitor-filters a[aria-current]{background:var(--accent-tint);color:var(--accent-text);border-color:var(--accent)}
.warning-shifts-link{color:var(--accent-text);text-underline-offset:3px}
#monitored-shifts{margin-top:16px}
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
    reached = [row for row in rows if row["absences_left"] == 0]
    threshold_only = fields.get("threshold") == "1"
    summary = stats((
        ("Monitored recipients", len(rows), "info"),
        ("With absences", sum(row["absent_after"] > 0 for row in rows), "warn"),
        ("Threshold reached", len(reached), "warn"),
    ))
    criteria = (f'<p class="overview-notes">Counts booked shifts that started at or after each send time, '
                f'using synced Shiftino attendance. The threshold is {batch["additional_absences"]} absences.</p>')
    query = {"batch": batch["id"], "view": "monitor"}
    selected_query = {**query, "threshold": "1" if threshold_only else ""}
    filters = '<nav class="warning-monitor-filters" aria-label="Filter monitored recipients">'
    for label, value in (("All sent", ""), ("Threshold reached", "1")):
        url = escape(with_query(WARNING_PATH, {**query, "threshold": value}))
        current = ' aria-current="true"' if threshold_only == bool(value) else ""
        filters += f'<a class="button" href="{url}"{current}>{label}</a>'
    filters += "</nav>"

    def history_link(row: dict) -> str:
        url = escape(with_query(WARNING_PATH, {**selected_query, "recipient": row["recipient_id"]}))
        name = escape(row["name"])
        return f'<a class="warning-shifts-link" href="{url}#monitored-shifts" aria-label="View shifts for {name}">View shifts</a>'

    empty = "No recipients have reached the absence threshold." if threshold_only else (
        "Record an SMS send in the Send list to start monitoring."
    )
    listing = table("Monitored recipients", reached if threshold_only else rows, MONITOR_COLUMNS,
                    actions=filters if rows else "", empty=empty, render_cells={"shifts": history_link})
    if recipient:
        shift_table = table(f'Shifts since sending to {recipient["name"]}', shifts, SHIFT_HISTORY_COLUMNS,
                            actions=link(with_query(WARNING_PATH, selected_query), "Close history"),
                            empty="No booked shifts since this send are in the synced data yet.")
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
        content = notice + history + warning_tabs(batch["id"], monitoring)
        content += warning_monitoring(batch, rows, fields, monitored_recipient, shift_history or [])
        sync_url = "/sync"
        if rows:
            first_send = min(row["sent_at"][:10] for row in rows)
            today = datetime.now(TEHRAN).date().isoformat()
            sync_url = with_query(sync_url, {"date_from": first_send, "date_to": today})
        return layout(WARNING_PATH, "Attendance warnings", "", content, actions=link(sync_url, "Update data"),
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
