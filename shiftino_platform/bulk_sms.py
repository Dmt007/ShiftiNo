import re
from datetime import datetime
from decimal import Decimal
from html import escape
from io import BytesIO
from zipfile import BadZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from .db import Database
from .keys import mobile_for_sms
from .panel_ui import layout, table
from .report_dimensions import TEHRAN
from .sources import SourceError
from .sms_recipients import SMS_TEST_CONTACT, with_test_recipient
from .user_directory import account_status
from .warnings import warning_sms_values
from .warning_views import TABS_STYLE, warning_tabs
from .xlsx_export import write_sheet


PATH = "/bulk-sms"
TEMPLATE_PATH = PATH + "/template"
NOTICE = "deactivation-notice"
NOTICE_SENT_PATH = PATH + "/record-deactivation-sms"
NOTICE_GENDER_PATH = PATH + "/deactivation-gender"
GENDERS = {"male": "Male", "female": "Female", "unknown": "Unknown"}
CAMPAIGNS = {"black-friday-bonus": "Black Friday bonus announcement", "black-friday-reminder": "Black Friday bonus reminder",
             NOTICE: "Account deactivation notice"}
PARAMETERS = ("bonus_value", "period_start", "period_end", "shift_presence_count")
RESERVATION_PARAMETERS = ("reservation_day", "reservation_start_hour", "reservation_end_hour")
ANNOUNCEMENT = """{bonus_value}  میلیون تومان پاداش!!!
ویژه بلک فرایدی!!!
شیفتینویی عزیز، سلام
💰از {period_start} تا {period_end} آذر، اگر در {shift_presence_count} شیفت حضور پیدا کنی، {bonus_value}  میلیون تومان پاداش علاوه بر حقوق خودت دریافت میکنی!
⚠️ توجه داشته باشید که در این بازه حتما باید در {shift_presence_count} شیفت حضور داشته باشید تا واجد شرایط دریافت پاداش شوید!
⏰ لینک رزرو {reservation_day} ساعت {reservation_start_hour} تا  {reservation_end_hour} فعال میشه، از دریافت پاداش جا نمونی!
📲 پیامک رزرو رو که دریافت کردی، بلافاصله چک کن و {shift_presence_count} شیفتت رو سریع رزرو کن!
باتشکر
منابع انسانی اسنپ شاپ
لغو ۱۱"""
REMINDER = """{bonus_value} میلیون تومان پاداش بلک‌فرایدی برای شما!!!
شیفتینویی عزیز، سلام؛
از {period_start} تا {period_end} آذر، اگر حداقل {shift_presence_count} شیفت رو حضور پیدا کنی، علاوه بر دستمزد روزانه، {bonus_value} میلیون تومان هم پاداش دریافت میکنی!
اگر هنوز رزرو نکردی، فرصت رو از دست نده و همین الان وارد لینک شو و شیفت‌هات رو ثبت کن.
https://shiftino.snappshop.ir/login
باتشکر"""


DEACTIVATION = """همکار شیفتینو،
سلام {Name}،
با توجه به رعایت‌نشدن موارد اعلام‌شده در اخطار قبلی، حساب کاربری شما غیرفعال شده است. لطفاً برای فعال‌سازی مجدد حساب کاربری، به واحد منابع انسانی مرکز مهرآباد جنوبی مراجعه فرمایید.
باتشکر
منابع انسانی اسنپ‌شاپ"""


