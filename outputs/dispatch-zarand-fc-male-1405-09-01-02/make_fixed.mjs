import fs from 'node:fs/promises';
import {FileBlob,SpreadsheetFile} from '@oai/artifact-tool';
const dir='C:/ShiftiNo/outputs/dispatch-zarand-fc-male-1405-09-01-02';
const text=await fs.readFile(`${dir}/only-new.tsv`,'utf16le');const rows=text.replace(/^\uFEFF/,'').trim().split(/\r?\n/).map(x=>x.split('\t')).slice(1).map(r=>r.map((v,i)=>i===6?null:(i>=7&&i<=9?Number(v):v)));
const wb=await SpreadsheetFile.importXlsx(await FileBlob.load('C:/ShiftiNo/shifts-template (3).xlsx'));const sh=wb.worksheets.getItem('Worksheet');sh.getRange('A2:L98').clear({applyTo:'contents'});sh.getRange('A2:L2').values=rows;sh.getRange('G2').formulas=[[`=IF(F2="","",IFERROR(VLOOKUP(F2,'مقادیر مجاز'!$B$2:$C$3,2,FALSE),""))`]];sh.getRange('D2:E2').setNumberFormat('@');sh.getRange('H2:J2').setNumberFormat('0');wb.recalculate();const x=await SpreadsheetFile.exportXlsx(wb);await x.save(`${dir}/dispatch-zarand-fc-male-fixed-no-duplicate.xlsx`);console.log('saved');
