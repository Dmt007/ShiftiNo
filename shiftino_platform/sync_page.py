from __future__ import annotations

from .panel_ui import layout


def sync_page(date_from: str, date_to: str) -> str:
    content = f"""<div class="update-grid">
<section class="panel surface"><h2>Sources and dates</h2>
<form id="update-form">
<div class="date-fields">
  <label>From<input name="date_from" type="date" value="{date_from}" required></label>
  <label>To<input name="date_to" type="date" value="{date_to}" required></label>
</div>
<fieldset><legend>Live from Shiftino</legend>
  <label class="check"><input name="live" type="checkbox" checked>Shift capacity, reservations and attendance</label>
  <label class="check"><input name="groups" type="checkbox">Users and group memberships</label>
  <label class="check"><input name="directory" type="checkbox">User directory (all accounts)</label>
  <div class="connection"><p id="connection-status" role="status">Checking Chrome…</p>
  <div><button type="button" id="open-shiftino">Open Shiftino</button>
  <button type="button" id="check-connection">Check connection</button></div></div>
</fieldset>
<div class="workbook"><label for="workbook">Attendance workbook <span>Optional</span></label>
  <input id="workbook" type="file" accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet">
  <p>Live updates download the attendance workbook from Shiftino. Choose a file to use it for attendance, or clear the live sources to import it by itself.</p>
</div>
<div class="update-actions"><button class="primary" type="submit" id="start-update">Start update</button>
<button class="danger" type="button" id="cancel-update" hidden>Stop update</button></div>
<p id="update-error" role="alert" hidden></p>
</form></section>
<section class="panel surface" aria-labelledby="run-heading"><h2 id="run-heading">Update status</h2>
<div id="app-notification" class="app-notification" role="status" aria-live="polite" hidden></div>
<p id="run-summary" role="status">Looking for the latest update…</p>
<div id="run-progress" class="run-progress" hidden>
<div class="run-progress-head"><strong id="progress-stage">Preparing update</strong><span id="progress-percent">0%</span></div>
<div class="run-progress-track"><div id="progress-fill"></div></div>
<p id="progress-detail"></p>
</div>
<ul id="run-steps"></ul>
<div class="run-links"><a href="/shift-performance">View shift report</a><a href="/sync-runs">Sync history</a></div>
</section>
</div>"""
    return layout("/sync", "Update data", "Choose a shift range and the sources to refresh.", content,
                  style=SYNC_STYLE, script=SYNC_SCRIPT)


