import {FileBlob,SpreadsheetFile} from '@oai/artifact-tool';
const src='C:/ShiftiNo/outputs/dispatch-zarand-fc-male-1405-09-01-02/dispatch-zarand-fc-male-template.xlsx';
const out='C:/ShiftiNo/outputs/dispatch-zarand-fc-male-1405-09-01-02/dispatch-zarand-fc-male-with-mohammad-hossein.xlsx';
const wb=await SpreadsheetFile.importXlsx(await FileBlob.load(src));
const sh=wb.worksheets.getItem('Worksheet');
const vals=sh.getRange('L2:L4').values;
sh.getRange('L2:L4').values=vals.map(r=>[String(r[0]).includes('محمدحسین')?r[0]:`${r[0]}|محمدحسین`]);
wb.recalculate();const x=await SpreadsheetFile.exportXlsx(wb);await x.save(out);console.log('saved',JSON.stringify(sh.getRange('L2:L4').values));
