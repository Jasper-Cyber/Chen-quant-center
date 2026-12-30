"""
Report sections. Each follows the same steps (Template Method): collect its data from the context, then write its
blocks; without data it says what is missing and why. Sections register themselves by key, so options can switch
them on and off and new ones can be added without touching the builder.

The analysis sections (industry, competition, factors, scenarios) show the figures ChenQuant calculates, then an AI
part: each section asks the AI its own request with only the facts it needs (ai_task), and the answers are put in
the section's place.
"""
from __future__ import annotations

import statistics
from abc import ABC, abstractmethod

from equity_report.ai_blocks import AITask, PLAIN_FORMAT, ai_note, parse_json, public, text_to_blocks
from equity_report.analysis import (STATEMENT_ORDER, clean_scenarios, factor_figures, factor_table, free_cash_flow,
                                    fx_sensitivity, growth_rates, margin_stability, money, monthly_seasonality, number,
                                    pct, quarterly_revenue, scenario_values, statement_table, trailing_revenue,
                                    valuation_history, year_figures)
from equity_report.context import ReportContext
from equity_report.models import (BulletList, CAPEX, LinkItem, Note, Paragraph, REVENUE, ReportSection, Subheading,
                                  Table)
from equity_report.narrators import FactsNarrator

SECTIONS = {}  # key -> Section class


def register(cls):
    SECTIONS[cls.key] = cls
    return cls


class Section(ABC):
    key = ""
    title = ""
    data_name = ""  # what the section needs, as named in the context's gaps
    # Data the service must gather for it: "profile", "prices", "financials", "news", "suggestion", "peers", "fx", or
    # the key of an add-on source passed to ReportService(extras=...), e.g. "backtest"
    needs = frozenset()
    ai_topics = ""  # what its AI part covers, for the note shown when no AI is chosen

    def build(self, ctx: ReportContext) -> ReportSection:
        """The template method: collect, then write; or say why the data is missing."""
        data = self.collect(ctx)
        blocks = self.write(data, ctx) if data else [Note(self.unavailable(ctx), "unavailable")]
        return ReportSection(self.key, self.title, blocks)

    def ai_task(self, ctx: ReportContext):
        """The section's AI request (AITask), or None for sections without an AI part."""
        return None

    @abstractmethod
    def collect(self, ctx: ReportContext):
        """This section's data from the context; None or empty when there is none."""

    @abstractmethod
    def write(self, data, ctx: ReportContext) -> list:
        """The section's blocks."""

    def unavailable(self, ctx: ReportContext) -> str:
        reasons = [f"{g.source}: {g.reason}" for g in ctx.gaps_for(self.data_name)]
        return f"{self.data_name.capitalize() or self.title} not available" + (f" ({'; '.join(reasons)})." if reasons else ".")

    def ai_part(self, ctx: ReportContext, general_knowledge: bool = True) -> list:
        """The section's AI answer as blocks with a note; or why it is missing; or how to add one."""
        if ctx.ai_label is None:
            return [Note(f"AI analysis not requested. Choose an AI service, or use Copy & Paste, to add "
                         f"{self.ai_topics}.")]
        text, error = ctx.ai_answers.get(self.key, (None, "no answer"))
        if not text:
            return [Note(f"AI analysis unavailable ({error}).", "unavailable")]
        return text_to_blocks(text) + [ai_note(ctx.ai_label, general_knowledge)]


def _latest_indicators(ctx: ReportContext) -> list:
    """(label, value) of value-chain indicators in the newest fiscal year."""
    fin = ctx.financials
    if fin is None or fin.is_empty():
        return []
    period = fin.periods()[0]
    f = factor_figures(fin, period)
    capex, revenue = fin.value(CAPEX, period), fin.value(REVENUE, period)
    rows = [("Revenue growth", pct(f["revenue_growth"])), ("Gross margin", pct(f["gross_margin"], False)),
            ("R&D / revenue", pct(f["rd_share"], False)),
            ("Capital expenditure / revenue", pct(abs(capex) / revenue, False) if capex is not None and revenue else "n/a"),
            ("Inventory days", f"{f['inventory_days']:,.0f}" if f["inventory_days"] is not None else "n/a"),
            ("Receivable days", f"{f['receivable_days']:,.0f}" if f["receivable_days"] is not None else "n/a")]
    return [(label, value) for label, value in rows if value != "n/a"]