SYNC_STYLE = """
.workbook p,.connection p,#run-summary{color:var(--muted);margin:0;font-size:13px}
.update-grid{display:grid;grid-template-columns:minmax(0,1.1fr) minmax(0,1fr);gap:16px;align-items:start}
.date-fields{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.date-fields label,.workbook>label{display:grid;gap:6px;font-size:13px;color:var(--ink);font-weight:650}
.date-fields input,#workbook{min-width:0;width:100%;border:1px solid var(--field-border);border-radius:8px;padding:8px;background:var(--field);color:var(--ink);font-size:13px}
.update-grid fieldset{border:1px solid var(--line);border-radius:10px;margin:18px 0 0;padding:12px;min-inline-size:0}
.update-grid legend{font-size:13px;font-weight:650;color:var(--ink);padding:0 4px}
.check{display:flex;align-items:center;gap:8px;font-size:14px;margin:4px 0 9px}
.check input{accent-color:var(--accent);margin:0;width:16px;height:16px}
.connection{padding-top:9px;border-top:1px solid var(--line)}.connection div{display:flex;gap:8px;flex-wrap:wrap;margin-top:8px}
.workbook{margin:17px 0}.workbook>label{display:flex;justify-content:space-between;margin-bottom:6px}.workbook span{color:var(--muted);font-weight:400}
.workbook p{margin-top:6px}
#update-error{color:var(--bad);font-size:13px;margin:10px 0 0}
#cancel-update{border-color:var(--bad);color:var(--bad);background:transparent}.update-actions{display:flex;gap:8px;flex-wrap:wrap}
#run-summary{min-height:1.45em}#run-steps{list-style:none;margin:12px 0 0;padding:0}
.run-progress{margin:14px 0 4px;padding:12px;border:1px solid var(--accent-border);border-radius:9px;background:var(--accent-tint)}
.run-progress[hidden]{display:none}.run-progress-head{display:flex;justify-content:space-between;gap:12px;font-size:13px}
.run-progress-track{height:9px;margin-top:8px;overflow:hidden;border-radius:99px;background:var(--line)}
.run-progress-track>div{height:100%;width:0;border-radius:inherit;background:var(--accent);transition:width .35s ease}
.run-progress p{margin:7px 0 0;color:var(--muted);font-size:12px;min-height:1.2em}
.notification-test{display:flex;align-items:center;gap:10px;margin:12px 0 2px}.notification-test button{padding:7px 10px;font-size:12px}.notification-test span{color:var(--muted);font-size:12px}.app-notification{margin:0 0 12px;padding:10px 12px;border:1px solid var(--accent-border);border-radius:8px;background:var(--accent-tint);color:var(--ink);font-size:13px;font-weight:650}.app-notification[hidden]{display:none}
#run-steps li{padding:10px 0;border-top:1px solid var(--line);font-size:13px}
.step-top{display:flex;justify-content:space-between;align-items:baseline;gap:10px}
.step-detail{margin:4px 0 0;color:var(--muted);overflow-wrap:anywhere}
.step-status{font-weight:650;color:var(--info)}.step-status[data-status="succeeded"]{color:var(--good)}
.step-status[data-status="partial"]{color:var(--warn)}.step-status[data-status="failed"]{color:var(--bad)}
.run-links{display:flex;flex-wrap:wrap;gap:14px;margin-top:12px}.run-links a{font-size:13px}
@media(max-width:960px){.update-grid{grid-template-columns:1fr}}
@media(max-width:540px){.date-fields{grid-template-columns:1fr}}
"""


