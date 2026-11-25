import json, sys
from run import evaluate, OUT, save

before=json.loads((OUT/'before.json').read_text(encoding='utf-8'))
full=[r for r in before['rows'] if r['capacity']==r['booked']]
start=int(sys.argv[1]) if len(sys.argv)>1 else 0
end=min(int(sys.argv[2]) if len(sys.argv)>2 else len(full),len(full))
ids=[r['id'] for r in full[start:end]]
expr='''(async()=>{const ids=IDS;const pause=()=>new Promise(r=>setTimeout(r,1100));const out=[];for(const id of ids){await pause();const rr=await fetch('/admin/shifts/'+id,{credentials:'same-origin'});if(!rr.ok)throw Error('Read HTTP '+rr.status);const doc=new DOMParser().parseFromString(await rr.text(),'text/html');const before=JSON.parse(doc.querySelector('#app').getAttribute('data-page')).props.shift;if(before.is_active){out.push({id,result:'already_active',date:before.start_date,capacity:before.total_capacity,booked:before.booked_count});continue}const token=document.querySelector('meta[name="csrf-token"]')?.content;const c=document.cookie.split(';').map(x=>x.trim()).find(x=>x.startsWith('XSRF-TOKEN='));const h={'Content-Type':'application/json','Accept':'text/html'};if(token)h['X-CSRF-TOKEN']=token;if(c)h['X-XSRF-TOKEN']=decodeURIComponent(c.slice(10));await pause();const res=await fetch('/admin/shifts/'+id+'/toggle-active',{method:'POST',credentials:'same-origin',headers:h,body:'{}'});await pause();const ar=await fetch('/admin/shifts/'+id,{credentials:'same-origin'});if(!ar.ok)throw Error('Verify HTTP '+ar.status);const ad= new DOMParser().parseFromString(await ar.text(),'text/html');const after=JSON.parse(ad.querySelector('#app').getAttribute('data-page')).props.shift;out.push({id,result:after.is_active?'activated':'failed',http:res.status,date:after.start_date,capacity:after.total_capacity,booked:after.booked_count})}return JSON.stringify(out)})()'''.replace('IDS',json.dumps(ids))
result=evaluate(expr)
save(f'activate-full-{start:03}-{end:03}.json',result)
print(json.dumps({'range':[start,end],'total_full':len(full),'results':{x:sum(r['result']==x for r in result) for x in set(r['result'] for r in result)},'details':result if len(result)<2 else None},ensure_ascii=False))
assert all(r['result'] in ('activated','already_active') for r in result)
