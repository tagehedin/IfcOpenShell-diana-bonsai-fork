# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 diana-bonsai-fork
#
# This file is part of Bonsai.
#
# Bonsai is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Bonsai is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Bonsai.  If not, see <http://www.gnu.org/licenses/>.
"""What belongs to a country: currency, VAT, usual mark-ups, price list, cost index, statistics, climate limits. All of it is data.
The arithmetic (estimate.py) knows none of it (fork, 2026-12-31). No Blender here.

To add a country: a file beside sweden.py that makes a RuleSet with its tables, and a line in every(). What a rule set leaves out
is left out of the answer: without statistics there is no comparison, without limits no verdict."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class RuleSet:
    key: str = "PLAIN"
    name: str = "No country"
    currency: str = ""

    vat: float = 0.0  # %
    vat_name: str = "VAT"
    site: float = 0.0  # %, usual costs of the building site
    fee: float = 0.0  # %, usual contractor's fee
    unforeseen: float = 0.0  # %

    gross: tuple = ("gross floor area", "")  # what the area is called, and what that means in English
    inner: tuple = ("usable floor area", "")
    homes: tuple = ("living area", "")

    prices: Path | None = None  # the list that comes with the program
    prices_before: Path | None = None  # rows it had once. When a row in it is changed, the old one goes here
    own_prices: str = ""  # the name of the user's own copy
    frame_vat: float | None = None
    """% of VAT in the prices of bim/module/frame, whose list is in Swedish kronor. None: they do not fit this currency."""

    index: Path | None = None
    index_name: str = ""

    statistics: Path | None = None
    statistics_name: str = ""
    statistics_means: str = ""  # what the published price holds: "with VAT, without land"
    statistics_also: str = ""  # what it holds that this estimate does not
    contractor: float = 1.0  # how much of the published price is the contractor's
    kinds: dict = field(default_factory=lambda: {"HOUSE": "one-family houses", "FLATS": "multi-family houses"})
    regions: tuple = ()  # the first one is the whole country

    climate: Path | None = None
    climate_name: str = ""
    climate_limits: dict = field(default_factory=dict)
    """HOUSE or FLATS -> ((from this many m² of heated area, kg CO2e per m² of gross floor area), ...), the smallest first."""
    climate_says: str = ""  # who asks for it and from when
    climate_usual: dict = field(default_factory=dict)  # HOUSE or FLATS -> kg CO2e per m², what others have declared
    climate_usual_says: str = ""  # who has counted, and what

    by_kind: dict = field(default_factory=dict)
    """HOUSE or FLATS -> what is not the same for them: {"FLATS": {"site": 18.0}}."""

    def usual(self, name: str, kind: str):
        return self.by_kind.get(kind, {}).get(name, getattr(self, name))

    def limit(self, kind: str, heated: float) -> float | None:
        fits = [value for least, value in self.climate_limits.get(kind, ()) if heated >= least]
        return fits[-1] if fits else None

    def named(self, name: str) -> str:
        """A property that holds money: Cost -> CostKr."""
        return name + re.sub(r"\W", "", self.currency).capitalize()

    def money(self, value: float) -> str:
        return f"{round(value, -1 if abs(value) >= 1000 else 0):,.0f} {self.currency}".replace(",", " ").strip()


_more: dict[str, RuleSet] = {}


def add(rule_set: RuleSet) -> None:
    """For a rule set that lives in another add-on, and for the tests."""
    _more[rule_set.key] = rule_set


def every() -> dict[str, RuleSet]:
    """The first one is used when nobody has chosen."""
    from . import sweden

    return {r.key: r for r in (sweden.SWEDEN, sweden.NO_RULES)} | _more


def get(key: str = "") -> RuleSet:
    found = every()
    return found.get(key) or next(iter(found.values()))
