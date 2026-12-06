import fs from "node:fs/promises";
import {FileBlob, SpreadsheetFile} from "@oai/artifact-tool";
import {withTestRecipient} from "./sms_test_contact.mjs";

const sourcePath = process.argv[2] || "C:/ShiftiNo/bulk-message-black_friday_bonus-active-groups-corrected.xlsx";
const dictionaryPath = process.argv[3] || "C:/ShiftiNo/outputs/active-user-group-members.json";
const outputPath = process.argv[4] || "C:/ShiftiNo/bulk-message-black_friday_bonus-active-groups-updated.xlsx";

const dictionary = JSON.parse(await fs.readFile(dictionaryPath, "utf8"));
const wb = await SpreadsheetFile.importXlsx(await FileBlob.load(sourcePath));
const ws = wb.worksheets.getItem("Worksheet");
const used = ws.getUsedRange();
const lastRow = Math.max(2, used.rowIndex + used.rowCount);
const existingValues = ws.getRange(`A2:H${lastRow}`).values;
const existingRows = existingValues.filter(row => row?.[0] !== null && row?.[0] !== undefined && String(row[0]).trim() !== "");
const existingMobiles = new Set(existingRows.map(row => String(row[0]).trim()));
const users = dictionary.users
  .filter(user => user.user_is_active === true && user.mobile)
  .sort((a, b) => String(a.mobile).localeCompare(String(b.mobile)));
const newUsers = users.filter(user => !existingMobiles.has(String(user.mobile).trim()));
const parameters = [3.6, "۸", "۱۴", 4, "پنجشنبه ۵ آذر", "17:00", "20:00"];
const addedRows = newUsers.map(user => [user.mobile, ...parameters]);
const allRows = withTestRecipient(existingRows.concat(addedRows), parameters);

ws.getRange(`A2:H${lastRow}`).clear({applyTo: "contents"});
ws.getRange(`A2:H${allRows.length + 1}`).values = allRows;
ws.getRange("A1:H1").format = {font: {bold: true}, horizontalAlignment: "center", verticalAlignment: "center"};
ws.getRange(`A2:H${allRows.length + 1}`).format = {horizontalAlignment: "center", verticalAlignment: "center"};
ws.getRange(`A2:A${allRows.length + 1}`).setNumberFormat("@");
ws.getRange(`B2:B${allRows.length + 1}`).setNumberFormat("0.0");
for (const [col, width] of [["A:A", 16], ["B:B", 14], ["C:D", 16], ["E:E", 18], ["F:F", 24], ["G:H", 16]]) ws.getRange(col).format.columnWidth = width;
ws.freezePanes.freezeRows(1);

wb.recalculate();
const errors = await wb.inspect({kind: "match", searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!|#SPILL!|#CALC!", options: {useRegex: true, maxResults: 100}, summary: "bulk SMS update errors"});
console.log(errors.ndjson);
const exported = await SpreadsheetFile.exportXlsx(wb);
await exported.save(outputPath);
console.log(JSON.stringify({existing: existingRows.length, activeUsers: users.length, added: addedRows.length, final: allRows.length, output: outputPath}));
