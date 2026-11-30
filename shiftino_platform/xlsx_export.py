from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter


def write_sheet(sheet, columns: dict[str, str], rows: list[dict], rates: tuple[str, ...] = ()) -> None:
    sheet.append(list(columns.values()))
    widths = [len(label) for label in columns.values()]
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="B300AD")
    rate_columns = {index for index, key in enumerate(columns, 1) if key in rates}
    for row_index, row in enumerate(rows, 2):
        sheet.append([row.get(key) for key in columns])
        for column in range(1, len(columns) + 1):
            cell = sheet.cell(row_index, column)
            if cell.data_type == "f":
                cell.data_type = "s"
            if column in rate_columns and cell.value is not None:
                cell.value /= 100
                cell.number_format = "0.0%"
            widths[column - 1] = max(widths[column - 1], len(str(cell.value or "")))
    sheet.freeze_panes = "A2"
    for column, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(column)].width = min(45, max(12, width + 2))
