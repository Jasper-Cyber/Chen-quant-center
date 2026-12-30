"""
Assembles a Report from the gathered context, section by section in the order the options give (Builder).
"""
from __future__ import annotations

from datetime import datetime

from equity_report.context import ReportContext
from equity_report.models import Report
from equity_report.sections import SECTIONS


class ReportBuilder:
    def __init__(self, ctx: ReportContext):
        self.ctx = ctx
        self.sections = []

    def add(self, key: str) -> "ReportBuilder":
        if key not in SECTIONS:
            raise KeyError(f"unknown report section '{key}' (known: {', '.join(SECTIONS)})")
        section = SECTIONS[key]().build(self.ctx)
        if section is not None:  # a section may leave itself out (e.g. no price suggestion requested)
            self.sections.append(section)
        return self

    def add_all(self, keys) -> "ReportBuilder":
        for key in keys:
            self.add(key)
        return self

    def build(self) -> Report:
        ctx = self.ctx
        title = ctx.options.title or f"Equity Research Report: {ctx.company_name} ({ctx.symbol})"
        return Report(symbol=ctx.symbol, title=title, company_name=ctx.company_name, generated_at=datetime.now(),
                      sections=list(self.sections), sources=sorted(set(ctx.sources.values())), gaps=list(ctx.gaps),
                      facts=ctx.facts(), tables=dict(ctx.workbook), context=ctx)
