from openpyxl.styles import Font, PatternFill


def write_sheet(sheet, columns: dict[str, str], rows: list[dict], rates: tuple[str, ...] = ()) -> None:
    sheet.append(list(columns.values()))
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="B300AD")
    rate_columns = [index for index, key in enumerate(columns, 1) if key in rates]
    for row in rows:
        sheet.append([row.get(key) for key in columns])
        for cell in sheet[sheet.max_row]:
            if cell.data_type == "f":
                cell.data_type = "s"
        for column in rate_columns:
            cell = sheet.cell(row=sheet.max_row, column=column)
            if cell.value is not None:
                cell.value /= 100
                cell.number_format = "0.0%"
    sheet.freeze_panes = "A2"
    for column in sheet.columns:
        width = min(45, max(12, max(len(str(cell.value or "")) for cell in column) + 2))
        sheet.column_dimensions[column[0].column_letter].width = width
