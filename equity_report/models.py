"""
Data passed between the report's providers, sections and renderers: plain dataclasses, no I/O.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional, Union

# Canonical names of the annual statement lines; every provider maps its own names onto these
REVENUE = "Revenue"
GROSS_PROFIT = "Gross profit"
OPERATING_INCOME = "Operating income"
NET_INCOME = "Net income"
DILUTED_EPS = "Diluted EPS"
EBITDA = "EBITDA"
OPERATING_CASH_FLOW = "Operating cash flow"
CAPEX = "Capital expenditure"  # negative: cash spent
FREE_CASH_FLOW = "Free cash flow"
TOTAL_ASSETS = "Total assets"
TOTAL_LIABILITIES = "Total liabilities"
TOTAL_DEBT = "Total debt"
CASH = "Cash and equivalents"
EQUITY = "Shareholders' equity"
COST_OF_REVENUE = "Cost of revenue"
RD_EXPENSE = "Research and development"
SGA_EXPENSE = "Selling, general and administrative"
PRETAX_INCOME = "Pretax income"
UNUSUAL_ITEMS = "Unusual items"  # one-time gains (+) and charges (-) as the source classifies them
INVENTORY = "Inventory"
RECEIVABLES = "Accounts receivable"
DILUTED_SHARES = "Diluted average shares"
STATEMENT_LINES = (REVENUE, COST_OF_REVENUE, GROSS_PROFIT, RD_EXPENSE, SGA_EXPENSE, OPERATING_INCOME, UNUSUAL_ITEMS,
                   PRETAX_INCOME, NET_INCOME, DILUTED_EPS, DILUTED_SHARES, EBITDA, OPERATING_CASH_FLOW, CAPEX,
                   FREE_CASH_FLOW, TOTAL_ASSETS, TOTAL_LIABILITIES, TOTAL_DEBT, CASH, INVENTORY, RECEIVABLES, EQUITY)

# Sections in the order a report shows them (see sections.py): the analysis frame, then market data and sources
DEFAULT_SECTIONS = ("summary", "overview", "industry_chain", "competition", "factors", "financials", "scenarios",
                    "valuation", "price", "price_suggestion", "news", "sources")


@dataclass
class CompanyProfile:
    symbol: str
    name: str
    sector: Optional[str] = None
    industry: Optional[str] = None
    country: Optional[str] = None
    employees: Optional[int] = None
    website: Optional[str] = None
    description: Optional[str] = None  # the company's own business description, as published by the source
    currency: Optional[str] = None  # of the share price (an ADR trades in USD ...)
    financial_currency: Optional[str] = None  # ... while its statements may be in another currency (KRW)
    exchange: Optional[str] = None
    market_cap: Optional[float] = None
    valuation: dict = field(default_factory=dict)  # ratio name -> value as published, e.g. {"Trailing P/E": 39.3}
    notes: list = field(default_factory=list)  # caveats about the data, e.g. ratios left out and why
    source: str = ""


@dataclass
class FinancialStatements:
    """
    Annual statement lines: {canonical line name: {fiscal year end: value}}; the full statements as published, for the
    Excel workbook ({statement name: {"periods": [dates], "rows": [(line, [values])]}}); and quarterly lines
    ({canonical line: {quarter end: value}}, e.g. revenue for seasonality).
    """
    lines: dict
    currency: Optional[str] = None
    source: str = ""
    tables: dict = field(default_factory=dict)
    quarterly: dict = field(default_factory=dict)

    def periods(self) -> list:
        """Fiscal year ends with any value, newest first."""
        return sorted({p for values in self.lines.values() for p in values}, reverse=True)

    def value(self, line: str, period: date) -> Optional[float]:
        return self.lines.get(line, {}).get(period)

    def is_empty(self) -> bool:
        return not any(self.lines.values())


@dataclass
class NewsItem:
    title: str
    published: Optional[datetime] = None
    publisher: str = ""
    link: str = ""
    summary: str = ""
    source: str = ""


@dataclass
class Peer:
    """A company in the same industry, with its figures as published (revenue in its own reporting currency)."""
    symbol: str
    name: str
    exchange: str = ""
    market_cap: Optional[float] = None  # in the trading currency
    currency: Optional[str] = None  # trading currency
    financial_currency: Optional[str] = None
    revenue: Optional[float] = None  # trailing twelve months
    revenue_usd: Optional[float] = None
    revenue_growth: Optional[float] = None
    gross_margin: Optional[float] = None
    operating_margin: Optional[float] = None
    net_margin: Optional[float] = None
    trailing_pe: Optional[float] = None
    is_company: bool = False


@dataclass
class PriceSuggestion:
    """Suggested purchase price and target selling price, e.g. from the terminal's algorithms or entered by hand."""
    entry: Optional[float]
    target: Optional[float]
    stop: Optional[float] = None
    action: Optional[str] = None  # "BUY" / "SELL" signal of the model, None when only price levels are given
    model: str = ""  # which algorithm produced it
    as_of: Optional[date] = None
    rationale: list = field(default_factory=list)  # how each number was obtained, one line each
    source: str = ""


@dataclass
class ReportOptions:
    sections: tuple = DEFAULT_SECTIONS
    include_price_suggestion: bool = True
    max_news: int = 10
    statement_years: int = 5
    price_history_years: int = 6  # covers the fiscal year ends of the valuation history
    max_peers: int = 8
    title: Optional[str] = None


@dataclass
class DataGap:
    """Data a report could not get, and why; shown in the report instead of filling the gap with anything else."""
    what: str
    source: str
    reason: str


# Content blocks of a section; renderers turn them into Markdown, HTML or Word
@dataclass
class Paragraph:
    text: str


@dataclass
class Subheading:
    text: str


@dataclass
class LinkItem:
    text: str
    url: str
    detail: str = ""


@dataclass
class BulletList:
    items: list  # str or LinkItem


@dataclass
class Table:
    headers: list
    rows: list  # list of lists of str
    caption: str = ""


@dataclass
class Note:
    text: str
    kind: str = "info"  # "info", "unavailable" or "ai"


@dataclass
class Image:
    """A picture (PNG), e.g. a chart; `name` is its file name when saved next to a Markdown report."""
    name: str
    data: bytes
    caption: str = ""


Block = Union[Paragraph, Subheading, BulletList, Table, Note, Image]


@dataclass
class ReportSection:
    key: str
    title: str
    blocks: list


@dataclass
class Report:
    symbol: str
    title: str
    company_name: str
    generated_at: datetime
    sections: list
    sources: list  # data sources actually used
    gaps: list  # DataGap
    facts: dict = field(default_factory=dict)  # the figures the summary is written from (ReportContext.facts())
    tables: dict = field(default_factory=dict)  # data tables for the Excel workbook: {sheet: (headers, rows)}
    context: object = field(default=None, repr=False)  # the ReportContext, to rebuild with answers pasted later

    def section(self, key: str) -> Optional[ReportSection]:
        return next((s for s in self.sections if s.key == key), None)
