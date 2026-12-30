"""
Figures computed from the imported data (returns, volatility, margins, growth), and how numbers are written in a
report. Pure functions: nothing here fetches data or estimates anything the data does not contain.
"""
from __future__ import annotations

import math
from datetime import date
from typing import Optional

import pandas as pd

from equity_report.models import (CAPEX, CASH, COST_OF_REVENUE, DILUTED_EPS, DILUTED_SHARES, EBITDA, EQUITY,
                                  FREE_CASH_FLOW, FinancialStatements, GROSS_PROFIT, INVENTORY, NET_INCOME,
                                  OPERATING_CASH_FLOW, OPERATING_INCOME, PRETAX_INCOME, RD_EXPENSE, RECEIVABLES,
                                  REVENUE, SGA_EXPENSE, TOTAL_ASSETS, TOTAL_DEBT, TOTAL_LIABILITIES, UNUSUAL_ITEMS)

TRADING_DAYS = 252
RETURN_WINDOWS = (("1 month", 21), ("3 months", 63), ("6 months", 126), ("1 year", 252), ("3 years", 756))
STATEMENT_ORDER = (REVENUE, COST_OF_REVENUE, GROSS_PROFIT, RD_EXPENSE, SGA_EXPENSE, OPERATING_INCOME, UNUSUAL_ITEMS,
                   PRETAX_INCOME, NET_INCOME, DILUTED_EPS, DILUTED_SHARES, EBITDA, OPERATING_CASH_FLOW, CAPEX,
                   FREE_CASH_FLOW, TOTAL_ASSETS, TOTAL_LIABILITIES, TOTAL_DEBT, CASH, INVENTORY, RECEIVABLES, EQUITY)
# Lines that are counts or per-share amounts, not money totals
PER_SHARE_LINES = (DILUTED_EPS,)
COUNT_LINES = (DILUTED_SHARES,)
CURRENCY_SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "CNY": "¥", "HKD": "HK$", "KRW": "₩", "TWD": "NT$"}


# ---------- formatting ----------

def money(value: Optional[float], currency: Optional[str] = "USD", short: bool = True) -> str:
    """$478.83B, -$9.04B, $348.51; other currencies by their symbol or code."""
    if value is None or not math.isfinite(value):
        return "n/a"
    symbol = CURRENCY_SYMBOLS.get((currency or "USD").upper(), f"{currency} ")
    sign, size = ("-" if value < 0 else ""), abs(value)
    if short:
        for limit, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
            if size >= limit:
                return f"{sign}{symbol}{size / limit:,.2f}{suffix}"
    return f"{sign}{symbol}{size:,.2f}"


def pct(value: Optional[float], signed: bool = True) -> str:
    if value is None or not math.isfinite(value):
        return "n/a"
    return f"{value * 100:+.2f}%" if signed else f"{value * 100:.2f}%"


def number(value: Optional[float], decimals: int = 2) -> str:
    if value is None or not math.isfinite(value):
        return "n/a"
    return f"{value:,.{decimals}f}"


# ---------- share price ----------

def price_stats(df: pd.DataFrame) -> dict:
    """Last close, 52-week range, returns over several windows, one-year volatility and drawdown, moving averages."""
    close = df["close"].astype(float)
    last, last_day = float(close.iloc[-1]), df.index[-1]
    year = df[df.index > last_day - pd.Timedelta(days=365)]
    stats = {
        "last_close": last,
        "last_date": last_day.date(),
        "high_52w": float(year["high"].max()),
        "low_52w": float(year["low"].min()),
        "returns": {label: last / float(close.iloc[-1 - n]) - 1 for label, n in RETURN_WINDOWS if len(close) > n},
        "volatility_1y": None,
        "max_drawdown_1y": None,
        "sma50": float(close.iloc[-50:].mean()) if len(close) >= 50 else None,
        "sma200": float(close.iloc[-200:].mean()) if len(close) >= 200 else None,
        "bars": len(df),
        "first_date": df.index[0].date(),
    }
    daily = close.pct_change().dropna().iloc[-TRADING_DAYS:]
    if len(daily) >= 20:
        stats["volatility_1y"] = float(daily.std() * math.sqrt(TRADING_DAYS))
    year_close = year["close"].astype(float)
    if len(year_close) >= 2:
        stats["max_drawdown_1y"] = float((year_close / year_close.cummax() - 1).min())
    return stats


# ---------- financial statements ----------

