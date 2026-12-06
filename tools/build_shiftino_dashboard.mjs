import fs from "node:fs/promises";
import {FileBlob, SpreadsheetFile} from "@oai/artifact-tool";

const normalizedPath = process.argv[2];
const outputPath = process.argv[3];
const data = JSON.parse(await fs.readFile(normalizedPath, "utf8"));
const wb = await SpreadsheetFile.importXlsx(await FileBlob.load("C:/ShiftiNo/shifts-template (3).xlsx"));
const dashboard = wb.worksheets.getItem("Worksheet");
dashboard.name = "Dashboard";
dashboard.getRange("A1:Z500").clear({applyTo: "all"});

const toExcelDate = iso => new Date(`${iso}T12:00:00Z`);
const minDate = data.date_from;
const maxDate = data.date_to;
const baseUrl = "https://shiftino.snappshop.ir/admin/shifts/";

dashboard.getRange("A1:J1").merge();
dashboard.getRange("A1").values = [["Shiftino capacity control panel"]];
dashboard.getRange("A1:J1").format = {fill: "#203864", font: {bold: true, color: "#FFFFFF", size: 16}, horizontalAlignment: "center", verticalAlignment: "center"};
dashboard.getRange("A2:B5").values = [
  ["Date from", toExcelDate(minDate)],
  ["Date to", toExcelDate(maxDate)],
  ["Fetched records", data.records_read],
  ["Link base", baseUrl],
];
dashboard.getRange("A2:A5").format = {fill: "#D9EAF7", font: {bold: true, color: "#1F1F1F"}};
dashboard.getRange("B2:B3").setNumberFormat("yyyy-mm-dd");
dashboard.getRange("B2:B3").format = {fill: "#FFF2CC", font: {bold: true}};
dashboard.getRange("A7:D7").values = [["Total plan", "Total reserved", "Active open capacity", "Fulfillment"]];
dashboard.getRange("A8:D8").formulas = [[
  `=SUMIFS('Plan vs Actual'!$E$2:$E$${data.summary.length + 1},'Plan vs Actual'!$A$2:$A$${data.summary.length + 1},">="&$B$2,'Plan vs Actual'!$A$2:$A$${data.summary.length + 1},"<="&$B$3)`,
  `=SUMIFS('Plan vs Actual'!$F$2:$F$${data.summary.length + 1},'Plan vs Actual'!$A$2:$A$${data.summary.length + 1},">="&$B$2,'Plan vs Actual'!$A$2:$A$${data.summary.length + 1},"<="&$B$3)`,
  `=SUMIFS('Plan vs Actual'!$G$2:$G$${data.summary.length + 1},'Plan vs Actual'!$A$2:$A$${data.summary.length + 1},">="&$B$2,'Plan vs Actual'!$A$2:$A$${data.summary.length + 1},"<="&$B$3)`,
  "=IFERROR(B8/A8,0)",
]];
dashboard.getRange("A7:D7").format = {fill: "#7030A0", font: {bold: true, color: "#FFFFFF"}, horizontalAlignment: "center"};
dashboard.getRange("A8:D8").format = {fill: "#E4DFEC", font: {bold: true, size: 14}, horizontalAlignment: "center"};
dashboard.getRange("A8:C8").setNumberFormat("#,##0");
dashboard.getRange("D8").setNumberFormat("0%");