def notice_rows(db: Database, *, pending_only: bool = False) -> list[dict]:
    condition = "closed=0 AND sent_at IS NULL" if pending_only else "closed=0 OR sent_at IS NOT NULL"
    rows = db.rows(f"""SELECT n.id,n.mobile,n.name,n.sms_gender AS gender,n.sent_at,
        CASE WHEN n.sent_at IS NULL THEN 'Pending' ELSE 'Sent' END AS status,
        CASE WHEN n.sent_at IS NULL THEN n.id END AS notice_id,
        r.source,r.batch_id,r.action,report_tehran_wall_time(r.recorded_at) AS reason_time,
        r.absences_at_warning,r.absences_after_warning,r.booking_deadline
        FROM deactivation_notices n LEFT JOIN deactivation_reasons r ON r.notice_id=n.id
        WHERE {condition} ORDER BY n.sent_at IS NOT NULL,n.id DESC,r.recorded_at,r.source,r.batch_id""")
    notices = {}
    for row in rows:
        if row["id"] not in notices:
            notice = {key: row[key] for key in ("id", "mobile", "name", "gender", "sent_at", "status", "notice_id")}
            notices[row["id"]] = {**warning_sms_values(notice), "reasons": []}
        if row["source"]:
            notices[row["id"]]["reasons"].append({key: row[key] for key in (
                "source", "batch_id", "action", "reason_time", "absences_at_warning", "absences_after_warning", "booking_deadline")})
    return list(notices.values())


def notice_reason_cell(row: dict) -> str:
    if row["status"] == "Test SMS":
        return "—"
    lines = []
    for reason in row.get("reasons", []):
        if reason["source"] == "attendance":
            detail = f'اخطار حضور · {reason["absences_at_warning"]} غیبت در بازهٔ اخطار'
            if reason["absences_after_warning"] is not None:
                detail += f' · {reason["absences_after_warning"]} غیبت پس از اخطار'
        elif reason["source"] == "first_booking":
            detail = "اخطار اولین رزرو · پایان مهلت بدون رزرو به‌موقع"
            if reason["booking_deadline"]:
                detail += f' · مهلت {reason["booking_deadline"][:16]}'
        else:
            detail = reason["source"]
        method = "ثبت دستیِ حساب غیرفعال" if reason["action"] == "mark_inactive" else "غیرفعال‌سازی از پنل"
        stamp = (reason["reason_time"] or "")[:16]
        lines.append(f'<div dir="rtl" lang="fa">{escape(detail)}<br><small>فهرست {reason["batch_id"]} · '
                     f'{method} · <bdi>{escape(stamp)}</bdi></small></div>')
    return "".join(lines) or '<span lang="fa">دلیل ثبت نشده</span>'


def update_notice_gender(db: Database, notice_id: int, gender: str) -> dict:
    if gender not in GENDERS:
        raise ValueError("Choose Male, Female, or Unknown.")
    with db.transaction(immediate=True) as conn:
        row = conn.execute("""UPDATE deactivation_notices SET sms_gender=?
            WHERE id=? AND closed=0 AND sent_at IS NULL RETURNING name,sms_gender AS gender""",
            (gender, notice_id)).fetchone()
        if row is None:
            raise ValueError("This notice is no longer pending.")
        return warning_sms_values(dict(row))


def record_notices(db: Database, ids: list[int]) -> None:
    if not ids:
        raise ValueError("Select the recipients whose SMS was sent.")
    stamp = datetime.now(TEHRAN).strftime("%Y-%m-%d %H:%M:%S")
    with db.transaction(immediate=True) as conn:
        for notice_id in set(ids):
            change = conn.execute("""UPDATE deactivation_notices SET sent_at=COALESCE(sent_at, ?)
                WHERE id=? AND closed=0""", (stamp, notice_id))
            if not change.rowcount:
                raise ValueError("A selected notice is no longer current. Review the pool and try again.")


def notice_workbook(rows: list[dict]) -> Workbook:
    workbook = Workbook()
    workbook.active.title = "Worksheet"
    write_sheet(workbook.active, {"mobile": "mobile", "name": "Name"}, with_test_recipient(rows, SMS_TEST_CONTACT))
    return workbook