@register
class SummarySection(Section):
    key, title, data_name = "summary", "Summary", "summary"
    needs = frozenset({"profile", "prices", "financials", "news", "suggestion"})

    def ai_task(self, ctx):
        return AITask(self.key, "Executive summary",
                      "Write the executive summary: what the company does, its recent financial performance and trend, "
                      "its valuation, and the main points of the recent news. Name the most important risks the facts "
                      "show.", public(ctx.facts()), PLAIN_FORMAT)

    def collect(self, ctx):
        return ctx.facts()

    def write(self, facts, ctx):
        text, error = ctx.ai_answers.get(self.key, (None, None))
        if text:
            withheld = [name for key, name in (("price_suggestion", "price suggestion"), ("backtest", "backtest"))
                        if key in facts]
            note = ai_note(ctx.ai_label, False)
            if withheld:
                note.text += f" Your {' and '.join(withheld)} {'were' if len(withheld) > 1 else 'was'} not sent to it."
            return text_to_blocks(text) + [note]
        blocks = FactsNarrator().summary(facts)
        if ctx.ai_label and error:
            blocks.insert(0, Note(f"AI summary unavailable ({error}); the figures are listed instead.", "unavailable"))
        return blocks


@register
class OverviewSection(Section):
    key, title, data_name = "overview", "Company Overview", "company profile"
    needs = frozenset({"profile"})

    def collect(self, ctx):
        return ctx.profile

    def write(self, p, ctx):
        details = [(label, value) for label, value in (
            ("Sector", p.sector), ("Industry", p.industry), ("Country", p.country), ("Exchange", p.exchange),
            ("Employees", f"{p.employees:,}" if p.employees else None),
            ("Market capitalisation", money(p.market_cap, p.currency) if p.market_cap else None),
            ("Website", p.website)) if value]
        blocks = []
        if details:
            blocks.append(Table(["", ""], [[k, v] for k, v in details]))
        if p.description:
            blocks.append(Paragraph(p.description))
            blocks.append(Note(f"Business description as published by {p.source}."))
        return blocks


@register
class IndustryChainSection(Section):
    key, title, data_name = "industry_chain", "Industry Analysis: Value Chain", "company profile"
    needs = frozenset({"profile", "financials", "news", "peers"})
    TOPICS = ("Production process", "Supply chain", "Technical bottlenecks", "Market trend",
              "Seasonal and cyclical impact")
    ai_topics = "the production process, supply chain, technical bottlenecks, market trend and cyclical impact"

    def ai_task(self, ctx):
        facts = {"company": ctx.profile_facts(), "indicators_latest_year": dict(_latest_indicators(ctx)),
                 "quarterly_revenue": [(d.isoformat(), v, g) for d, v, g in quarterly_revenue(ctx.financials)[:8]]
                 if ctx.financials else [],
                 "competitors": [p.name for p in ctx.peers if not p.is_company], "recent_news": ctx.news_titles()}
        return AITask(self.key, "Industry analysis: value chain (vertical)",
                      "Analyse the industry vertically, along the value chain the company is part of. Use these "
                      "headings: " + "; ".join(self.TOPICS) + ". For each, explain what it means for this company, "
                      "using the indicators where they show it (gross margin, inventory days, capital expenditure, "
                      "quarterly revenue).", facts)

    def collect(self, ctx):
        return ctx.profile

    def write(self, p, ctx):
        blocks = []
        rows = _latest_indicators(ctx)
        if rows:
            blocks.append(Table(["Indicator, newest fiscal year", ctx.financials.periods()[0].isoformat()],
                                [list(r) for r in rows]))
        return blocks + self.ai_part(ctx)


