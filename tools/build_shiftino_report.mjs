import fs from "node:fs/promises";
import {FileBlob, SpreadsheetFile} from "@oai/artifact-tool";

const normalizedPath = process.argv[2];
const outputPath = process.argv[3];
const data = JSON.parse(await fs.readFile(normalizedPath, "utf8"));
const wb = await SpreadsheetFile.importXlsx(await FileBlob.load("C:/ShiftiNo/shifts-template (3).xlsx"));
const rawSheet = wb.worksheets.getItem("Worksheet");
rawSheet.name = "Panel Raw";

const rawHeader = [["ID", "Task", "Title", "Start", "End", "Total capacity", "Booked", "Remaining capacity", "Status", "Canceled"]];
const raw = data.raw.map(x => [x.id, x.task, x.title, x.start, x.end, x.capacity, x.booked, x.canceled ? null : Math.max(0, (x.capacity || 0) - (x.booked || 0)), x.canceled ? "Canceled" : x.active ? "Active" : "Inactive", x.canceled || ""]);
rawSheet.getRange("A1:L5000").clear({applyTo: "all"});
rawSheet.getRange(`A1:J${raw.length + 1}`).values = rawHeader.concat(raw);
rawSheet.getRange("A1:J1").format = {fill: "#1F4E78", font: {bold: true, color: "#FFFFFF"}, horizontalAlignment: "center", verticalAlignment: "center"};
rawSheet.getRange(`F2:H${raw.length + 1}`).setNumberFormat("#,##0");
rawSheet.freezePanes.freezeRows(1);
rawSheet.getRange("A:J").format.wrapText = true;
for (const [col, width] of [["A:A", 16], ["B:B", 24], ["C:C", 34], ["D:E", 20], ["F:H", 14], ["I:J", 14]]) rawSheet.getRange(col).format.columnWidth = width;

const sum = wb.worksheets.add("Plan vs Actual");
const sumHeader = [["Date", "Department", "Location", "Shift", "Plan", "Reserved (all statuses)", "Active open capacity", "Fulfillment %", "Raw shift count", "Rule"]];
const sumRows = data.summary.map(x => [x.date, x.department, x.location_code, x.shift_code, x.plan, x.reserved, x.active_available, x.fulfillment, x.raw_shift_count, "Reserved across active and inactive records, open capacity from active records only"]);
sum.getRange(`A1:J${sumRows.length + 1}`).values = sumHeader.concat(sumRows);
sum.getRange("A1:J1").format = {fill: "#7030A0", font: {bold: true, color: "#FFFFFF"}, horizontalAlignment: "center", verticalAlignment: "center"};
sum.getRange(`E2:G${sumRows.length + 1}`).setNumberFormat("#,##0");
sum.getRange(`H2:H${sumRows.length + 1}`).setNumberFormat("0%");
sum.freezePanes.freezeRows(1);
sum.getRange("A:J").format.wrapText = true;
for (const [col, width] of [["A:A", 14], ["B:B", 22], ["C:D", 12], ["E:G", 16], ["H:I", 14], ["J:J", 64]]) sum.getRange(col).format.columnWidth = width;

const view = wb.worksheets.add("Final Table");
const viewHeader = [["تاریخ شمسی", "تاریخ میلادی", "FC morning", "FC night", "Dispatch Mehrabad morning", "Dispatch Mehrabad night", "Dispatch Zarand morning", "Dispatch Zarand night", "HUB"]];
const find = (date, department, location, shift) => data.summary.find(x => x.date === date && x.department === department && x.location_code === location && x.shift_code === shift);
const format = x => x ? `${x.plan}/${x.reserved}/${x.active_available}/${Math.round(x.fulfillment * 100)}%` : "-";
const dates = [...new Set(data.summary.map(x => x.date))].sort();
const persianDate = date => new Intl.DateTimeFormat("fa-IR-u-ca-persian", {day: "numeric", month: "long"}).format(new Date(`${date}T12:00:00Z`));
const viewRows = dates.map(date => [persianDate(date), date, format(find(date, "FC", "Mehrabad", "AM")), format(find(date, "FC", "Mehrabad", "PM")), format(find(date, "Dispatch", "Mehrabad", "AM")), format(find(date, "Dispatch", "Mehrabad", "PM")), format(find(date, "Dispatch", "Zarand", "AM")), format(find(date, "Dispatch", "Zarand", "PM")), format(find(date, "HUB", "Mehrabad", "AM"))]);
view.getRange(`A1:I${viewRows.length + 1}`).values = viewHeader.concat(viewRows);
view.getRange("A1:I1").format = {fill: "#7030A0", font: {bold: true, color: "#FFFFFF"}, horizontalAlignment: "center", verticalAlignment: "center"};
view.getRange("A:I").format.wrapText = true;
view.freezePanes.freezeRows(1);
for (const [col, width] of [["A:A", 16], ["B:B", 16], ["C:I", 23]]) view.getRange(col).format.columnWidth = width;

wb.recalculate();
const errors = await wb.inspect({kind: "match", searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!|#SPILL!|#CALC!", options: {useRegex: true, maxResults: 100}, summary: "formula errors"});
console.log(errors.ndjson);
const exported = await SpreadsheetFile.exportXlsx(wb);
await exported.save(outputPath);
console.log(`saved ${outputPath}`);
