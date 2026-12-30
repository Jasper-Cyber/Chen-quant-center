"""Offline tests of equity_report with in-memory sources. Run: python -m unittest discover equity_report/tests"""
import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from equity_report import FactsNarrator, ReportOptions, ReportService, TextModelNarrator, save_report
from equity_report.analysis import money, price_stats, statement_table, year_figures
from equity_report.models import (CAPEX, CompanyProfile, EQUITY, FinancialStatements, NET_INCOME, NewsItem,
                                  OPERATING_CASH_FLOW, REVENUE, Note, Table)
from equity_report.providers import CsvFinancials, FileNews, ManualSuggestion, NoSuggestion, ProviderError
from equity_report.providers.sec import parse_company_facts

FY24, FY25 = date(2024, 12, 31), date(2025, 12, 31)


def prices(days=800, start=100.0, step=0.001):
    index = pd.bdate_range(end="2026-11-13", periods=days)
    close = start * np.cumprod(np.full(days, 1 + step))
    return pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close, "volume": 1000},
                        index=index)


class Source:
    """One in-memory provider for every interface; values or exceptions per method."""

    def __init__(self, name="Test source", **answers):
        self.name, self.answers = name, answers

    def _answer(self, key):
        value = self.answers.get(key)
        if isinstance(value, Exception):
            raise value
        return value

    def profile(self, symbol):
        return self._answer("profile")

    def price_history(self, symbol, years):
        return self._answer("prices")

    def financials(self, symbol):
        return self._answer("financials")

    def news(self, symbol, limit):
        return (self._answer("news") or [])[:limit]


PROFILE = CompanyProfile(symbol="TEST", name="Test Corp <b>", sector="Technology", industry="Semiconductors",
                         country="United States", employees=1200, description="Makes test chips.", currency="USD",
                         market_cap=5e9, valuation={"Trailing P/E": 21.5, "Analysts' recommendation": "buy"},
                         source="Test source")
FINANCIALS = FinancialStatements(lines={REVENUE: {FY25: 1200.0, FY24: 1000.0}, NET_INCOME: {FY25: 120.0, FY24: 90.0},
                                        OPERATING_CASH_FLOW: {FY25: 200.0}, CAPEX: {FY25: -50.0}, EQUITY: {FY25: 600.0}},
                                 currency="USD", source="Test source")
NEWS = [NewsItem("Older headline", datetime(2026, 11, 1, 9, 0), "Wire", "https://example.com/1"),
        NewsItem("Newest headline", datetime(2026, 11, 12, 15, 30), "Paper", "https://example.com/2")]


def service(source=None, suggestions=None, narrator=None, **chains):
    source = source or Source(profile=PROFILE, prices=prices(), financials=FINANCIALS, news=sorted(NEWS, key=lambda n: n.published, reverse=True))
    return ReportService(profiles=chains.get("profiles", [source]), prices=chains.get("prices", [source]),
                         financials=chains.get("financials", [source]), news=chains.get("news", [source]),
                         suggestions=suggestions, narrator=narrator)


class AnalysisTests(unittest.TestCase):
    def test_price_stats(self):
        st = price_stats(prices(days=300, step=0.001))
        self.assertAlmostEqual(st["returns"]["1 month"], 1.001 ** 21 - 1, places=9)
        self.assertNotIn("3 years", st["returns"])  # not enough history
        self.assertAlmostEqual(st["max_drawdown_1y"], 0.0)  # a rising series never falls from a high
        self.assertAlmostEqual(st["volatility_1y"], 0.0, places=9)

    def test_year_figures_and_free_cash_flow(self):
        f = year_figures(FINANCIALS, FY25)
        self.assertAlmostEqual(f["revenue_growth"], 0.2)
        self.assertAlmostEqual(f["net_margin"], 0.1)
        self.assertAlmostEqual(f["free_cash_flow"], 150.0)  # operating cash flow + capex
        self.assertAlmostEqual(f["return_on_equity"], 0.2)
        headers, rows = statement_table(FINANCIALS, 4)
        self.assertEqual(headers, ["Fiscal year end", "2025-12-31", "2024-12-31"])
        self.assertIn(["Revenue growth", "+20.00%", "n/a"], rows)

    def test_money(self):
        self.assertEqual(money(478.834e9), "$478.83B")
        self.assertEqual(money(-9.041e9), "-$9.04B")
        self.assertEqual(money(1234.5, "KRW", short=False), "₩1,234.50")
        self.assertEqual(money(None), "n/a")


