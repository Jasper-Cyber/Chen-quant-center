"""
Yahoo Finance (through yfinance): company profile and valuation ratios, daily prices, annual statements and news.
"""
from __future__ import annotations

import math
import warnings
from datetime import datetime
from typing import Callable, Optional

import pandas as pd

from equity_report.models import (CASH, CAPEX, COST_OF_REVENUE, CompanyProfile, DILUTED_EPS, DILUTED_SHARES, EBITDA,
                                  EQUITY, FREE_CASH_FLOW, FinancialStatements, GROSS_PROFIT, INVENTORY, NET_INCOME,
                                  NewsItem, OPERATING_CASH_FLOW, OPERATING_INCOME, PRETAX_INCOME, Peer, RD_EXPENSE,
                                  RECEIVABLES, REVENUE, SGA_EXPENSE, TOTAL_ASSETS, TOTAL_DEBT, TOTAL_LIABILITIES,
                                  UNUSUAL_ITEMS)
from equity_report.providers.base import ProviderError

# Yahoo's statement rows for each canonical line, in order of preference
YAHOO_LINES = {
    REVENUE: ("Total Revenue", "Operating Revenue"),
    COST_OF_REVENUE: ("Cost Of Revenue", "Reconciled Cost Of Revenue"),
    RD_EXPENSE: ("Research And Development",),
    SGA_EXPENSE: ("Selling General And Administration",),
    PRETAX_INCOME: ("Pretax Income",),
    UNUSUAL_ITEMS: ("Total Unusual Items", "Total Unusual Items Excluding Goodwill"),
    DILUTED_SHARES: ("Diluted Average Shares",),
    INVENTORY: ("Inventory",),
    RECEIVABLES: ("Accounts Receivable", "Receivables"),
    GROSS_PROFIT: ("Gross Profit",),
    OPERATING_INCOME: ("Operating Income",),
    NET_INCOME: ("Net Income", "Net Income Common Stockholders"),
    DILUTED_EPS: ("Diluted EPS",),
    EBITDA: ("EBITDA",),
    OPERATING_CASH_FLOW: ("Operating Cash Flow",),
    CAPEX: ("Capital Expenditure",),
    FREE_CASH_FLOW: ("Free Cash Flow",),
    TOTAL_ASSETS: ("Total Assets",),
    TOTAL_LIABILITIES: ("Total Liabilities Net Minority Interest",),
    TOTAL_DEBT: ("Total Debt",),
    CASH: ("Cash And Cash Equivalents",),
    EQUITY: ("Stockholders Equity",),
}
# Valuation ratios Yahoo publishes for a stock: report label -> quote field
YAHOO_VALUATION = (
    ("Trailing P/E", "trailingPE"),
    ("Forward P/E", "forwardPE"),
    ("Price / sales (TTM)", "priceToSalesTrailing12Months"),
    ("Price / book", "priceToBook"),
    ("EV / EBITDA", "enterpriseToEbitda"),
    ("Enterprise value", "enterpriseValue"),
    ("Dividend yield (TTM)", "trailingAnnualDividendYield"),
    ("Beta", "beta"),
    ("Analysts' mean target price", "targetMeanPrice"),
    ("Analysts' recommendation", "recommendationKey"),
)
# Statements in the Excel workbook, in the order of yfinance's frames
STATEMENT_NAMES = ("Income statement", "Balance sheet", "Cash flow")
# Over-the-counter quotes (mostly foreign shares also listed as ADRs) are left out of the competitor list
OTC_EXCHANGES = ("PNK", "OQB", "OQX", "OEM", "OID", "OGM")
# Ratios Yahoo computes from the share price together with statement figures: wrong when the two are in different
# currencies (an ADR priced in USD of a company reporting in KRW showed an enterprise value of -$97.78T)
MIXED_CURRENCY_RATIOS = ("Price / sales (TTM)", "EV / EBITDA", "Enterprise value", "Dividend yield (TTM)")


def default_yahoo_symbol(symbol: str) -> str:
    """BRK.B -> BRK-B: Yahoo writes share classes with a dash."""
    return symbol.upper().strip().replace(".", "-")


def _number(value) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


