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
"""The sum: what each building part costs, the mark-ups, and what it comes to per m2 (fork, 2026-12-31). No Blender here.

Building parts and installations                       A
+ costs of the building site, % of A                   B
+ the contractor's fee, % of A + B                     C
= contract sum without unforeseen                      A + B + C      (entreprenadkostnad)
+ unforeseen, % of A + B + C                           D
+ VAT on all of it                                     E
= what it costs to have it built, without land and without the client's own costs (design, permits, interest)."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from bonsai.bim.module.cost_estimate.prices import Climate, Index, Prices

VAT = 25.0  # %, mervärdesskattelagen (2023:200) 9 kap. 2 §, in its wording until 2028
CONTRACTOR = 0.82  # the contractor's part of building cost in SCB's index for multi-family houses, the client's is 0.18
LIMITS = {"small": 150, "house": 130, "flats": 235}
"""kg CO2e per m2 BTA, A1-A5, from 1 January 2030: a PROPOSAL in Boverket's report 2026:16, table 3. Not decided."""
ORDER = ("PLATTA PÅ MARK", "GRUND", "YTTERVÄGG", "BEKLÄDNAD", "INNERVÄGG", "BJÄLKLAG", "TAK", "STOMME", "PELARE", "BALK", "FÖNSTER", "FASADPARTI", "YTTERDÖRR", "INNERDÖRR", "TRAPPA", "RAMP", "RÄCKE", "ALTAN", "KÖK", "GARDEROB", "BADRUM", "WC", "TVÄTT", "INSTALLATIONER")  # fmt: skip
ENGLISH = {
    "PLATTA PÅ MARK": "Slab on ground",
    "GRUND": "Foundations",
    "YTTERVÄGG": "Outer walls",
    "BEKLÄDNAD": "Screens",
    "INNERVÄGG": "Inner walls",
    "BJÄLKLAG": "Floors",
    "TAK": "Roof",
    "STOMME": "Frames",
    "PELARE": "Columns",
    "BALK": "Beams",
    "FÖNSTER": "Windows",
    "FASADPARTI": "Glazed facades",
    "YTTERDÖRR": "Outer doors",
    "INNERDÖRR": "Inner doors",
    "TRAPPA": "Stairs",
    "RAMP": "Ramps",
    "RÄCKE": "Railings",
    "ALTAN": "Decking",
    "KÖK": "Kitchens",
    "GARDEROB": "Wardrobes",
    "BADRUM": "Bathrooms",
    "WC": "Toilets",
    "TVÄTT": "Laundries",
    "INSTALLATIONER": "Heating, water, ventilation, electricity",
}


@dataclass
class Item:
    """One element, as the model gives it."""

    gid: str
    part: str
    sizes: dict  # unit -> how much
    names: tuple = ()  # type name, littera
    codes: tuple = ()
    layers: tuple = ()  # ((name, mm), ...)
    materials: tuple = ()  # names, when it has no layers
    file: str = ""
    frame: float | None = None  # kr without VAT, when its frame is drawn and priced
    frame_guess: float = 0.0
    uncertain: str = ""  # why its size or its part is a guess


@dataclass
class Line:
    """What one element costs."""

    item: Item
    name: str
    unit: str
    amount: float
    each: float  # kr per unit, after the index, without a frame that is priced by itself
    cost: float
    guess: float  # how much of the cost is a guess
    source: str
    co2: float | None = None
    co2_guess: bool = False


@dataclass
class Settings:
    site: float = 12.0
    fee: float = 10.0
    unforeseen: float = 10.0
    vat: float = VAT


@dataclass
class Estimate:
    lines: list = field(default_factory=list)
    unpriced: list = field(default_factory=list)
    settings: Settings = field(default_factory=Settings)
    bta: float = 0.0
    boa: float = 0.0
    boa_is: str = "BOA"
    kind: str = "Småhus"
    no_climate: dict = field(default_factory=dict)  # name of a layer or part -> how many elements

    @property
    def parts(self) -> float:
        return sum(l.cost for l in self.lines)

    @property
    def guessed(self) -> float:
        return sum(l.guess for l in self.lines)

    @property
    def site(self) -> float:
        return self.parts * self.settings.site / 100

    @property
    def fee(self) -> float:
        return (self.parts + self.site) * self.settings.fee / 100

    @property
    def contract(self) -> float:
        return self.parts + self.site + self.fee

    @property
    def unforeseen(self) -> float:
        return self.contract * self.settings.unforeseen / 100

    @property
    def before_vat(self) -> float:
        return self.contract + self.unforeseen

    @property
    def vat(self) -> float:
        return self.before_vat * self.settings.vat / 100

    @property
    def total(self) -> float:
        return self.before_vat + self.vat

    @property
    def co2(self) -> float:
        return sum(l.co2 or 0.0 for l in self.lines)

    def doubt(self) -> str:
        """Why BTA cannot be right, or nothing."""
        floors = sum(l.item.sizes.get("m²", 0) for l in self.lines if l.item.part in ("BJÄLKLAG", "PLATTA PÅ MARK"))
        if self.bta <= 0:
            return "BTA could not be measured: no storey has walls or rooms around it. Installations are not in the sum"
        if floors > 1.5 * self.bta:
            return f"BTA looks too small: the floors are {floors:.0f} m² and BTA {self.bta:.0f} m². The outer walls may not meet. The numbers per m² are too high"  # fmt: skip
        return ""

    def groups(self) -> list[tuple[str, list]]:
        """[(building part, its lines)] in the order a house is built."""
        found = defaultdict(list)
        for line in self.lines:
            found[line.item.part].append(line)
        return sorted(found.items(), key=lambda g: ORDER.index(g[0]) if g[0] in ORDER else len(ORDER))