@register
class CompetitionSection(Section):
    key, title, data_name = "competition", "Industry Analysis: Competition", "competitors"
    needs = frozenset({"profile", "financials", "peers", "news"})
    TOPICS = ("Market share", "Products and their content", "Cost of the content", "Selling prices",
              "Main competitors", "Competitive advantages")
    ai_topics = "market share, products, costs, selling prices, competitors and competitive advantages"
    HEADERS = ["Company", "Market cap", "Revenue (TTM)", "Share of listed peers' revenue", "Revenue growth",
               "Gross margin", "Operating margin", "Net margin", "P/E"]

    @staticmethod
    def _shares(peers) -> dict:
        total = sum(p.revenue_usd for p in peers if p.revenue_usd)
        return {p.symbol: p.revenue_usd / total for p in peers if p.revenue_usd and total}

    def ai_task(self, ctx):
        shares = self._shares(ctx.peers)
        facts = {"company": ctx.profile_facts(),
                 "peers_table": [{"name": p.name, "symbol": p.symbol, "this_company": p.is_company,
                                  "market_cap": p.market_cap, "revenue_ttm": p.revenue, "revenue_currency": p.financial_currency,
                                  "share_of_listed_peers_revenue_usd": shares.get(p.symbol), "revenue_growth": p.revenue_growth,
                                  "gross_margin": p.gross_margin, "operating_margin": p.operating_margin,
                                  "net_margin": p.net_margin, "pe": p.trailing_pe} for p in ctx.peers],
                 "company_latest_year": {k: v for k, v in (year_figures(ctx.financials, ctx.financials.periods()[0]).items()
                                         if ctx.financials and not ctx.financials.is_empty() else []) if v is not None},
                 "recent_news": ctx.news_titles()}
        return AITask(self.key, "Industry analysis: competition (horizontal)",
                      "Analyse the company horizontally, against its competitors. Use these headings: "
                      + "; ".join(self.TOPICS) + ". The peers table shows only listed companies of the same industry: "
                      "its revenue share is not the share of the whole market. Compare the company with the peers "
                      "using the table (growth, margins, P/E).", facts)

    def collect(self, ctx):
        return ctx.peers or ctx.profile

    def write(self, data, ctx):
        blocks = []
        if ctx.peers:
            shares = self._shares(ctx.peers)
            rows, raw = [], []
            for p in ctx.peers:
                label = f"{p.name} ({p.symbol})" + (" — this company" if p.is_company else "")
                rows.append([label, money(p.market_cap, p.currency), money(p.revenue, p.financial_currency),
                             pct(shares.get(p.symbol), False), pct(p.revenue_growth), pct(p.gross_margin, False),
                             pct(p.operating_margin, False), pct(p.net_margin, False), number(p.trailing_pe)])
                raw.append([label, p.market_cap, p.currency, p.revenue, p.financial_currency, p.revenue_usd,
                            shares.get(p.symbol), p.revenue_growth, p.gross_margin, p.operating_margin, p.net_margin,
                            p.trailing_pe])
            blocks.append(Table(self.HEADERS, rows))
            blocks.append(Note("The largest companies in the same Yahoo Finance industry (US listings), as published by "
                               "Yahoo Finance; revenue in each company's reporting currency. The share is of the combined "
                               "revenue of the companies listed, converted to US dollars at today's exchange rates, not "
                               "the share of the whole market."))
            ctx.workbook["Competitors"] = (["Company", "Market cap", "Trading currency", "Revenue (TTM)",
                                            "Reporting currency", "Revenue (USD)", "Share of listed peers' revenue",
                                            "Revenue growth", "Gross margin", "Operating margin", "Net margin", "P/E"], raw)
        else:
            blocks.append(Note(self.unavailable(ctx), "unavailable"))
        return blocks + self.ai_part(ctx)


