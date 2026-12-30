"""
equity_report: company research reports from public financial data and news, as a command-line program
(python -m equity_report) or a library for other programs such as the ChenQuant terminal.

    from equity_report import ReportService, ReportOptions
    service = ReportService.standalone()
    report, path = service.build_and_save("AAPL", "AAPL_report.html")

The package does not depend on the terminal: the terminal plugs its own data and price suggestions in through the
provider interfaces in equity_report.providers.
"""
from equity_report.models import (CompanyProfile, DEFAULT_SECTIONS, FinancialStatements, NewsItem, PriceSuggestion,
                                  Report, ReportOptions)
from equity_report.narrators import FactsNarrator, TextModelNarrator
from equity_report.renderers import save_report
from equity_report.service import ReportService

__all__ = ["ReportService", "ReportOptions", "Report", "PriceSuggestion", "CompanyProfile", "FinancialStatements",
           "NewsItem", "FactsNarrator", "TextModelNarrator", "save_report", "DEFAULT_SECTIONS"]
