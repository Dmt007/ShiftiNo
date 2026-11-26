"""Crawl Shiftino pages for a date range and create a traceable Excel report.

Example:
    python tools/crawl_shiftino.py --date-from 1405/09/01 --date-to 1405/09/07
    python tools/crawl_shiftino.py --date-from 2026-11-22 --date-to 2026-11-28 --plan-file plans.json
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import shutil
import subprocess
import sys
import urllib.request

import websocket


ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs"
CDP_URL = "http://127.0.0.1:55946/json/list"
TASKS = [
    ("Dispatch", "yzM5wLGJA36"),
    ("Fulfillment Center (FC)", "KXeLgdlgoY9"),
    ("HUB", "AmaZJMaJ9dE"),
    ("RTS", "lQMBJ4jgP85"),
]


def jalali_to_gregorian(jy: int, jm: int, jd: int) -> dt.date:
    """Convert a Jalali date without an external dependency."""
    jy -= 979
    if jm <= 6:
        days = 365 * jy + jy // 33 * 8 + (jy % 33 + 3) // 4 + (jm - 1) * 31 + jd - 1
    else:
        days = 365 * jy + jy // 33 * 8 + (jy % 33 + 3) // 4 + 186 + (jm - 7) * 30 + jd - 1
    days += 79
    gy = 1600 + 400 * (days // 146097)
    days %= 146097
    leap = True
    if days >= 36525:
        days -= 1
        gy += 100 * (days // 36524)
        days %= 36524
        if days >= 365:
            days += 1
        else:
            leap = False
    gy += 4 * (days // 1461)
    days %= 1461
    if days >= 366:
        leap = False
        days -= 1
        gy += days // 365
        days %= 365
    gd = days + 1
    month_days = [31, 29 if leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    gm = 1
    while gd > month_days[gm - 1]:
        gd -= month_days[gm - 1]
        gm += 1
    return dt.date(gy, gm, gd)


def parse_date(value: str) -> dt.date:
    value = value.strip().replace("/", "-")
    parts = [int(x) for x in value.split("-")]
    if len(parts) != 3:
        raise ValueError(f"Invalid date: {value}")
    if 1300 <= parts[0] < 1500:
        return jalali_to_gregorian(*parts)
    return dt.date(*parts)


def cdp_eval(expression: str):
    with urllib.request.urlopen(CDP_URL, timeout=5) as response:
        tabs = json.load(response)
    tab = next((t for t in tabs if "shiftino.snappshop.ir" in t.get("url", "")), None)
    if not tab:
        raise RuntimeError("No logged-in Shiftino tab was found on CDP port 55946")
    ws = websocket.create_connection(tab["webSocketDebuggerUrl"], timeout=180, suppress_origin=True)
    try:
        ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {
            "expression": expression, "returnByValue": True, "awaitPromise": True,
        }}))
        while True:
            message = json.loads(ws.recv())
            if message.get("id") != 1:
                continue
            result = message.get("result", {})
            if "exceptionDetails" in result:
                raise RuntimeError(result["exceptionDetails"])
            return json.loads(result["result"]["value"])
    finally:
        ws.close()


def crawl(date_from: dt.date, date_to: dt.date):
    dates = [(date_from + dt.timedelta(days=i)).isoformat() for i in range((date_to - date_from).days + 1)]
    js = r'''(async()=>{
      const dates=DATES, tasks=TASKS, rows=[];
      const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
      for(const date of dates) for(const [task,id] of tasks){
        let page=1,last=1;
        do{
          await sleep(900);
          const u=new URL('/admin/shifts',location.origin);
          u.searchParams.set('date_from',date); u.searchParams.set('date_to',date);
          u.searchParams.set('task_id',id); u.searchParams.set('status',''); u.searchParams.set('page',page);
          let response=await fetch(u,{credentials:'same-origin'});
          if(response.status===429){ await sleep(5000); response=await fetch(u,{credentials:'same-origin'}); }
          if(!response.ok) throw Error('HTTP '+response.status+' for '+date+' page '+page);
          const doc=new DOMParser().parseFromString(await response.text(),'text/html');
          const pageData=JSON.parse(doc.querySelector('#app').getAttribute('data-page')).props;
          last=pageData.shifts.last_page;
          rows.push(...pageData.shifts.data.map(s=>({id:s.id,task:s.task_name,title:s.title,start:s.start_date,end:s.end_date,capacity:s.total_capacity,booked:s.booked_count,active:s.is_active,canceled:s.canceled_at})));
          page++;
        }while(page<=last);
      }
      return JSON.stringify(rows);
    })()'''.replace("DATES", json.dumps(dates)).replace("TASKS", json.dumps(TASKS))
    return cdp_eval(js)


def default_plan(date: str, department: str, location: str, shift: str):
    if department == "FC":
        if shift == "AM":
            return 91 if date == "2026-11-26" else 88
        return 82
    if department == "Dispatch":
        if location == "Zarand":
            return 35
        return 23 if shift == "AM" else 26
    if department == "HUB":
        return 9
    return None


def load_plans(path: pathlib.Path | None):
    if not path:
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    return {(x["date"], x["department"], x["location"], x["shift"]): x["plan"] for x in value}


def normalize(rows, plan_file: pathlib.Path | None):
    plans = load_plans(plan_file)
    aggregate = {}
    for row in rows:
        if row.get("canceled"):
            continue
        title = row["title"]
        location = "Zarand" if "زرند" in title else ("Mehrabad" if "مهرآباد" in title else "Mehrabad")
        department = {"Fulfillment Center (FC)": "FC", "Dispatch": "Dispatch", "HUB": "HUB", "RTS": "RTS"}.get(row["task"], row["task"])
        shift = "AM" if ("صبح" in title or row["start"][11:13] in {"07", "08", "09"}) else "PM"
        key = (row["start"][:10], department, location, shift)
        item = aggregate.setdefault(key, {"reserved": 0, "active_available": 0, "raw_shift_count": 0})
        capacity = int(row.get("capacity") or 0)
        booked = int(row.get("booked") or 0)
        item["reserved"] += booked
        item["raw_shift_count"] += 1
        if row.get("active"):
            item["active_available"] += capacity - booked

    summary = []
    for key, item in sorted(aggregate.items()):
        plan = plans.get(key, default_plan(*key))
        if plan is None:
            continue
        summary.append({"date": key[0], "department": key[1], "location_code": key[2], "shift_code": key[3], "plan": plan, **item, "fulfillment": round(item["reserved"] / plan, 6) if plan else None})
    return summary


def main():
    parser = argparse.ArgumentParser(description="Crawl Shiftino and create an Excel report")
    parser.add_argument("--date-from", required=True, help="ISO or Jalali date, for example 2026-11-22 or 1405/09/01")
    parser.add_argument("--date-to", required=True, help="ISO or Jalali date")
    parser.add_argument("--plan-file", type=pathlib.Path, help="JSON list of date/department/location/shift/plan entries")
    parser.add_argument("--output", type=pathlib.Path, help="Output xlsx path")
    parser.add_argument("--plain-report", action="store_true", help="Create the plain three-sheet report without the dashboard")
    args = parser.parse_args()
    date_from, date_to = parse_date(args.date_from), parse_date(args.date_to)
    if date_to < date_from:
        parser.error("date-to must be on or after date-from")
    crawled_rows = crawl(date_from, date_to)
    rows = list({row["id"]: row for row in crawled_rows}.values())
    if len(rows) != len(crawled_rows):
        print(f"Removed {len(crawled_rows) - len(rows)} duplicate shift records by ID", file=sys.stderr)
    OUT.mkdir(exist_ok=True)
    raw_path = OUT / f"shiftino-raw-{date_from.isoformat()}-to-{date_to.isoformat()}.json"
    raw_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = normalize(rows, args.plan_file)
    normalized = {"records_read": len(rows), "raw": rows, "summary": summary, "date_from": date_from.isoformat(), "date_to": date_to.isoformat()}
    normalized_path = OUT / f"shiftino-normalized-{date_from.isoformat()}-to-{date_to.isoformat()}.json"
    normalized_path.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
    output = args.output or (OUT / f"shiftino-report-{date_from.isoformat()}-to-{date_to.isoformat()}.xlsx")
    node = shutil.which("node") or str(pathlib.Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node.exe")
    builder = ROOT / "tools" / ("build_shiftino_report.mjs" if args.plain_report else "build_shiftino_dashboard.mjs")
    subprocess.run([node, str(builder), str(normalized_path), str(output)], check=True)
    html_output = output.with_suffix(".html")
    html_builder = ROOT / "tools" / "build_shiftino_dashboard_html.py"
    subprocess.run([sys.executable, str(html_builder), "--input", str(normalized_path), "--output", str(html_output)], check=True)
    print(f"Read {len(rows)} records and wrote {output}")


if __name__ == "__main__":
    main()
