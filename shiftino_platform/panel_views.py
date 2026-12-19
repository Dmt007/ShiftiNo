from __future__ import annotations

from html import escape

from .capacity_opening import DEFAULT_PREPAYMENT_TOMANS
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
    k = m["operator_kpis"]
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
    operator_kpis = stats((
        ("WAU", k["wau"], ""), ("MAU", k["mau"], ""),
        ("Reserve / active agent", k["reserve_per_agent"], "good"),
        ("SAH", k["sah"], "good"), ("SAH / agent", k["sah_per_agent"], "good"),
        ("ALA (days)", k["ala"], ""), ("Churn rate", f'{k["churn_rate"]:.1f}%' if k["churn_rate"] is not None else None, "warn"),
        ("Top 10% reservation share", f'{k["top_10_share"]:.1f}%' if k["top_10_share"] is not None else None, ""),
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
        + '<section class="kpi-section"><div class="section-heading"><div><span class="eyebrow">OPERATOR KPIs</span><h2>Engagement and activity</h2></div><span class="overview-notes">'
        + f'{k["period_start"]} to {k["period_end"]}</span></div>' + operator_kpis
        + '<p class="kpi-definition">WAU and MAU count unique people with valid booked reservations. Reserve per agent is reservations per unique person. SAH is total booked shift hours. ALA is average days since the last booked shift. Churn compares the previous 28 days with the current 28 days.</p></section>'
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


def shift_opening() -> str:
    opening = f"""<div class="plan-workflow">
<section class="plan-stage" aria-labelledby="opening-heading">
<h2 id="opening-heading">Generate shifts</h2><p class="stage-note">Save daily targets and generate Morning and Night workbooks from your plan.</p>
<form id="opening-form" action="/api/shift-opening" method="post" class="stage-form">
<label class="file-drop"><input type="file" name="plan" accept=".xlsx,.xlsm" required aria-label="Capacity plan (.xlsx or .xlsm)">
<span class="sheet-symbol" aria-hidden="true"></span><span class="file-copy"><strong id="plan-file-name">Choose a workbook</strong>
<span id="plan-file-detail">or drop your .xlsx or .xlsm file here</span></span></label>
<label class="stage-field">Prepayment for all shifts<span class="amount-field"><input name="deposit"
value="{DEFAULT_PREPAYMENT_TOMANS:,}" inputmode="numeric" data-grouped-amount required
 aria-label="Prepayment for all shifts in tomans"><span>tomans</span></span></label>
<div class="stage-actions"><button class="primary">Generate and download</button>
<details class="format-help"><summary>Plan format</summary><p>Use Date, Department, Performance, Gender and Location,
plus attendance, capacity, start and end for S1 and S2. Performance is the Shiftino group name.
Use All, Male or Female for Gender and a dash in all four cells for an unused shift.</p></details></div></form>
<p id="opening-status" role="status" class="stage-status"></p></section>"""
    opening += """<section class="plan-stage activation-stage" aria-labelledby="activation-heading">
<h2 id="activation-heading">Saved batches</h2>
<p class="stage-note">Upload the batch workbook in <a href="https://shiftino.snappshop.ir/admin/shifts" target="_blank" rel="noopener">Shiftino</a> before activation.</p>
<form id="activate-shifts" class="stage-form" method="post" action="/api/shift-opening/activate">
<label class="stage-field">Batch<select name="batch" required disabled><option>Loading batches…</option></select></label>
<div class="batch-progress" id="batch-progress" hidden><span class="tag"></span><span></span></div>
<div class="activation-progress" id="activation-progress" hidden>
<div><label for="activation-meter">Activation progress</label><span id="activation-count"></span></div>
<progress id="activation-meter" value="0" max="1"></progress></div>
<div class="stage-actions"><button id="activate-batch" disabled>Activate matching shifts</button>
<a id="download-batch" hidden>Download workbook</a><button type="button" id="delete-batch" disabled>Delete batch</button></div></form>
<p class="stage-status" id="activation-status" role="status"></p>
<details id="shift-result-panel" hidden><summary>Shift results</summary><ul id="activation-results"></ul></details></section></div>"""
    return layout("/shift-opening", "Shift openning", "", opening, style=PLAN_STYLE, script=OPENING_SCRIPT)


def plans(rows: list[dict], requested_page: str) -> str:
    form = """<details class="plan-entry"><summary>Set daily plans manually</summary>
<form class="plan-form" method="post" action="/plans">
<label>Date<input name="work_date" type="date" required></label>
<label>Department<input name="department" required></label>
<label>Location<input name="location_code" required></label>
<label>Shift period<select name="shift_code"><option value="AM">Morning</option><option value="PM">Night</option></select></label>
<label>Capacity plan<input name="capacity_plan_value" type="number" min="0" step="1"></label>
<label>Attendance plan<input name="attendance_plan_value" type="number" min="0" step="1"></label>
<button class="primary">Save plan</button></form></details>"""
    page = page_number(requested_page, len(rows))
    visible = rows[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]
    saved = table(
        "Saved plans", visible, PLAN_COLUMNS,
        actions=link("/api/export/plans.xlsx", "Download Excel"),
        footer=paging("/plans", {}, page, len(rows), "plans"),
        empty="No daily plans have been saved yet.",
    )
    return layout("/plans", "Daily plans", "Review daily capacity and attendance targets.",
                  form + '<div class="plan-history">' + saved + '</div>', style=PLAN_STYLE)


PLAN_STYLE = """
.plan-workflow{display:grid;grid-template-columns:1.12fr 1fr;border:1px solid var(--field-border);border-radius:16px;
 background:var(--surface);margin:24px 0 16px}
.plan-stage{min-width:0;padding:clamp(20px,2.4vw,36px)}
.activation-stage{border-inline-start:1px solid var(--line);background:var(--table-stripe);border-radius:0 16px 16px 0}
.plan-stage h2,.plan-history h2{margin:0;color:var(--ink);font-size:clamp(19px,1.55vw,24px);line-height:1.2;letter-spacing:-.03em}
.stage-note{margin:7px 0 22px;color:var(--muted);font-size:14px}
.stage-note a,.format-help summary{color:var(--accent-text);text-underline-offset:3px}
.stage-form,.stage-field,.file-copy{display:grid;min-width:0}
.stage-form{gap:16px}
.stage-field{gap:6px;color:var(--sidebar-ink);font-size:13px;font-weight:650}
.stage-field select,.amount-field{width:100%;height:44px;background:var(--field);color:var(--ink);border:1px solid var(--field-border);
 border-radius:8px;font-size:14px;font-weight:500}
.stage-field select{padding:0 10px;text-overflow:ellipsis}
.amount-field{display:flex;align-items:center;gap:8px;padding-inline-end:12px}
.amount-field input{width:100%;min-width:0;height:100%;background:transparent;color:inherit;border:0;border-radius:8px;padding:0 12px}
.amount-field>span{font-size:12px;color:var(--muted)}
.file-drop{position:relative;display:flex;align-items:center;gap:14px;padding:14px 18px;min-height:76px;border:1px dashed var(--accent-border);
 border-radius:10px;background:color-mix(in srgb,var(--accent-tint) 48%,var(--surface));cursor:pointer}
.file-drop:hover,.file-drop:focus-within,.file-drop.is-over{background:var(--accent-tint);border-color:var(--accent)}
.file-drop:focus-within{outline:2px solid var(--focus);outline-offset:2px}
.file-drop input{position:absolute;inset:0;width:100%;height:100%;opacity:0;cursor:pointer}
.sheet-symbol{position:relative;flex:none;width:29px;height:34px;border:2px solid var(--accent-text);border-radius:4px;color:var(--accent-text)}
.sheet-symbol:after{content:'';position:absolute;inset:8px 4px 5px;border:1px solid currentColor;background:
 linear-gradient(to right,transparent 45%,currentColor 45% 51%,transparent 51%),
 repeating-linear-gradient(to bottom,transparent 0 4px,currentColor 4px 5px)}
.file-copy{gap:2px}.file-copy strong{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--accent-text);font-size:15px}
.file-copy>span{color:var(--muted);font-size:12px}
.stage-actions{display:flex;align-items:baseline;gap:16px;flex-wrap:wrap}
.stage-actions button{min-height:44px;padding-inline:16px}
.batch-progress{display:flex;align-items:center;gap:8px;color:var(--muted);font-size:13px;font-variant-numeric:tabular-nums}
.batch-progress[hidden]{display:none}
.activation-progress>div{display:flex;justify-content:space-between;gap:8px;margin-bottom:6px;color:var(--muted);
 font-size:12px;font-variant-numeric:tabular-nums}
.activation-progress progress{display:block;width:100%;height:8px;border:0;border-radius:4px;
 overflow:hidden;background:var(--track);accent-color:var(--accent)}
.activation-progress progress::-webkit-progress-bar{background:var(--track)}
.activation-progress progress::-webkit-progress-value{background:var(--accent)}
.activation-progress progress::-moz-progress-bar{background:var(--accent)}
#download-batch{font-size:13px;color:var(--accent-text)}
#delete-batch{margin-inline-start:auto}
#delete-batch:not(:disabled){color:var(--bad)}
.stage-actions button:disabled{color:var(--muted);background:var(--field);border-color:var(--field-border)}
.plan-stage summary,.plan-entry summary{cursor:pointer;font-size:13px;font-weight:650}
.format-help summary,#shift-result-panel summary{padding:10px 0}
.format-help[open]{flex-basis:100%}.format-help p{margin:0;font-size:13px;color:var(--muted);max-width:65ch}
.stage-status{margin:14px 0 0;font-size:13px;color:var(--sidebar-ink);overflow-wrap:anywhere}
.stage-status:empty{margin:0}.stage-status[data-state=error]{color:var(--bad)}.stage-status[data-state=success]{color:var(--good)}
#activation-results{list-style:none;padding:0;margin:0;max-height:270px;overflow:auto}
#activation-results li{border-top:1px solid var(--line);padding:9px 0;display:grid;gap:4px}
.result-top{display:flex;align-items:baseline;gap:8px;justify-content:space-between;font-size:13px;overflow-wrap:anywhere}
.result-top .tag{flex:none}.result-meta{font-size:12px;color:var(--muted);font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.plan-entry{margin:0 0 24px;border:1px solid var(--line);border-radius:10px;background:var(--surface)}
.plan-entry summary{padding:13px 18px;color:var(--sidebar-ink)}.plan-entry[open] summary{border-bottom:1px solid var(--line)}
.plan-history .section-heading{padding:15px 20px}.plan-history h2{font-size:18px}
.plan-history th,.plan-history td{padding:10px 14px}.plan-history td:last-child{color:var(--muted)}
@media(max-width:1050px){.plan-workflow{grid-template-columns:1fr}.activation-stage{border-inline-start:0;border-top:1px solid var(--line);border-radius:0 0 16px 16px}}
@media(max-width:540px){.plan-stage{padding:18px}.plan-workflow{margin-top:16px}.plan-stage h2{font-size:20px}
 .stage-actions{gap:10px}.stage-note{margin-bottom:16px}.plan-history .section-heading{padding:12px 14px}}
"""


OPENING_SCRIPT = """
const workbookInput = document.querySelector('#opening-form input[type=file]');
const dropArea = workbookInput.closest('.file-drop');
workbookInput.addEventListener('change', () => {
    const file = workbookInput.files[0];
    document.querySelector('#plan-file-name').textContent = file?.name || 'Choose a workbook';
    document.querySelector('#plan-file-detail').textContent = file ? 'Choose a different workbook' : 'or drop your .xlsx or .xlsm file here';
    document.querySelector('#opening-status').textContent = '';
});
dropArea.addEventListener('dragover', event => {event.preventDefault(); dropArea.classList.add('is-over')});
dropArea.addEventListener('dragleave', () => dropArea.classList.remove('is-over'));
dropArea.addEventListener('drop', event => {
    event.preventDefault();
    dropArea.classList.remove('is-over');
    const files = event.dataTransfer.files;
    if (files.length !== 1 || !/\\.xls[xm]$/i.test(files[0].name)) {
        const status = document.querySelector('#opening-status');
        status.dataset.state = 'error';
        status.textContent = 'Choose one .xlsx or .xlsm workbook.';
        return;
    }
    workbookInput.files = files;
    workbookInput.dispatchEvent(new Event('change'));
});
const activationForm = document.querySelector('#activate-shifts');
const activationStatus = document.querySelector('#activation-status');
const activationResults = document.querySelector('#activation-results');
const activationButton = document.querySelector('#activate-batch');
const deleteButton = document.querySelector('#delete-batch');
const batchDownload = document.querySelector('#download-batch');
const batchSelect = activationForm.elements.batch;
const progress = document.querySelector('#batch-progress');
const activationMeter = document.querySelector('#activation-meter');
const activationCount = document.querySelector('#activation-count');
const openingForm = document.querySelector('#opening-form');
const generateButton = openingForm.querySelector('button');
let savedBatches = [], busy = false;
const stateLabels = {pending:'Pending', activated:'Activated', already_active:'Already active',
    ambiguous:'Multiple matches', not_found:'Not found', canceled:'Canceled',
    details_changed:'Shift details differ', unconfirmed:'Unconfirmed', not_activated:'Still inactive'};

function showProgress({processed, total, active}) {
    activationMeter.closest('.activation-progress').hidden = !total;
    activationMeter.max = total || 1;
    activationMeter.value = processed;
    activationCount.textContent = processed + ' / ' + total + ' checked';
    activationMeter.setAttribute('aria-valuetext', activationCount.textContent + ' · ' + active + ' confirmed active');
}
function showRunningProgress(job) {
    showProgress(job);
    progress.lastElementChild.textContent = job.active + ' of ' + job.total + ' shifts confirmed active';
    const page = 'page ' + job.page + (job.pages ? ' of ' + job.pages : '');
    activationStatus.textContent = job.retry_after
        ? 'Shiftino is limiting requests. Resuming in ' + job.retry_after + 's…'
        : (job.recheck ? 'Rechecking unmatched shifts on ' : 'Checking and activating shifts on ') + page + '…';
}
function trackProgress(batch, onFinish) {
    let done = false;
    let timer;
    async function poll() {
        try {
            const data = await fetchJSON('/api/shift-opening/progress?' + paramsFor(batch));
            if (!done && data.progress) showRunningProgress(data.progress);
            else if (!done && onFinish) {
                done = true;
                await onFinish();
            }
        } catch {
            // The activation request reports any terminal error.
        }
        if (!done) timer = setTimeout(poll, 2000);
    }
    poll();
    return () => { done = true; clearTimeout(timer); };
}
function showShiftResults(rows) {
    const counts = new Map(), list = document.createDocumentFragment();
    for (const row of rows) {
        const label = stateLabels[row.status] || row.status;
        counts.set(label, (counts.get(label) || 0) + 1);
        const item = document.createElement('li');
        const top = document.createElement('div'), title = document.createElement('bdi'), badge = document.createElement('span');
        top.className = 'result-top';
        title.textContent = row.title;
        const tones = {pending:'neutral',activated:'good',already_active:'good',not_activated:'bad',unconfirmed:'warn'};
        badge.className = 'tag ' + (tones[row.status] || 'warn');
        badge.textContent = label;
        top.append(title, badge);
        const meta = document.createElement('span');
        meta.className = 'result-meta';
        meta.textContent = [row.template_start,row.message].filter(Boolean).join(' · ');
        item.append(top, meta);
        list.append(item);
    }
    activationResults.replaceChildren(list);
    document.querySelector('#shift-result-panel').hidden = !rows.length;
    showProgress({processed: rows.filter(row => row.status !== 'pending').length, total: rows.length,
                  active: rows.filter(row => ['activated', 'already_active'].includes(row.status)).length});
    activationStatus.textContent = Array.from(counts, ([key, value]) => key + ': ' + value).join(' · ') || 'No shifts in this file.';
}
function selectedBatch() {
    return savedBatches[batchSelect.selectedIndex];
}
function paramsFor(batch) {
    return new URLSearchParams({batch:batch.id, period:batch.period});
}
function updateControls() {
    const batch = selectedBatch();
    batchSelect.disabled = busy || !batch;
    activationButton.disabled = busy || !batch || batch.active === batch.count;
    activationButton.textContent = batch && (batch.active || batch.unconfirmed) && batch.active < batch.count
        ? 'Retry remaining shifts' : 'Activate matching shifts';
    deleteButton.disabled = busy || !batch;
    generateButton.disabled = busy;
    batchDownload.hidden = !batch?.downloadable;
    if (batch?.downloadable) batchDownload.href = '/api/shift-opening/workbook?' + paramsFor(batch);
    progress.hidden = !batch;
    if (batch) {
        const [badge, count] = progress.children;
        badge.className = 'tag ' + (batch.active === batch.count ? 'good' : batch.active || batch.unconfirmed ? 'warn' : 'neutral');
        badge.textContent = batch.status;
        count.textContent = batch.active + ' of ' + batch.count + ' shifts confirmed active';
    }
}
async function fetchJSON(url, options) {
    const response = await fetch(url, options);
    const data = await response.json();
    if (!response.ok) throw Error(data.error || 'Request failed.');
    return data;
}
let selectionVersion = 0;
async function loadShiftResults() {
    const version = ++selectionVersion;
    activationResults.replaceChildren();
    document.querySelector('#shift-result-panel').hidden = true;
    delete activationStatus.dataset.state;
    activationStatus.textContent = '';
    updateControls();
    const batch = selectedBatch();
    if (!batch) {
        showProgress({processed: 0, total: 0, active: 0});
        return;
    }
    try {
        const data = await fetchJSON('/api/shift-opening/status?' + paramsFor(batch));
        if (version !== selectionVersion) return;
        showShiftResults(data.rows);
        if (data.progress) {
            if (!busy) {
                busy = true;
                updateControls();
                trackProgress(batch, async () => {
                    try {
                        await refreshBatches(batchSelect.value);
                    } catch (error) {
                        showError(activationStatus, error);
                    } finally {
                        busy = false;
                        updateControls();
                    }
                });
            }
            showRunningProgress(data.progress);
        }
    } catch (error) {
        if (version === selectionVersion) {
            activationStatus.dataset.state = 'error';
            activationStatus.textContent = error.message;
        }
    }
}
async function refreshBatches(preferred, generation) {
    const data = await fetchJSON('/api/shift-opening/batches');
    savedBatches = data.batches;
    batchSelect.replaceChildren(...savedBatches.map(batch => new Option(
        batch.name + ' · ' + batch.status, batch.id + '-' + batch.period)));
    if (!savedBatches.length) batchSelect.add(new Option('No saved batches', ''));
    const generated = savedBatches.find(batch => String(batch.id) === generation);
    const selection = generated ? generated.id + '-' + generated.period : preferred;
    if ([...batchSelect.options].some(option => option.value === selection)) batchSelect.value = selection;
    await loadShiftResults();
}
activationForm.addEventListener('change', loadShiftResults);
function showError(status, error) {
    status.dataset.state = 'error';
    status.textContent = error.message;
}
refreshBatches().catch(error => showError(activationStatus, error));
async function changeBatch(deleting) {
    const batch = selectedBatch();
    if (busy || !batch) return;
    if (deleting && !confirm('Delete ' + batch.name + ' from saved batches? Daily plans and shifts in Shiftino are kept.')) return;
    busy = true;
    ++selectionVersion;
    updateControls();
    activationStatus.textContent = deleting ? 'Deleting batch…' : 'Starting the search on Shiftino page 1…';
    delete activationStatus.dataset.state;
    let failure;
    let stopTracking;
    try {
        const url = deleting ? '/api/shift-opening/delete' : activationForm.action;
        const request = fetchJSON(url, {method:'POST', body:paramsFor(batch)});
        if (!deleting) {
            showProgress({processed: batch.active, total: batch.count, active: batch.active});
            stopTracking = trackProgress(batch);
        }
        await request;
    } catch (error) {
        failure = error;
    } finally {
        stopTracking?.();
    }
    try {
        await refreshBatches(batchSelect.value);
    } catch (error) {
        failure ??= error;
    } finally {
        busy = false;
        updateControls();
        if (failure) {
            if (deleting) showError(activationStatus, failure);
            else showError(activationStatus, Error(failure.message + ' Confirmed results are saved.'));
        }
    }
}
deleteButton.addEventListener('click', () => changeBatch(true));
activationForm.addEventListener('submit', event => {
    event.preventDefault();
    changeBatch(false);
});
openingForm.addEventListener('submit', async event => {
    event.preventDefault();
    if (busy) return;
    busy = true;
    updateControls();
    const form = event.currentTarget, file = form.elements.plan.files[0];
    const status = document.querySelector('#opening-status');
    status.textContent = 'Preparing both shift files…';
    delete status.dataset.state;
    try {
        const urlWithDeposit = new URL(form.action);
        urlWithDeposit.searchParams.set('deposit', form.elements.deposit.value);
        const response = await fetch(urlWithDeposit, {method: 'POST', body: file,
            headers: {'Content-Type': file.type || 'application/octet-stream'}});
        if (!response.ok) throw Error((await response.json()).error || 'Could not prepare the files.');
        const url = URL.createObjectURL(await response.blob());
        const link = document.createElement('a');
        link.href = url;
        link.download = 'shift-opening.zip';
        link.click();
        const batch = response.headers.get('X-Opening-Batch');
        setTimeout(() => URL.revokeObjectURL(url), 60000);
        status.dataset.state = 'success';
        status.textContent = response.headers.get('X-Plan-Count') + ' daily plans saved · ' +
            response.headers.get('X-Opening-Count') + ' shifts generated. ZIP downloaded.';
        await refreshBatches(batchSelect.value, batch);
    } catch (error) {
        status.dataset.state = 'error';
        status.textContent = error.message;
    } finally {
        busy = false;
        updateControls();
    }
});
"""