class ServiceTests(unittest.TestCase):
    def test_full_report(self):
        messages = []
        svc = service(suggestions=ManualSuggestion(100.0, 110.0, 95.0, "buy"))
        svc.subscribe(messages.append)
        report = svc.build("test")
        self.assertEqual([s.key for s in report.sections],
                         ["summary", "overview", "industry_chain", "competition", "factors", "financials", "scenarios",
                          "valuation", "price", "price_suggestion", "news", "sources"])
        summary = report.section("summary").blocks[0].items
        self.assertTrue(any("revenue $1,200.00" in s.lower() or "+20.00% on the year before" in s for s in summary), summary)
        suggestion = report.section("price_suggestion").blocks[0]
        self.assertIn(["Distance to target", "+10.00%"], suggestion.rows)
        self.assertIn(["Signal", "BUY"], suggestion.rows)
        self.assertEqual(report.gaps, [])
        self.assertTrue(messages and messages[-1].startswith("Report on TEST ready"))

    def test_missing_data_is_reported_not_filled(self):
        source = Source(profile=None, prices=ProviderError("offline"), financials=FINANCIALS, news=[])
        report = service(source).build("TEST")
        overview = report.section("overview").blocks
        self.assertEqual(len(overview), 1)
        self.assertIsInstance(overview[0], Note)
        self.assertEqual(overview[0].kind, "unavailable")
        self.assertIn("offline", report.section("price").blocks[0].text)
        self.assertEqual({g.what for g in report.gaps}, {"company profile", "price history", "news"})

    def test_chain_falls_back(self):
        failing = Source("First source", financials=ProviderError("timed out"))
        working = Source("Second source", financials=FINANCIALS)
        svc = service(financials=[failing, working])
        ctx = svc.gather("TEST", ReportOptions(sections=("financials",)))
        self.assertEqual(ctx.financials.lines, FINANCIALS.lines)
        self.assertEqual(ctx.sources["financial statements"], "Second source")
        self.assertEqual([(g.source, g.reason) for g in ctx.fallbacks], [("First source", "timed out")])
        self.assertEqual(ctx.gaps, [])

    def test_only_needed_sources_are_asked(self):
        source = Source(profile=AssertionError("profile must not be asked"), financials=AssertionError("no statements"),
                        news=NEWS)
        report = service(source).build("TEST", ReportOptions(sections=("news",)))
        self.assertEqual([s.key for s in report.sections], ["news"])
        self.assertEqual(report.gaps, [])  # asking them would have recorded their errors as gaps

    def test_suggestion_is_optional(self):
        for suggestions, options in ((None, ReportOptions()), (NoSuggestion(), ReportOptions()),
                                     (ManualSuggestion(1, 2), ReportOptions(include_price_suggestion=False))):
            report = service(suggestions=suggestions).build("TEST", options)
            self.assertIsNone(report.section("price_suggestion"))

    def test_text_model_narrator(self):
        prompts = []
        narrator = TextModelNarrator(lambda p: prompts.append(p) or "First paragraph.\n\nSecond paragraph.", "Model X")
        report = service(narrator=narrator).build("TEST", ReportOptions(sections=("summary",)))
        blocks = report.section("summary").blocks
        self.assertEqual([b.text for b in blocks[:2]], ["First paragraph.", "Second paragraph."])
        self.assertEqual(blocks[-1].kind, "ai")
        self.assertIn("Base every statement about the company on the facts below", prompts[0])
        self.assertIn('"revenue": 1200.0', prompts[0])

    def test_text_model_failure_falls_back_to_figures(self):
        def broken(prompt):
            raise TimeoutError("model offline")
        report = service(narrator=TextModelNarrator(broken)).build("TEST", ReportOptions(sections=("summary",)))
        blocks = report.section("summary").blocks
        self.assertEqual(blocks[0].kind, "unavailable")
        self.assertIn("model offline", blocks[0].text)
        self.assertTrue(blocks[1].items)  # the figures instead


