import collections
import json
import sys
from run import OUT, evaluate, save

snapshot=json.loads((OUT/'before.json').read_text(encoding='utf-8'))
expr='''(async()=>{const rows=[];const groups=[];const tasks=[['Dispatch','yzM5wLGJA36'],['Fulfillment Center (FC)','KXeLgdlgoY9'],['HUB','AmaZJMaJ9dE'],['RTS','lQMBJ4jgP85']];for(let d=22;d<=28;d++){for(const [task,id] of tasks){let page=1,last=1;do{await new Promise(r=>setTimeout(r,1400));const u=new URL('/admin/shifts',location.origin);u.searchParams.set('date_from','2026-11-'+d);u.searchParams.set('date_to','2026-11-'+d);u.searchParams.set('task_id',id);u.searchParams.set('page',page);const r=await fetch(u,{credentials:'same-origin'});if(!r.ok)throw Error('Verify HTTP '+r.status);const doc=new DOMParser().parseFromString(await r.text(),'text/html');const p=JSON.parse(doc.querySelector('#app').getAttribute('data-page')).props;if(!p.shifts)throw Error('Authentication or listing missing');last=p.shifts.last_page;groups.push({date:'2026-11-'+d,task,page,total:p.shifts.total});rows.push(...p.shifts.data.map(s=>({id:s.id,task:s.task_name,title:s.title,start:s.start_date,capacity:s.total_capacity,booked:s.booked_count,active:s.is_active,canceled:s.canceled_at})));page++}while(page<=last)}}return JSON.stringify({rows,groups})})()'''
expr=expr.replace("await new Promise(r=>setTimeout(r,1400));",'')
result=evaluate(expr)
save('after.json',result)
after={r['id']:r for r in result['rows']}
missing=[r['id'] for r in snapshot['rows'] if r['id'] not in after]
active=[r['id'] for r in snapshot['rows'] if r['id'] in after and after[r['id']]['active']]
canceled=[r['id'] for r in snapshot['rows'] if r['id'] in after and after[r['id']]['canceled']]
capacity_changes=[r['id'] for r in snapshot['rows'] if r['id'] in after and after[r['id']]['capacity']!=r['capacity']]
counts=collections.Counter(r['task'] for r in snapshot['rows'])
report={'targets':len(snapshot['rows']),'confirmed_inactive':len(snapshot['rows'])-len(missing)-len(active),'missing':missing,'still_active':active,'canceled':canceled,'capacity_changes':capacity_changes,'by_task':dict(counts),'before_booked':sum(r['booked'] for r in snapshot['rows']),'after_booked':sum(after[r['id']]['booked'] for r in snapshot['rows'] if r['id'] in after),'active_in_range':sum(r['active'] for r in after.values())}
save('final-report.json',report)
print(json.dumps(report,ensure_ascii=False,indent=2))
assert not missing and not active and not canceled and not capacity_changes