def campaign_templates(db: Database) -> dict[str, str]:
    templates = {"black-friday-bonus": ANNOUNCEMENT, "black-friday-reminder": REMINDER, NOTICE: DEACTIVATION}
    for row in db.rows("SELECT campaign, message FROM bulk_sms_templates"):
        if row["campaign"] in templates:
            templates[row["campaign"]] = row["message"]
    return templates


def save_template(db: Database, campaign: str, message: str) -> None:
    if campaign not in CAMPAIGNS:
        raise ValueError("Choose a campaign.")
    if not message.strip():
        raise ValueError("Enter the SMS template.")
    allowed = ("Name",) if campaign == NOTICE else PARAMETERS + (RESERVATION_PARAMETERS if campaign == "black-friday-bonus" else ())
    for token in re.findall(r"\{([^{}]*)\}", message):
        if token not in allowed:
            raise ValueError(f"Unknown parameter: {{{token}}}.")
    with db.transaction(immediate=True) as conn:
        conn.execute("""INSERT INTO bulk_sms_templates(campaign, message) VALUES(?, ?)
            ON CONFLICT(campaign) DO UPDATE SET message=excluded.message""", (campaign, message))


def campaign_parameters(fields: dict) -> dict:
    if fields.get("campaign") not in CAMPAIGNS:
        raise ValueError("Choose a campaign.")
    bonus, start, end, shifts = (fields.get(key, "").strip() for key in PARAMETERS)
    bonus = bonus.replace("٫", ".")
    if not re.fullmatch(r"\d+(?:\.\d+)?", bonus) or len(bonus.replace(".", "")) > 15 or Decimal(bonus) <= 0:
        raise ValueError("Enter a positive bonus in millions of tomans (up to 15 digits).")
    if not all(re.fullmatch(r"\d{1,2}", day) and 1 <= int(day) <= 30 for day in (start, end)):
        raise ValueError("Start and end must be days 1 to 30 of Azar.")
    if int(start) > int(end):
        raise ValueError("The end day must be on or after the start day.")
    if not re.fullmatch(r"\d{1,15}", shifts) or int(shifts) < 1:
        raise ValueError("Enter a positive whole number of shifts.")
    params = {"bonus_value": Decimal(bonus), "period_start": start, "period_end": end, "shift_presence_count": int(shifts)}
    if fields["campaign"] == "black-friday-bonus":
        day, opening, closing = (fields.get(key, "").strip() for key in RESERVATION_PARAMETERS)
        if not day:
            raise ValueError("Enter the reservation day.")
        for value in (opening, closing):
            hour, _, minute = value.partition(":")
            if not re.fullmatch(r"\d{1,2}(?::\d{2})?", value) or int(hour) > 23 or int(minute or 0) > 59:
                raise ValueError("Enter the reservation hours in 24-hour time, for example 17:00.")
        params.update(zip(RESERVATION_PARAMETERS, (day, opening, closing)))
    return params


def directory_recipients(directory: bytes, *, active_only: bool = True) -> tuple[list[str], int, int]:
    try:
        workbook = load_workbook(BytesIO(directory), read_only=True, data_only=True)
    except (BadZipFile, InvalidFileException, OSError, KeyError) as exc:
        raise SourceError("The Shiftino user directory could not be opened.") from exc
    try:
        rows = workbook.active.values
        header = next(rows, ())
        if "موبایل" not in header or "فعال" not in header:
            raise SourceError("The Shiftino user directory is missing the mobile or active column.")
        mobile_col, active_col = header.index("موبایل"), header.index("فعال")
        mobiles = set()
        invalid = duplicates = 0
        for row in rows:
            if not any(row):
                continue
            try:
                active = account_status(row[active_col])
            except ValueError as exc:
                raise SourceError(str(exc)) from exc
            if active_only and not active:
                continue
            mobile = mobile_for_sms(str(row[mobile_col] or ""))
            if not mobile:
                invalid += 1
            elif mobile in mobiles:
                duplicates += 1
            else:
                mobiles.add(mobile)
        return sorted(mobiles), invalid, duplicates
    finally:
        workbook.close()