def free_cash_flow(fin: FinancialStatements, period: date) -> Optional[float]:
    """As published, or operating cash flow plus capital expenditure (which is negative)."""
    value = fin.value(FREE_CASH_FLOW, period)
    if value is None:
        ocf, capex = fin.value(OPERATING_CASH_FLOW, period), fin.value(CAPEX, period)
        if ocf is not None and capex is not None:
            value = ocf + capex
    return value


def _ratio(a: Optional[float], b: Optional[float]) -> Optional[float]:
    return a / b if a is not None and b not in (None, 0) else None


def year_figures(fin: FinancialStatements, period: date) -> dict:
    """Key figures of one fiscal year, with growth against the fiscal year before it (if reported)."""
    periods = fin.periods()
    previous = next((p for p in periods if p < period), None)
    revenue, net = fin.value(REVENUE, period), fin.value(NET_INCOME, period)
    prev_revenue = fin.value(REVENUE, previous) if previous else None
    equity = fin.value(EQUITY, period)
    return {
        "period": period,
        "revenue": revenue,
        "revenue_growth": _ratio(revenue - prev_revenue, abs(prev_revenue)) if revenue is not None and prev_revenue else None,
        "gross_margin": _ratio(fin.value(GROSS_PROFIT, period), revenue),
        "operating_margin": _ratio(fin.value(OPERATING_INCOME, period), revenue),
        "net_income": net,
        "net_margin": _ratio(net, revenue),
        "diluted_eps": fin.value(DILUTED_EPS, period),
        "free_cash_flow": free_cash_flow(fin, period),
        "return_on_equity": _ratio(net, equity) if equity and equity > 0 else None,
        "debt_to_equity": _ratio(fin.value(TOTAL_DEBT, period), equity) if equity and equity > 0 else None,
        "cash": fin.value(CASH, period),
        "total_debt": fin.value(TOTAL_DEBT, period),
    }


def statement_table(fin: FinancialStatements, years: int) -> tuple:
    """(headers, rows) of the newest `years` fiscal years: statement lines as published, then ratios computed from them."""
    periods = fin.periods()[:years]
    currency = fin.currency
    headers = ["Fiscal year end"] + [p.isoformat() for p in periods]
    rows = []
    for line in STATEMENT_ORDER:
        values = [free_cash_flow(fin, p) if line == FREE_CASH_FLOW else fin.value(line, p) for p in periods]
        if all(v is None for v in values):
            continue
        if line in COUNT_LINES:
            fmt = lambda v: "n/a" if v is None else f"{v / 1e6:,.1f}M"
        elif line in PER_SHARE_LINES:
            fmt = lambda v: money(v, currency, short=False)
        else:
            fmt = lambda v: money(v, currency)
        rows.append([line] + [fmt(v) for v in values])
    figures = [year_figures(fin, p) for p in periods]
    for label, key, signed in (("Revenue growth", "revenue_growth", True), ("Gross margin", "gross_margin", False),
                               ("Operating margin", "operating_margin", False), ("Net margin", "net_margin", False),
                               ("Return on equity", "return_on_equity", False)):
        if any(f[key] is not None for f in figures):
            rows.append([label] + [pct(f[key], signed) for f in figures])
    if any(f["debt_to_equity"] is not None for f in figures):
        rows.append(["Debt / equity"] + [number(f["debt_to_equity"]) for f in figures])
    return headers, rows


# ---------- valuation history ----------

def price_on(prices: pd.DataFrame, day: date) -> Optional[float]:
    """Close on the day, or on the last trading day before it; None if the history starts later."""
    if prices is None or prices.empty or prices.index[0] > pd.Timestamp(day) + pd.Timedelta(days=1):
        return None
    upto = prices[prices.index <= pd.Timestamp(day) + pd.Timedelta(hours=23)]
    return float(upto["close"].iloc[-1]) if not upto.empty else None


def valuation_history(fin: FinancialStatements, prices: pd.DataFrame, years: int) -> list:
    """
    P/E and P/B at each fiscal year end: the closing price that day, diluted EPS of the year, and book value per share
    (shareholders' equity / diluted average shares, which are adjusted for splits like the EPS).
    """
    rows = []
    for period in fin.periods()[:years]:
        price, eps = price_on(prices, period), fin.value(DILUTED_EPS, period)
        shares, equity = fin.value(DILUTED_SHARES, period), fin.value(EQUITY, period)
        bvps = equity / shares if equity is not None and shares else None
        rows.append({"period": period, "price": price, "eps": eps, "bvps": bvps,
                     "pe": price / eps if price and eps and eps > 0 else None,
                     "pb": price / bvps if price and bvps and bvps > 0 else None,
                     "market_cap": price * shares if price and shares else None})
    return rows