class YahooFinance:
    """Company profile, daily prices and annual statements of a stock from Yahoo Finance."""
    name = "Yahoo Finance"

    def __init__(self, symbol_map: Callable[[str], str] = default_yahoo_symbol):
        self.symbol_map = symbol_map
        self._tickers = {}

    def _ticker(self, symbol: str):
        import yfinance as yf
        key = self.symbol_map(symbol)
        if key not in self._tickers:
            self._tickers[key] = yf.Ticker(key)
        return self._tickers[key]

    def profile(self, symbol: str) -> Optional[CompanyProfile]:
        try:
            info = self._ticker(symbol).info or {}
        except Exception as e:
            raise ProviderError(f"could not read the company profile: {e}") from e
        name = info.get("longName") or info.get("shortName")
        if not name:
            return None
        valuation = {}
        for label, key in YAHOO_VALUATION:
            value = info.get(key)
            if isinstance(value, str) and value and value != "none":
                valuation[label] = value
            elif _number(value) is not None:
                valuation[label] = _number(value)
        notes = []
        currency, financial_currency = info.get("currency"), info.get("financialCurrency")
        if currency and financial_currency and currency != financial_currency:
            dropped = [label for label in MIXED_CURRENCY_RATIOS if valuation.pop(label, None) is not None]
            notes.append(f"The shares trade in {currency} while the company reports in {financial_currency}."
                         + (f" {', '.join(dropped)} are left out: Yahoo Finance calculates them from both, which mixes "
                            f"the two currencies." if dropped else ""))
        employees = _number(info.get("fullTimeEmployees"))
        return CompanyProfile(
            symbol=symbol.upper(), name=name, sector=info.get("sector"), industry=info.get("industry"),
            country=info.get("country"), employees=int(employees) if employees else None, website=info.get("website"),
            description=info.get("longBusinessSummary"), currency=info.get("currency"),
            financial_currency=info.get("financialCurrency") or info.get("currency"),
            exchange=info.get("fullExchangeName") or info.get("exchange"), market_cap=_number(info.get("marketCap")),
            valuation=valuation, notes=notes, source=self.name)

    def price_history(self, symbol: str, years: int) -> Optional[pd.DataFrame]:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                df = self._ticker(symbol).history(period=f"{max(1, int(years))}y", interval="1d", auto_adjust=False,
                                                  actions=False)
        except Exception as e:
            raise ProviderError(f"could not download daily prices: {e}") from e
        if df is None or df.empty:
            return None
        df = df.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]]
        df = df[df["close"].notna()]
        if getattr(df.index, "tz", None) is not None:
            df.index = df.index.tz_localize(None)
        return df

    def financials(self, symbol: str) -> Optional[FinancialStatements]:
        ticker = self._ticker(symbol)
        try:
            frames = [ticker.income_stmt, ticker.balance_sheet, ticker.cashflow]
        except Exception as e:
            raise ProviderError(f"could not read the financial statements: {e}") from e
        lines = {}
        for line, rows in YAHOO_LINES.items():
            for frame in frames:
                row = next((r for r in rows if frame is not None and r in frame.index), None)
                if row is None:
                    continue
                values = {pd.Timestamp(col).date(): _number(v) for col, v in frame.loc[row].items()}
                values = {period: v for period, v in values.items() if v is not None}
                if values:
                    lines[line] = values
                    break
        if not lines:
            return None
        tables = {}
        for name, frame in zip(STATEMENT_NAMES, frames):
            if frame is None or frame.empty:
                continue
            periods = [pd.Timestamp(col).date() for col in frame.columns]
            rows = [(str(label), [_number(v) for v in values]) for label, values in frame.iterrows()]
            rows = [(label, values) for label, values in rows if any(v is not None for v in values)]
            tables[name] = {"periods": periods, "rows": rows}
        quarterly = {}
        try:
            q = ticker.quarterly_income_stmt
            if q is not None and "Total Revenue" in q.index:
                values = {pd.Timestamp(col).date(): _number(v) for col, v in q.loc["Total Revenue"].items()}
                quarterly[REVENUE] = {d: v for d, v in values.items() if v is not None}
        except Exception:
            pass
        currency = None
        try:
            currency = (ticker.info or {}).get("financialCurrency")
        except Exception:
            pass
        return FinancialStatements(lines=lines, currency=currency, source=self.name, tables=tables, quarterly=quarterly)

    def market_series(self, symbol: str, years: int) -> Optional[pd.DataFrame]:
        """Daily closes of a market series such as an exchange rate ("KRW=X") or the dollar index ("DX-Y.NYB")."""
        import yfinance as yf
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                df = yf.Ticker(symbol).history(period=f"{max(1, int(years))}y", interval="1d", auto_adjust=False,
                                               actions=False)
        except Exception as e:
            raise ProviderError(f"could not download {symbol}: {e}") from e
        if df is None or df.empty:
            return None
        df = df.rename(columns=str.lower)[["close"]].dropna()
        if getattr(df.index, "tz", None) is not None:
            df.index = df.index.tz_localize(None)
        return df

    def fx_rate(self, from_currency: str, to_currency: str) -> Optional[float]:
        """How many units of to_currency one unit of from_currency buys now (through the US dollar)."""
        return fx_rate(from_currency, to_currency)


