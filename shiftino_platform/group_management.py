from __future__ import annotations

import csv
import io
import threading
import uuid
from pathlib import Path

from openpyxl import load_workbook

from .keys import mobile_for_sms
from .panel_ui import layout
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
MAX_UPLOAD = 32 * 1024 * 1024
_PENDING: dict[str, dict] = {}
_LOCK = threading.Lock()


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
    return {"token": token, "group": group, "rows": len(numbers) + len(errors), "valid": len(numbers), "errors": errors}


def execute(token: str, client: CdpClient | None = None) -> dict:
    with _LOCK:
        payload = _PENDING.get(token)
    if not payload:
        raise ValueError("This upload preview has expired. Upload the workbook again.")
    client = client or CdpClient()
    result = client.apply_group_management(GROUPS, payload["group"], payload["numbers"])
    with _LOCK:
        _PENDING.pop(token, None)
    return result


def page() -> str:
    options = "".join(f'<option value="{gid}">{name}</option>' for name, gid in GROUPS.items())
    content = f'''<section class="panel surface group-manager">
<div class="group-manager-head"><div><span class="eyebrow">GROUP MANAGEMENT</span><h2>Update user groups</h2><p>Upload phone numbers, review the preview, then run the final replacement.</p></div></div>
<div class="group-flow"><span>1. Select group</span><span>2. Upload Excel</span><span>3. Review</span><span>4. Finalize</span></div>
<form id="group-form"><label>Target group<select id="group-select" required>{options}</select></label><div class="group-upload"><label id="group-dropzone" class="group-dropzone" for="group-file"><span class="group-drop-icon" aria-hidden="true">⇧</span><strong>Drop Excel or CSV here</strong><small>or click to choose a file · up to 32 MB</small><span id="group-file-name">No file selected</span><input id="group-file" type="file" accept=".xlsx,.xlsm,.csv" required></label></div><button class="primary" type="submit">Preview upload</button></form>
<div id="group-preview" class="group-preview" hidden></div>
 </section>'''
    return layout("/group-management", "Group management", "Replace managed Shiftino groups from an Excel phone list.", content, style=STYLE, script=SCRIPT)


STYLE = '''.group-manager{max-width:980px}.group-manager-head h2{margin:5px 0;font-size:22px}.group-manager-head p{margin:0;color:var(--muted);font-size:13px}.group-flow{display:flex;gap:8px;flex-wrap:wrap;margin:18px 0;padding:10px;border:1px solid var(--line);border-radius:8px;color:var(--muted);font-size:12px}.group-flow span{padding:5px 9px;border-radius:6px;background:var(--table-stripe)}#group-form{display:grid;grid-template-columns:1fr 1.4fr auto;align-items:end;gap:12px}.group-manager label{display:grid;gap:6px;font-size:12px;font-weight:650}.group-manager select{height:40px;padding:7px 9px;border:1px solid var(--field-border);border-radius:8px;background:var(--field);color:var(--ink)}.group-dropzone{min-height:84px;display:grid;place-items:center;gap:3px;padding:10px;border:1px dashed var(--accent-border);border-radius:9px;background:var(--field);color:var(--ink);cursor:pointer;text-align:center}.group-dropzone:hover,.group-dropzone.is-dragging{border-color:var(--accent);background:var(--accent-tint)}.group-dropzone input{position:absolute;width:1px;height:1px;opacity:0}.group-dropzone strong{font-size:12px}.group-dropzone small,.group-file-name{color:var(--muted);font-size:10px}.group-file-name{max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.group-drop-icon{font-size:18px;color:var(--accent-text)}.group-preview{margin-top:18px;padding:14px;border:1px solid var(--accent-border);border-radius:10px;background:var(--accent-tint)}.group-preview h3{margin:0 0 8px;font-size:15px}.group-preview p{margin:5px 0;color:var(--muted);font-size:12px}.group-preview .danger{color:var(--bad)}.group-preview button{margin-top:12px}@media(max-width:700px){#group-form{grid-template-columns:1fr}.group-flow{flex-direction:column}}'''



SCRIPT = '''const form=document.querySelector('#group-form');const fileInput=document.querySelector('#group-file');const dropzone=document.querySelector('#group-dropzone');const fileName=document.querySelector('#group-file-name');const groupSelect=document.querySelector('#group-select');const preview=document.querySelector('#group-preview');let token='';
function showFile(file){if(!file)return;const allowed=/[.](xlsx|xlsm|csv)$/i.test(file.name);if(!allowed){fileName.textContent='Choose an .xlsx, .xlsm or .csv file';fileInput.value='';return}const transfer=new DataTransfer();transfer.items.add(file);fileInput.files=transfer.files;fileName.textContent=file.name;}
fileInput.addEventListener('change',()=>showFile(fileInput.files[0]));['dragenter','dragover'].forEach(type=>dropzone.addEventListener(type,event=>{event.preventDefault();dropzone.classList.add('is-dragging')}));['dragleave','drop'].forEach(type=>dropzone.addEventListener(type,event=>{event.preventDefault();dropzone.classList.remove('is-dragging')}));dropzone.addEventListener('drop',event=>showFile(event.dataTransfer.files[0]));
form.addEventListener('submit',async event=>{event.preventDefault();const file=fileInput.files[0];if(!file)return;preview.hidden=false;preview.textContent='Reading workbook…';try{const response=await fetch('/api/group-management/preview?group='+encodeURIComponent(groupSelect.value)+'&filename='+encodeURIComponent(file.name),{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file});const data=await response.json();if(!response.ok)throw Error(data.error);token=data.token;preview.innerHTML=`<h3>Preview · ${data.group}</h3><p>${data.valid} valid phone numbers will be processed. ${data.errors.length} rows will be skipped.</p><p class="danger">Finalizing first clears the current members of this group, then assigns the uploaded users.</p>${data.errors.length?'<p>Skipped rows: '+data.errors.map(row=>`row ${row.row} (${row.reason})`).join(', ')+'</p>':''}<button class="primary" id="finalize-groups" type="button">Final update</button>`;document.querySelector('#finalize-groups').addEventListener('click',runFinal)}catch(error){preview.innerHTML='<p class="danger">'+error.message+'</p>'}});
async function runFinal(){const button=document.querySelector('#finalize-groups');button.disabled=true;button.textContent='Updating Shiftino…';try{const response=await fetch('/api/group-management/final',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token})});const data=await response.json();if(!response.ok)throw Error(data.error);preview.innerHTML=`<h3>Update complete</h3><p>${data.cleared} old members cleared. ${data.assigned} users assigned to ${data.group}.</p><p>${data.fallback_added} active users without a managed group were added to NewJoiner.</p><p>${data.import_missing?.length?'Phone numbers not found in Shiftino: '+data.import_missing.length:'All uploaded phone numbers were found.'}</p>${data.import_missing?.length?'<p>'+data.import_missing.join(', ')+'</p>':''}<p>${data.missing.length?'Users still without a managed group: '+data.missing.length:'All active users have a managed group.'}</p>${data.missing.length?'<p>'+data.missing.map(row=>row.mobile||row.employee_code||row.name).join(', ')+'</p>':''}`}catch(error){button.disabled=false;button.textContent='Final update';preview.innerHTML+='<p class="danger">'+error.message+'</p>'}}
'''