SYNC_SCRIPT = """
const form = document.querySelector('#update-form');
const submit = document.querySelector('#start-update');
const cancel = document.querySelector('#cancel-update');
const formError = document.querySelector('#update-error');
const runSummary = document.querySelector('#run-summary');
const steps = document.querySelector('#run-steps');
const progress = document.querySelector('#run-progress');
const progressStage = document.querySelector('#progress-stage');
const progressPercent = document.querySelector('#progress-percent');
const progressFill = document.querySelector('#progress-fill');
const progressDetail = document.querySelector('#progress-detail');
const testNotification = document.querySelector('#test-notification');
const notificationTestStatus = document.querySelector('#notification-test-status');
const appNotification = document.querySelector('#app-notification');
const connection = document.querySelector('#connection-status');
const check = document.querySelector('#check-connection');
const openShiftino = document.querySelector('#open-shiftino');
const names = {shifts: 'Shift capacity', shift_reservations: 'Reservations', user_groups: 'Users and groups',
    attendance_workbook: 'Attendance workbook', attendance: 'Attendance', user_directory: 'User directory'};
const labels = {running: 'Running', succeeded: 'Updated', partial: 'Updated with issues', failed: 'Failed'};
let statusTimer;
let pollVersion = 0;
let alertedRunId = null;
let appNotificationTimer;
let activeRunId = null;

function showAppNotification(title, message) {
    appNotification.textContent = `${title} ? ${message}`;
    appNotification.hidden = false;
    clearTimeout(appNotificationTimer);
    appNotificationTimer = setTimeout(() => { appNotification.hidden = true; }, 12000);
}

async function sendBrowserAlert(title, message) {
    let shown = false;
    try {
        if ('Notification' in window) {
            if (Notification.permission === 'default') await Notification.requestPermission();
            if (Notification.permission === 'granted') {
                new Notification(title, {body: message});
                shown = true;
            }
        }
    } catch {}
    try {
        const AudioContextClass = window.AudioContext || window.webkitAudioContext;
        if (AudioContextClass) {
            const context = new AudioContextClass();
            const oscillator = context.createOscillator();
            const gain = context.createGain();
            oscillator.frequency.value = 880;
            gain.gain.setValueAtTime(0.12, context.currentTime);
            gain.gain.exponentialRampToValueAtTime(0.001, context.currentTime + 0.45);
            oscillator.connect(gain).connect(context.destination);
            oscillator.start();
            oscillator.stop(context.currentTime + 0.45);
            oscillator.addEventListener('ended', () => context.close?.(), {once: true});
        }
    } catch {}
    return shown;
}

function alertWarningCheck(run) {
    const check = run?.warning_check;
    if (!check || alertedRunId === run.id || (!check.follow_up_count && !check.new_recipient_count && !check.tomorrow_open_shift_count)) return;
    alertedRunId = run.id;
    const parts = [];
    if (check.follow_up_count) parts.push(`${check.follow_up_count} warning follow-up${check.follow_up_count === 1 ? '' : 's'} reached the threshold`);
    if (check.new_recipient_count) parts.push(`${check.new_recipient_count} new warning recipient${check.new_recipient_count === 1 ? '' : 's'} are available`);
    if (check.tomorrow_open_shift_count) parts.push(`${check.tomorrow_open_shift_count} shift${check.tomorrow_open_shift_count === 1 ? '' : 's'} tomorrow have ${check.tomorrow_open_slot_count} open slot${check.tomorrow_open_slot_count === 1 ? '' : 's'}`);
    const message = parts.join('. ');
    showAppNotification('Shiftino warning review', message);
    sendBrowserAlert('Shiftino warning review', message);
}

function setError(message) {
    formError.textContent = message;
    formError.hidden = !message;
}

async function request(url, options) {
    const response = await fetch(url, options);
    return {response, data: await response.json()};
}

async function checkConnection() {
    check.disabled = true;
    try {
        const {data} = await request('/api/sync/connection');
        connection.textContent = data.message;
    } catch {
        connection.textContent = 'Could not check Chrome. Try checking again.';
    } finally {
        check.disabled = false;
    }
}

function renderRun(run) {
    const running = run?.status === 'running';
    activeRunId = running ? run.id : null;
    submit.disabled = running;
    cancel.hidden = !running;
    cancel.disabled = Boolean(run?.cancel_requested);
    cancel.textContent = run?.cancel_requested ? 'Stopping...' : 'Stop update';
    submit.textContent = running ? 'Update running…' : 'Start update';
    runSummary.textContent = run
        ? `${run.error_code === 'CANCELED' ? 'Stopped' : (labels[run.status] || run.status)} · ${run.requested_from} to ${run.requested_to}${
            running && run.error_message ? ` · ${run.error_message}` : ''}`
        : 'No updates yet.';
    progress.hidden = !run;
    if (run) {
        const percent = Number(run.progress_percent || 0);
        progressStage.textContent = run.progress_message || run.error_message || 'Preparing update.';
        progressPercent.textContent = `${percent}%`;
        progressFill.style.width = `${percent}%`;
        progressDetail.textContent = run.status === 'running'
            ? `Stage ${run.progress_current || 0} of ${run.progress_total || 0} · started ${new Date(run.started_at).toLocaleTimeString()}`
            : (run.error_message || 'Update finished.');
    }
    steps.replaceChildren();
    if (!run) return;
    for (const step of run.steps) {
        const item = document.createElement('li');
        const top = document.createElement('div');
        top.className = 'step-top';
        const name = document.createElement('strong');
        name.textContent = names[step.source_key] || step.source_key;
        const state = document.createElement('span');
        state.className = 'step-status';
        state.dataset.status = step.status;
        state.textContent = labels[step.status] || step.status;
        top.append(name, state);
        item.append(top);
        const detail = step.error_message || (step.finished_at ? `${step.rows_written} rows written` : '');
        if (detail) {
            const message = document.createElement('p');
            message.className = 'step-detail';
            message.textContent = detail;
            item.append(message);
        }
        steps.append(item);
    }
    if (!running && run.error_message && (run.error_code || !run.steps.length)) {
        const notice = document.createElement('li');
        notice.textContent = run.error_message;
        steps.append(notice);
    }
}

async function poll(runId) {
    clearTimeout(statusTimer);
    const version = ++pollVersion;
    try {
        const {response, data} = await request('/api/sync/status' + (runId ? `?id=${runId}` : ''));
        if (version !== pollVersion) return;
        if (!response.ok) throw Error(data.error);
        renderRun(data.run);
        if (data.run?.status !== 'running') alertWarningCheck(data.run);
        const update = data.last_data_update;
        const lastUpdate = document.querySelector('#last-data-update');
        if (update && lastUpdate && lastUpdate.querySelector('time')?.dateTime !== update.datetime) {
            const time = document.createElement('time');
            time.dateTime = update.datetime;
            time.textContent = update.label;
            lastUpdate.replaceChildren(time);
        }
        if (data.run?.status === 'running') statusTimer = setTimeout(() => poll(data.run.id), 1800);
        else if (runId) checkConnection();
    } catch {
        if (version !== pollVersion) return;
        runSummary.textContent = 'Connection lost. Checking update status again…';
        statusTimer = setTimeout(() => poll(runId), 3500);
    }
}

form.addEventListener('submit', async event => {
    event.preventDefault();
    setError('');
    const fields = new FormData(form);
    const file = document.querySelector('#workbook').files[0];
    const params = new URLSearchParams({
        date_from: fields.get('date_from'), date_to: fields.get('date_to'),
        live: fields.has('live') ? '1' : '0', groups: fields.has('groups') ? '1' : '0',
        directory: fields.has('directory') ? '1' : '0'
    });
    if (params.get('date_from') > params.get('date_to')) {
        setError('The end date must be on or after the start date.');
        return;
    }
    if (!file && !fields.has('live') && !fields.has('groups') && !fields.has('directory')) {
        setError('Select a live source or choose an Excel file.');
        return;
    }
    if (file && (!file.name.toLowerCase().endsWith('.xlsx') || file.size > 32 * 1024 * 1024)) {
        setError('Choose an .xlsx workbook up to 32 MB.');
        return;
    }
    clearTimeout(statusTimer);
    pollVersion++;
    submit.disabled = true;
    submit.textContent = file ? 'Uploading workbook…' : 'Starting update…';
    try {
        const options = {method: 'POST'};
        if (file) {
            options.headers = {'Content-Type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'};
            options.body = file;
        }
        const {response, data} = await request('/api/import-shift-range?' + params, options);
        if (!response.ok && response.status !== 409) throw Error(data.error);
        await poll(data.run_id);
    } catch (error) {
        setError(error.message || 'Could not start the update.');
        await poll();
    }
});

cancel.addEventListener('click', async () => {
    if (!activeRunId) return;
    cancel.disabled = true;
    cancel.textContent = 'Stopping...';
    try {
        const {response, data} = await request('/api/sync/cancel?id=' + encodeURIComponent(activeRunId), {method: 'POST'});
        if (!response.ok) throw Error(data.error || 'Could not stop the update.');
        await poll(data.run_id);
    } catch (error) {
        cancel.disabled = false;
        setError(error.message || 'Could not stop the update.');
    }
});

openShiftino.addEventListener('click', async () => {
    openShiftino.disabled = true;
    try {
        const {data} = await request('/api/sync/open-shiftino', {method: 'POST'});
        connection.textContent = data.message;
    } catch {
        connection.textContent = 'Could not open Shiftino in Chrome.';
    } finally {
        openShiftino.disabled = false;
    }
});
check.addEventListener('click', checkConnection);
if (testNotification && notificationTestStatus) testNotification.addEventListener('click', async () => {
    testNotification.disabled = true;
    notificationTestStatus.textContent = 'Sending test notification?';
    showAppNotification('Shiftino test notification', 'Browser notifications and sound are working.');
    const shown = await sendBrowserAlert('Shiftino test notification', 'Browser notifications and sound are working.');
    notificationTestStatus.textContent = shown
        ? 'Sent. Check the browser notification and sound.'
        : 'Sound played. Allow browser notifications if you want the popup too.';
    testNotification.disabled = false;
});
checkConnection();
poll();
"""
