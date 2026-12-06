import fs from "node:fs/promises";
import {FileBlob, SpreadsheetFile} from "@oai/artifact-tool";
import {withTestRecipient} from "./sms_test_contact.mjs";

const dictionaryPath = process.argv[2] || "C:/ShiftiNo/outputs/active-user-group-members.json";
const outputPath = process.argv[3] || "C:/ShiftiNo/bulk-message-black_friday_bonus-active-groups.xlsx";
const templatePath = process.argv[4] || "C:/ShiftiNo/bulk-message-black_friday_bonus-template.xlsx";
const bonusValue = Number(process.argv[5] || 3.6);
const periodStart = process.argv[6] || "۸";
const periodEnd = process.argv[7] || "۱۴";
const shiftPresenceCount = Number(process.argv[8] || 4);
const mode = process.argv[9] || "filled";
const dictionary = mode === "template" ? {users: []} : JSON.parse(await fs.readFile(dictionaryPath, "utf8"));
const recipients = dictionary.users.filter(x => x.user_is_active === true && x.mobile).sort((a, b) => a.mobile.localeCompare(b.mobile));
const unique = [...new Map(recipients.map(x => [x.mobile, x])).values()];

const wb = await SpreadsheetFile.importXlsx(await FileBlob.load(templatePath));
const ws = wb.worksheets.getItem("Worksheet");
const used = ws.getUsedRange();
ws.getRange(`A1:H${used.rowIndex + used.rowCount}`).clear({applyTo: "contents"});
const headers = [["mobile", "bonus_value", "period_start", "period_end", "shift_presence_count"]];
const parameters = [bonusValue, periodStart, periodEnd, shiftPresenceCount];
const rows = withTestRecipient(unique.map(x => [x.mobile, ...parameters]), parameters);
ws.getRange("A1:E1").values = headers;
ws.getRange("A1:E1").format = {font: {bold: true}, horizontalAlignment: "center", verticalAlignment: "center"};
if (rows.length > 0) {
  ws.getRange(`A2:E${rows.length + 1}`).values = rows;
  ws.getRange(`A2:E${rows.length + 1}`).format = {horizontalAlignment: "center", verticalAlignment: "center"};
  ws.getRange(`A2:A${rows.length + 1}`).setNumberFormat("@");
  ws.getRange(`B2:B${rows.length + 1}`).setNumberFormat("0.0");
}
for (const [col, width] of [["A:A", 16], ["B:B", 14], ["C:D", 16], ["E:E", 22]]) ws.getRange(col).format.columnWidth = width;
ws.freezePanes.freezeRows(1);
wb.recalculate();
const errors = await wb.inspect({kind: "match", searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!|#SPILL!|#CALC!", options: {useRegex: true, maxResults: 100}, summary: "bulk SMS template errors"});
console.log(errors.ndjson);
const exported = await SpreadsheetFile.exportXlsx(wb);
await exported.save(outputPath);
console.log(`saved ${outputPath} with ${rows.length} recipients`);
