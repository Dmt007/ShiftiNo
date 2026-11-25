import datetime
import json
import pathlib
import sys
import urllib.request
import websocket

OUT = pathlib.Path('C:/ShiftiNo/outputs/deactivate-20261121')
OUT.mkdir(parents=True, exist_ok=True)

def evaluate(expression):
    with urllib.request.urlopen('http://127.0.0.1:55946/json/list',timeout=5) as r:
        tabs = [t for t in json.load(r) if 'shiftino.snappshop.ir/admin' in t.get('url','')]
    assert len(tabs)==1, 'Expected one Shiftino admin tab'
    ws = websocket.create_connection(tabs[0]['webSocketDebuggerUrl'],timeout=55,suppress_origin=True)
    try:
        ws.send(json.dumps({'id':1,'method':'Runtime.evaluate','params':{'expression':expression,'returnByValue':True,'awaitPromise':True}}))
        while True:
            d=json.loads(ws.recv())
            if d.get('id')!=1:
                continue
            if 'error' in d:
                raise RuntimeError(str(d['error']))
            if 'exceptionDetails' in d.get('result',{}):
                raise RuntimeError(str(d['result']['exceptionDetails']))
            return json.loads(d['result']['result']['value'])
    finally:
        ws.close()

def save(name,value):
    (OUT/name).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')

mode=sys.argv[1] if len(sys.argv)>1 else None
if mode=='snapshot':
    expr='''(async()=>{const tasks=[['Dispatch','yzM5wLGJA36'],['Fulfillment Center (FC)','KXeLgdlgoY9'],['HUB','AmaZJMaJ9dE'],['RTS','lQMBJ4jgP85']];const results=[];for(let d=22;d<=28;d++){const date='2026-11-'+d;const batch=await Promise.all(tasks.map(async ([task,id])=>{const u=new URL('/admin/shifts',location.origin);u.searchParams.set('date_from',date);u.searchParams.set('date_to',date);u.searchParams.set('task_id',id);u.searchParams.set('status','active');const r=await fetch(u,{credentials:'same-origin'});if(!r.ok)throw Error('Read HTTP '+r.status);const doc=new DOMParser().parseFromString(await r.text(),'text/html');const p=JSON.parse(doc.querySelector('#app').getAttribute('data-page')).props;if(!p.shifts||p.shifts.last_page>1)throw Error('Unexpected pagination or authentication');return {date,task,total:p.shifts.total,rows:p.shifts.data.map(s=>({id:s.id,task:s.task_name,title:s.title,start:s.start_date,end:s.end_date,capacity:s.total_capacity,booked:s.booked_count,active:s.is_active,canceled:s.canceled_at}))}}));results.push(...batch)}return JSON.stringify({groups:results,rows:results.flatMap(g=>g.rows)})})()'''
    result=evaluate(expr)
    rows=result['rows']
    assert len(rows)==len(set(r['id'] for r in rows))
    assert all(r['active'] and not r['canceled'] and '2026-11-22'<=r['start'][:10]<='2026-11-28' for r in rows)
    result['observed_at']=datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=3,minutes=30))).isoformat()
    save('before.json',result)
    print(json.dumps({'targets':len(rows),'capacity':sum(r['capacity'] for r in rows),'booked':sum(r['booked'] for r in rows),'time':result['observed_at']},ensure_ascii=False))
elif mode=='deactivate':
    snapshot=json.loads((OUT/'before.json').read_text(encoding='utf-8'))
    rows=snapshot['rows']
    start,end=int(sys.argv[2]),int(sys.argv[3])
    ids=[r['id'] for r in rows[start:end]]
    expr='''(async()=>{const ids=TARGET_IDS;const log=[];globalThis.shiftinoDeactivationAudit=globalThis.shiftinoDeactivationAudit||[];const read=async id=>{const r=await fetch('/admin/shifts/'+id,{credentials:'same-origin'});if(!r.ok)throw Error('Read HTTP '+r.status);const doc=new DOMParser().parseFromString(await r.text(),'text/html');const p=JSON.parse(doc.querySelector('#app').getAttribute('data-page')).props;if(!p.shift)throw Error('Shift missing');return p.shift};for(const id of ids){try{const before=await read(id);if(before.id!==id||before.start_date.slice(0,10)<'2026-11-22'||before.start_date.slice(0,10)>'2026-11-28'||before.canceled_at)throw Error('Unexpected target');if(!before.is_active){const rec={id,result:'already_inactive'};log.push(rec);globalThis.shiftinoDeactivationAudit.push(rec);continue}const token=document.querySelector('meta[name="csrf-token"]')?.content;const cookie=document.cookie.split(';').map(c=>c.trim()).find(c=>c.startsWith('XSRF-TOKEN='));if(!token&&!cookie)throw Error('No CSRF token');const headers={'Content-Type':'application/json','Accept':'text/html'};if(token)headers['X-CSRF-TOKEN']=token;if(cookie)headers['X-XSRF-TOKEN']=decodeURIComponent(cookie.slice('XSRF-TOKEN='.length));const response=await fetch('/admin/shifts/'+id+'/toggle-active',{method:'POST',credentials:'same-origin',headers,body:'{}'});const after=await read(id);const sameBookings=JSON.stringify((before.bookings||[]).map(b=>[b.id,b.status]).sort())===JSON.stringify((after.bookings||[]).map(b=>[b.id,b.status]).sort());const rec={id,result:!after.is_active&&!after.canceled_at?'deactivated':'failed',http:response.status,task:after.task_name,title:after.title,start:after.start_date,capacity:after.total_capacity,booked_before:before.booked_count,booked_after:after.booked_count,reservationsUnchanged:sameBookings,canceled:after.canceled_at};log.push(rec);globalThis.shiftinoDeactivationAudit.push(rec);if(rec.result!=='deactivated'||!sameBookings)throw Error('Verification needs review')}catch(e){return JSON.stringify({ok:false,log,error:String(e)})}}return JSON.stringify({ok:true,log})})()'''.replace('TARGET_IDS',json.dumps(ids))
    # Pace all requests to stay below the site's observed rate limit.
    expr=expr.replace("const read=async id=>{const r=await fetch", "const pause=()=>new Promise(r=>setTimeout(r,1300));const read=async id=>{await pause();const r=await fetch")
    expr=expr.replace("const response=await fetch", "await pause();const response=await fetch")
    result=evaluate(expr)
    save(f'batch-{start:03}-{end:03}.json',result)
    print(json.dumps({'range':[start,end],'ok':result.get('ok'),'count':len(result.get('log',[])),'results':dict(__import__('collections').Counter(r['result'] for r in result.get('log',[]))),'details':result.get('log') if end-start==1 else None,'error':result.get('error')},ensure_ascii=False))
    if not result.get('ok'):
        sys.exit(2)
