from __future__ import annotations

import csv
import io
import json
import os
import threading
import uuid
from pathlib import Path

from openpyxl import load_workbook

from .keys import mobile_for_sms
from .panel_ui import layout
from .runtime import runtime_directory
from .sources import CdpClient, SourceError


GROUPS = {
    "NewJoiner": "klvwRZMwA5Y",
    "FCNewJoiner": "6bKwKLegkql",
    "FCLowPerformer": "7ABxN5Dgk8m",
    "FCHighPerformer": "pd1gqDQwALY",
    "DispatchNewJoiner": "WqQJpvpgm26",
    "DispatchLowPerformer": "vyYgWVnwAqO",
    "DispatchHighPerformer": "QeMJjdLgljP",
}
GROUP_LINKS = {name: f"https://shiftino.snappshop.ir/admin/user-groups/{gid}" for name, gid in GROUPS.items()}
GROUP_NAMES_BY_ID = {group_id: name for name, group_id in GROUPS.items()}
MAX_UPLOAD = 32 * 1024 * 1024
_PENDING: dict[str, dict] = {}
_LOCK = threading.Lock()
_PENDING_PATH = runtime_directory() / "group_management_pending.json"


def _load_pending() -> None:
    try:
        value = json.loads(_PENDING_PATH.read_text(encoding="utf-8"))
        if isinstance(value, dict):
            _PENDING.update({str(key): item for key, item in value.items() if isinstance(item, dict)})
    except (OSError, ValueError, TypeError):
        return


