"""
Everything gathered for one report, shared by its sections, and the facts handed to the summary writer.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import pandas as pd

from equity_report.analysis import price_stats, year_figures
from equity_report.models import CompanyProfile, FinancialStatements, PriceSuggestion, ReportOptions


@dataclass
class ReportContext:
    symbol: str
    options: ReportOptions
    profile: Optional[CompanyProfile] = None
    prices: Optional[pd.DataFrame] = None
    financials: Optional[FinancialStatements] = None
    news: list = field(default_factory=list)
    suggestion: Optional[PriceSuggestion] = None
    sources: dict = field(default_factory=dict)  # what -> source name that delivered it
    gaps: list = field(default_factory=list)  # DataGap: data that could not be had
    fallbacks: list = field(default_factory=list)  # DataGap: sources tried before the one that delivered
    extras: dict = field(default_factory=dict)  # data of add-on sections (e.g. a backtest), by key
    peers: list = field(default_factory=list)  # Peer: the company and its largest competitors
    fx_to_price: Optional[float] = None  # statement currency -> price currency, when they differ
    fx_series: Optional[pd.DataFrame] = None  # exchange rate (or dollar index) for the FX sensitivity
    fx_series_label: str = ""
    narrator: object = None
    ai_label: Optional[str] = None  # who writes the AI parts; None: no AI chosen
    ai_tasks: list = field(default_factory=list)  # AITask of each AI part, for answering by copy & paste
    ai_answers: dict = field(default_factory=dict)  # part key -> (text, error)
    workbook: dict = field(default_factory=dict)  # sheet name -> (headers, rows) for the Excel workbook
    _price_stats: Optional[dict] = None

    @property
    def price_currency(self) -> Optional[str]:
        """Currency of the share price, market value and price suggestion."""
        return self.profile.currency if self.profile else None

    @property
    def statement_currency(self) -> Optional[str]:
        """Currency of the financial statements, which can differ (an ADR in USD, statements in KRW)."""
        return (self.financials.currency if self.financials else None) or \
            (self.profile.financial_currency if self.profile else None)

    @property
    def company_name(self) -> str:
        return self.profile.name if self.profile else self.symbol

    def price_stats(self) -> Optional[dict]:
        if self._price_stats is None and self.prices is not None and not self.prices.empty:
            self._price_stats = price_stats(self.prices)
        return self._price_stats

    def gaps_for(self, what: str) -> list:
        return [g for g in self.gaps if g.what == what]

    def news_titles(self, limit: int = 8) -> list:
        return [f"{n.published:%Y-%m-%d} {n.title}" if n.published else n.title for n in self.news[:limit]]

    def profile_facts(self) -> dict:
        p = self.profile
        if p is None:
            return {"symbol": self.symbol}
        return {k: v for k, v in (("name", p.name), ("symbol", p.symbol), ("sector", p.sector), ("industry", p.industry),
                                  ("country", p.country), ("employees", p.employees), ("description", p.description),
                                  ("market_cap", p.market_cap), ("price_currency", p.currency),
                                  ("statement_currency", self.statement_currency)) if v is not None}

    def facts(self) -> dict:
        """The report's data as plain values: the only input of the summary writer."""
        facts = {"symbol": self.symbol, "company": self.company_name, "price_currency": self.price_currency}
        if self.profile:
            p = self.profile
            facts["profile"] = {k: v for k, v in (("sector", p.sector), ("industry", p.industry), ("country", p.country),
                                                  ("employees", p.employees), ("market_cap", p.market_cap),
                                                  ("currency", p.currency)) if v is not None}
            if p.valuation:
                facts["valuation"] = dict(p.valuation)
        stats = self.price_stats()
        if stats:
            facts["price"] = {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in stats.items()}
        if self.financials and not self.financials.is_empty():
            latest = self.financials.periods()[0]
            figures = year_figures(self.financials, latest)
            figures["period"] = latest.isoformat()
            facts["financials"] = {"currency": self.statement_currency, **{k: v for k, v in figures.items() if v is not None}}
        if self.suggestion:
            s = self.suggestion
            facts["price_suggestion"] = {"model": s.model, "action": s.action, "entry": s.entry, "target": s.target,
                                         "stop": s.stop, "as_of": s.as_of.isoformat() if s.as_of else None}
        if self.news:
            facts["news"] = [{"title": n.title, "publisher": n.publisher,
                              "published": n.published.isoformat(timespec="minutes") if n.published else None}
                             for n in self.news]
        for key, data in self.extras.items():
            if isinstance(data, dict) and data.get("facts"):
                facts[key] = data["facts"]
        if self.gaps:
            facts["not_available"] = sorted({g.what for g in self.gaps})
        return facts
