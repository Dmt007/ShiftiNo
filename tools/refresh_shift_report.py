"""Refresh the 1-7 Azar shift report from the already logged-in Chrome tab.

Run: python refresh_shift_report.py
Outputs: outputs/latest-shift-report.md and outputs/latest-shift-report.json
"""
import datetime as dt
import json
import pathlib
import urllib.request
import websocket

ROOT = pathlib.Path(r"C:/ShiftiNo")
OUT = ROOT / "outputs"
CDP = "http://127.0.0.1:55946/json/list"
TASKS = [("Dispatch", "yzM5wLGJA36"), ("Fulfillment Center (FC)", "KXeLgdlgoY9"), ("HUB", "AmaZJMaJ9dE"), ("RTS", "lQMBJ4jgP85")]

def cdp_eval(expr):
    with urllib.request.urlopen(CDP, timeout=5) as f:
        tab = next(t for t in json.load(f) if "shiftino.snappshop.ir" in t.get("url", ""))
    ws = websocket.create_connection(tab["webSocketDebuggerUrl"], timeout=120, suppress_origin=True)
    try:
        ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {"expression": expr, "returnByValue": True, "awaitPromise": True}}))
        while True:
            msg = json.loads(ws.recv())
            if msg.get("id") != 1:
                continue
            if "exceptionDetails" in msg.get("result", {}):
                raise RuntimeError(msg["result"]["exceptionDetails"])
            return json.loads(msg["result"]["result"]["value"])
    finally:
        ws.close()

JS = r'''(async()=>{const tasks=TASKS;const rows=[];const sleep=ms=>new Promise(r=>setTimeout(r,ms));for(let d=22;d<=28;d++)for(const [task,id] of tasks){let page=1,last=1;do{await sleep(1200);const u=new URL('/admin/shifts',location.origin);u.searchParams.set('date_from','2026-11-'+d);u.searchParams.set('date_to','2026-11-'+d);u.searchParams.set('task_id',id);u.searchParams.set('status','');u.searchParams.set('page',page);let r=await fetch(u,{credentials:'same-origin'});if(r.status===429){await sleep(5000);r=await fetch(u,{credentials:'same-origin'})}if(!r.ok)throw Error('HTTP '+r.status);const doc=new DOMParser().parseFromString(await r.text(),'text/html');const p=JSON.parse(doc.querySelector('#app').getAttribute('data-page')).props;last=p.shifts.last_page;rows.push(...p.shifts.data.map(s=>({id:s.id,task:s.task_name,title:s.title,start:s.start_date,end:s.end_date,capacity:s.total_capacity,booked:s.booked_count,active:s.is_active,canceled:s.canceled_at})));page++}while(page<=last)}return JSON.stringify(rows)})()'''.replace("TASKS", json.dumps(TASKS, ensure_ascii=False))

rows = cdp_eval(JS)
(OUT / "live-panel-rows-current.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
agg = {}
for r in rows:
    if r.get("canceled"):
        continue
    location = "Ø²Ø±Ù†Ø¯" if "Ø²Ø±Ù†Ø¯" in r["title"] else "Ù…Ù‡Ø±Ø¢Ø¨Ø§Ø¯"
    if r["task"] != "Dispatch":
        location = "Ù…Ù‡Ø±Ø¢Ø¨Ø§Ø¯"
    shift = ("ØµØ¨Ø­" if r["start"][11:16] in ("07:00", "08:00", "09:00") else "Ø´Ø¨")
    key = (r["start"][:10], r["task"], location, shift)
    agg.setdefault(key, [0, 0, 0])
    agg[key][0] += r["capacity"]
    agg[key][1] += r["booked"]
    if r["active"]:
        agg[key][2] += r["capacity"] - r["booked"]

def plan_capacity(date, task, location, shift):
    day = int(date[-2:]) - 21
    if task == "Fulfillment Center (FC)": return (91 if day == 5 and shift == "ØµØ¨Ø­" else 88) if shift == "ØµØ¨Ø­" else 82
    if task == "Dispatch":
        if location == "Ø²Ø±Ù†Ø¯": return 35
        return 23 if shift == "ØµØ¨Ø­" else 26
    if task == "HUB": return 9
    return None

lines = ["# Ú¯Ø²Ø§Ø±Ø´ Ø¨Ù‡â€ŒØ±ÙˆØ²Ø´Ø¯Ù‡ Ø´ÛŒÙØªâ€ŒÙ‡Ø§", "", f"Ø²Ù…Ø§Ù† Ø®ÙˆØ§Ù†Ø¯Ù†: {dt.datetime.now(dt.timezone(dt.timedelta(hours=3, minutes=30))).isoformat()}", "", "ÙØ±Ù…Øª: Plan / Actual / Available ÙØ¹Ø§Ù„ / Ø¯Ø±ØµØ¯ ØªØ­Ù‚Ù‚", "", "| ØªØ§Ø±ÛŒØ® | ÙˆØ¸ÛŒÙÙ‡ | Ù„ÙˆÚ©ÛŒØ´Ù† | Ø´ÛŒÙØª | Plan / Actual / Available | Ø¯Ø±ØµØ¯ |", "|---|---|---|---|---:|---:|"]
for key, (capacity, booked, available) in sorted(agg.items()):
    date, task, location, shift = key
    plan = plan_capacity(date, task, location, shift)
    if plan is None: continue
    pct = f"{booked / plan:.0%}" if plan else "n/a"
    lines.append(f"| {date} | {task} | {location} | {shift} | {plan}/{booked}/{available} | {pct} |")

report = {"read_at": lines[2].split(": ", 1)[1], "records_read": len(rows), "rows": [{"date": k[0], "task": k[1], "location": k[2], "shift": k[3], "plan_capacity": plan_capacity(*k), "booked": v[1], "active_available": v[2]} for k, v in sorted(agg.items()) if plan_capacity(*k) is not None]}
(OUT / "latest-shift-report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
(OUT / "latest-shift-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"Read {len(rows)} records; wrote latest-shift-report.md and latest-shift-report.json")

