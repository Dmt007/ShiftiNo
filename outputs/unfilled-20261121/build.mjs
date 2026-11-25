import fs from 'node:fs/promises';
import assert from 'node:assert/strict';
import {FileBlob, SpreadsheetFile} from '@oai/artifact-tool';

const out = 'C:/ShiftiNo/outputs/unfilled-20261121';
const wb = await SpreadsheetFile.importXlsx(await FileBlob.load('C:/ShiftiNo/shifts-template (3).xlsx'));
const sh = wb.worksheets.getItem('Worksheet');
const templates = sh.getRange('A2:L7').values;
const source = JSON.parse(await fs.readFile('C:/ShiftiNo/outputs/capacity-20261121/verified-source.json','utf8'));
const priceRecords=JSON.parse(await fs.readFile(`${out}/price-reference.json`,'utf8'));
const groups = new Map();
for (const r of source.rows) {
  const center = r.title.includes('زرند') ? 'Zarand' : 'Mehrabad';
  const key = JSON.stringify([r.task,center,r.start,r.end]);
  if (!groups.has(key)) groups.set(key,{task:r.task,center,start:r.start,end:r.end,capacity:0,booked:0});
  const g = groups.get(key);
  g.capacity += r.capacity;
  g.booked += r.booked;
}
// Existing HUB records are reactivated separately; omit them from the import file
// because the importer rejects duplicate task/title/start-time records even when inactive.
const gaps = [...groups.values()].filter(g=>g.capacity>g.booked && g.task!=='HUB').sort((a,b)=>a.start.localeCompare(b.start)||a.task.localeCompare(b.task)||a.center.localeCompare(b.center));
assert.equal(gaps.length,33);
assert.equal(gaps.reduce((s,g)=>s+g.capacity-g.booked,0),544);
const fmt = new Intl.DateTimeFormat('en-US-u-ca-persian-nu-latn',{timeZone:'UTC',year:'numeric',month:'2-digit',day:'2-digit'});
function jalali(value) {
  const parts = Object.fromEntries(fmt.formatToParts(new Date(value.replace(' ','T')+'Z')).map(p=>[p.type,p.value]));
  return `${parts.year}/${parts.month}/${parts.day} ${value.slice(11)}`;
}
const values = gaps.map(g=>{
  const night = g.start.slice(11,13)==='19';
  let t;
  if (g.task==='Fulfillment Center (FC)') t=templates[night?1:0];
  else if(g.task==='Dispatch') t=templates[(g.center==='Zarand'?2:4)+(night?1:0)];
  else { assert.equal(g.task,'HUB'); t=templates[0]; }
  const v=[...t];
  v[0]=g.task;
  if (g.task==='Fulfillment Center (FC)' && night) v[1]='اف سی شب';
  if (g.task==='HUB') {v[1]='هاب';v[2]='ویژه آقایان';}
  v[3]=jalali(g.start);v[4]=jalali(g.end);v[6]=null;
  v[7]=g.capacity-g.booked;
  const price=priceRecords.find(p=>p.task===g.task && p.center===g.center && p.start===v[3] && p.end===v[4]);
  assert(price,'Missing source price');
  v[8]=price.base;v[9]=price.deposit;
  return v;
});
sh.getRange('A2:L98').clear({applyTo:'contents'});
for(let row=3;row<=values.length+1;row++) sh.getRange(`A${row}:L${row}`).copyFrom(sh.getRange('A2:L2'),'all');
sh.getRange(`A2:L${values.length+1}`).values=values;
sh.getRange('G2').formulas=[[`=IF(F2="","",IFERROR(VLOOKUP(F2,'مقادیر مجاز'!$B$2:$C$3,2,FALSE),""))`]];
sh.getRange(`G2:G${values.length+1}`).fillDown();
// Jalali strings match the import template's required representation.
sh.getRange(`D2:E${values.length+1}`).setNumberFormat('@');
sh.getRange(`H2:J${values.length+1}`).setNumberFormat('0');
// Fit populated fields while retaining the template's other formatting.
for(const [col,width] of Object.entries({B:34,C:18,D:27,E:27,F:20,H:14,I:16,J:20,K:23,L:86})) sh.getRange(`${col}1:${col}${values.length+1}`).format.columnWidth=width;
wb.recalculate();
const actual=sh.getRange(`A2:L${values.length+1}`).values;
assert.equal(actual.reduce((s,r)=>s+r[7],0),544);
for(let i=0;i<actual.length;i++) {
  assert.equal(actual[i][7],gaps[i].capacity-gaps[i].booked);
  assert(actual[i][6] && !String(actual[i][6]).startsWith('#'));
  assert.equal(actual[i][3],jalali(gaps[i].start));
  assert.equal(actual[i][4],jalali(gaps[i].end));
  assert.equal(actual[i][9],50000);
  assert.equal(actual[i][8],gaps[i].start.slice(11,13)==='19'?1641600:1368000);
  assert(actual[i][11]);
}
console.log((await wb.inspect({kind:'match',searchTerm:'#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!',options:{useRegex:true,maxResults:20},maxChars:1000})).ndjson);
for(const [name,range] of [['capacities','H1:L40']]) {
  const png=await wb.render({sheetName:'Worksheet',range,scale:1.3,format:'png'});
  await fs.writeFile(`${out}/${name}.png`,new Uint8Array(await png.arrayBuffer()));
}
const file=await SpreadsheetFile.exportXlsx(wb);
await file.save(`${out}/unfilled-shifts-1405-09-01-to-07.xlsx`);
await fs.writeFile(`${out}/expected-rows.json`,JSON.stringify({observedAt:source.observed_at,values:actual,gaps},null,2));
console.log(JSON.stringify({rows:actual.length,seats:544,output:`${out}/unfilled-shifts-1405-09-01-to-07.xlsx`}));
process.exit(0);
