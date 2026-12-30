"""Data sources for reports; each implements one of the interfaces in base.py."""
from equity_report.providers.base import (FinancialsProvider, NewsProvider, PriceHistoryProvider, ProfileProvider,
                                          ProviderChain, ProviderError, SuggestionProvider)
from equity_report.providers.files import CsvFinancials, FileNews
from equity_report.providers.sec import SecEdgar
from equity_report.providers.suggestions import ManualSuggestion, NoSuggestion
from equity_report.providers.yahoo import YahooFinance, YahooNews

__all__ = ["ProfileProvider", "PriceHistoryProvider", "FinancialsProvider", "NewsProvider", "SuggestionProvider",
           "ProviderChain", "ProviderError", "YahooFinance", "YahooNews", "SecEdgar", "CsvFinancials", "FileNews",
           "ManualSuggestion", "NoSuggestion"]