const detailHeader = [["Date", "Department", "Location", "Shift", "Plan", "Reserved", "Active open", "Fulfillment", "In selected range"]];
const detailRows = data.summary.map(x => [toExcelDate(x.date), x.department, x.location_code, x.shift_code, x.plan, x.reserved, x.active_available, x.fulfillment, null]);
const detailStart = 11;
dashboard.getRange(`A${detailStart}:I${detailStart + detailRows.length}`).values = detailHeader.concat(detailRows);
dashboard.getRange(`I${detailStart + 1}:I${detailStart + detailRows.length}`).formulas = detailRows.map((_, i) => [`=IF(AND(A${detailStart + 1 + i}>=$B$2,A${detailStart + 1 + i}<=$B$3),"Show","Outside")`]);
dashboard.getRange(`A${detailStart}:I${detailStart}`).format = {fill: "#5B9BD5", font: {bold: true, color: "#FFFFFF"}, horizontalAlignment: "center"};
dashboard.getRange(`A${detailStart + 1}:A${detailStart + detailRows.length}`).setNumberFormat("yyyy-mm-dd");
dashboard.getRange(`E${detailStart + 1}:G${detailStart + detailRows.length}`).setNumberFormat("#,##0");
dashboard.getRange(`H${detailStart + 1}:H${detailStart + detailRows.length}`).setNumberFormat("0%");
dashboard.getRange(`A${detailStart}:I${detailStart + detailRows.length}`).format.wrapText = true;
dashboard.getRange(`A${detailStart}:I${detailStart + detailRows.length}`).format.autofitRows();
dashboard.freezePanes.freezeRows(detailStart);

const raw = wb.worksheets.add("Panel Raw");
const rawHeader = [["Shift link", "Task", "Title", "Start", "End", "Total capacity", "Booked", "Remaining capacity", "Status", "Canceled", "Shift ID", "Exact URL"]];
const rawRows = data.raw.map((x, i) => [null, x.task, x.title, x.start, x.end, x.capacity, x.booked, x.canceled ? null : Math.max(0, (x.capacity || 0) - (x.booked || 0)), x.canceled ? "Canceled" : x.active ? "Active" : "Inactive", x.canceled || "", x.id, `${baseUrl}${x.id}`]);
raw.getRange(`A1:L${rawRows.length + 1}`).values = rawHeader.concat(rawRows);
raw.getRange(`A2:A${rawRows.length + 1}`).formulas = data.raw.map((x, i) => [`=HYPERLINK("${baseUrl}${x.id}","${x.id}")`]);
raw.getRange("A1:L1").format = {fill: "#1F4E78", font: {bold: true, color: "#FFFFFF"}, horizontalAlignment: "center"};
raw.getRange(`F2:H${rawRows.length + 1}`).setNumberFormat("#,##0");
raw.getRange("A:L").format.wrapText = true;
raw.freezePanes.freezeRows(1);
for (const [col, width] of [["A:A", 20], ["B:B", 22], ["C:C", 34], ["D:E", 20], ["F:H", 14], ["I:J", 14], ["K:K", 18], ["L:L", 55]]) raw.getRange(col).format.columnWidth = width;

const summary = wb.worksheets.add("Plan vs Actual");
const summaryHeader = [["Date", "Department", "Location", "Shift", "Plan", "Reserved (all statuses)", "Active open capacity", "Fulfillment %", "Raw shift count", "Rule"]];
const summaryRows = data.summary.map(x => [toExcelDate(x.date), x.department, x.location_code, x.shift_code, x.plan, x.reserved, x.active_available, x.fulfillment, x.raw_shift_count, "Reserved across active and inactive records, open capacity from active records only"]);
summary.getRange(`A1:J${summaryRows.length + 1}`).values = summaryHeader.concat(summaryRows);
summary.getRange("A1:J1").format = {fill: "#7030A0", font: {bold: true, color: "#FFFFFF"}, horizontalAlignment: "center"};
summary.getRange(`A2:A${summaryRows.length + 1}`).setNumberFormat("yyyy-mm-dd");
summary.getRange(`E2:G${summaryRows.length + 1}`).setNumberFormat("#,##0");
summary.getRange(`H2:H${summaryRows.length + 1}`).setNumberFormat("0%");
summary.getRange("A:J").format.wrapText = true;
summary.freezePanes.freezeRows(1);
for (const [col, width] of [["A:A", 14], ["B:B", 22], ["C:D", 12], ["E:G", 16], ["H:I", 14], ["J:J", 64]]) summary.getRange(col).format.columnWidth = width;