@register
class FactorsSection(Section):
    key, title, data_name = "factors", "Factor Analysis", "financial statements"
    needs = frozenset({"profile", "financials", "prices", "fx"})
    TOPICS = ("Price and quantity", "Margin", "Sustainability", "Seasonality", "Growth (CAGR)", "Inventory days",
              "Foreign exchange", "One-time items")
    ai_topics = "an analysis of price and quantity, margin, sustainability, seasonality, growth, inventory, FX and one-time items"

    def _data(self, ctx) -> dict:
        fin = ctx.financials
        return {"table": factor_table(fin, ctx.options.statement_years), "growth": growth_rates(fin),
                "margin_std": margin_stability(fin), "quarters": quarterly_revenue(fin)[:8],
                "months": monthly_seasonality(ctx.prices), "fx": fx_sensitivity(ctx.prices, ctx.fx_series)}

    def ai_task(self, ctx):
        if ctx.financials is None or ctx.financials.is_empty():
            return None
        d = self._data(ctx)
        headers, rows = d["table"]
        facts = {"company": {k: v for k, v in ctx.profile_facts().items() if k != "description"},
                 "factor_measures": {"years": headers[1:], **{r[0]: r[1:] for r in rows}},
                 "cagr": {k: {"from": v["from"].isoformat(), "to": v["to"].isoformat(), "cagr": v["cagr"]}
                          for k, v in d["growth"].items()},
                 "net_margin_standard_deviation": d["margin_std"],
                 "quarterly_revenue": [(q.isoformat(), v, g) for q, v, g in d["quarters"]],
                 "average_share_return_by_month": [(m, avg, up, n) for m, avg, up, n in d["months"]],
                 "fx_sensitivity": ({"series": ctx.fx_series_label, **{k: (v.isoformat() if hasattr(v, "isoformat") else v)
                                                                      for k, v in d["fx"].items()}} if d["fx"] else None),
                 "statement_currency": ctx.statement_currency, "price_currency": ctx.price_currency}
        return AITask(self.key, "Factor analysis",
                      "Analyse these factors of the company, one heading each: " + "; ".join(self.TOPICS) + ". Use the "
                      "measures given and say what they show. The statements do not split revenue into prices and "
                      "volumes: say what the facts suggest and where industry knowledge is needed. Point out one-time "
                      "items and whether earnings without them look sustainable.", facts)

    def collect(self, ctx):
        return ctx.financials

    def write(self, fin, ctx):
        d = self._data(ctx)
        headers, rows = d["table"]
        blocks = [Subheading("Measures from the statements"), Table(headers, rows)]
        if d["growth"]:
            blocks.append(Table(["Compound annual growth (CAGR)", "From", "To", "CAGR"],
                                [[k, v["from"].isoformat(), v["to"].isoformat(), pct(v["cagr"])]
                                 for k, v in d["growth"].items()]))
        if d["margin_std"] is not None:
            blocks.append(Paragraph(f"Net margin varied by {pct(d['margin_std'], False)} (standard deviation) across "
                                    f"the fiscal years shown: the lower, the steadier the earnings."))
        blocks.append(Subheading("Seasonality"))
        if d["quarters"]:
            blocks.append(Table(["Quarter end", "Revenue", "vs. a year before"],
                                [[q.isoformat(), money(v, fin.currency), pct(g)] for q, v, g in d["quarters"]]))
        else:
            blocks.append(Note("Quarterly revenue not available.", "unavailable"))
        if d["months"]:
            blocks.append(Table(["Month", "Average share return", "Years with a rise", "Years"],
                                [[m, pct(avg), pct(up, False), str(n)] for m, avg, up, n in d["months"]]))
        blocks.append(Subheading("Foreign exchange"))
        if d["fx"]:
            fx = d["fx"]
            blocks.append(Paragraph(f"Daily share returns against {ctx.fx_series_label}, {fx['from']} to {fx['to']} "
                                    f"({fx['days']} days): correlation {number(fx['correlation'])}, beta "
                                    f"{number(fx['beta'])} (share move per 1% move of the series)."))
        else:
            blocks.append(Note("Exchange-rate sensitivity not available.", "unavailable"))
        blocks.append(Note("Price and quantity: the published statements do not split revenue into prices and volumes."))
        ctx.workbook["Factors"] = (headers, rows)
        part = self.ai_part(ctx)
        if part and isinstance(part[0], Subheading):  # the AI's own headings follow the data
            return blocks + part
        return blocks + [Subheading("Analysis")] + part