class FileAndSecTests(unittest.TestCase):
    def test_csv_financials(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "f.csv")
            path.write_text("Line,2025-12-31,2024\nTotal Revenue,\"1,200\",1000\nNet income,120,\n", encoding="utf-8")
            fin = CsvFinancials(path, currency="USD").financials("ANY")
            self.assertEqual(fin.lines[REVENUE], {FY25: 1200.0, date(2024, 12, 31): 1000.0})
            self.assertEqual(fin.lines[NET_INCOME], {FY25: 120.0})
            path.write_text("Line,2025\nSomething else,1\n", encoding="utf-8")
            with self.assertRaises(ProviderError):
                CsvFinancials(path).financials("ANY")

    def test_news_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "n.json")
            path.write_text(json.dumps([{"title": "A", "published": "2026-11-10T08:00", "symbol": "TEST"},
                                        {"title": "B", "symbol": "OTHER"}, {"title": "C", "published": "2026-11-12"}]))
            self.assertEqual([n.title for n in FileNews(path).news("test", 10)], ["C", "A"])

    def test_sec_company_facts(self):
        def fact(val, start, end, form="10-K", fp="FY", filed="2026-02-01"):
            return {"val": val, "start": start, "end": end, "form": form, "fp": fp, "filed": filed}
        facts = {"facts": {"us-gaap": {
            "Revenues": {"units": {"USD": [fact(1000, "2024-01-01", "2024-12-31"), fact(1200, "2025-01-01", "2025-12-31"),
                                           fact(1210, "2025-01-01", "2025-12-31", filed="2026-06-01", form="10-K/A"),
                                           fact(300, "2025-10-01", "2025-12-31"),  # a quarter inside the 10-K
                                           fact(999, "2025-01-01", "2025-12-31", form="10-Q", fp="Q4")]}},
            "Assets": {"units": {"USD": [{"val": 5000, "end": "2025-12-31", "form": "10-K", "fp": "FY", "filed": "2026-02-01"}]}},
            "PaymentsToAcquirePropertyPlantAndEquipment": {"units": {"USD": [fact(80, "2025-01-01", "2025-12-31")]}},
        }}}
        lines = parse_company_facts(facts)
        self.assertEqual(lines[REVENUE], {FY25: 1210.0, FY24: 1000.0})  # the restated figure wins
        self.assertEqual(lines["Total assets"], {FY25: 5000.0})
        self.assertEqual(lines[CAPEX], {FY25: -80.0})


class YahooProfileTests(unittest.TestCase):
    def test_mixed_currency_ratios_are_left_out(self):
        from types import SimpleNamespace
        from equity_report.providers.yahoo import YahooFinance
        yahoo = YahooFinance()
        # SKHY on 2026-11-18: an ADR priced in USD of a company reporting in KRW
        yahoo._tickers["SKHY"] = SimpleNamespace(info={
            "longName": "SK hynix Inc.", "currency": "USD", "financialCurrency": "KRW", "trailingPE": 7.79,
            "priceToSalesTrailing12Months": 0.0032, "enterpriseToEbitda": -0.452, "enterpriseValue": -9.78e13,
            "trailingAnnualDividendYield": 21.48, "priceToBook": 3.80})
        p = yahoo.profile("SKHY")
        self.assertEqual((p.currency, p.financial_currency), ("USD", "KRW"))
        self.assertEqual(set(p.valuation), {"Trailing P/E", "Price / book"})
        self.assertIn("mixes the two currencies", p.notes[0])
        yahoo._tickers["AAPL"] = SimpleNamespace(info={"longName": "Apple Inc.", "currency": "USD",
                                                       "financialCurrency": "USD", "enterpriseToEbitda": 30.0})
        self.assertEqual(yahoo.profile("AAPL").valuation, {"EV / EBITDA": 30.0})


class FakeResponse:
    def __init__(self, status, body):
        self.status_code, self._body, self.text = status, body, json.dumps(body)

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, response):
        self.response, self.calls = response, []

    def post(self, url, **kw):
        self.calls.append((url, kw))
        return self.response

    def get(self, url, **kw):
        self.calls.append((url, kw))
        return self.response


