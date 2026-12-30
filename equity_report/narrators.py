"""
Who writes a report's text (Strategy): FactsNarrator states the figures without generating text; TextModelNarrator lets
a text model (Claude through the user's plan, ChatGPT or Gemini) write each AI part from that part's facts.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Optional, Protocol

from equity_report.analysis import money, number, pct
from equity_report.models import BulletList, Note


class Narrator(Protocol):
    def summary(self, facts: dict) -> list:
        """Blocks of the Summary section, written from facts (ReportContext.facts())."""
        ...


class FactsNarrator:
    """States the report's key figures as sentences; every value comes from the data, nothing is generated."""

    def summary(self, facts: dict) -> list:
        cur = facts.get("price_currency")  # share price and suggested prices
        fin_cur = (facts.get("financials") or {}).get("currency")  # statements, e.g. KRW for a USD-traded ADR
        items = []
        profile = facts.get("profile") or {}
        described = ", ".join(v for v in (profile.get("industry"), profile.get("sector") and f"{profile['sector']} sector",
                                          profile.get("country")) if v)
        if described:
            items.append(f"{facts['company']} ({facts['symbol']}): {described}.")
        price = facts.get("price")
        if price:
            returns = price.get("returns", {})
            parts = [f"{label} {pct(returns[label])}" for label in ("3 months", "1 year") if label in returns]
            items.append(f"Shares closed at {money(price['last_close'], cur, short=False)} on {price['last_date']}"
                         + (f" ({', '.join(parts)})" if parts else "") +
                         f"; 52-week range {money(price['low_52w'], cur, short=False)} - {money(price['high_52w'], cur, short=False)}.")
            if price.get("volatility_1y") is not None:
                items.append(f"Over the last year the annualised volatility was {pct(price['volatility_1y'], False)} and "
                             f"the deepest fall from a high was {pct(price['max_drawdown_1y'])}.")
            sma = [f"{'above' if price['last_close'] >= price[k] else 'below'} its {n}-day average "
                   f"({money(price[k], cur, short=False)})" for k, n in (("sma50", 50), ("sma200", 200)) if price.get(k)]
            if sma:
                items.append("The price is " + " and ".join(sma) + ".")
        fin = facts.get("financials")
        if fin:
            text = f"Fiscal year ending {fin['period']}: revenue {money(fin.get('revenue'), fin_cur)}"
            if fin.get("revenue_growth") is not None:
                text += f" ({pct(fin['revenue_growth'])} on the year before)"
            if fin.get("net_income") is not None:
                text += f", net income {money(fin['net_income'], fin_cur)}"
            if fin.get("net_margin") is not None:
                text += f", net margin {pct(fin['net_margin'], False)}"
            items.append(text + ".")
            extra = [f"free cash flow {money(fin['free_cash_flow'], fin_cur)}" if fin.get("free_cash_flow") is not None else "",
                     f"return on equity {pct(fin['return_on_equity'], False)}" if fin.get("return_on_equity") is not None else "",
                     f"debt / equity {number(fin['debt_to_equity'])}" if fin.get("debt_to_equity") is not None else ""]
            if any(extra):
                text = "; ".join(e for e in extra if e)
                items.append(text[0].upper() + text[1:] + ".")
        valuation = facts.get("valuation") or {}
        ratios = [f"{k} {number(v) if isinstance(v, (int, float)) else v}" for k, v in valuation.items()
                  if k in ("Trailing P/E", "Forward P/E", "Price / sales (TTM)", "EV / EBITDA")]
        if ratios:
            items.append("Valuation: " + ", ".join(ratios) + ".")
        s = facts.get("price_suggestion")
        if s:
            upside = (s["target"] / s["entry"] - 1) if s.get("entry") and s.get("target") else None
            items.append(f"{s['model']}" + (f": {s['action']} signal" if s.get("action") else "") +
                         f"; suggested entry {money(s.get('entry'), cur, short=False)}, target "
                         f"{money(s.get('target'), cur, short=False)}" + (f" ({pct(upside)})" if upside is not None else "") +
                         (f", stop {money(s['stop'], cur, short=False)}" if s.get("stop") else "") + ".")
        bt = facts.get("backtest")
        if bt:
            items.append(f"Backtest ({bt.get('strategy', 'strategy')}, {bt.get('start')} to {bt.get('end')}): return "
                         f"{pct(bt.get('total_return'))}, Sharpe ratio {number(bt.get('sharpe_ratio'))}, largest drawdown "
                         f"{pct(bt.get('max_drawdown'))}, {bt.get('trades', 0)} trades.")
        news = facts.get("news")
        if news:
            latest = news[0]
            items.append(f"{len(news)} recent news articles; the latest" +
                         (f" ({latest['published'][:10]}, {latest['publisher']})" if latest.get("published") else "") +
                         f": \"{latest['title']}\".")
        if facts.get("not_available"):
            items.append("Not available: " + ", ".join(facts["not_available"]) + ".")
        return [BulletList(items)] if items else [Note("No data was available for a summary.", "unavailable")]


class TextModelNarrator:
    """
    A text model writes the AI parts of a report. complete(prompt) -> text is any model call the caller provides
    (Claude Code with the user's plan, an API, ...), so this package stays independent of model vendors. Parts are
    asked in parallel, a few at a time; a part that fails is reported in its section, and the others still arrive.
    """

    def __init__(self, complete: Callable[[str], str], model_label: str = "a text model", max_parallel: int = 3):
        self.complete = complete
        self.model_label = model_label
        self.max_parallel = max_parallel

    def answer(self, prompts: dict, progress: Optional[Callable[[str], None]] = None) -> dict:
        """{part key: (text, None)} or {part key: (None, error message)} for {part key: prompt}."""
        answers = {}
        if not prompts:
            return answers
        with ThreadPoolExecutor(max_workers=max(1, min(self.max_parallel, len(prompts)))) as pool:
            futures = {pool.submit(self.complete, prompt): key for key, prompt in prompts.items()}
            for future in as_completed(futures):
                key = futures[future]
                try:
                    text = (future.result() or "").strip()
                    answers[key] = (text, None) if text else (None, "empty answer")
                except Exception as e:
                    answers[key] = (None, str(e))
                if progress:
                    progress(f"{self.model_label}: {len(answers)} of {len(prompts)} parts written")
        return answers