const links = wb.worksheets.add("Shift Links");
const linkRows = data.raw.map(x => [null, x.id, x.task, x.title, x.start, x.canceled ? "Canceled" : x.active ? "Active" : "Inactive", x.capacity, x.booked, x.canceled ? null : Math.max(0, (x.capacity || 0) - (x.booked || 0)), `${baseUrl}${x.id}`]);
links.getRange(`A1:J${linkRows.length + 1}`).values = [["Open shift", "Shift ID", "Task", "Title", "Start", "Status", "Capacity", "Booked", "Open", "Exact URL"]].concat(linkRows);
links.getRange(`A2:A${linkRows.length + 1}`).formulas = data.raw.map(x => [`=HYPERLINK("${baseUrl}${x.id}","Open shift")`]);
links.getRange("A1:J1").format = {fill: "#70AD47", font: {bold: true, color: "#FFFFFF"}, horizontalAlignment: "center"};
links.getRange(`G2:I${linkRows.length + 1}`).setNumberFormat("#,##0");
links.getRange("A:J").format.wrapText = true;
links.freezePanes.freezeRows(1);
for (const [col, width] of [["A:A", 18], ["B:B", 18], ["C:C", 22], ["D:D", 34], ["E:E", 20], ["F:F", 14], ["G:I", 12], ["J:J", 55]]) links.getRange(col).format.columnWidth = width;

const finalTable = wb.worksheets.add("Final Table");
const persianDate = date => new Intl.DateTimeFormat("fa-IR-u-ca-persian", {day: "numeric", month: "long"}).format(toExcelDate(date));
const finalHeader = [["تاریخ شمسی", "تاریخ میلادی", "FC صبح", "FC شب", "دیسپچ مهرآباد صبح", "دیسپچ مهرآباد شب", "دیسپچ زرند صبح", "دیسپچ زرند شب", "هاب"]];
const findSummary = (date, department, location, shift) => data.summary.find(x => x.date === date && x.department === department && x.location_code === location && x.shift_code === shift);
const compact = x => x ? `${x.plan}/${x.reserved}/${x.active_available}/${Math.round(x.fulfillment * 100)}%` : "-";
const finalDates = [...new Set(data.summary.map(x => x.date))].sort();
const finalRows = finalDates.map(date => [persianDate(date), date, compact(findSummary(date, "FC", "Mehrabad", "AM")), compact(findSummary(date, "FC", "Mehrabad", "PM")), compact(findSummary(date, "Dispatch", "Mehrabad", "AM")), compact(findSummary(date, "Dispatch", "Mehrabad", "PM")), compact(findSummary(date, "Dispatch", "Zarand", "AM")), compact(findSummary(date, "Dispatch", "Zarand", "PM")), compact(findSummary(date, "HUB", "Mehrabad", "AM"))]);
finalTable.getRange(`A1:I${finalRows.length + 1}`).values = finalHeader.concat(finalRows);
finalTable.getRange("A1:I1").format = {fill: "#7030A0", font: {bold: true, color: "#FFFFFF"}, horizontalAlignment: "center", verticalAlignment: "center"};
finalTable.getRange("A:I").format.wrapText = true;
finalTable.freezePanes.freezeRows(1);
for (const [col, width] of [["A:A", 16], ["B:B", 16], ["C:I", 23]]) finalTable.getRange(col).format.columnWidth = width;

const chartData = dashboard.getRange(`K11:N${10 + data.summary.length}`);
const chartRows = data.summary.map(x => [x.date, x.plan, x.reserved, x.active_available]);
dashboard.getRange(`K11:N${11 + chartRows.length}`).values = [["Date", "Plan", "Reserved", "Active open"]].concat(chartRows);
dashboard.getRange(`L12:N${11 + chartRows.length}`).setNumberFormat("#,##0");
const chart = dashboard.charts.add("bar", dashboard.getRange(`K11:N${11 + chartRows.length}`));
chart.title = "Plan, reserved and active open capacity";
chart.setPosition("K2", "T20");
chart.legend = {position: "top"};

wb.recalculate();
const errors = await wb.inspect({kind: "match", searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!|#SPILL!|#CALC!", options: {useRegex: true, maxResults: 100}, summary: "dashboard formula errors"});
console.log(errors.ndjson);
const exported = await SpreadsheetFile.exportXlsx(wb);
await exported.save(outputPath);
console.log(`saved ${outputPath}`);