class AIServiceTests(unittest.TestCase):
    def test_openai(self):
        from equity_report.ai import AIServiceError, make_completion
        s = FakeSession(FakeResponse(200, {"choices": [{"message": {"content": "Summary text."}}]}))
        self.assertEqual(make_completion("chatgpt", "sk-test", "gpt-x", s)("prompt"), "Summary text.")
        url, kw = s.calls[0]
        self.assertTrue(url.endswith("/chat/completions"))
        self.assertEqual(kw["headers"]["Authorization"], "Bearer sk-test")
        self.assertEqual(kw["json"]["model"], "gpt-x")
        bad = FakeSession(FakeResponse(404, {"error": {"message": "The model `gpt-x` does not exist"}}))
        with self.assertRaisesRegex(AIServiceError, "does not exist"):
            make_completion("chatgpt", "sk-test", "gpt-x", bad)("prompt")
        with self.assertRaisesRegex(AIServiceError, "no OpenAI API key"):
            make_completion("chatgpt", "", "gpt-x")("prompt")

    def test_gemini(self):
        from equity_report.ai import make_completion
        s = FakeSession(FakeResponse(200, {"candidates": [{"content": {"parts": [
            {"text": "thinking...", "thought": True}, {"text": "Answer."}]}}]}))
        self.assertEqual(make_completion("gemini", "g-key", "models/gemini-x", s)("prompt"), "Answer.")
        url, kw = s.calls[0]
        self.assertTrue(url.endswith("/models/gemini-x:generateContent"))
        self.assertEqual(kw["headers"]["x-goog-api-key"], "g-key")
        self.assertNotIn("key=", url)  # the key is not put in the URL

    def test_list_models(self):
        from equity_report.ai import list_models
        s = FakeSession(FakeResponse(200, {"data": [{"id": "gpt-5.5"}, {"id": "gpt-image-2"}, {"id": "text-embedding-3"},
                                                    {"id": "o4-mini"}, {"id": "gpt-6.2-sol"}]}))
        self.assertEqual(list_models("chatgpt", "k", s), ["o4-mini", "gpt-6.2-sol", "gpt-5.5"])
        s = FakeSession(FakeResponse(200, {"models": [
            {"name": "models/gemini-flash-latest", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]}]}))
        self.assertEqual(list_models("gemini", "k", s), ["gemini-flash-latest"])

    def test_private_results_are_not_sent(self):
        prompts = []
        narrator = TextModelNarrator(lambda p: prompts.append(p) or "Text.", "Model X")
        svc = service(suggestions=ManualSuggestion(100.0, 123.45), narrator=narrator)
        report = svc.build("TEST", ReportOptions(sections=("summary", "price_suggestion")))
        self.assertNotIn("123.45", prompts[0])
        self.assertNotIn("price_suggestion", prompts[0])
        self.assertIn("price suggestion was not sent", report.section("summary").blocks[-1].text)