def active_recipients(directory: bytes) -> tuple[list[str], int, int]:
    return directory_recipients(directory)


def campaign_workbook(mobiles: list[str], parameters: dict) -> Workbook:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Worksheet"
    columns = {key: key for key in ("mobile", *parameters)}
    rows = [{"mobile": number, **parameters} for number in mobiles]
    write_sheet(sheet, columns, with_test_recipient(rows, {**SMS_TEST_CONTACT, **parameters}))
    return workbook


def bulk_sms_page(templates: dict[str, str], fields: dict | None = None, error: str = "", *, notices: list[dict] | None = None) -> str:
    fields = fields or {}
    notices = with_test_recipient(notices or [], {**SMS_TEST_CONTACT, "status": "Test SMS"})
    pending = sum(row["status"] == "Pending" for row in notices)
    example = next((row for row in notices if row["status"] == "Pending"), notices[-1])
    notice_download = "Download pending notices" if pending else "Download test SMS Excel"
    campaign = fields.get("campaign")
    if campaign not in CAMPAIGNS:
        campaign = "black-friday-bonus"
    options = "".join(f'<option value="{key}" data-template="{escape(templates[key])}"'
                      f'{" selected" if key == campaign else ""}>{label}</option>'
                      for key, label in CAMPAIGNS.items())

    def field(key: str, label: str, mode: str = "numeric") -> str:
        return (f'<label>{label}<input required name="{key}" inputmode="{mode}" '
                f'value="{escape(fields.get(key, ""))}" autocomplete="off"></label>')

    is_notice = campaign == NOTICE
    bonus_attrs = " hidden disabled" if is_notice else ""
    reservation_attrs = "" if campaign == "black-friday-bonus" else " hidden disabled"
    content = f"""<div class="deactivation-tabs"{"" if is_notice else " hidden"}>{warning_tabs(None, False, pool=True)}</div>
    <div class="sms-layout"><section class="panel">
    <header class="section-heading"><h2>Campaign settings</h2></header>
    <form class="filters sms-form" method="post" action="{PATH}">
    <label class="sms-wide">Campaign<select name="campaign">{options}</select></label>
    <fieldset class="sms-wide bonus-inputs"{bonus_attrs}><div>{field("bonus_value", "Bonus (million tomans)", "decimal")}{field("shift_presence_count", "Minimum shifts attended")}
    {field("period_start", "Start day in Azar")}{field("period_end", "End day in Azar")}</div></fieldset>
    <fieldset class="sms-wide sms-reservation"{reservation_attrs}><legend>Reservation window</legend>
    <div>{field("reservation_day", "Reservation day", "text")}
    {field("reservation_start_hour", "Start time (24h)", "text")}{field("reservation_end_hour", "End time (24h)", "text")}</div></fieldset>
    <label class="sms-wide sms-active-only"{' hidden' if is_notice else ''}><input type="checkbox" name="active_only" value="1"{' checked' if fields.get('active_only', '1') == '1' else ''}>Active users only</label>
    <input type="hidden" name="active_only" value="0">
    <p class="sms-wide sms-feedback sms-audience"{'' if is_notice else ' hidden'}>{'Recipients: pending notices and the test contact.' if pending else 'Recipient: test contact only.'}</p>
    <div class="sms-wide"><button class="button primary" data-notice-label="{notice_download}">{notice_download if is_notice else 'Download Excel'}</button></div>
    <p class="sms-wide sms-feedback" role="status">{escape(error)}</p></form></section>
    <section class="panel"><header class="section-heading"><h2>SMS preview</h2><span class="sms-campaign">{CAMPAIGNS[campaign]}</span></header>
    <pre class="sms-preview" dir="rtl" lang="fa">{escape(templates[campaign])}</pre>
    <details class="sms-editor"><summary>Edit template</summary>
    <form method="post" action="{TEMPLATE_PATH}">
    <input type="hidden" name="campaign" value="{campaign}">
    <label>Message template<textarea name="message" rows="7" dir="rtl" lang="fa" required>{escape(templates[campaign])}</textarea></label>
    <div class="sms-parameters">Parameters: <span class="bonus-tokens"{' hidden' if is_notice else ''}>{' · '.join('<code>{' + key + '}</code>' for key in PARAMETERS)}</span>
    <code class="name-token" data-notice="{example.get('id', '')}" data-example="{escape(example['name'])}"{'' if is_notice else ' hidden'}>{{Name}}</code>
    <span class="reservation-tokens"{' hidden' if reservation_attrs else ''}> · {' · '.join('<code>{' + key + '}</code>' for key in RESERVATION_PARAMETERS)}</span></div>
    <button class="button" type="submit">Save template</button>
    <span class="sms-feedback" role="status"></span></form></details></section></div>"""
    def gender_cell(row: dict) -> str:
        if row["status"] == "Test SMS":
            return "—"
        gender = row["gender"] if row.get("gender") in GENDERS else "unknown"
        if row["status"] == "Sent":
            return GENDERS.get(gender, "Unknown")
        options = "".join(f'<option value="{key}"{" selected" if key == gender else ""}>{value}</option>'
                          for key, value in GENDERS.items())
        return (f'<form class="notice-gender" method="post" action="{NOTICE_GENDER_PATH}">'
                f'<input type="hidden" name="notice" value="{row["id"]}">'
                f'<select name="gender" aria-label="Gender for {escape(row["name"])}">{options}</select>'
                '<button type="submit" disabled>Save</button><span class="sms-feedback" role="status"></span>'
                '<noscript><input type="submit" value="Save"></noscript></form>')
    controls = (f'<form id="record-notices" method="post" action="{NOTICE_SENT_PATH}">'
                '<button class="button">Mark selected as sent</button></form>') if pending else ""
    pool = table(f"Deactivation SMS pool · {pending} pending", notices,
                 {"name": "Person / SMS name", "gender": "Gender", "mobile": "Mobile", "reasons": "Deactivation reason",
                  "status": "SMS status", "sent_at": "Recorded sent (Tehran)"},
                 actions=controls, selection="notice_id" if pending else "", selection_form="record-notices",
                 empty="Accounts marked inactive in monitoring will appear here.", render_cells={
                     "gender": gender_cell, "reasons": notice_reason_cell,
                     "name": lambda row: f'<bdi class="notice-name">{escape(row["name"])}</bdi>'})
    content += f'<div class="sms-pool"{"" if is_notice else " hidden"}>{pool}</div>'
    return layout(PATH, "Bulk SMS", "", content, style=TABS_STYLE + STYLE, script=SCRIPT)


