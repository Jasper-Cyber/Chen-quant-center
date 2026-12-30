"""
The report's data as an Excel workbook: key figures, the full statements as published, the valuation history,
competitors, factors and scenarios, one sheet each.
"""
from __future__ import annotations

from pathlib import Path

SHEET_ORDER = ("Key figures", "Income statement", "Balance sheet", "Cash flow", "Valuation history", "Factors",
               "Competitors", "Scenarios")


def save_workbook(report, path) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    book = Workbook()
    info = book.active
    info.title = "About"
    info.append([report.title])
    info["A1"].font = Font(bold=True, size=13)
    info.append([f"Generated {report.generated_at:%Y-%m-%d %H:%M}"])
    info.append([f"Data: {', '.join(report.sources) if report.sources else 'none'}"])
    info.append(["Figures as published by the sources; money amounts in the reporting currency of each company, "
                 "ratios as fractions (0.25 = 25%)."])
    info.column_dimensions["A"].width = 110

    names = [n for n in SHEET_ORDER if n in report.tables] + [n for n in report.tables if n not in SHEET_ORDER]
    header_fill = PatternFill("solid", fgColor="E2E8F0")
    for name in names:
        headers, rows = report.tables[name]
        sheet = book.create_sheet(name[:31])
        sheet.append(list(headers))
        for cell in sheet[1]:
            cell.font = Font(bold=True)
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")
        for row in rows:
            sheet.append([v if v is None or isinstance(v, (int, float, str)) else str(v) for v in row])
        sheet.freeze_panes = "B2"
        for col in range(1, len(headers) + 1):
            width = max(len(str(sheet.cell(r, col).value or "")) for r in range(1, min(sheet.max_row, 200) + 1))
            sheet.column_dimensions[get_column_letter(col)].width = min(max(12, width + 2), 60)
        for row in sheet.iter_rows(min_row=2, min_col=2):
            for cell in row:
                if isinstance(cell.value, float):
                    cell.number_format = "#,##0.00" if abs(cell.value) < 1000 else "#,##0"
    book.save(path)
    return path