class ClaudeCodeTests(unittest.TestCase):
    def test_find_claude_code_picks_newest_extension_copy(self):
        from unittest import mock
        from equity_report import ai
        with tempfile.TemporaryDirectory() as home:
            exe = "claude.exe" if __import__("os").name == "nt" else "claude"
            for version in ("2.1.259", "2.1.327", "2.1.30"):
                folder = Path(home, ".vscode", "extensions", f"anthropic.claude-code-{version}-win32-x64",
                              "resources", "native-binary")
                folder.mkdir(parents=True)
                (folder / exe).write_bytes(b"")
            with mock.patch.object(ai.shutil, "which", return_value=None), mock.patch.object(ai.Path, "home", return_value=Path(home)):
                self.assertIn("2.1.327", ai.find_claude_code())
                self.assertEqual(ai.find_claude_code(str(folder / exe)), str(folder / exe))  # a path set in Settings
            with mock.patch.object(ai.shutil, "which", return_value="C:/bin/claude.exe"):
                self.assertEqual(ai.find_claude_code(), "C:/bin/claude.exe")  # a standalone install first

    def test_claude_code_complete(self):
        from types import SimpleNamespace
        from unittest import mock
        from equity_report import ai
        calls = []

        def fake_run(args, **kw):
            calls.append((args, kw))
            return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(
                {"type": "result", "subtype": "success", "is_error": False, "result": "Plan answer."}))
        env = {"CLAUDECODE": "1", "ANTHROPIC_API_KEY": "sk-should-not-pass", "PATH": "x"}
        with mock.patch.object(ai, "find_claude_code", return_value="claude.exe"), \
                mock.patch.object(ai.subprocess, "run", side_effect=fake_run), mock.patch.dict(ai.os.environ, env, clear=True):
            self.assertEqual(ai.make_completion("claude_code", model="haiku")("the prompt"), "Plan answer.")
        args, kw = calls[0]
        self.assertEqual(args[:2], ["claude.exe", "-p"])
        self.assertEqual(args[args.index("--tools") + 1], "")  # no tools
        self.assertIn("--no-session-persistence", args)
        self.assertNotIn("--bare", args)  # minimal mode would refuse the subscription sign-in
        self.assertEqual(args[args.index("--model") + 1], "haiku")
        self.assertEqual(kw["input"], "the prompt")  # through standard input, not the command line
        self.assertNotIn("ANTHROPIC_API_KEY", kw["env"])  # the user's plan, never an API key
        self.assertNotIn("CLAUDECODE", kw["env"])

    def test_claude_code_errors(self):
        from types import SimpleNamespace
        from unittest import mock
        from equity_report import ai
        limit = SimpleNamespace(returncode=1, stderr="", stdout=json.dumps(
            {"type": "result", "subtype": "success", "is_error": True, "result": "Claude usage limit reached"}))
        with mock.patch.object(ai, "find_claude_code", return_value="claude.exe"), \
                mock.patch.object(ai.subprocess, "run", return_value=limit):
            with self.assertRaisesRegex(ai.AIServiceError, "usage limit reached"):
                ai.claude_code_complete("p")
        with mock.patch.object(ai, "find_claude_code", return_value=None):
            with self.assertRaisesRegex(ai.AIServiceError, "not found"):
                ai.claude_code_complete("p")

    def test_copy_paste_summary(self):
        from equity_report.service import apply_pasted_answer, copy_paste_request
        report = service(suggestions=ManualSuggestion(100.0, 123.45)).build("TEST")
        request = copy_paste_request(report)
        self.assertIn("=== PART: summary ===", request)
        self.assertIn("=== PART: scenarios ===", request)
        self.assertNotIn("123.45", request)  # the suggestion stays private here too
        answer = ("=== PART: summary ===\nPasted one.\n\nPasted two.\n\n=== PART: industry_chain ===\n"
                  "### Supply chain\nIndustry knowledge: chips come from foundries.")
        report = apply_pasted_answer(report, answer, "ChatGPT (answer pasted from the chat app)")
        blocks = report.section("summary").blocks
        self.assertEqual([b.text for b in blocks[:2]], ["Pasted one.", "Pasted two."])
        self.assertIn("ChatGPT (answer pasted from the chat app)", blocks[-1].text)
        chain = report.section("industry_chain").blocks
        self.assertTrue(any(getattr(b, "text", "") == "Supply chain" for b in chain))
        self.assertIn("not in the pasted answer", report.section("competition").blocks[-1].text)


class AddOnSectionTests(unittest.TestCase):
    def test_extra_source_and_section(self):
        from equity_report.models import Image
        from equity_report.sections import SECTIONS, Section, register

        class Backtest:
            name = "Test backtester"
            asked = 0

            def collect(self, symbol, options):
                Backtest.asked += 1
                return {"facts": {"strategy": "S", "start": "2024-01-01", "end": "2026-01-01", "total_return": 0.25,
                                  "sharpe_ratio": 1.2, "max_drawdown": -0.1, "trades": 7},
                        "chart": b"\\x89PNG fake"}

        @register
        class BacktestSection(Section):
            key, title, data_name = "test_backtest", "Backtest", "test_backtest"
            needs = frozenset({"backtest"})

            def collect(self, ctx):
                return ctx.extras.get("backtest")

            def write(self, data, ctx):
                return [Image("bt.png", data["chart"], "Equity curve")]
        try:
            svc = service()
            svc.extras = {"backtest": Backtest()}
            svc.build("TEST", ReportOptions(sections=("summary",)))
            self.assertEqual(Backtest.asked, 0)  # not needed, not asked
            report = svc.build("TEST", ReportOptions(sections=("summary", "test_backtest")))
            self.assertEqual(Backtest.asked, 1)
            self.assertTrue(any("Backtest (S, 2024-01-01 to 2026-01-01): return +25.00%" in s
                                for s in report.section("summary").blocks[0].items))
            with tempfile.TemporaryDirectory() as tmp:
                save_report(report, Path(tmp, "r.md"))
                self.assertEqual(Path(tmp, "bt.png").read_bytes(), b"\\x89PNG fake")
                self.assertIn("data:image/png;base64,", save_report(report, Path(tmp, "r.html")).read_text(encoding="utf-8"))
        finally:
            SECTIONS.pop("test_backtest", None)


