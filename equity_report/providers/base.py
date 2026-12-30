"""
Interfaces every data source implements, and the chain that tries several sources in turn.

A provider returns None (or an empty list) when its source has nothing for the symbol, and raises ProviderError when
it could not ask (no connection, a bad file, a missing setting). Either way the report says what is missing; nothing
is filled in.
"""
from __future__ import annotations

from typing import Optional, Protocol, runtime_checkable

import pandas as pd

from equity_report.models import CompanyProfile, DataGap, FinancialStatements, NewsItem, PriceSuggestion


class ProviderError(Exception):
    """The source could not deliver the data (network, unknown symbol, unreadable file, missing setting)."""


@runtime_checkable
class ProfileProvider(Protocol):
    name: str

    def profile(self, symbol: str) -> Optional[CompanyProfile]: ...


@runtime_checkable
class PriceHistoryProvider(Protocol):
    name: str

    def price_history(self, symbol: str, years: int) -> Optional[pd.DataFrame]:
        """Daily bars, oldest first: columns open, high, low, close, volume; a DatetimeIndex without time zone."""
        ...


@runtime_checkable
class FinancialsProvider(Protocol):
    name: str

    def financials(self, symbol: str) -> Optional[FinancialStatements]: ...


@runtime_checkable
class NewsProvider(Protocol):
    name: str

    def news(self, symbol: str, limit: int) -> list: ...


@runtime_checkable
class SuggestionProvider(Protocol):
    name: str

    def suggest(self, symbol: str) -> Optional[PriceSuggestion]: ...


def _is_empty(result) -> bool:
    if result is None:
        return True
    if isinstance(result, pd.DataFrame):
        return result.empty
    if isinstance(result, FinancialStatements):
        return result.is_empty()
    if isinstance(result, (list, tuple, dict)):
        return len(result) == 0
    return False


class ProviderChain:
    """
    Chain of Responsibility: asks each provider in order and keeps the first non-empty answer. Sources that failed or
    had nothing are returned as gaps, so the report can say which ones were tried.
    """

    def __init__(self, providers, method: str, what: str):
        self.providers = [p for p in providers if p is not None]
        self.method = method
        self.what = what

    def ask(self, *args) -> tuple:
        """(first non-empty result or None, name of the provider that gave it, [DataGap])"""
        gaps = []
        for provider in self.providers:
            name = getattr(provider, "name", type(provider).__name__)
            try:
                result = getattr(provider, self.method)(*args)
            except ProviderError as e:
                gaps.append(DataGap(self.what, name, str(e)))
                continue
            except Exception as e:  # a source's own bug must not stop the report
                gaps.append(DataGap(self.what, name, f"{type(e).__name__}: {e}"))
                continue
            if not _is_empty(result):
                return result, name, gaps
            gaps.append(DataGap(self.what, name, "no data for this symbol"))
        return None, None, gaps