class YahooNews:
    """Recent news articles Yahoo Finance tags with the stock (headline, publisher, time and link)."""
    name = "Yahoo Finance news"

    def __init__(self, symbol_map: Callable[[str], str] = default_yahoo_symbol):
        self.symbol_map = symbol_map

    def news(self, symbol: str, limit: int) -> list:
        import yfinance as yf
        query = self.symbol_map(symbol)
        try:
            raw = yf.Search(query, max_results=1, news_count=max(1, limit), timeout=15).news or []
        except Exception as e:
            raise ProviderError(f"could not read news: {e}") from e
        items = []
        for article in raw:
            title, link = (article.get("title") or "").strip(), article.get("link") or ""
            if not title:
                continue
            published = article.get("providerPublishTime")
            items.append((query in (article.get("relatedTickers") or []), NewsItem(
                title=title, link=link, publisher=article.get("publisher") or "",
                published=datetime.fromtimestamp(published) if isinstance(published, (int, float)) else None,
                source=self.name)))
        # Articles tagged with the stock first; without any, the search results as they are
        tagged = [item for is_tagged, item in items if is_tagged]
        chosen = tagged or [item for _, item in items]
        chosen.sort(key=lambda n: n.published or datetime.min, reverse=True)
        return chosen[:limit]


_usd_rates = {}  # currency -> units per US dollar


def units_per_usd(currency: str) -> Optional[float]:
    """Units of a currency per US dollar now, from Yahoo Finance ("KRW=X")."""
    currency = (currency or "USD").upper()
    if currency == "USD":
        return 1.0
    if currency not in _usd_rates:
        import yfinance as yf
        try:
            _usd_rates[currency] = _number(yf.Ticker(f"{currency}=X").fast_info["lastPrice"])
        except Exception:
            _usd_rates[currency] = None
    return _usd_rates[currency]


def fx_rate(from_currency: str, to_currency: str) -> Optional[float]:
    """Units of to_currency per unit of from_currency; None if a rate is not available."""
    if (from_currency or "USD").upper() == (to_currency or "USD").upper():
        return 1.0
    a, b = units_per_usd(from_currency), units_per_usd(to_currency)
    return b / a if a and b else None


class YahooPeers:
    """
    Competitors: the largest companies in the stock's industry in Yahoo Finance's screener (US listings, over-the-
    counter quotes left out), with their revenue, growth and margins as Yahoo publishes them.
    """
    name = "Yahoo Finance screener"

    def __init__(self, symbol_map: Callable[[str], str] = default_yahoo_symbol):
        self.symbol_map = symbol_map

    def peers(self, symbol: str, profile, limit: int) -> list:
        import yfinance as yf
        from yfinance import EquityQuery
        if profile is None or not profile.industry:
            return []
        own = self.symbol_map(symbol)
        query = EquityQuery("and", [EquityQuery("eq", ["region", "us"]),
                                    EquityQuery("eq", ["industry", profile.industry.replace(" - ", "\u2014")])])
        try:
            quotes = yf.screen(query, size=max(25, limit * 3), offset=0, sortField="intradaymarketcap",
                               sortAsc=False).get("quotes", [])
        except Exception as e:
            raise ProviderError(f"could not read the industry list: {e}") from e
        chosen = [q for q in quotes if q.get("symbol") == own or q.get("exchange") not in OTC_EXCHANGES][:limit]
        if own not in {q.get("symbol") for q in chosen}:
            mine = next((q for q in quotes if q.get("symbol") == own), None)
            if mine is not None:
                chosen = chosen[:limit - 1] + [mine]
        if not chosen:
            return []
        try:
            from yahooquery import Ticker as YQTicker
            financial = YQTicker([q["symbol"] for q in chosen], asynchronous=True).financial_data
        except Exception:
            financial = {}
        peers = []
        for q in chosen:
            data = financial.get(q["symbol"]) if isinstance(financial, dict) else None
            data = data if isinstance(data, dict) else {}
            revenue, currency = _number(data.get("totalRevenue")), data.get("financialCurrency")
            rate = units_per_usd(currency) if revenue is not None and currency else None
            peers.append(Peer(
                symbol=q["symbol"], name=q.get("longName") or q.get("shortName") or q["symbol"],
                exchange=q.get("fullExchangeName") or q.get("exchange", ""), market_cap=_number(q.get("marketCap")),
                currency=q.get("currency"), financial_currency=currency, revenue=revenue,
                revenue_usd=revenue / rate if revenue is not None and rate else None,
                revenue_growth=_number(data.get("revenueGrowth")), gross_margin=_number(data.get("grossMargins")),
                operating_margin=_number(data.get("operatingMargins")), net_margin=_number(data.get("profitMargins")),
                trailing_pe=_number(q.get("trailingPE")), is_company=q["symbol"] == own))
        return peers