@register
class FinancialsSection(Section):
    key, title, data_name = "financials", "Financial Data", "financial statements"
    needs = frozenset({"financials", "prices", "profile"})

    def collect(self, ctx):
        return ctx.financials

    def write(self, fin, ctx):
        years = ctx.options.statement_years
        periods = fin.periods()[:years]
        headers, rows = statement_table(fin, years)
        blocks = [Table(headers, rows),
                  Note(f"Annual figures from {fin.source}" + (f", in {fin.currency}" if fin.currency else "") +
                       f"; {len(periods)} fiscal years available. Growth, margins and ratios are calculated from them.")]
        # Excel: the key figures as numbers, then each full statement as published
        ctx.workbook["Key figures"] = (["Line"] + [p.isoformat() for p in periods],
                                       [[line] + [free_cash_flow(fin, p) if line == "Free cash flow" else fin.value(line, p)
                                                  for p in periods] for line in STATEMENT_ORDER
                                        if any(fin.value(line, p) is not None for p in periods)])
        for name, table in fin.tables.items():
            ctx.workbook[name] = (["Line"] + [p.isoformat() for p in table["periods"]],
                                  [[label] + list(values) for label, values in table["rows"]])

        history = valuation_history(fin, ctx.prices, years)
        same_currency = (ctx.price_currency or fin.currency) == fin.currency
        blocks.append(Subheading("P/E and P/B at each fiscal year end"))
        if not same_currency:
            blocks.append(Note(f"Not calculated: the shares trade in {ctx.price_currency} while the statements are in "
                               f"{fin.currency}.", "unavailable"))
        elif any(h["price"] for h in history):
            cur = fin.currency
            blocks.append(Table(["Fiscal year end", "Share price", "Diluted EPS", "P/E", "Book value per share", "P/B",
                                 "Market value"],
                                [[h["period"].isoformat(), money(h["price"], cur, short=False),
                                  money(h["eps"], cur, short=False), number(h["pe"]) if h["pe"] else "n/m",
                                  money(h["bvps"], cur, short=False), number(h["pb"]) if h["pb"] else "n/m",
                                  money(h["market_cap"], cur)] for h in history]))
            blocks.append(Note("Share price: the close on the fiscal year end (or the last trading day before). Book "
                               "value per share: shareholders' equity / diluted average shares. n/m: not meaningful "
                               "(loss or negative equity)."))
            ctx.workbook["Valuation history"] = (["Fiscal year end", "Share price", "Diluted EPS", "P/E",
                                                  "Book value per share", "P/B", "Market value"],
                                                 [[h["period"].isoformat(), h["price"], h["eps"], h["pe"], h["bvps"],
                                                   h["pb"], h["market_cap"]] for h in history])
        else:
            blocks.append(Note("Share prices for the fiscal year ends are not available.", "unavailable"))
        blocks.append(Note("All figures and the full statements as published are in the Excel workbook (Save / "
                           "Export, Excel)."))
        return blocks


