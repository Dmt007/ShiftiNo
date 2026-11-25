import fs from "node:fs/promises";
import {FileBlob, SpreadsheetFile} from "@oai/artifact-tool";

const input = process.argv[2];
const output = process.argv[3];
const data = JSON.parse(await fs.readFile(input, "utf8"));
const wb = await SpreadsheetFile.importXlsx(await FileBlob.load("C:/ShiftiNo/shifts-template (3).xlsx"));
const plan = wb.worksheets.getItem("Worksheet");
plan.name = "Plan Rows";
plan.getRange("A1:H5000").clear({applyTo: "all"});
const header = [["Date (Jalali)", "Department", "Location", "Shift", "Performance / group", "Capacity", "Source", "Notes"]];
const rows = data.rows.map(x => [x.date_jalali, x.department, x.location, x.shift, x.performance, x.capacity, "User plan image", "Use this capacity when preparing the shift-opening template"]);
plan.getRange(`A1:H${rows.length + 1}`).values = header.concat(rows);
plan.getRange("A1:H1").format = {fill: "#7030A0", font: {bold: true, color: "#FFFFFF"}, horizontalAlignment: "center", verticalAlignment: "center"};
plan.getRange("A:H").format.wrapText = true;
plan.getRange(`F2:F${rows.length + 1}`).setNumberFormat("#,##0");
plan.freezePanes.freezeRows(1);
for (const [col, width] of [["A:A", 16], ["B:B", 18], ["C:C", 16], ["D:D", 12], ["E:E", 22], ["F:F", 14], ["G:G", 18], ["H:H", 48]]) plan.getRange(col).format.columnWidth = width;

const summary = wb.worksheets.add("Daily Totals");
const summaryHeader = [["Date (Jalali)", "FC morning", "FC night", "Dispatch Mehrabad morning", "Dispatch Mehrabad night", "Dispatch Zarand morning", "Dispatch Zarand night", "HUB morning", "AS morning"]];
const dates = [...new Set(data.rows.map(x => x.date_jalali))];
const total = (date, dep, loc, shift) => data.rows.filter(x => x.date_jalali === date && x.department === dep && x.location === loc && x.shift === shift).reduce((a, x) => a + x.capacity, 0);
const summaryRows = dates.map(date => [date, total(date, "FC", "Mehrabad", "AM"), total(date, "FC", "Mehrabad", "PM"), total(date, "Dispatch", "Mehrabad", "AM"), total(date, "Dispatch", "Mehrabad", "PM"), total(date, "Dispatch", "Zarand", "AM"), total(date, "Dispatch", "Zarand", "PM"), total(date, "HUB", "Mehrabad", "AM"), total(date, "AS", "Mehrabad", "AM")]);
summary.getRange(`A1:I${summaryRows.length + 1}`).values = summaryHeader.concat(summaryRows);
summary.getRange("A1:I1").format = {fill: "#1F4E78", font: {bold: true, color: "#FFFFFF"}, horizontalAlignment: "center", verticalAlignment: "center"};
summary.getRange(`B2:I${summaryRows.length + 1}`).setNumberFormat("#,##0");
summary.getRange("A:I").format.wrapText = true;
summary.freezePanes.freezeRows(1);
for (const [col, width] of [["A:A", 16], ["B:I", 22]]) summary.getRange(col).format.columnWidth = width;

const notes = wb.worksheets.add("Read Me");
notes.getRange("A1:B8").values = [
  ["Item", "Value"],
  ["Source", "User-supplied plan images"],
  ["Date range", "1405/09/08 through 1405/09/14"],
  ["FC morning total", data.totals.FC_AM],
  ["FC night total", data.totals.FC_PM],
  ["Dispatch Mehrabad totals", `${data.totals.Dispatch_Mehrabad_AM} morning / ${data.totals.Dispatch_Mehrabad_PM} night`],
  ["Dispatch Zarand totals", `${data.totals.Dispatch_Zarand_AM} morning / ${data.totals.Dispatch_Zarand_PM} night`],
  ["Other totals", `${data.totals.HUB_AM} HUB morning / ${data.totals.AS_AM} AS morning`],
];
notes.getRange("A1:B1").format = {fill: "#70AD47", font: {bold: true, color: "#FFFFFF"}};
notes.getRange("A:B").format.wrapText = true;
notes.getRange("A:A").format.columnWidth = 28;
notes.getRange("B:B").format.columnWidth = 52;

wb.recalculate();
const errors = await wb.inspect({kind: "match", searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!|#SPILL!|#CALC!", options: {useRegex: true, maxResults: 100}, summary: "plan errors"});
console.log(errors.ndjson);
const exported = await SpreadsheetFile.exportXlsx(wb);
await exported.save(output);
console.log(`saved ${output}`);
