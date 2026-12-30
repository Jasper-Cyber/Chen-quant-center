"""
SEC EDGAR: annual figures from the XBRL "company facts" of US companies' 10-K filings (the official source).

The SEC requires every request to identify the caller with a name and contact e-mail in the User-Agent header
(https://www.sec.gov/os/accessing-edgar-data). This source is skipped until one is configured.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from equity_report.models import (CASH, CAPEX, COST_OF_REVENUE, DILUTED_EPS, DILUTED_SHARES, EQUITY,
                                  FinancialStatements, GROSS_PROFIT, INVENTORY, NET_INCOME, OPERATING_CASH_FLOW,
                                  OPERATING_INCOME, PRETAX_INCOME, RD_EXPENSE, RECEIVABLES, REVENUE, SGA_EXPENSE,
                                  TOTAL_ASSETS, TOTAL_LIABILITIES)
from equity_report.providers.base import ProviderError

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"

# US-GAAP concepts for each canonical line, in order of preference, and whether the value covers a period (income and
# cash flow: one fiscal year) or a moment (balance sheet: the fiscal year end)
SEC_CONCEPTS = {
    REVENUE: (("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet"), "period"),
    COST_OF_REVENUE: (("CostOfRevenue", "CostOfGoodsAndServicesSold"), "period"),
    GROSS_PROFIT: (("GrossProfit",), "period"),
    RD_EXPENSE: (("ResearchAndDevelopmentExpense",), "period"),
    SGA_EXPENSE: (("SellingGeneralAndAdministrativeExpense",), "period"),
    PRETAX_INCOME: (("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                     "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"),
                    "period"),
    DILUTED_SHARES: (("WeightedAverageNumberOfDilutedSharesOutstanding",), "period"),
    OPERATING_INCOME: (("OperatingIncomeLoss",), "period"),
    NET_INCOME: (("NetIncomeLoss",), "period"),
    DILUTED_EPS: (("EarningsPerShareDiluted",), "period"),
    OPERATING_CASH_FLOW: (("NetCashProvidedByUsedInOperatingActivities",), "period"),
    CAPEX: (("PaymentsToAcquirePropertyPlantAndEquipment",), "period"),
    TOTAL_ASSETS: (("Assets",), "instant"),
    TOTAL_LIABILITIES: (("Liabilities",), "instant"),
    CASH: (("CashAndCashEquivalentsAtCarryingValue",), "instant"),
    EQUITY: (("StockholdersEquity",), "instant"),
    INVENTORY: (("InventoryNet",), "instant"),
    RECEIVABLES: (("AccountsReceivableNetCurrent",), "instant"),
}
# Units of each kind of line in the company facts
LINE_UNITS = {DILUTED_EPS: "USD/shares", DILUTED_SHARES: "shares"}
QUARTER_DAYS = (80, 100)
ANNUAL_FORMS = ("10-K", "10-K/A")
# A fiscal year reported in a 10-K lasts about a year (52/53-week years included)
FISCAL_YEAR_DAYS = (350, 380)


def parse_quarterly_revenue(facts: dict, quarters: int = 12) -> dict:
    """
    {quarter end: revenue} of the newest `quarters` fiscal quarters: Q1-Q3 from quarterly reports (10-Q), Q4 as the
    fiscal year (10-K) less its first three quarters.
    """
    gaap = (facts or {}).get("facts", {}).get("us-gaap", {})
    for concept in SEC_CONCEPTS[REVENUE][0]:
        entries = gaap.get(concept, {}).get("units", {}).get("USD", [])
        quarters_by_end, years_by_end = {}, {}
        for e in entries:
            if "start" not in e or "end" not in e:
                continue
            start, end = date.fromisoformat(e["start"]), date.fromisoformat(e["end"])
            days, filed = (end - start).days, e.get("filed", "")
            if QUARTER_DAYS[0] <= days <= QUARTER_DAYS[1] and e.get("form") in ("10-Q", "10-Q/A", "10-K", "10-K/A"):
                if end not in quarters_by_end or filed > quarters_by_end[end][0]:
                    quarters_by_end[end] = (filed, float(e["val"]), start)
            elif FISCAL_YEAR_DAYS[0] <= days <= FISCAL_YEAR_DAYS[1] and e.get("form") in ANNUAL_FORMS:
                if end not in years_by_end or filed > years_by_end[end][0]:
                    years_by_end[end] = (filed, float(e["val"]), start)
        values = {end: v for end, (_, v, _) in quarters_by_end.items()}
        for end, (_, total, start) in years_by_end.items():
            inside = [v for q_end, (_, v, q_start) in quarters_by_end.items() if q_start >= start and q_end < end]
            if end not in values and len(inside) == 3:
                values[end] = total - sum(inside)
        if values:
            return {end: values[end] for end in sorted(values, reverse=True)[:quarters]}
    return {}


def parse_company_facts(facts: dict, years: int = 6) -> dict:
    """
    {canonical line: {fiscal year end: value}} from an SEC company facts document, newest `years` fiscal years.
    Only figures from annual reports are used; a figure restated in a later filing replaces the earlier one.
    """
    gaap = (facts or {}).get("facts", {}).get("us-gaap", {})
    lines = {}
    for line, (concepts, kind) in SEC_CONCEPTS.items():
        for concept in concepts:
            units = gaap.get(concept, {}).get("units", {})
            entries = units.get(LINE_UNITS.get(line, "USD"), [])
            values = {}  # fiscal year end -> (filed, value)
            for e in entries:
                if e.get("form") not in ANNUAL_FORMS or e.get("fp") != "FY" or "end" not in e:
                    continue
                end = date.fromisoformat(e["end"])
                if kind == "period":
                    if "start" not in e:
                        continue
                    days = (end - date.fromisoformat(e["start"])).days
                    if not FISCAL_YEAR_DAYS[0] <= days <= FISCAL_YEAR_DAYS[1]:
                        continue
                filed = e.get("filed", "")
                if end not in values or filed > values[end][0]:
                    values[end] = (filed, float(e["val"]))
            if values:
                newest = sorted(values, reverse=True)[:years]
                sign = -1.0 if line == CAPEX else 1.0  # payments for equipment are reported positive
                lines[line] = {end: sign * values[end][1] for end in newest}
                break
    return lines


class SecEdgar:
    """Annual figures from the SEC's company facts; needs user_agent such as "Jane Doe jane@example.com"."""
    name = "SEC EDGAR"

    def __init__(self, user_agent: Optional[str] = None, years: int = 6, session=None):
        self.user_agent = (user_agent or "").strip()
        self.years = years
        self._session = session
        self._ciks = None

    def _get(self, url: str) -> dict:
        import requests
        session = self._session or requests
        try:
            response = session.get(url, headers={"User-Agent": self.user_agent, "Accept-Encoding": "gzip, deflate"},
                                   timeout=20)
        except Exception as e:
            raise ProviderError(f"could not reach the SEC: {e}") from e
        if response.status_code == 404:
            return {}
        if response.status_code != 200:
            raise ProviderError(f"the SEC answered {response.status_code}")
        return response.json()

    def _cik(self, symbol: str) -> Optional[int]:
        if self._ciks is None:
            listing = self._get(TICKERS_URL)
            self._ciks = {row["ticker"].upper(): int(row["cik_str"]) for row in listing.values()}
        return self._ciks.get(symbol.upper().replace(".", "-")) or self._ciks.get(symbol.upper())

    def financials(self, symbol: str) -> Optional[FinancialStatements]:
        if not self.user_agent:
            raise ProviderError("skipped: the SEC requires a name and e-mail (User-Agent), none is configured")
        cik = self._cik(symbol)
        if cik is None:
            return None  # not an SEC filer
        facts = self._get(FACTS_URL.format(cik=cik))
        lines = parse_company_facts(facts, self.years)
        if not lines:
            return None
        quarterly = parse_quarterly_revenue(facts)
        return FinancialStatements(lines=lines, currency="USD", source=self.name,
                                   quarterly={REVENUE: quarterly} if quarterly else {})