@register
class ScenarioSection(Section):
    key, title, data_name = "scenarios", "Scenario Analysis", "financial statements"
    needs = frozenset({"profile", "financials", "prices", "news", "fx"})
    ai_topics = "AI scenarios"
    JSON_FORMAT = ('Format: JSON only, no other text: {"scenarios": [{"name": "...", "description": "...", '
                   '"revenue_growth": 0.10, "net_margin": 0.20, "pe": 25, "probability": 0.5}]}')

    @staticmethod
    def _history(ctx) -> dict:
        fin = ctx.financials
        periods = fin.periods()[:ctx.options.statement_years]
        figures = [year_figures(fin, p) for p in periods]
        pes = [h["pe"] for h in valuation_history(fin, ctx.prices, ctx.options.statement_years) if h["pe"]]
        current_pe = (ctx.profile.valuation.get("Trailing P/E") if ctx.profile else None)
        latest = fin.value(REVENUE, periods[0]) if periods else None
        trailing = trailing_revenue(fin)
        if trailing:
            base, base_is = trailing["revenue"], f"revenue of the last four quarters (to {trailing['to'].isoformat()})"
        else:
            base, base_is = latest, (f"revenue of the fiscal year ended {periods[0].isoformat()}" if periods else "")
        # Yahoo's trailing figures for the company itself, from the competitor list (when it was gathered)
        own = next((p for p in ctx.peers if p.is_company), None)
        return {"periods": [p.isoformat() for p in periods],
                "revenue_growth": [f["revenue_growth"] for f in figures if f["revenue_growth"] is not None],
                "net_margin": [f["net_margin"] for f in figures if f["net_margin"] is not None],
                "pe_at_year_ends": pes, "current_pe": current_pe if isinstance(current_pe, (int, float)) else None,
                "latest_fiscal_year_revenue": latest, "base_revenue": base, "base_revenue_is": base_is,
                "net_margin_last_12_months": own.net_margin if own else None,
                "operating_margin_last_12_months": own.operating_margin if own else None,
                "revenue_growth_latest_quarter_vs_year_before": own.revenue_growth if own else None}

    def ai_task(self, ctx):
        if ctx.financials is None or ctx.financials.is_empty():
            return None
        h = self._history(ctx)
        stats = ctx.price_stats() or {}
        valuation = ctx.profile.valuation if ctx.profile else {}
        facts = {"company": {k: v for k, v in ctx.profile_facts().items() if k != "description"}, "history": h,
                 "quarterly_revenue": [(q.isoformat(), v, g) for q, v, g in quarterly_revenue(ctx.financials)[:5]],
                 "share_price": stats.get("last_close"), "share_returns": stats.get("returns"),
                 "analysts_mean_target_price": valuation.get("Analysts' mean target price"),
                 "forward_pe": valuation.get("Forward P/E"), "recent_news": ctx.news_titles()}
        return AITask(self.key, "Scenario analysis",
                      "Set 3 or 4 likely scenarios for the next 12 months (for example bear, base and bull). For each "
                      "give: a short name; a description of what happens, how it affects the business and expected "
                      "earnings, and why you chose its probability; revenue_growth (fraction: revenue of the next 12 "
                      f"months against history.base_revenue, the {h['base_revenue_is']}); net_margin (fraction); pe "
                      "(the price/earnings multiple the market would pay); probability (fraction; all probabilities add "
                      "up to 1). Base the numbers on the facts: the history of growth, margins and P/E, the recent "
                      "quarters and the news.", facts, self.JSON_FORMAT)

    def collect(self, ctx):
        return ctx.financials if ctx.financials and not ctx.financials.is_empty() else None

    def _from_history(self, h) -> list:
        """
        Low / median / high growth, anchored on today: revenue growth as in the company's weakest, median and
        strongest of the years shown, with the last 12 months' net margin (else the latest fiscal year's) and the
        current P/E (or the median year-end P/E) held fixed. Combining the extremes of growth, margin and P/E would
        give values no one expects (a P/E from a year of depressed earnings). These are a sensitivity to growth, not
        bear and bull cases: for a company whose growth is changing, every row can sit above or below today's price.
        """
        pe = h["current_pe"] or (statistics.median(h["pe_at_year_ends"]) if h["pe_at_year_ends"] else None)
        if not h["revenue_growth"] or not h["net_margin"] or not pe:
            return []
        trailing_margin = h.get("net_margin_last_12_months")
        margin = trailing_margin if trailing_margin and trailing_margin > 0 else h["net_margin"][0]
        margin_is = "the last 12 months' net margin" if margin is trailing_margin else "the latest net margin"
        pick = {"Low growth": min, "Median growth": statistics.median, "High growth": max}
        words = {"Low growth": "weakest", "Median growth": "median", "High growth": "strongest"}
        weights = {"Low growth": 0.25, "Median growth": 0.5, "High growth": 0.25}
        pe_source = "today's P/E" if h["current_pe"] else "the median fiscal year-end P/E"
        return [{"name": name, "probability": weights[name], "revenue_growth": f(h["revenue_growth"]),
                 "net_margin": margin, "pe": pe,
                 "description": f"Revenue growth as in the {words[name]} of the last {len(h['revenue_growth'])} "
                                f"fiscal years ({pct(f(h['revenue_growth']))}); {margin_is} ({pct(margin, False)}) "
                                f"and {pe_source} ({number(pe)})."}
                for name, f in pick.items()]

    def write(self, fin, ctx):
        h = self._history(ctx)
        blocks, scenarios, origin = [], [], "history"
        if ctx.ai_label is not None:
            text, error = ctx.ai_answers.get(self.key, (None, "no answer"))
            scenarios = clean_scenarios(parse_json(text)) if text else []
            if scenarios:
                origin = "ai"
            else:
                reason = error or "the answer had no usable scenarios"
                blocks.append(Note(f"AI scenarios unavailable ({reason}); scenarios from the company's own history are "
                                   f"shown instead.", "unavailable"))
        if not scenarios:
            scenarios = self._from_history(h)
        if not scenarios or not h["base_revenue"]:
            return blocks + [Note("Not enough history (growth, margins and P/E) for scenarios.", "unavailable")]

        stats = ctx.price_stats() or {}
        price = stats.get("last_close")
        market_cap = ctx.profile.market_cap if ctx.profile else None
        same_currency = (ctx.price_currency or fin.currency) == fin.currency
        fx = 1.0 if same_currency else ctx.fx_to_price
        cur = ctx.price_currency
        if fx is None:
            blocks.append(Note(f"Values not calculated: no exchange rate from {fin.currency} to {cur}.", "unavailable"))
            fx = 0.0
        result = scenario_values(scenarios, h["base_revenue"], market_cap, price, fx)
        rows = []
        for r in result["rows"]:
            rows.append([r["name"], pct(r["weight"], False), pct(r["revenue_growth"]), money(r["revenue"], fin.currency),
                         pct(r["net_margin"], False), money(r["net_income"], fin.currency), number(r["pe"]),
                         money(r["value"], cur, short=False) if r["value"] else "n/m", pct(r["change"])])
        if result["expected_value"]:
            rows.append(["Expected value (probability-weighted)", pct(result["probability_valued"] /
                                                                      result["probability_total"], False)
                         if result["probability_total"] else "", "", "", "", "", "",
                         money(result["expected_value"], cur, short=False), pct(result["expected_change"])])
        blocks.append(Table(["Scenario", "Probability", "Revenue growth", "Revenue, next 12 months", "Net margin",
                             "Net income", "P/E", "Value per share", "vs. current price"], rows,
                            caption=f"Growth from the {h['base_revenue_is']}: {money(h['base_revenue'], fin.currency)}."))
        blocks.append(BulletList([f"{s['name']}: {s['description']}" for s in scenarios if s.get("description")]))
        if origin == "ai":
            blocks.append(ai_note(ctx.ai_label, True))
            blocks.append(Note("The assumptions and probabilities are the AI's; revenue, net income and values are "
                               f"calculated by ChenQuant from them and the {h['base_revenue_is']}."))
        else:
            blocks.append(Note("Scenarios from the company's own history: past growth rates repeated with today's margin "
                               "and P/E, so they show how the value depends on growth, not a forecast. The probabilities "
                               "25% / 50% / 25% are a fixed rule, not an estimate. Choose an AI service for scenarios "
                               "with their own assumptions and estimated probabilities."))
        blocks.append(Note(f"Value per share: net income of the next 12 months × P/E" + ("" if same_currency else f", converted "
                           f"from {fin.currency} to {cur}") + ", compared with today's market value "
                           f"({money(market_cap, cur)}) and applied to the share price ({money(price, cur, short=False)}). "
                           "Loss-making scenarios get no value and are left out of the expected value."))
        ctx.workbook["Scenarios"] = (["Scenario", "Probability", "Revenue growth", "Revenue, next 12 months", "Net margin",
                                      "Net income", "P/E", "Value per share", "vs. current price"],
                                     [[r["name"], r["weight"], r["revenue_growth"], r["revenue"], r["net_margin"],
                                       r["net_income"], r["pe"], r["value"], r["change"]] for r in result["rows"]])
        return blocks


