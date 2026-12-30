"""
ReportService: the one entry point for the command line and for the terminal (Facade). It asks the data sources,
records what could not be had, asks the AI for each AI part of the report, and hands everything to the builder;
listeners receive progress messages (Observer).
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Callable, Optional

from equity_report.ai_blocks import build_prompt, combined_request, split_combined_answer
from equity_report.builder import ReportBuilder
from equity_report.context import ReportContext
from equity_report.models import DataGap, FinancialStatements, Report, ReportOptions
from equity_report.narrators import FactsNarrator
from equity_report.providers.base import ProviderChain, ProviderError
from equity_report.providers.suggestions import NoSuggestion
from equity_report.renderers import save_report
from equity_report.sections import SECTIONS

# Exchange-rate series for the FX sensitivity: a company reporting in another currency against the US dollar
# ("KRW=X": won per dollar), a company reporting in dollars against the dollar index
DOLLAR_INDEX = ("DX-Y.NYB", "the US dollar index")


def merge_financials(results: list) -> Optional[FinancialStatements]:
    """
    One set of statements from several sources ([(source name, FinancialStatements)], most trusted first): each line
    and year comes from the first source that has it; sources in another currency are not mixed in.
    """
    results = [(name, fin) for name, fin in results if fin is not None and not fin.is_empty()]
    if not results:
        return None
    base_name, base = results[0]
    lines = {line: dict(values) for line, values in base.lines.items()}
    quarterly = {line: dict(values) for line, values in base.quarterly.items()}
    tables, used = dict(base.tables), [base_name]
    for name, fin in results[1:]:
        if base.currency and fin.currency and fin.currency != base.currency:
            continue
        added = False
        for line, values in fin.lines.items():
            target = lines.setdefault(line, {})
            for period, value in values.items():
                if period not in target:
                    target[period] = value
                    added = True
        for line, values in fin.quarterly.items():
            target = quarterly.setdefault(line, {})
            for period, value in values.items():
                target.setdefault(period, value)
        for table_name, table in fin.tables.items():
            if table_name not in tables:
                tables[table_name] = table
                added = True
        if added:
            used.append(name)
    return FinancialStatements(lines=lines, currency=base.currency, source=" + ".join(used), tables=tables,
                               quarterly=quarterly)


class ReportService:
    def __init__(self, profiles=(), prices=(), financials=(), news=(), suggestions=None, narrator=None, extras=None,
                 peers=(), markets=None):
        """
        profiles ... news, peers: lists of providers, asked in order until one has data (financial statements are
        merged from all of them, the first winning).
        suggestions: one SuggestionProvider (or None); narrator: who writes the AI parts (FactsNarrator: none).
        extras: data of add-on sections, {key: provider with a name and collect(symbol, options)}; a provider is asked
        only when a chosen section needs its key (e.g. the terminal's "backtest").
        markets: exchange rates and market series (market_series(symbol, years), fx_rate(from, to)).
        """
        self.profiles = ProviderChain(profiles, "profile", "company profile")
        self.prices = ProviderChain(prices, "price_history", "price history")
        self.financials = ProviderChain(financials, "financials", "financial statements")
        self.news = ProviderChain(news, "news", "news")
        self.peers = ProviderChain(peers, "peers", "competitors")
        self.suggestions = ProviderChain([suggestions] if suggestions else [], "suggest", "price suggestion")
        self.narrator = narrator or FactsNarrator()
        self.extras = dict(extras or {})
        self.markets = markets
        self._listeners = []

    @classmethod
    def standalone(cls, sec_user_agent: Optional[str] = None, financial_files=(), news_files=(), suggestions=None,
                   narrator=None) -> "ReportService":
        """
        Sources for use without the terminal: Yahoo Finance; SEC EDGAR first for financial statements when a
        User-Agent is given; the user's own CSV / JSON files before both.
        """
        from equity_report.providers import CsvFinancials, FileNews, SecEdgar, YahooFinance, YahooNews
        from equity_report.providers.yahoo import YahooPeers
        yahoo = YahooFinance()
        financials = [CsvFinancials(p) for p in financial_files] + ([SecEdgar(sec_user_agent)] if sec_user_agent else [])
        return cls(profiles=[yahoo], prices=[yahoo], financials=financials + [yahoo],
                   news=[FileNews(p) for p in news_files] + [YahooNews()], suggestions=suggestions, narrator=narrator,
                   peers=[YahooPeers()], markets=yahoo)

    def subscribe(self, listener: Callable[[str], None]) -> Callable[[str], None]:
        self._listeners.append(listener)
        return listener

    def _progress(self, message: str):
        for listener in list(self._listeners):
            try:
                listener(message)
            except Exception:
                pass  # a listener's error must not stop the report

    def _ask(self, ctx: ReportContext, chain: ProviderChain, *args):
        result, source, gaps = chain.ask(*args)
        if result is None:
            ctx.gaps.extend(gaps)
        else:
            ctx.sources[chain.what] = source
            ctx.fallbacks.extend(gaps)
        return result

    def _gather_financials(self, ctx: ReportContext, symbol: str):
        """Statements from every source, merged (the most trusted first); failures are recorded as gaps."""
        results, gaps = [], []
        for provider in self.financials.providers:
            name = getattr(provider, "name", type(provider).__name__)
            try:
                fin = provider.financials(symbol)
            except ProviderError as e:
                gaps.append(DataGap("financial statements", name, str(e)))
                continue
            except Exception as e:
                gaps.append(DataGap("financial statements", name, f"{type(e).__name__}: {e}"))
                continue
            if fin is None or fin.is_empty():
                gaps.append(DataGap("financial statements", name, "no data for this symbol"))
            else:
                results.append((name, fin))
        merged = merge_financials(results)
        if merged is None:
            ctx.gaps.extend(gaps)
        else:
            ctx.sources["financial statements"] = merged.source
            ctx.fallbacks.extend(gaps)
        return merged

    def _gather_fx(self, ctx: ReportContext, symbol: str, options: ReportOptions):
        """Exchange rate from the statement currency to the price currency, and the series for the FX sensitivity."""
        if self.markets is None:
            return
        statement, price = ctx.statement_currency, ctx.price_currency
        if statement and price and statement != price:
            try:
                ctx.fx_to_price = self.markets.fx_rate(statement, price)
            except Exception as e:
                ctx.gaps.append(DataGap("exchange rate", "markets", str(e)))
        series, label = (f"{statement}=X", f"the {statement} per US dollar rate") \
            if statement and statement != "USD" else DOLLAR_INDEX
        try:
            ctx.fx_series = self.markets.market_series(series, 3)
            ctx.fx_series_label = label
        except Exception as e:
            ctx.gaps.append(DataGap("exchange rate", "markets", str(e)))

    def gather(self, symbol: str, options: ReportOptions) -> ReportContext:
        """Asks the sources for the data the chosen sections need."""
        symbol = symbol.upper().strip()
        suggestions_wanted = options.include_price_suggestion and any(
            not isinstance(p, NoSuggestion) for p in self.suggestions.providers)
        options = replace(options, include_price_suggestion=suggestions_wanted)
        needs = set().union(*(SECTIONS[key].needs for key in options.sections if key in SECTIONS))
        ctx = ReportContext(symbol=symbol, options=options, narrator=self.narrator)
        if needs & {"profile", "peers", "fx"}:
            self._progress(f"Reading the company profile of {symbol}...")
            ctx.profile = self._ask(ctx, self.profiles, symbol)
        if "prices" in needs:
            self._progress("Reading daily prices...")
            ctx.prices = self._ask(ctx, self.prices, symbol, options.price_history_years)
        if needs & {"financials", "fx"}:
            self._progress("Reading financial statements...")
            ctx.financials = self._gather_financials(ctx, symbol)
        if "news" in needs and options.max_news > 0:
            self._progress("Reading recent news...")
            ctx.news = self._ask(ctx, self.news, symbol, options.max_news) or []
        if "peers" in needs and self.peers.providers:
            self._progress("Reading the competitors in the industry...")
            ctx.peers = self._ask(ctx, self.peers, symbol, ctx.profile, options.max_peers) or []
        if "fx" in needs:
            self._gather_fx(ctx, symbol, options)
        if "suggestion" in needs and suggestions_wanted:
            self._progress("Calculating the suggested purchase and target prices...")
            ctx.suggestion = self._ask(ctx, self.suggestions, symbol)
        for key, provider in self.extras.items():
            if key in needs:
                self._progress(getattr(provider, "progress_message", f"Preparing {key}..."))
                result = self._ask(ctx, ProviderChain([provider], "collect", key), symbol, options)
                if result is not None:
                    ctx.extras[key] = result
        return ctx

    def ask_ai(self, ctx: ReportContext):
        """The AI parts: each chosen section's own request, answered in parallel by the narrator (if it is an AI)."""
        ctx.ai_tasks = [task for task in (SECTIONS[key]().ai_task(ctx) for key in ctx.options.sections
                                          if key in SECTIONS) if task is not None]
        answer = getattr(self.narrator, "answer", None)
        if answer is None or not ctx.ai_tasks:
            return
        ctx.ai_label = getattr(self.narrator, "model_label", "an AI")
        self._progress(f"Asking {ctx.ai_label} to write {len(ctx.ai_tasks)} parts of the report...")
        prompts = {t.key: build_prompt(t, ctx.company_name, ctx.symbol) for t in ctx.ai_tasks}
        ctx.ai_answers = answer(prompts, self._progress)

    def build(self, symbol: str, options: Optional[ReportOptions] = None) -> Report:
        options = options or ReportOptions()
        ctx = self.gather(symbol, options)
        self.ask_ai(ctx)
        self._progress("Writing the report...")
        report = ReportBuilder(ctx).add_all(ctx.options.sections).build()
        missing = len(report.gaps)
        self._progress(f"Report on {ctx.symbol} ready" + (f" ({missing} kinds of data not available)." if missing else "."))
        return report

    def build_and_save(self, symbol: str, path, options: Optional[ReportOptions] = None) -> tuple:
        """(report, saved path); the format follows the file extension (.md, .html, .docx or .xlsx)."""
        report = self.build(symbol, options)
        saved = save_report(report, Path(path))
        self._progress(f"Saved {saved}")
        return report, saved


def copy_paste_request(report: Report) -> str:
    """All AI parts of a report as one request to paste into ChatGPT, Claude or Gemini (public facts only)."""
    ctx = report.context
    if ctx is None or not ctx.ai_tasks:
        return ""
    return combined_request(ctx.ai_tasks, ctx.company_name, ctx.symbol)


def apply_pasted_answer(report: Report, text: str, written_by: str) -> Report:
    """The report written again with the parts of an answer pasted from a chat app (missing parts are reported)."""
    ctx = report.context
    keys = [t.key for t in ctx.ai_tasks]
    found = split_combined_answer(text, keys)
    ctx.ai_label = written_by
    ctx.ai_answers = {key: (found[key], None) if found.get(key) else (None, "this part was not in the pasted answer")
                      for key in keys}
    return ReportBuilder(ctx).add_all(ctx.options.sections).build()