STYLE = """
.sms-layout{display:grid;grid-template-columns:minmax(320px,.9fr) minmax(0,1.1fr);gap:16px;align-items:start}
.sms-layout .panel{margin:0}.filters.sms-form{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;padding:18px}
.sms-form label{min-width:0}.filters.sms-form input{width:100%}.sms-wide{grid-column:1/-1}
.filters.sms-form .sms-active-only{display:flex;align-items:center;gap:8px}.filters.sms-form input[type=checkbox]{width:16px;height:16px;margin:0;accent-color:var(--accent)}
.filters.sms-form .sms-active-only[hidden]{display:none}
.sms-preview{margin:0;padding:20px;white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;line-height:2}
.sms-feedback{margin:0;font-size:13px;color:var(--sidebar-ink)}.sms-feedback:empty{display:none}
.sms-campaign,.sms-parameters{font-size:12px;color:var(--muted)}
.sms-reservation{margin:0;padding:10px 0 0;border:0;border-top:1px solid var(--line);min-width:0}
.sms-reservation legend{padding:0 6px 0 0;font-weight:650}.sms-reservation div{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.sms-reservation label:first-child{grid-column:1/-1}
.bonus-inputs{border:0;padding:0;margin:0;min-width:0}.bonus-inputs>div{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
.sms-pool{margin-top:16px}
.notice-gender{display:flex;align-items:center;gap:6px;margin:0}
.notice-gender select{padding:6px;background:var(--field);color:var(--ink);border:1px solid var(--field-border);border-radius:6px}
.notice-gender button{min-height:32px;padding:4px 8px}
.sms-editor{border-top:1px solid var(--line);padding:12px 18px}
.sms-editor summary{cursor:pointer;color:var(--accent-text);font-weight:650}
.sms-editor form,.sms-editor label{display:grid;gap:8px}.sms-editor form{padding:12px 0;justify-items:start}
.sms-editor label{width:100%}.sms-editor textarea{box-sizing:border-box;width:100%;padding:10px;font:inherit;line-height:1.75;color:var(--ink);background:var(--field);border:1px solid var(--field-border);border-radius:8px;resize:vertical}
@media(max-width:1000px){.sms-layout{grid-template-columns:minmax(0,1fr)}}
"""