class FrameworkTests(unittest.TestCase):
    """The analysis frame: valuation history, factors, scenarios, competitors, per-part AI and the workbook."""

    FY = [date(2021, 12, 31), date(2022, 12, 31), date(2023, 12, 31), date(2024, 12, 31), date(2025, 12, 31)]

    def fin(self):
        from equity_report import models as m
        lines = {
            m.REVENUE: dict(zip(self.FY, [800.0, 900.0, 1000.0, 1100.0, 1210.0])),
            m.COST_OF_REVENUE: dict(zip(self.FY, [400.0, 450.0, 500.0, 550.0, 600.0])),
            m.NET_INCOME: dict(zip(self.FY, [80.0, 90.0, 110.0, 99.0, 121.0])),
            m.DILUTED_EPS: dict(zip(self.FY, [0.8, 0.9, 1.1, 0.99, 1.21])),
            m.DILUTED_SHARES: dict(zip(self.FY, [100.0] * 5)),
            m.EQUITY: dict(zip(self.FY, [400.0, 450.0, 500.0, 550.0, 605.0])),
            m.INVENTORY: dict(zip(self.FY, [100.0, 90.0, 100.0, 110.0, 120.0])),
            m.UNUSUAL_ITEMS: {self.FY[3]: -20.0},
        }
        return FinancialStatements(lines=lines, currency="USD", source="Test source",
                                   tables={"Income statement": {"periods": self.FY[::-1], "rows": [("Total Revenue", [1210.0, 1100.0, 1000.0, 900.0, 800.0])]}},
                                   quarterly={REVENUE: {date(2025, 12, 31): 330.0, date(2024, 12, 31): 300.0, date(2025, 9, 30): 300.0}})

    def year_end_prices(self):
        index = pd.bdate_range("2021-06-01", "2026-11-13")
        return pd.DataFrame({"open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0, "volume": 1}, index=index)

    def test_valuation_history_and_factors(self):
        from equity_report.analysis import factor_figures, growth_rates, valuation_history
        fin, prices = self.fin(), self.year_end_prices()
        h = valuation_history(fin, prices, 5)
        self.assertEqual(h[0]["period"], self.FY[-1])
        self.assertAlmostEqual(h[0]["pe"], 10.0 / 1.21)
        self.assertAlmostEqual(h[0]["pb"], 10.0 / 6.05)  # equity / diluted shares = 6.05 per share
        f = factor_figures(fin, self.FY[-1])
        self.assertAlmostEqual(f["inventory_days"], 120.0 / 600.0 * 365)
        self.assertAlmostEqual(factor_figures(fin, self.FY[3])["unusual_share"], -20.0 / 99.0)
        g = growth_rates(fin)["Revenue"]
        self.assertAlmostEqual(g["cagr"], (1210.0 / 800.0) ** (1 / g["years"]) - 1)

    def test_scenario_values(self):
        from equity_report.analysis import clean_scenarios, scenario_values
        scenarios = clean_scenarios({"scenarios": [
            {"name": "Bear", "revenue_growth": -0.1, "net_margin": -0.05, "pe": 10, "probability": 0.25},
            {"name": "Base", "revenue_growth": 0.1, "net_margin": 0.1, "pe": 20, "probability": 0.5},
            {"name": "Bull", "revenue_growth": "0.2", "net_margin": 0.12, "pe": 25, "probability": 0.25},
            {"name": "Broken", "pe": 10}]})
        self.assertEqual([s["name"] for s in scenarios], ["Bear", "Base", "Bull"])  # incomplete one dropped
        result = scenario_values(scenarios, revenue=1000.0, market_cap=2000.0, price=20.0, fx=1.0)
        base = result["rows"][1]
        self.assertAlmostEqual(base["value"], 20.0 * (1100.0 * 0.1 * 20 / 2000.0))  # 22.0
        self.assertIsNone(result["rows"][0]["value"])  # a loss gets no value
        bull = 20.0 * (1200.0 * 0.12 * 25 / 2000.0)
        self.assertAlmostEqual(result["expected_value"], (0.5 * base["value"] + 0.25 * bull) / 0.75)
        # an ADR priced in USD of a company reporting in KRW: only the market values matter
        adr = scenario_values(scenarios[1:2], revenue=1_000_000.0, market_cap=100.0, price=50.0, fx=0.001)
        self.assertAlmostEqual(adr["rows"][0]["value"], 50.0 * (1_100_000 * 0.1 * 20 * 0.001 / 100.0))

    def test_merge_financials(self):
        from equity_report.service import merge_financials
        sec = FinancialStatements(lines={REVENUE: {date(2020, 12, 31): 700.0, date(2025, 12, 31): 1211.0}},
                                  currency="USD", source="SEC EDGAR")
        merged = merge_financials([("SEC EDGAR", sec), ("Yahoo Finance", self.fin())])
        self.assertEqual(merged.lines[REVENUE][date(2025, 12, 31)], 1211.0)  # the first source wins
        self.assertEqual(merged.lines[REVENUE][date(2020, 12, 31)], 700.0)
        self.assertEqual(merged.lines[REVENUE][date(2021, 12, 31)], 800.0)  # filled from the second
        self.assertIn("Income statement", merged.tables)
        self.assertEqual(merged.source, "SEC EDGAR + Yahoo Finance")
        krw = FinancialStatements(lines={NET_INCOME: {date(2019, 12, 31): 5.0}}, currency="KRW", source="X")
        self.assertNotIn(date(2019, 12, 31), merge_financials([("A", sec), ("X", krw)]).lines.get(NET_INCOME, {}))

    def frame_service(self, narrator=None):
        from equity_report.models import Peer
        source = Source(profile=PROFILE, prices=self.year_end_prices(), financials=self.fin(), news=NEWS)

        class Peers:
            name = "Test peers"

            def peers(self, symbol, profile, limit):
                return [Peer("TEST", "Test Corp", revenue=1210.0, revenue_usd=1210.0, gross_margin=0.5, is_company=True),
                        Peer("BIG", "Big Rival", revenue=3630.0, revenue_usd=3630.0, gross_margin=0.6)]

        class Markets:
            def market_series(self, symbol, years):
                return None

            def fx_rate(self, a, b):
                return 1.0
        return ReportService(profiles=[source], prices=[source], financials=[source], news=[source], peers=[Peers()],
                             markets=Markets(), narrator=narrator)

    def test_one_request_per_part(self):
        prompts = []

        def complete(prompt):
            prompts.append(prompt)
            if '"Scenario analysis"' in prompt:
                return json.dumps({"scenarios": [{"name": "Base", "description": "Steady.", "revenue_growth": 0.1,
                                                  "net_margin": 0.1, "pe": 20, "probability": 1.0}]})
            if '"Industry analysis: competition (horizontal)"' in prompt:
                raise TimeoutError("took too long")
            return "### Margin\nIndustry knowledge: margins are steady.\n- point one\n- point two"
        report = self.frame_service(TextModelNarrator(complete, "Model X")).build("TEST")
        self.assertEqual(len(prompts), 5)  # summary, value chain, competition, factors, scenarios
        self.assertTrue(all("Base every statement" in p for p in prompts))
        chain = report.section("industry_chain").blocks
        self.assertTrue(any(type(b).__name__ == "Subheading" and b.text == "Margin" for b in chain))
        self.assertTrue(any(type(b).__name__ == "BulletList" and b.items == ["point one", "point two"] for b in chain))
        self.assertIn("Industry knowledge", chain[-1].text)  # the general-knowledge caveat
        competition = report.section("competition").blocks
        self.assertIn("took too long", competition[-1].text)  # one failed part, the others still there
        peers_table = competition[0]
        self.assertEqual(peers_table.rows[0][3], "25.00%")  # 1210 of 4840
        scenario_table = report.section("scenarios").blocks[0]
        self.assertEqual(scenario_table.rows[0][0], "Base")
        self.assertIn("Scenarios", report.tables)

    def test_no_ai_frame(self):
        report = self.frame_service().build("TEST")
        self.assertIn("AI analysis not requested", report.section("industry_chain").blocks[-1].text)
        scenarios = report.section("scenarios").blocks
        self.assertEqual([r[0] for r in scenarios[0].rows][:3], ["Low growth", "Median growth", "High growth"])
        self.assertTrue(any("fixed rule" in getattr(b, "text", "") for b in scenarios))
        history = next(b for b in report.section("financials").blocks
                       if isinstance(b, Table) and b.headers[0] == "Fiscal year end" and "P/E" in b.headers)
        self.assertEqual(history.rows[0][3], f"{10 / 1.21:,.2f}")
        with tempfile.TemporaryDirectory() as tmp:
            path = save_report(report, Path(tmp, "data.xlsx"))
            from openpyxl import load_workbook
            book = load_workbook(path)
            self.assertEqual(book.sheetnames[:4], ["About", "Key figures", "Income statement", "Valuation history"])
            self.assertEqual(book["Key figures"]["A2"].value, "Revenue")
            self.assertEqual(book["Key figures"]["B2"].value, 1210.0)

    def test_scenarios_grow_from_last_four_quarters(self):
        from equity_report.analysis import trailing_revenue
        fin = self.fin()
        self.assertIsNone(trailing_revenue(fin))  # three quarters only: the fiscal year is the base
        fin.quarterly[REVENUE] = {date(2026, 3, 31): 320.0, date(2026, 6, 30): 340.0, date(2026, 9, 30): 360.0,
                                  date(2025, 12, 31): 330.0, date(2025, 9, 30): 300.0}
        ttm = trailing_revenue(fin)
        self.assertEqual((ttm["revenue"], ttm["to"]), (1350.0, date(2026, 9, 30)))
        report = self.frame_service().build("TEST")  # its own statements: no quarters after the fiscal year
        self.assertIn("fiscal year ended 2025-12-31", report.section("scenarios").blocks[0].caption)
        gapped = dict(fin.quarterly[REVENUE])
        del gapped[date(2026, 3, 31)]
        fin.quarterly[REVENUE] = gapped
        self.assertIsNone(trailing_revenue(fin))  # a missing quarter: no trailing figure

    def test_sec_quarterly_revenue(self):
        from equity_report.providers.sec import parse_quarterly_revenue

        def fact(val, start, end, form, fp="Q1"):
            return {"val": val, "start": start, "end": end, "form": form, "fp": fp, "filed": "2026-01-01"}
        facts = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
            fact(100, "2025-01-01", "2025-03-31", "10-Q"), fact(110, "2025-04-01", "2025-06-30", "10-Q"),
            fact(120, "2025-07-01", "2025-09-30", "10-Q"), fact(500, "2025-01-01", "2025-12-31", "10-K", "FY")]}}}}}
        q = parse_quarterly_revenue(facts)
        self.assertEqual(q[date(2025, 12, 31)], 170.0)  # the year less its first three quarters
        self.assertEqual(q[date(2025, 3, 31)], 100.0)


class RendererTests(unittest.TestCase):
    def test_formats(self):
        report = service(suggestions=ManualSuggestion(100.0, 110.0)).build("TEST")
        with tempfile.TemporaryDirectory() as tmp:
            md = save_report(report, Path(tmp, "r.md")).read_text(encoding="utf-8")
            self.assertIn("## Suggested Purchase and Target Prices", md)
            self.assertIn("[Newest headline](https://example.com/2)", md)
            page = save_report(report, Path(tmp, "r.html")).read_text(encoding="utf-8")
            self.assertIn("Test Corp &lt;b&gt;", page)  # names are escaped
            self.assertNotIn("Test Corp <b>", page)
            docx_bytes = save_report(report, Path(tmp, "r.docx")).read_bytes()
            self.assertTrue(docx_bytes.startswith(b"PK"))
            with self.assertRaises(ValueError):
                save_report(report, Path(tmp, "r.pdf"))


if __name__ == "__main__":
    unittest.main()
