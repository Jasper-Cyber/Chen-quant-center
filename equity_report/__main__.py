"""
Command line: python -m equity_report SYMBOL [options]

Examples
    python -m equity_report AAPL
    python -m equity_report NVDA --ai claude_code --excel reports/NVDA.xlsx
    python -m equity_report MSFT -o reports/MSFT.docx --sections summary,financials,news
    python -m equity_report NVDA --financials-csv nvda.csv --news-file nvda_news.json
    python -m equity_report TSLA --entry 380 --target 430 --stop 355 --action BUY
    python -m equity_report AAPL --sec-user-agent "Jane Doe jane@example.com"   (or set SEC_USER_AGENT)
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import date
from pathlib import Path

from equity_report.models import DEFAULT_SECTIONS, ReportOptions
from equity_report.providers.suggestions import ManualSuggestion
from equity_report.renderers import RENDERERS
from equity_report.sections import SECTIONS
from equity_report.service import ReportService


def parse_args(argv=None):
    parser = argparse.ArgumentParser(prog="python -m equity_report", description="Write a company research report "
                                     "from public financial data and news.")
    parser.add_argument("symbol", help="stock symbol, e.g. AAPL")
    parser.add_argument("-o", "--output", help="file to write: .md, .html or .docx "
                        "(default: SYMBOL_report_YYYYMMDD.html in the current folder)")
    parser.add_argument("--sections", default=",".join(DEFAULT_SECTIONS),
                        help=f"comma-separated sections in order (default: all). Known: {', '.join(SECTIONS)}")
    parser.add_argument("--financials-csv", action="append", default=[], metavar="FILE",
                        help="annual figures from a CSV file, used before the online sources (repeatable)")
    parser.add_argument("--news-file", action="append", default=[], metavar="FILE",
                        help="news from a CSV or JSON file, used before Yahoo Finance news (repeatable)")
    parser.add_argument("--sec-user-agent", default=os.environ.get("SEC_USER_AGENT"),
                        help="name and e-mail the SEC requires to use its EDGAR data (or set SEC_USER_AGENT)")
    parser.add_argument("--entry", type=float, help="suggested purchase price to show in the report")
    parser.add_argument("--target", type=float, help="target selling price to show in the report")
    parser.add_argument("--stop", type=float, help="stop-loss price to show in the report")
    parser.add_argument("--action", choices=["BUY", "SELL", "buy", "sell"], help="signal shown with the prices")
    parser.add_argument("--ai", choices=["claude_code", "chatgpt", "gemini"],
                        help="let Claude (your Claude plan, through Claude Code), ChatGPT or Gemini write the analysis "
                             "parts, one request each (API keys in OPENAI_API_KEY / GEMINI_API_KEY)")
    parser.add_argument("--ai-model", help="model name (default: sonnet / gpt-5.5 / gemini-flash-latest)")
    parser.add_argument("--max-news", type=int, default=10)
    parser.add_argument("--years", type=int, default=5, help="fiscal years in the statements table (default 5)")
    parser.add_argument("--excel", metavar="FILE", help="also save the report's data as an Excel workbook (.xlsx)")
    parser.add_argument("-q", "--quiet", action="store_true", help="no progress messages")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    sections = tuple(s.strip() for s in args.sections.split(",") if s.strip())
    unknown = [s for s in sections if s not in SECTIONS]
    if unknown:
        print(f"Unknown section(s): {', '.join(unknown)}. Known: {', '.join(SECTIONS)}", file=sys.stderr)
        return 2
    suggestion = None
    if args.entry is not None or args.target is not None:
        suggestion = ManualSuggestion(args.entry, args.target, args.stop, args.action)
    narrator = None
    if args.ai:
        from equity_report.ai import PROVIDERS, make_completion
        from equity_report.narrators import TextModelNarrator
        key = {"chatgpt": os.environ.get("OPENAI_API_KEY", ""), "gemini": os.environ.get("GEMINI_API_KEY", "")}.get(args.ai, "")
        model = args.ai_model or PROVIDERS[args.ai]["default_model"]
        narrator = TextModelNarrator(make_completion(args.ai, key, model), f"{PROVIDERS[args.ai]['label']}, {model}")
    service = ReportService.standalone(sec_user_agent=args.sec_user_agent, financial_files=args.financials_csv,
                                       news_files=args.news_file, suggestions=suggestion, narrator=narrator)
    if not args.quiet:
        service.subscribe(lambda message: print(message, file=sys.stderr))
    options = ReportOptions(sections=sections, include_price_suggestion=suggestion is not None,
                            max_news=args.max_news, statement_years=args.years)
    output = args.output or f"{args.symbol.upper()}_report_{date.today():%Y%m%d}.html"
    if Path(output).suffix.lower() not in RENDERERS and Path(output).suffix.lower() != ".xlsx":
        print(f"Unsupported report format '{Path(output).suffix}' (use {', '.join(RENDERERS)})", file=sys.stderr)
        return 2
    report, path = service.build_and_save(args.symbol, output, options)
    print(path)
    if args.excel:
        from equity_report.renderers import save_report
        print(save_report(report, args.excel))
    return 0 if report.sections else 1


if __name__ == "__main__":
    sys.exit(main())