def _save_pending() -> None:
    try:
        _PENDING_PATH.parent.mkdir(parents=True, exist_ok=True)
        temporary = _PENDING_PATH.with_suffix(".tmp")
        temporary.write_text(json.dumps(_PENDING, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, _PENDING_PATH)
    except OSError:
        return


_load_pending()


def _read_numbers(raw: bytes, filename: str) -> tuple[list[str], list[dict]]:
    rows: list[list[object]] = []
    if filename.casefold().endswith(".csv"):
        text = raw.decode("utf-8-sig", errors="replace")
        rows = list(csv.reader(io.StringIO(text)))
    else:
        book = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        try:
            sheet = book.active
            rows = [list(row) for row in sheet.iter_rows(values_only=True)]
        finally:
            book.close()
    if not rows:
        raise ValueError("The workbook is empty.")
    header = [str(value or "").strip().casefold() for value in rows[0]]
    phone_index = next((index for index, value in enumerate(header) if any(word in value for word in ("mobile", "phone", "موبایل", "تلفن", "شماره"))), None)
    start = 1 if phone_index is not None else 0
    phone_index = phone_index if phone_index is not None else 0
    seen: set[str] = set()
    valid: list[str] = []
    errors: list[dict] = []
    for row_number, row in enumerate(rows[start:], start + 1):
        value = row[phone_index] if phone_index < len(row) else ""
        mobile = mobile_for_sms(str(value or ""))
        if not mobile:
            errors.append({"row": row_number, "value": str(value or ""), "reason": "invalid phone"})
        elif mobile in seen:
            errors.append({"row": row_number, "value": mobile, "reason": "duplicate"})
        else:
            seen.add(mobile)
            valid.append(mobile)
    if not valid:
        raise ValueError("No valid phone numbers were found. Use a mobile or phone column.")
    return valid, errors


def preview_upload(raw: bytes, filename: str, group: str) -> dict:
    group = GROUP_NAMES_BY_ID.get(group, group)
    if group not in GROUPS:
        raise ValueError("Choose one of the managed groups.")
    if not raw or len(raw) > MAX_UPLOAD:
        raise ValueError("Choose a nonempty workbook up to 32 MB.")
    if not filename.casefold().endswith((".xlsx", ".xlsm", ".csv")):
        raise ValueError("Choose an .xlsx, .xlsm or .csv file.")
    numbers, errors = _read_numbers(raw, filename)
    token = uuid.uuid4().hex
    result = {"token": token, "group": group, "group_id": GROUPS[group], "numbers": numbers, "errors": errors}
    with _LOCK:
        _PENDING[token] = result
        _save_pending()
    return {"token": token, "group": group, "rows": len(numbers) + len(errors), "valid": len(numbers), "errors": errors}


def execute(token: str, client: CdpClient | None = None) -> dict:
    return execute_batch([token], client)


def execute_batch(tokens: list[str], client: CdpClient | None = None) -> dict:
    """Apply every uploaded group in one atomic replacement request."""
    with _LOCK:
        payloads = [_PENDING.get(token) for token in tokens]
    if not tokens or any(payload is None for payload in payloads):
        raise ValueError("One or more upload previews have expired. Upload the workbook again.")
    groups = [payload["group"] for payload in payloads]
    if len(set(groups)) != len(groups):
        raise ValueError("Each managed group can be added only once to a batch.")
    missing_groups = [name for name in GROUPS if name not in groups]
    if missing_groups:
        raise ValueError("Add every managed group before finalizing: " + ", ".join(missing_groups))
    owners: dict[str, str] = {}
    for payload in payloads:
        for mobile in payload["numbers"]:
            previous = owners.get(mobile)
            if previous and previous != payload["group"]:
                raise ValueError(f"The phone number {mobile} appears in both {previous} and {payload['group']}.")
            owners[mobile] = payload["group"]
    client = client or CdpClient()
    result = client.apply_group_management_batch(
        GROUPS, [{"group": payload["group"], "numbers": payload["numbers"]} for payload in payloads]
    )
    with _LOCK:
        for token in tokens:
            _PENDING.pop(token, None)
        _save_pending()
    return result | {"groups": groups}


def page(history: list[dict] | None = None) -> str:
    options = "".join(f'<option value="{name}">{name}</option>' for name in GROUPS)
    content = f'''<section class="panel surface group-manager">
<div class="group-manager-head"><div><span class="eyebrow">GROUP MANAGEMENT</span><h2>Update user groups</h2><p>Add one workbook per group, review the full batch, then apply all groups together.</p></div></div>
<div class="group-flow"><span>1. Select group</span><span>2. Upload Excel</span><span>3. Add to batch</span><span>4. Apply all groups</span></div>
<form id="group-form"><label>Target group<select id="group-select" required>{options}</select></label><div class="group-upload"><label id="group-dropzone" class="group-dropzone" for="group-file"><span class="group-drop-icon" aria-hidden="true">⇧</span><strong>Drop Excel or CSV here</strong><small>or click to choose a file · up to 32 MB</small><span id="group-file-name">No file selected</span><input id="group-file" type="file" accept=".xlsx,.xlsm,.csv" required></label></div><button class="primary" type="submit">Preview upload</button></form>
<div id="group-preview" class="group-preview" hidden></div>
<section class="group-history"><h3>Recent group updates</h3>{_history_markup(history or [])}</section>
 </section>'''
    return layout("/group-management", "Group management", "Replace managed Shiftino groups from an Excel phone list.", content, style=STYLE, script=SCRIPT)


def _history_markup(rows: list[dict]) -> str:
    if not rows:
        return '<p class="group-history-empty">No group updates have been recorded.</p>'
    items = []
    for row in rows:
        try:
            details = json.loads(row.get("details_json") or "{}")
        except (TypeError, ValueError):
            details = {}
        action = row.get("action", "").removeprefix("group_management_").replace("_", " ").title()
        summary = " · ".join(f"{key}: {value}" for key, value in details.items() if value not in (None, "", [], {}))
        items.append(f'<li><strong>{action}</strong> <span>{row.get("created_at", "")}</span><p>{summary or "No details"}</p></li>')
    return '<ul class="group-history-list">' + "".join(items) + '</ul>'


STYLE = '''.group-manager{max-width:980px}.group-manager-head h2{margin:5px 0;font-size:22px}.group-manager-head p{margin:0;color:var(--muted);font-size:13px}.group-flow{display:flex;gap:8px;flex-wrap:wrap;margin:18px 0;padding:10px;border:1px solid var(--line);border-radius:8px;color:var(--muted);font-size:12px}.group-flow span{padding:5px 9px;border-radius:6px;background:var(--table-stripe)}#group-form{display:grid;grid-template-columns:1fr 1.4fr auto;align-items:end;gap:12px}.group-manager label{display:grid;gap:6px;font-size:12px;font-weight:650}.group-manager select{height:40px;padding:7px 9px;border:1px solid var(--field-border);border-radius:8px;background:var(--field);color:var(--ink)}.group-dropzone{min-height:84px;display:grid;place-items:center;gap:3px;padding:10px;border:1px dashed var(--accent-border);border-radius:9px;background:var(--field);color:var(--ink);cursor:pointer;text-align:center}.group-dropzone:hover,.group-dropzone.is-dragging{border-color:var(--accent);background:var(--accent-tint)}.group-dropzone input{position:absolute;width:1px;height:1px;opacity:0}.group-dropzone strong{font-size:12px}.group-dropzone small,.group-file-name{color:var(--muted);font-size:10px}.group-file-name{max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.group-drop-icon{font-size:18px;color:var(--accent-text)}.group-preview{margin-top:18px;padding:14px;border:1px solid var(--accent-border);border-radius:10px;background:var(--accent-tint)}.group-preview h3{margin:0 0 8px;font-size:15px}.group-preview p{margin:5px 0;color:var(--muted);font-size:12px}.group-preview .danger{color:var(--bad)}.group-preview button{margin-top:12px;margin-inline-end:8px}.group-preview .secondary{background:transparent;color:var(--accent-text);border:1px solid var(--accent-border)}.group-progress{margin:12px 0}.group-progress-track{height:8px;overflow:hidden;border-radius:99px;background:var(--line)}.group-progress-fill{height:100%;width:0;border-radius:inherit;background:var(--accent);transition:width .35s ease}.group-progress-label{display:flex;justify-content:space-between;margin-top:6px;color:var(--muted);font-size:11px}@media(max-width:700px){#group-form{grid-template-columns:1fr}.group-flow{flex-direction:column}}'''



SCRIPT = '''const form=document.querySelector('#group-form');const fileInput=document.querySelector('#group-file');const dropzone=document.querySelector('#group-dropzone');const fileName=document.querySelector('#group-file-name');const groupSelect=document.querySelector('#group-select');const preview=document.querySelector('#group-preview');let queue=[];try{queue=JSON.parse(localStorage.getItem('shiftino-group-batch')||'[]');if(!Array.isArray(queue))queue=[]}catch(error){queue=[]}
function showFile(file){if(!file)return;const allowed=/[.](xlsx|xlsm|csv)$/i.test(file.name);if(!allowed){fileName.textContent='Choose an .xlsx, .xlsm or .csv file';fileInput.value='';return}const transfer=new DataTransfer();transfer.items.add(file);fileInput.files=transfer.files;fileName.textContent=file.name;}
function clearBatch(){queue=[];localStorage.removeItem('shiftino-group-batch');renderQueue();}function renderQueue(){const ready=queue.length===groupSelect.options.length;preview.hidden=false;preview.innerHTML='<h3>Batch update - '+queue.length+'/'+groupSelect.options.length+' groups</h3>'+queue.map(item=>'<p>- '+item.group+' - '+item.valid+' valid phone numbers</p>').join('')+(ready?'<p class=\"danger\">All groups are ready. Use Apply all groups to run or Clear batch to start over.</p><button class=\"primary\" id=\"finalize-groups\" type=\"button\">Apply all groups</button>':'<p>Add the remaining groups, then apply once.</p>')+'<button class=\"secondary\" id=\"clear-group-batch\" type=\"button\">Clear batch</button>';groupSelect.disabled=ready;fileInput.disabled=ready;document.querySelector('#group-form button[type=submit]').disabled=ready;[...groupSelect.options].forEach(option=>{option.disabled=queue.some(item=>item.group===option.value)});const next=[...groupSelect.options].find(option=>!option.disabled);if(next&&!ready)groupSelect.value=next.value;}
preview.addEventListener('click',event=>{const target=event.target.closest('button');if(!target)return;if(target.id==='clear-group-batch')clearBatch();if(target.id==='finalize-groups')runFinal();if(target.id==='retry-group-update'&&!target.disabled)runFinal()});
fileInput.addEventListener('change',()=>showFile(fileInput.files[0]));['dragenter','dragover'].forEach(type=>dropzone.addEventListener(type,event=>{event.preventDefault();dropzone.classList.add('is-dragging')}));['dragleave','drop'].forEach(type=>dropzone.addEventListener(type,event=>{event.preventDefault();dropzone.classList.remove('is-dragging')}));dropzone.addEventListener('drop',event=>showFile(event.dataTransfer.files[0]));
form.addEventListener('submit',async event=>{event.preventDefault();const file=fileInput.files[0];if(!file)return;if(queue.some(item=>item.group===groupSelect.value)){renderQueue();preview.innerHTML+='<p class="danger">This group is already in the batch.</p>';return}preview.hidden=false;preview.textContent='Reading workbook...';try{const response=await fetch('/api/group-management/preview?group='+encodeURIComponent(groupSelect.value)+'&filename='+encodeURIComponent(file.name),{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file});const data=await response.json();if(!response.ok)throw Error(data.error);queue.push({token:data.token,group:data.group,valid:data.valid});localStorage.setItem('shiftino-group-batch',JSON.stringify(queue));fileInput.value='';fileName.textContent='No file selected';renderQueue()}catch(error){preview.innerHTML='<p class="danger">'+error.message+'</p>'}});
async function runFinal(){const button=document.querySelector('#finalize-groups');if(button){button.disabled=true;button.textContent='Updating all groups...'}const stages=['Preparing batch','Clearing current group memberships','Loading active users','Assigning uploaded users','Checking managed-group coverage','Adding users without a managed group'];let stage=0;preview.innerHTML='<h3>Updating all groups</h3><div class="group-progress"><div class="group-progress-track"><div id="group-progress-fill" class="group-progress-fill"></div></div><div class="group-progress-label"><span id="group-progress-stage">'+stages[0]+'</span><span id="group-progress-percent">0%</span></div></div><p>Please keep this page open while Shiftino is updated.</p>';const fill=document.querySelector('#group-progress-fill');const label=document.querySelector('#group-progress-stage');const percent=document.querySelector('#group-progress-percent');const timer=setInterval(()=>{if(stage<stages.length-1)stage++;const value=Math.min(88,Math.round((stage+1)*88/stages.length));fill.style.width=value+'%';label.textContent=stages[stage];percent.textContent=value+'%';},3500);try{const response=await fetch('/api/group-management/final',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({tokens:queue.map(item=>item.token)})});const data=await response.json();if(!response.ok){const error=new Error(data.error||'Group update failed');error.retryAfter=data.retry_after;error.status=response.status;throw error}clearInterval(timer);fill.style.width='100%';label.textContent='Completed';percent.textContent='100%';preview.innerHTML+='<h3>Update complete</h3><p>'+data.cleared+' old memberships cleared. '+data.assigned+' users assigned across '+data.groups.length+' groups.</p><p>'+data.fallback_added+' active users without a managed group were added to NewJoiner.</p><p>'+(data.import_missing?.length?'Phone numbers not found in Shiftino: '+data.import_missing.length:'All uploaded phone numbers were found.')+'</p><p>'+(data.missing.length?'Users still without a managed group: '+data.missing.length:'All active users have a managed group.')+'</p>';queue=[];localStorage.removeItem('shiftino-group-batch');[...groupSelect.options].forEach(option=>option.disabled=false)}catch(error){clearInterval(timer);if(error.status===429||/429|rate limit/i.test(error.message)){const seconds=Math.max(15,Number(error.retryAfter)||60);label.textContent='Rate limited';percent.textContent='Waiting';fill.style.width='88%';preview.innerHTML+='<p class="danger">Shiftino is temporarily rate limiting requests. The batch is saved and will remain ready.</p><button class="primary" id="retry-group-update" type="button" disabled>Retry in '+seconds+'s</button>';const retry=document.querySelector('#retry-group-update');const until=Date.now()+seconds*1000;const countdown=setInterval(()=>{const left=Math.max(0,until-Date.now());retry.textContent=left?'Retry in '+Math.ceil(left/1000)+'s':'Retry update';retry.disabled=Boolean(left);if(!left)clearInterval(countdown)},500)}else{if(button){button.disabled=false;button.textContent='Apply all groups'}label.textContent='Stopped';if(/expired|preview/i.test(error.message)){queue=[];localStorage.removeItem('shiftino-group-batch');renderQueue();preview.innerHTML+='<p class="danger">This saved batch expired after the panel restarted. Upload the seven workbooks again to create a fresh batch.</p>'}else preview.innerHTML+='<p class="danger">'+error.message+'</p>'}}}
'''
