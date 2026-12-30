"""
Price suggestions that do not need the terminal: none at all, or levels entered by hand. The terminal plugs in its
own provider (app/reporting/terminal_bridge.py) through the same SuggestionProvider interface.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from equity_report.models import PriceSuggestion


class NoSuggestion:
    """Reports without a suggested purchase or selling price."""
    name = "no price suggestion"

    def suggest(self, symbol: str) -> Optional[PriceSuggestion]:
        return None


class ManualSuggestion:
    """Price levels the user enters for one report."""
    name = "entered by hand"

    def __init__(self, entry: Optional[float], target: Optional[float], stop: Optional[float] = None,
                 action: Optional[str] = None, note: str = ""):
        self.levels = (entry, target, stop)
        self.action = action.upper() if action else None
        self.note = note

    def suggest(self, symbol: str) -> Optional[PriceSuggestion]:
        entry, target, stop = self.levels
        if entry is None and target is None:
            return None
        rationale = ["Levels entered by hand."] + ([self.note] if self.note else [])
        return PriceSuggestion(entry=entry, target=target, stop=stop, action=self.action, model="Manual entry",
                               as_of=date.today(), rationale=rationale, source=self.name)
