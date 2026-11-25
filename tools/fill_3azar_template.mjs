import {FileBlob, SpreadsheetFile} from '@oai/artifact-tool';

const source = 'C:/Users/Mohamadhosein.saeedi/Desktop/New Microsoft Excel Worksheet (3).xlsx';
const output = 'C:/Users/Mohamadhosein.saeedi/Desktop/New Microsoft Excel Worksheet (3)-3azar-action.xlsx';
const workbook = await SpreadsheetFile.importXlsx(await FileBlob.load(source));
const sheet = workbook.worksheets.getItem('Sheet1');

const dispatchGroups = 'NewJoiner|DispatchNewJoiner|DispatchLowPerformer|DispatchHighPerformer';
const fcGroups = 'NewJoiner|FCNewJoiner|FCLowPerformer|FCHighPerformer';
const processingAddress = 'تهران،مهرآباد جنوبی،خیابان دانشگاه هوایی شمالی،خیابان شهید محسن نجفی،کوچه دانش،پلاک یک';
const logisticsAddress = 'تهران منطقه 18 ، خیابان 45 متری زرند - خیابان الغدیر - پشت ایستگاه اتوبوس - انبار اسنپ شاپ (کمال)-پلاک 22';

const rows = [
  ['Dispatch', 'دیسپچ مرکز زرند صبح', 'ویژه آقایان', '1405/09/03 07:00:00', '1405/09/03 19:00:00', 'مرکز لجستیک', logisticsAddress, 17, 1368000, 50000, 'توضیحات اختیاری', dispatchGroups],
  ['Dispatch', 'دیسپچ مرکز زرند شب', 'ویژه آقایان', '1405/09/03 19:00:00', '1405/09/04 07:00:00', 'مرکز لجستیک', logisticsAddress, 1, 1641600, 50000, 'توضیحات اختیاری', dispatchGroups],
  ['Fulfillment Center (FC)', 'اف سی صبح', 'همه', '1405/09/03 07:00:00', '1405/09/03 19:00:00', 'مرکز پردازش', processingAddress, 14, 1368000, 50000, 'توضیحات اختیاری', fcGroups],
  ['HUB', 'هاب', 'ویژه آقایان', '1405/09/03 08:00:00', '1405/09/03 20:00:00', 'مرکز پردازش', processingAddress, 3, 1368000, 50000, 'توضیحات اختیاری', fcGroups],
];

sheet.getRange('A2:L200').clear({applyTo: 'contents'});
sheet.getRange('A2:L5').values = rows;
sheet.getRange('D2:E5').setNumberFormat('@');
sheet.getRange('H2:J5').setNumberFormat('0');
workbook.recalculate();
const xlsx = await SpreadsheetFile.exportXlsx(workbook);
await xlsx.save(output);
console.log(output);
