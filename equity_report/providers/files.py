"""
Data the user imports from files: annual figures from a CSV table, news from a CSV or JSON file.
"""
from __future__ import annotations

import csv
import json
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from equity_report.models import FinancialStatements, NewsItem, STATEMENT_LINES
from equity_report.providers.base import ProviderError
from equity_report.providers.yahoo import YAHOO_LINES

# Line names accepted in a CSV file: the report's own names and Yahoo's, in any letter case
_LINE_NAMES = {name.lower(): name for name in STATEMENT_LINES}
_LINE_NAMES.update({row.lower(): line for line, rows in YAHOO_LINES.items() for row in rows})


def _period(text: str) -> date:
    text = text.strip()
    return date(int(text), 12, 31) if len(text) == 4 and text.isdigit() else date.fromisoformat(text)


def _when(text) -> Optional[datetime]:
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text).strip())
    except ValueError:
        return None


class CsvFinancials:
    """
    Annual figures from a CSV file: the first column names the line, every other column is a fiscal year end
    (YYYY-MM-DD, or YYYY for 31 December). Example:

        Line,2025-09-30,2024-09-30
        Revenue,416161000000,391035000000
        Net income,112010000000,93736000000

    Line names: Revenue, Gross profit, Operating income, Net income, Diluted EPS, EBITDA, Operating cash flow,
    Capital expenditure, Free cash flow, Total assets, Total liabilities, Total debt, Cash and equivalents,
    Shareholders' equity (Yahoo's names such as "Total Revenue" work too). A file applies to every symbol it is used
    for, unless a symbols set is given.
    """
    name = "CSV file"

    def __init__(self, path, currency: Optional[str] = None, symbols=None):
        self.path = Path(path)
        self.currency = currency
        self.symbols = {s.upper() for s in symbols} if symbols else None
        self.name = f"CSV file {self.path.name}"

    def financials(self, symbol: str) -> Optional[FinancialStatements]:
        if self.symbols is not None and symbol.upper() not in self.symbols:
            return None
        try:
            with self.path.open(newline="", encoding="utf-8-sig") as f:
                rows = list(csv.reader(f))
        except OSError as e:
            raise ProviderError(f"could not read {self.path}: {e}") from e
        if len(rows) < 2:
            return None
        try:
            periods = [_period(cell) for cell in rows[0][1:]]
        except ValueError as e:
            raise ProviderError(f"{self.path.name}: the header must list fiscal year ends ({e})") from e
        lines, unknown = {}, []
        for row in rows[1:]:
            if not row or not row[0].strip():
                continue
            line = _LINE_NAMES.get(row[0].strip().lower())
            if line is None:
                unknown.append(row[0].strip())
                continue
            values = {}
            for period, cell in zip(periods, row[1:]):
                cell = cell.strip().replace(",", "")
                if cell:
                    try:
                        values[period] = float(cell)
                    except ValueError:
                        raise ProviderError(f"{self.path.name}: '{row[0]}' has a value that is not a number: {cell}")
            if values:
                lines[line] = values
        if unknown and not lines:
            raise ProviderError(f"{self.path.name}: no known line names (found {', '.join(unknown[:5])})")
        return FinancialStatements(lines=lines, currency=self.currency, source=self.name) if lines else None


class FileNews:
    """
    News from a file: CSV with the columns title, published, publisher, link, summary (title required), or JSON with a
    list of objects with the same keys. A "symbol" column/key limits an item to that stock.
    """

    def __init__(self, path):
        self.path = Path(path)
        self.name = f"news file {self.path.name}"

    def _records(self) -> list:
        try:
            if self.path.suffix.lower() == ".json":
                data = json.loads(self.path.read_text(encoding="utf-8-sig"))
                return data if isinstance(data, list) else data.get("news", [])
            with self.path.open(newline="", encoding="utf-8-sig") as f:
                return list(csv.DictReader(f))
        except (OSError, ValueError) as e:
            raise ProviderError(f"could not read {self.path}: {e}") from e

    def news(self, symbol: str, limit: int) -> list:
        items = []
        for record in self._records():
            record = {str(k).strip().lower(): v for k, v in record.items()}
            if record.get("symbol") and str(record["symbol"]).upper() != symbol.upper():
                continue
            title = str(record.get("title") or "").strip()
            if title:
                items.append(NewsItem(title=title, published=_when(record.get("published")),
                                      publisher=str(record.get("publisher") or ""), link=str(record.get("link") or ""),
                                      summary=str(record.get("summary") or ""), source=self.name))
        items.sort(key=lambda n: n.published or datetime.min, reverse=True)
        return items[:limit]