# ---------- factors ----------

def cagr(first: Optional[float], last: Optional[float], years: float) -> Optional[float]:
    """Compound annual growth rate; None when either end is missing or not positive."""
    if first is None or last is None or first <= 0 or last <= 0 or years <= 0:
        return None
    return (last / first) ** (1 / years) - 1


def growth_rates(fin: FinancialStatements) -> dict:
    """CAGR of revenue, net income, diluted EPS and free cash flow between the oldest and newest fiscal years."""
    out = {}
    for label, getter in (("Revenue", lambda p: fin.value(REVENUE, p)), ("Net income", lambda p: fin.value(NET_INCOME, p)),
                          ("Diluted EPS", lambda p: fin.value(DILUTED_EPS, p)),
                          ("Free cash flow", lambda p: free_cash_flow(fin, p))):
        periods = [p for p in sorted(fin.periods()) if getter(p) is not None]
        if len(periods) >= 2:
            years = (periods[-1] - periods[0]).days / 365.25
            out[label] = {"from": periods[0], "to": periods[-1], "years": round(years, 1),
                          "cagr": cagr(getter(periods[0]), getter(periods[-1]), years)}
    return out


def factor_figures(fin: FinancialStatements, period: date) -> dict:
    """Factor measures of one fiscal year (None where the statements do not give them)."""
    f = year_figures(fin, period)
    revenue, cost = fin.value(REVENUE, period), fin.value(COST_OF_REVENUE, period)
    inventory, receivables = fin.value(INVENTORY, period), fin.value(RECEIVABLES, period)
    net, unusual = fin.value(NET_INCOME, period), fin.value(UNUSUAL_ITEMS, period)
    f.update({
        "rd_share": _ratio(fin.value(RD_EXPENSE, period), revenue),
        "sga_share": _ratio(fin.value(SGA_EXPENSE, period), revenue),
        "inventory_days": _ratio(inventory, cost) * 365 if inventory is not None and cost else None,
        "receivable_days": _ratio(receivables, revenue) * 365 if receivables is not None and revenue else None,
        "cash_conversion": _ratio(f["free_cash_flow"], net) if net and net > 0 else None,
        "unusual_items": unusual,
        "unusual_share": _ratio(unusual, abs(net)) if unusual and net else None,
        "pretax_income": fin.value(PRETAX_INCOME, period),
    })
    return f


FACTOR_ROWS = (("Revenue growth", "revenue_growth", "pct+"), ("Gross margin", "gross_margin", "pct"),
               ("Operating margin", "operating_margin", "pct"), ("Net margin", "net_margin", "pct"),
               ("R&D / revenue", "rd_share", "pct"), ("SG&A / revenue", "sga_share", "pct"),
               ("Inventory days", "inventory_days", "days"), ("Receivable days", "receivable_days", "days"),
               ("Free cash flow / net income", "cash_conversion", "x"), ("Unusual items", "unusual_items", "money"),
               ("Unusual items / net income", "unusual_share", "pct+"), ("Return on equity", "return_on_equity", "pct"))


def factor_table(fin: FinancialStatements, years: int) -> tuple:
    """(headers, rows) of the factor measures over the newest `years` fiscal years, rows without data left out."""
    periods = fin.periods()[:years]
    figures = [factor_figures(fin, p) for p in periods]
    fmt = {"pct": lambda v: pct(v, False), "pct+": pct, "days": lambda v: "n/a" if v is None else f"{v:,.0f}",
           "x": lambda v: "n/a" if v is None else f"{v:,.2f}x", "money": lambda v: money(v, fin.currency)}
    rows = [[label] + [fmt[kind](f[key]) for f in figures] for label, key, kind in FACTOR_ROWS
            if any(f[key] is not None for f in figures)]
    return ["Fiscal year end"] + [p.isoformat() for p in periods], rows


def margin_stability(fin: FinancialStatements) -> Optional[float]:
    """Standard deviation of the yearly net margin (lower: steadier earnings)."""
    margins = [year_figures(fin, p)["net_margin"] for p in fin.periods()]
    margins = [m for m in margins if m is not None]
    return float(pd.Series(margins).std()) if len(margins) >= 3 else None


def quarterly_revenue(fin: FinancialStatements) -> list:
    """[(quarter end, revenue, growth on the same quarter a year before)], newest first."""
    values = fin.quarterly.get(REVENUE, {})
    rows = []
    for end in sorted(values, reverse=True):
        year_before = next((d for d in values if 350 <= (end - d).days <= 380), None)
        rows.append((end, values[end], _ratio(values[end] - values[year_before], abs(values[year_before]))
                     if year_before is not None and values[year_before] else None))
    return rows