SCRIPT = r"""
const form = document.querySelector('.sms-form');
const preview = document.querySelector('.sms-preview');
const campaignSelect = form.elements.campaign;
const editor = document.querySelector('.sms-editor form');
const message = editor.elements.message;
const save = editor.querySelector('button');
const saveStatus = editor.querySelector('[role=status]');
const drafts = new Map();
function previewMessage() {
    preview.textContent = message.value.replace(/\{(\w+)\}/g, (token, key) => {
        if (key === 'Name') return document.querySelector('.name-token').dataset.example;
        const field = form.elements.namedItem(key);
        return field instanceof HTMLInputElement && !field.matches(':disabled') ? field.value.trim() || token : token;
    });
}
function selectTemplate() {
    const option = campaignSelect.selectedOptions[0];
    const notice = option.value === 'deactivation-notice';
    const bonus = form.querySelector('.bonus-inputs');
    bonus.disabled = bonus.hidden = notice;
    document.querySelector('.sms-pool').hidden = !notice;
    document.querySelector('.deactivation-tabs').hidden = !notice;
    document.querySelector('.name-token').hidden = !notice;
    document.querySelector('.bonus-tokens').hidden = notice;
    form.querySelector('.sms-active-only').hidden = notice;
    form.querySelector('.sms-audience').hidden = !notice;
    const download = form.querySelector('.sms-wide button');
    download.textContent = notice ? download.dataset.noticeLabel : 'Download Excel';
    const reservation = form.querySelector('.sms-reservation');
    reservation.hidden = reservation.disabled = option.value !== 'black-friday-bonus';
    document.querySelector('.reservation-tokens').hidden = reservation.hidden;
    editor.elements.campaign.value = option.value;
    document.querySelector('.sms-campaign').textContent = option.textContent;
    message.value = drafts.get(option.value) ?? option.dataset.template;
    saveStatus.textContent = message.value !== option.dataset.template ? 'Unsaved changes' : '';
    previewMessage();
}
campaignSelect.addEventListener('change', selectTemplate);
message.addEventListener('input', () => {
    drafts.set(campaignSelect.value, message.value);
    saveStatus.textContent = message.value !== campaignSelect.selectedOptions[0].dataset.template ? 'Unsaved changes' : '';
    previewMessage();
});
editor.addEventListener('submit', async event => {
    event.preventDefault();
    if (save.disabled) return;
    const option = campaignSelect.selectedOptions[0];
    const text = message.value;
    save.disabled = true;
    saveStatus.textContent = 'Saving…';
    try {
        const response = await fetch(editor.action, {method: 'POST', body: new URLSearchParams(new FormData(editor)),
            headers: {Accept: 'application/json'}});
        if (!response.ok) throw Error((await response.json()).error || 'Could not save template.');
        option.dataset.template = text;
        if (drafts.get(option.value) === text) drafts.delete(option.value);
        if (campaignSelect.value === option.value)
            saveStatus.textContent = message.value === text ? 'Template saved.' : 'Unsaved changes';
    } catch (error) {
        if (campaignSelect.value === option.value) saveStatus.textContent = error.message;
    } finally { save.disabled = false; }
});
form.addEventListener('input', previewMessage);
selectTemplate();
for (const genderForm of document.querySelectorAll('.notice-gender')) {
    const select = genderForm.elements.gender;
    const button = genderForm.querySelector('button');
    const status = genderForm.querySelector('[role=status]');
    let savedGender = select.querySelector('option[selected]').value;
    const syncButton = () => { button.disabled = select.disabled || select.value === savedGender; };
    syncButton();
    select.addEventListener('change', () => {
        status.textContent = '';
        syncButton();
    });
    genderForm.addEventListener('submit', async event => {
        event.preventDefault();
        if (button.disabled) return;
        const body = new URLSearchParams(new FormData(genderForm));
        select.disabled = true;
        syncButton();
        status.textContent = 'Saving…';
        try {
            const response = await fetch(genderForm.action, {method: 'POST', body, headers: {Accept: 'application/json'}});
            const result = await response.json();
            if (!response.ok) throw Error(result.error || 'Could not save gender.');
            savedGender = result.gender;
            const row = genderForm.closest('tr');
            row.querySelector('.notice-name').textContent = result.name;
            row.querySelector('[name=notice_id]').setAttribute('aria-label', result.name);
            select.setAttribute('aria-label', 'Gender for ' + result.name);
            const token = document.querySelector('.name-token');
            if (token.dataset.notice === body.get('notice')) {
                token.dataset.example = result.name;
                previewMessage();
            }
            status.textContent = 'Saved';
        } catch (error) {
            status.textContent = error.message;
        } finally {
            select.disabled = false;
            syncButton();
        }
    });
}
const noticeSelection = document.querySelector('.sms-pool input[data-select-all]');
if (noticeSelection) {
    const notices = [...document.querySelectorAll('.sms-pool input[name=notice_id]')];
    const syncNotices = () => {
        const selected = notices.filter(input => input.checked).length;
        noticeSelection.checked = selected === notices.length && notices.length > 0;
        noticeSelection.indeterminate = selected > 0 && selected < notices.length;
    };
    noticeSelection.addEventListener('change', () => {
        notices.forEach(input => { input.checked = noticeSelection.checked; });
        syncNotices();
    });
    notices.forEach(input => input.addEventListener('change', syncNotices));
    syncNotices();
}
form.addEventListener('submit', async event => {
    event.preventDefault();
    const feedback = form.querySelector('[role=status]');
    const button = form.querySelector('button');
    if (button.disabled) return;
    const body = new URLSearchParams(new FormData(form));
    button.disabled = true;
    feedback.textContent = campaignSelect.value === 'deactivation-notice' ? 'Preparing pending notices…' :
        'Reading users from Shiftino. Sign in to the Shiftino Chrome window if prompted.';
    try {
        const response = await fetch(form.action, {method: 'POST', body, headers: {Accept: 'application/json'}});
        if (!response.ok) {
            const result = await response.json();
            throw Error(result.error || 'Could not create the workbook.');
        }
        const blob = await response.blob();
        const url = URL.createObjectURL(blob);
        const download = document.createElement('a');
        download.href = url;
        download.download = response.headers.get('Content-Disposition').split('filename=')[1];
        document.body.append(download);
        download.click();
        download.remove();
        setTimeout(() => URL.revokeObjectURL(url), 60000);
        feedback.textContent = response.headers.get('X-SMS-Summary');
    } catch (error) {
        feedback.textContent = error.message;
    } finally {
        button.disabled = false;
    }
});
"""