CLIMATE_OF = {"FÖNSTER": "#fönster", "YTTERDÖRR": "#ytterdörr", "INNERDÖRR": "#innerdörr", "FASADPARTI": "#fasadparti"}
OTHER_GLASS = re.compile(
    r"gallerdurk|glasbetong|glasblock", re.I
)  # facades that the triple glazed product says nothing about
THIN = 15.0  # mm without climate data that a wall may have and still be counted: tiles, a finish. It is said
LAYERED = ("YTTERVÄGG", "BEKLÄDNAD", "INNERVÄGG", "BJÄLKLAG", "TAK", "PLATTA PÅ MARK", "ALTAN")


def price(item: Item, prices: Prices, index: Index, kind: str) -> Line | None:
    """None when the list has no price for it."""
    units = [u for u, much in item.sizes.items() if much > 0]
    row = prices.find(item.part, units, item.names, item.codes, [n for n, _mm in item.layers] or item.materials)
    if row is None:
        return None
    factor = index.factor(row.month, kind)
    amount = item.sizes[row.unit]
    each = row.kr * (factor or 1.0)
    if item.frame is not None:  # the frame has its own price and is a line of its own
        each -= row.frame * (factor or 1.0)
    cost = each * amount
    unsure = row.guess or factor is None or bool(item.uncertain)
    return Line(item, row.name, row.unit, amount, each, cost, cost if unsure else 0.0, row.source)


def estimate(items, prices: Prices, index: Index, climate: Climate | None, settings: Settings, bta: float, boa: float, boa_is: str = "BOA", kind: str = "Småhus") -> Estimate:  # fmt: skip
    out = Estimate(settings=settings, bta=bta, boa=boa, boa_is=boa_is, kind=kind)
    for item in items:
        line = price(item, prices, index, kind)
        if line is None:
            out.unpriced.append(item)
            continue
        if climate is not None:
            _climate(item, line, climate, out.no_climate)
        out.lines.append(line)
        if item.frame is not None:
            own = Item(item.gid, "STOMME", {"st": 1}, item.names, file=item.file)
            out.lines.append(Line(own, "Stomme enligt egen beräkning, material", "st", 1, item.frame, item.frame, item.frame_guess, "Stommens egen prislista"))  # fmt: skip
    if bta > 0:
        whole = Item("", "INSTALLATIONER", {"m² BTA": bta})
        if (line := price(whole, prices, index, kind)) is not None:
            out.lines.append(line)
    return out


def _climate(item: Item, line: Line, climate: Climate, missing: dict) -> None:
    area = item.sizes.get("m²", 0.0)
    if item.part in CLIMATE_OF and area and not OTHER_GLASS.search(" ".join(item.names)):
        found = climate.material(CLIMATE_OF[item.part])
        line.co2, line.co2_guess = sum(m.co2 * m.density for m in found) * area, True
    elif item.part in LAYERED and item.layers and area:
        each, line.co2_guess, unknown = climate.per_m2(item.layers)
        for name in set(unknown):
            missing[name] = missing.get(name, 0) + 1
        if sum(mm for name, mm in item.layers if name in unknown) <= THIN:  # half a wall would look like a good wall
            line.co2 = each * area
    else:
        name = f"{ENGLISH.get(item.part, item.part).lower()} without layers" if item.part in LAYERED else ENGLISH.get(item.part, item.part).lower()  # fmt: skip
        missing[name] = missing.get(name, 0) + 1


def compared(e: Estimate, statistics: dict, index: Index, region: str = "Riket") -> dict | None:
    """SCB's price for new homes beside this one, both per m2 of home and with VAT.

    SCB's "byggnadspris" is what the client pays for the building without the land, with VAT and with the client's own costs. The
    contractor's part of it is taken as 82 %, the weight in SCB's index; that conversion is ours, not SCB's."""
    row = statistics.get((e.kind, region))
    if row is None or e.boa <= 0:
        return None
    year, kr, projects, source = row
    factor = index.factor(year, e.kind) or 1.0
    now = kr * CONTRACTOR * factor
    return {"year": year, "published": kr, "projects": projects, "source": source, "now": now, "ours": e.total / e.boa, "ratio": e.total / e.boa / now, "region": region}  # fmt: skip


def limit(e: Estimate, usable: float) -> int:
    if e.kind != "Småhus":
        return LIMITS["flats"]
    return LIMITS["house"] if usable >= 130 else LIMITS["small"]
