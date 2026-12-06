"""Build a self-contained interactive HTML dashboard from normalized Shiftino data."""

from __future__ import annotations

import argparse
import json
import pathlib


ROOT = pathlib.Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=pathlib.Path, required=True)
    parser.add_argument("--output", type=pathlib.Path, required=True)
    args = parser.parse_args()

    data = json.loads(args.input.read_text(encoding="utf-8"))
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = r'''<!doctype html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>داشبورد کنترل ظرفیت شیفتینو</title>
<style>
:root{--ink:#182230;--muted:#64748b;--bg:#f5f7fb;--card:#fff;--line:#e4e9f1;--purple:#6f35a8;--blue:#2878c8;--green:#1f9d67;--orange:#e88928;--red:#c74747}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font-family:Tahoma,"Segoe UI",sans-serif;font-size:14px}main{max-width:1500px;margin:0 auto;padding:24px}.top{display:flex;justify-content:space-between;align-items:flex-start;gap:18px;margin-bottom:18px}.title h1{margin:0 0 7px;font-size:25px}.title p{margin:0;color:var(--muted)}.controls{display:flex;flex-wrap:wrap;gap:10px;align-items:end;background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px;box-shadow:0 4px 18px #26364d0b}.control{display:flex;flex-direction:column;gap:5px}.control label{color:var(--muted);font-size:12px}.control input,.control select{height:36px;border:1px solid #cfd8e5;border-radius:8px;padding:0 9px;background:#fff;color:var(--ink);font:inherit}.control button{height:36px;border:0;border-radius:8px;padding:0 16px;background:var(--purple);color:#fff;font:inherit;cursor:pointer}.cards{display:grid;grid-template-columns:repeat(4,minmax(150px,1fr));gap:12px;margin-bottom:18px}.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px;box-shadow:0 4px 18px #26364d0b}.card .label{color:var(--muted);font-size:12px}.card .value{font-size:27px;font-weight:700;margin-top:7px}.card:nth-child(1){border-top:4px solid var(--blue)}.card:nth-child(2){border-top:4px solid var(--purple)}.card:nth-child(3){border-top:4px solid var(--green)}.card:nth-child(4){border-top:4px solid var(--orange)}.grid{display:grid;grid-template-columns:minmax(0,1.5fr) minmax(360px,1fr);gap:16px;margin-bottom:16px}.panel{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px;box-shadow:0 4px 18px #26364d0b;overflow:hidden}.panel h2{font-size:16px;margin:0 0 13px}.table-wrap{overflow:auto;max-height:540px}table{width:100%;border-collapse:collapse;white-space:nowrap}th,td{border-bottom:1px solid var(--line);padding:9px 10px;text-align:right}th{position:sticky;top:0;background:#f1f4f9;color:#40516a;font-size:12px;z-index:1}td.num{text-align:center;font-variant-numeric:tabular-nums}.pill{display:inline-block;border-radius:999px;padding:3px 8px;font-size:12px;background:#eef2f7}.pill.active{background:#def6e9;color:#14794d}.pill.inactive{background:#fce7e7;color:#a53131}a{color:#186bc2;text-decoration:underline}svg{width:100%;height:285px;background:linear-gradient(180deg,#fbfcfe,#f6f8fb);border:1px solid var(--line);border-radius:10px}.bar-label{font-size:10px;fill:#526174}.bar-plan{fill:#9abde6}.bar-reserved{fill:#6f35a8}.bar-open{fill:#35ae79}.legend{display:flex;gap:16px;color:var(--muted);font-size:12px;margin:9px 0 0}.legend span:before{content:"";display:inline-block;width:11px;height:11px;border-radius:3px;margin-left:5px;vertical-align:-1px}.legend .p:before{background:#9abde6}.legend .r:before{background:#6f35a8}.legend .o:before{background:#35ae79}.compact td{font-weight:600;direction:ltr;text-align:center}.compact th{direction:rtl}.empty{padding:25px;text-align:center;color:var(--muted)}.footer{color:var(--muted);font-size:12px;margin-top:14px}@media(max-width:900px){main{padding:14px}.top{flex-direction:column}.controls{width:100%}.cards{grid-template-columns:repeat(2,1fr)}.grid{grid-template-columns:1fr}}@media(max-width:520px){.cards{grid-template-columns:1fr}.title h1{font-size:20px}}
</style>
</head>
<body>
<main>
<section class="top"><div class="title"><h1>داشبورد کنترل ظرفیت شیفتینو</h1><p>رزرو شامل شیفت‌های فعال و غیرفعال است. ظرفیت باز فقط از شیفت‌های فعال محاسبه می‌شود.</p></div><div class="controls"><div class="control"><label for="from">از تاریخ میلادی</label><input id="from" type="date"></div><div class="control"><label for="to">تا تاریخ میلادی</label><input id="to" type="date"></div><div class="control"><label for="department">دپارتمان</label><select id="department"><option value="all">همه</option><option value="FC">FC</option><option value="Dispatch">Dispatch</option><option value="HUB">HUB</option></select></div><div class="control"><label for="location">لوکیشن</label><select id="location"><option value="all">همه</option><option value="M">مهرآباد</option><option value="Z">زرند</option></select></div><div class="control"><button id="apply">اعمال فیلتر</button></div></div></section>
<section class="cards"><div class="card"><div class="label">پلن</div><div class="value" id="kpiPlan">۰</div></div><div class="card"><div class="label">رزرو شده</div><div class="value" id="kpiReserved">۰</div></div><div class="card"><div class="label">ظرفیت باز فعال</div><div class="value" id="kpiOpen">۰</div></div><div class="card"><div class="label">درصد تحقق</div><div class="value" id="kpiFulfillment">۰٪</div></div></section>
<section class="grid"><div class="panel"><h2>مقایسه پلن، رزرو و ظرفیت باز</h2><div id="chart"></div><div class="legend"><span class="p">پلن</span><span class="r">رزرو</span><span class="o">ظرفیت باز فعال</span></div></div><div class="panel"><h2>جدول خلاصه روزانه</h2><div class="table-wrap"><table class="compact"><thead><tr><th>تاریخ شمسی</th><th>تاریخ میلادی</th><th>FC صبح</th><th>FC شب</th><th>دیسپچ مهرآباد صبح</th><th>دیسپچ مهرآباد شب</th><th>دیسپچ زرند صبح</th><th>دیسپچ زرند شب</th><th>هاب</th></tr></thead><tbody id="compactBody"></tbody></table></div></div></section>
<section class="panel"><h2>جزئیات شیفت‌ها و لینک مستقیم</h2><div class="table-wrap"><table><thead><tr><th>تاریخ</th><th>دپارتمان</th><th>لوکیشن</th><th>شیفت</th><th>پلن</th><th>رزرو</th><th>باز فعال</th><th>تحقق</th><th>تعداد رکورد</th></tr></thead><tbody id="detailBody"></tbody></table></div></section>
<section class="panel" style="margin-top:16px"><h2>همه لینک‌های شیفت</h2><div class="table-wrap"><table><thead><tr><th>لینک</th><th>شناسه</th><th>دپارتمان</th><th>عنوان</th><th>شروع</th><th>وضعیت</th><th>ظرفیت</th><th>رزرو</th><th>باز</th></tr></thead><tbody id="linksBody"></tbody></table></div></section>
<div class="footer" id="footer"></div>
</main>
<script>
const DATA=__PAYLOAD__;
const BASE='https://shiftino.snappshop.ir/admin/shifts/';
const faDigits=n=>String(n).replace(/\d/g,d=>'۰۱۲۳۴۵۶۷۸۹'[d]);
const pct=n=>faDigits(Math.round(n*100))+'٪';
const num=n=>faDigits(Number(n||0).toLocaleString('en-US'));
const persianDate=iso=>new Intl.DateTimeFormat('fa-IR-u-ca-persian',{day:'numeric',month:'long'}).format(new Date(iso+'T12:00:00Z'));
const dateOf=x=>x.date;
function readFilters(){return {from:document.querySelector('#from').value,to:document.querySelector('#to').value,department:document.querySelector('#department').value,location:document.querySelector('#location').value};}
function selectedSummary(){const f=readFilters();return DATA.summary.filter(x=>(!f.from||x.date>=f.from)&&(!f.to||x.date<=f.to)&& (f.department==='all'||x.department===f.department) && (f.location==='all'||x.location_code===f.location));}
function selectedRaw(){const f=readFilters();return DATA.raw.filter(x=>{if(x.canceled)return false;const d=x.start.slice(0,10);const dep=x.task==='Fulfillment Center (FC)'?'FC':x.task;const loc=x.title.includes('زرند')?'Z':(x.title.includes('مهرآباد')?'M':'M');return (!f.from||d>=f.from)&&(!f.to||d<=f.to)&&(f.department==='all'||dep===f.department)&&(f.location==='all'||loc===f.location);});}
function setKpis(rows){const plan=rows.reduce((a,x)=>a+x.plan,0),reserved=rows.reduce((a,x)=>a+x.reserved,0),open=rows.reduce((a,x)=>a+x.active_available,0);document.querySelector('#kpiPlan').textContent=num(plan);document.querySelector('#kpiReserved').textContent=num(reserved);document.querySelector('#kpiOpen').textContent=num(open);document.querySelector('#kpiFulfillment').textContent=pct(plan?reserved/plan:0);}
function renderChart(rows){const byDate={};rows.forEach(x=>{byDate[x.date]??={plan:0,reserved:0,open:0};byDate[x.date].plan+=x.plan;byDate[x.date].reserved+=x.reserved;byDate[x.date].open+=x.active_available;});const vals=Object.entries(byDate);if(!vals.length){document.querySelector('#chart').innerHTML='<div class="empty">داده‌ای برای این فیلتر وجود ندارد</div>';return;}const w=760,h=285,left=44,bottom=34,top=20,max=Math.max(1,...vals.flatMap(([,v])=>[v.plan,v.reserved,v.open])),groupW=(w-left-18)/vals.length,barW=Math.min(22,groupW/4);let s=`<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="نمودار ظرفیت"><line x1="${left}" y1="${top}" x2="${left}" y2="${h-bottom}" stroke="#b9c4d2"/><line x1="${left}" y1="${h-bottom}" x2="${w-10}" y2="${h-bottom}" stroke="#b9c4d2"/>`;vals.forEach(([d,v],i)=>{const x=left+10+i*groupW;[['plan', 'bar-plan'],['reserved','bar-reserved'],['open','bar-open']].forEach((a,j)=>{const height=(v[a[0]]/max)*(h-top-bottom);const y=h-bottom-height;s+=`<rect class="${a[1]}" x="${x+j*(barW+3)}" y="${y}" width="${barW}" height="${height}" rx="3"><title>${d} ${a[0]} ${v[a[0]]}</title></rect>`;});s+=`<text class="bar-label" x="${x+barW+2}" y="${h-12}" text-anchor="middle">${d.slice(5)}</text>`;});s+='</svg>';document.querySelector('#chart').innerHTML=s;}
function compactValue(x){return x?`${x.plan}/${x.reserved}/${x.active_available}/${Math.round(x.fulfillment*100)}%`:'—';}
function renderCompact(rows){const dates=[...new Set(rows.map(x=>x.date))].sort();const find=(d,dep,loc,sh)=>rows.find(x=>x.date===d&&x.department===dep&&x.location_code===loc&&x.shift_code===sh);document.querySelector('#compactBody').innerHTML=dates.map(d=>{const cells=[find(d,'FC','M','AM'),find(d,'FC','M','PM'),find(d,'Dispatch','M','AM'),find(d,'Dispatch','M','PM'),find(d,'Dispatch','Z','AM'),find(d,'Dispatch','Z','PM'),find(d,'HUB','M','AM')];return `<tr><td>${persianDate(d)}</td><td dir="ltr">${d}</td>${cells.map(x=>`<td>${compactValue(x)}</td>`).join('')}</tr>`;}).join('')||'<tr><td colspan="9" class="empty">داده‌ای وجود ندارد</td></tr>';}
function renderDetails(rows){document.querySelector('#detailBody').innerHTML=rows.map(x=>`<tr><td dir="ltr">${x.date}</td><td>${x.department}</td><td>${x.location_code==='Z'?'زرند':'مهرآباد'}</td><td>${x.shift_code==='AM'?'صبح':'شب'}</td><td class="num">${num(x.plan)}</td><td class="num">${num(x.reserved)}</td><td class="num">${num(x.active_available)}</td><td class="num">${pct(x.fulfillment)}</td><td class="num">${num(x.raw_shift_count)}</td></tr>`).join('')||'<tr><td colspan="9" class="empty">داده‌ای وجود ندارد</td></tr>';}
function renderLinks(rows){document.querySelector('#linksBody').innerHTML=rows.map(x=>{const d=x.start.slice(0,10);const dep=x.task==='Fulfillment Center (FC)'?'FC':x.task;const loc=x.title.includes('زرند')?'Z':(x.title.includes('مهرآباد')?'M':'M');if(readFilters().department!=='all'&&dep!==readFilters().department)return '';if(readFilters().location!=='all'&&loc!==readFilters().location)return '';return `<tr><td><a href="${BASE}${encodeURIComponent(x.id)}" target="_blank" rel="noopener">باز کردن</a></td><td dir="ltr">${x.id}</td><td>${dep}</td><td>${x.title}</td><td dir="ltr">${x.start}</td><td><span class="pill ${x.active?'active':'inactive'}">${x.active?'فعال':'غیرفعال'}</span></td><td class="num">${num(x.capacity)}</td><td class="num">${num(x.booked)}</td><td class="num">${num(Math.max(0,(x.capacity||0)-(x.booked||0)))}</td></tr>`;}).join('')||'<tr><td colspan="9" class="empty">داده‌ای وجود ندارد</td></tr>';}
function render(){const rows=selectedSummary();setKpis(rows);renderChart(rows);renderCompact(rows);renderDetails(rows);renderLinks(selectedRaw());document.querySelector('#footer').textContent=`${num(DATA.records_read)} رکورد از پنل خوانده شده است. آخرین دادهٔ این فایل مربوط به ${DATA.date_from} تا ${DATA.date_to} است.`;}
document.querySelector('#from').value=DATA.date_from;document.querySelector('#to').value=DATA.date_to;document.querySelector('#apply').addEventListener('click',render);['from','to','department','location'].forEach(id=>document.querySelector('#'+id).addEventListener('change',render));render();
</script>
</body>
</html>'''.replace("__PAYLOAD__", payload)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(html, encoding="utf-8")
    print(f"saved {args.output}")


if __name__ == "__main__":
    main()