@register
class PriceSuggestionSection(Section):
    key, title, data_name = "price_suggestion", "Suggested Purchase and Target Prices", "price suggestion"
    needs = frozenset({"suggestion"})

    def build(self, ctx):
        if not ctx.options.include_price_suggestion:
            return None  # left out of the report
        return super().build(ctx)

    def collect(self, ctx):
        return ctx.suggestion

    def write(self, s, ctx):
        cur = ctx.price_currency
        rows = []
        if s.action:
            rows.append(["Signal", s.action])
        rows.append(["Suggested purchase price", money(s.entry, cur, short=False)])
        rows.append(["Target selling price", money(s.target, cur, short=False)])
        if s.entry and s.target:
            rows.append(["Distance to target", pct(s.target / s.entry - 1)])
        if s.stop:
            rows.append(["Stop loss", money(s.stop, cur, short=False)])
        if s.as_of:
            rows.append(["As of", s.as_of.isoformat()])
        blocks = [Table(["", s.model or "Suggestion"], rows)]
        if s.rationale:
            blocks.append(BulletList(list(s.rationale)))
        blocks.append(Note(f"Source: {s.source or s.model}. These levels come from the stated rules; they are not a "
                           f"forecast."))
        return blocks


@register
class PriceSection(Section):
    key, title, data_name = "price", "Share Price and Risk", "price history"
    needs = frozenset({"prices"})

    def collect(self, ctx):
        return ctx.price_stats()

    def write(self, st, ctx):
        cur = ctx.price_currency
        rows = [["Last close", f"{money(st['last_close'], cur, short=False)} ({st['last_date']})"],
                ["52-week range", f"{money(st['low_52w'], cur, short=False)} - {money(st['high_52w'], cur, short=False)}"]]
        rows += [[f"Return, {label}", pct(value)] for label, value in st["returns"].items()]
        if st["volatility_1y"] is not None:
            rows.append(["Volatility, 1 year (annualised)", pct(st["volatility_1y"], False)])
        if st["max_drawdown_1y"] is not None:
            rows.append(["Largest fall from a high, 1 year", pct(st["max_drawdown_1y"])])
        for key, n in (("sma50", 50), ("sma200", 200)):
            if st[key]:
                side = "above" if st["last_close"] >= st[key] else "below"
                rows.append([f"{n}-day moving average", f"{money(st[key], cur, short=False)} (price {side})"])
        return [Table(["", ""], rows),
                Note(f"From {st['bars']} daily closes, {st['first_date']} to {st['last_date']} "
                     f"({ctx.sources.get('price history', 'unknown source')}).")]


