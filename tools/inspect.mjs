import {FileBlob, SpreadsheetFile} from '@oai/artifact-tool';
const paths=['outputs/panel-refresh-export.xlsx','outputs/active-shifts-readable-1405-09-01-to-07.xlsx','outputs/active-shifts-1405-09-01-to-07.xlsx'];
for (const p of paths){
 const wb=await SpreadsheetFile.importXlsx(await FileBlob.load(p));
 console.log('FILE',p);
 console.log((await wb.inspect({kind:'sheet',include:'id,name',maxChars:3000})).ndjson);
 console.log((await wb.inspect({kind:'workbook,sheet,table',maxChars:6000,tableMaxRows:5,tableMaxCols:12,tableMaxCellChars:60})).ndjson.slice(0,6000));
}