def trailing_revenue(fin: FinancialStatements):
    """
    Revenue of the last four quarters, when they follow one another and end after the latest fiscal year:
    {"revenue", "to", "quarters"}. None otherwise: the latest fiscal year is then the newest full-year figure.
    """
    values = fin.quarterly.get(REVENUE, {})
    ends = sorted(values, reverse=True)[:4]
    periods = fin.periods()
    if len(ends) < 4 or not periods or ends[0] <= periods[0]:
        return None
    if any(not 80 <= (later - earlier).days <= 100 for later, earlier in zip(ends, ends[1:])):
        return None
    if any(values[end] is None for end in ends):
        return None
    return {"revenue": float(sum(values[end] for end in ends)), "to": ends[0], "quarters": ends}


def monthly_seasonality(prices: pd.DataFrame) -> list:
    """[(month, average return, share of years with a rise, years)] from month-end closes."""
    if prices is None or len(prices) < 260:
        return []
    monthly = prices["close"].astype(float).resample("ME").last().pct_change().dropna()
    rows = []
    for month in range(1, 13):
        values = monthly[monthly.index.month == month]
        if len(values):
            rows.append((date(2000, month, 1).strftime("%b"), float(values.mean()), float((values > 0).mean()), len(values)))
    return rows


def fx_sensitivity(prices: pd.DataFrame, fx: pd.DataFrame, days: int = 2 * TRADING_DAYS) -> Optional[dict]:
    """Correlation and beta of the stock's daily returns to an exchange rate's daily changes (last two years)."""
    if prices is None or fx is None or prices.empty or fx.empty:
        return None
    stock = prices["close"].astype(float).pct_change()
    rate = fx["close"].astype(float).pct_change()
    stock.index, rate.index = stock.index.normalize(), rate.index.normalize()
    joined = pd.concat([stock, rate], axis=1, join="inner").dropna().iloc[-days:]
    if len(joined) < 60:
        return None
    s, r = joined.iloc[:, 0], joined.iloc[:, 1]
    variance = float(r.var())
    return {"correlation": float(s.corr(r)), "beta": float(s.cov(r) / variance) if variance else None,
            "days": len(joined), "from": joined.index[0].date(), "to": joined.index[-1].date()}


# ---------- scenarios ----------

SCENARIO_FIELDS = ("revenue_growth", "net_margin", "pe", "probability")


def clean_scenarios(raw) -> list:
    """Scenarios with numeric assumptions ({"name", "description", "revenue_growth", "net_margin", "pe",
    "probability"}); anything without them is dropped."""
    items = raw.get("scenarios") if isinstance(raw, dict) else raw
    out = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        try:
            values = {k: float(item[k]) for k in SCENARIO_FIELDS}
        except (KeyError, TypeError, ValueError):
            continue
        if values["probability"] < 0:
            continue
        out.append({"name": str(item.get("name") or f"Scenario {len(out) + 1}"),
                    "description": str(item.get("description") or ""), **values})
    return out


def scenario_values(scenarios: list, revenue: float, market_cap: float, price: float, fx: float = 1.0,
                    years: float = 1.0) -> dict:
    """
    Value of each scenario and the probability-weighted expected value. Revenue (statement currency) grows for
    `years`, earns the net margin, and is valued at the P/E; converted to the price currency with fx, the equity value
    is compared with today's market value, and the share price moves in proportion. This needs no share count, so it
    also holds for ADRs. Loss-making scenarios get no value and are left out of the expected value.
    """
    rows, weight, expected = [], 0.0, 0.0
    total_probability = sum(s["probability"] for s in scenarios)
    for s in scenarios:
        future_revenue = revenue * (1 + s["revenue_growth"]) ** years
        net_income = future_revenue * s["net_margin"]
        value = change = None
        if net_income > 0 and s["pe"] > 0 and market_cap and price:
            equity = net_income * s["pe"] * fx
            change = equity / market_cap - 1
            value = price * (1 + change)
            weight += s["probability"]
            expected += s["probability"] * value
        rows.append({**s, "revenue": future_revenue, "net_income": net_income, "value": value, "change": change,
                     "weight": s["probability"] / total_probability if total_probability else None})
    expected_value = expected / weight if weight else None
    return {"rows": rows, "expected_value": expected_value,
            "expected_change": expected_value / price - 1 if expected_value and price else None,
            "probability_total": total_probability, "probability_valued": weight}