@register
class ValuationSection(Section):
    key, title, data_name = "valuation", "Valuation Today", "company profile"
    needs = frozenset({"profile"})

    def collect(self, ctx):
        return ctx.profile.valuation if ctx.profile else None

    def write(self, valuation, ctx):
        rows = []
        for label, value in valuation.items():
            if label == "Enterprise value" or label == "Analysts' mean target price":
                text = money(value, ctx.price_currency, short=label == "Enterprise value")
            elif label == "Dividend yield (TTM)":
                text = pct(value, False)
            elif isinstance(value, (int, float)):
                text = number(value)
            else:
                text = str(value)
            rows.append([label, text])
        return [Table(["", ""], rows)] + [Note(n) for n in ctx.profile.notes] + \
            [Note(f"As published by {ctx.profile.source}.")]

    def unavailable(self, ctx):
        return "Valuation ratios not available." if ctx.profile else super().unavailable(ctx)


@register
class NewsSection(Section):
    key, title, data_name = "news", "Recent News", "news"
    needs = frozenset({"news"})

    def collect(self, ctx):
        return ctx.news

    def write(self, news, ctx):
        items = []
        for n in news:
            detail = " · ".join(x for x in (n.published.strftime("%Y-%m-%d %H:%M") if n.published else "", n.publisher) if x)
            if n.summary:
                detail = f"{detail} — {n.summary}" if detail else n.summary
            items.append(LinkItem(n.title, n.link, detail) if n.link else (f"{n.title} ({detail})" if detail else n.title))
        return [BulletList(items), Note(f"Headlines from {ctx.sources.get('news', 'unknown source')}.")]


@register
class SourcesSection(Section):
    key, title, data_name = "sources", "Data Sources and Gaps", "sources"

    def collect(self, ctx):
        return True

    def write(self, _, ctx):
        blocks = []
        if ctx.sources:
            blocks.append(Table(["Data", "Source"], [[what.capitalize(), source] for what, source in ctx.sources.items()]))
        if ctx.ai_label:
            blocks.append(Paragraph(f"AI parts written by {ctx.ai_label}, each from its own request with only that part's "
                                    f"facts; your suggested prices and backtests are never sent."))
        if ctx.gaps:
            blocks.append(Paragraph("Not available:"))
            blocks.append(BulletList([f"{g.what.capitalize()} — {g.source}: {g.reason}" for g in ctx.gaps]))
        if ctx.fallbacks:
            blocks.append(Paragraph("Sources tried first:"))
            blocks.append(BulletList([f"{g.what.capitalize()} — {g.source}: {g.reason}" for g in ctx.fallbacks]))
        if not blocks:
            blocks.append(Note("No data sources were used."))
        return blocks
