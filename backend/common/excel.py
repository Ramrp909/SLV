"""Excel export utilities.

Reusable ``ExcelExporter`` for reports and list exports. Writes ``decimal.Decimal``
values directly (openpyxl stores them as numeric cells) and never converts them
through float. Returns ``.xlsx`` bytes and/or a Django ``FileResponse`` helper
with the spreadsheet content type and a ``Content-Disposition: attachment``
header.
"""

from dataclasses import dataclass, field
from io import BytesIO
from typing import Any

from django.http import FileResponse
from openpyxl import Workbook

XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@dataclass
class SheetSpec:
    """Specification for a single worksheet.

    ``columns`` is the header row. ``rows`` is a list of rows, each row a list of
    cell values in column order. Cell values may be ``str``, ``int``,
    ``decimal.Decimal``, ``bool`` or ``None``.
    """

    title: str
    columns: list[str]
    rows: list[list[Any]] = field(default_factory=list)


class ExcelExporter:
    """Build an .xlsx workbook from sheet specifications.

    Example::

        exporter = ExcelExporter()
        exporter.add_sheet(
            "Products",
            ["product_code", "company", "qty_on_hand"],
            [["P1", "Berger", Decimal("4")]],
        )
        response = exporter.to_file_response("products.xlsx")
    """

    def __init__(self, sheets: list[SheetSpec] | None = None) -> None:
        self.sheets: list[SheetSpec] = [
            SheetSpec(s.title, list(s.columns), [list(r) for r in s.rows]) for s in (sheets or [])
        ]

    def add_sheet(self, title: str, columns: list[str], rows: list[list[Any]]) -> None:
        """Append a worksheet with the given header row and data rows."""
        self.sheets.append(
            SheetSpec(title=title, columns=list(columns), rows=[list(row) for row in rows])
        )

    def to_bytes(self) -> bytes:
        """Serialize the workbook to ``.xlsx`` bytes."""
        wb = Workbook()
        first = True
        for spec in self.sheets:
            ws = wb.active if first else wb.create_sheet(spec.title)
            first = False
            ws.title = spec.title
            ws.append(list(spec.columns))
            for row in spec.rows:
                ws.append(list(row))
        buffer = BytesIO()
        wb.save(buffer)
        return buffer.getvalue()

    def to_file_response(self, filename: str = "export.xlsx") -> FileResponse:
        """Return a ``FileResponse`` delivering the workbook as an attachment."""
        content = self.to_bytes()
        response = FileResponse(
            BytesIO(content),
            as_attachment=True,
            filename=filename,
        )
        response["Content-Type"] = XLSX_CONTENT_TYPE
        return response
