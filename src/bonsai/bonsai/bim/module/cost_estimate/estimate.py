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
"""The sum: what each building part costs, the mark-ups, and what it comes to per m2 (fork, 2026-12-31). No Blender here, and no country: that is the rule set (rules/).

Building parts and installations                       A
+ costs of the building site, % of A                   B
+ the contractor's fee, % of A + B                     C
= contract sum without unforeseen                      A + B + C
+ unforeseen, % of A + B + C                           D
+ VAT on all of it                                     E
= what it costs to have it built, without land and without the client's own costs (design, permits, interest)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace

from bonsai.bim.module.cost_estimate import words
from bonsai.bim.module.cost_estimate.prices import Climate, Index, Own, Prices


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
    frame: float | None = None  # its price without VAT, when its frame is drawn and priced
    frame_guess: float = 0.0
    timber: float = 0.0  # m³ in its frame, when that is drawn
    carries: str = ""  # the layer that the model says is load-bearing
    uncertain: str = ""  # why its size or its part is a guess


@dataclass
class Line:
    """What one element costs."""

    item: Item
    name: str
    unit: str
    amount: float
    each: float  # price per unit, after the index, without a frame that is priced by itself
    cost: float
    guess: float  # how much of the cost is a guess
    source: str
    price_is_guess: bool = False  # and not its size
    own: bool = False  # a price of the user's own
    co2: float | None = None
    co2_guess: bool = False


SURE, UNSURE = 0.10, 0.25
"""How far off a price with a source, and a guessed one, may be. Our own judgement: nobody has measured it."""


@dataclass
class Settings:
    """All in %."""

    site: float = 0.0
    fee: float = 0.0
    unforeseen: float = 0.0
    vat: float = 0.0


@dataclass
class Estimate:
    lines: list = field(default_factory=list)
    unpriced: list = field(default_factory=list)
    settings: Settings = field(default_factory=Settings)
    gross: float = 0.0  # m², gross floor area
    homes: float = 0.0  # m² of home, or the usable area when no homes are marked
    homes_marked: bool = True
    heated: float = 0.0  # m² inside the outer walls on heated storeys
    kind: str = "HOUSE"  # or FLATS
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
    def spread(self) -> float:
        """Share of the total that it may be off, up or down. As if all prices were too low, or too high, together."""
        return SURE + (UNSURE - SURE) * self.guessed / self.parts if self.parts else 0.0

    @property
    def low(self) -> float:
        return self.total * (1 - self.spread)

    @property
    def high(self) -> float:
        return self.total * (1 + self.spread)

    @property
    def co2(self) -> float:
        return sum(l.co2 or 0.0 for l in self.lines)

    def doubt(self) -> str:
        """Why the gross floor area cannot be right, or nothing."""
        floors = sum(l.item.sizes.get("m²", 0) for l in self.lines if l.item.part in ("FLOOR", "GROUND_SLAB"))
        if self.gross <= 0:
            return "The floor area could not be measured: no storey has walls or rooms around it. Installations are not in the sum"  # fmt: skip
        if floors > 1.5 * self.gross:
            return f"The floor area looks too small: the floors are {floors:.0f} m² and the area {self.gross:.0f} m². The outer walls may not meet. The numbers per m² are too high"  # fmt: skip
        return ""

    def groups(self) -> list[tuple[str, list]]:
        """[(building part, its lines)] in the order a house is built."""
        found = defaultdict(list)
        for line in self.lines:
            found[line.item.part].append(line)
        return sorted(found.items(), key=lambda g: words.ORDER.index(g[0]) if g[0] in words.ORDER else len(words.ORDER))

    def ask_for(self, most: int = 3) -> list[tuple[str, str, float, list]]:
        """The guessed prices that the most money rests on: [(building part, its price row, cost, its lines)]"""
        found = defaultdict(list)
        for line in self.lines:
            if line.price_is_guess:
                found[line.item.part, line.name].append(line)
        rows = [(part, name, sum(l.cost for l in lines), lines) for (part, name), lines in found.items()]
        return sorted(rows, key=lambda r: -r[2])[:most]


CLIMATE_OF = {"WINDOW": "#window", "OUTER_DOOR": "#outer_door", "INNER_DOOR": "#inner_door", "GLAZED_FACADE": "#glazed_facade"}  # fmt: skip
THIN = 15.0  # mm without climate data that a wall may have and still be counted: tiles, a finish. It is said
LAYERED = ("OUTER_WALL", "SCREEN", "INNER_WALL", "FLOOR", "ROOF", "GROUND_SLAB", "DECKING", "BALCONY")


def price(item: Item, prices: Prices | Own, index: Index, kind: str) -> Line | None:
    """None when the list has no price for it."""
    units = [u for u, much in item.sizes.items() if much > 0]
    row = prices.find(item.part, units, item.names, item.codes, item.layers or item.materials, kind, item.carries)
    if row is None:
        return None
    factor = index.factor(row.month, kind)
    amount = item.sizes[row.unit]
    each = row.each * (factor or 1.0)
    if item.frame is not None:  # the frame has its own price and is a line of its own
        each -= row.frame * (factor or 1.0)
    cost = each * amount
    unsure = row.guess or factor is None or bool(item.uncertain)
    return Line(item, row.name, row.unit, amount, each, cost, cost if unsure else 0.0, row.source, row.guess, row.own)


def estimate(items, prices: Prices | Own, index: Index, climate: Climate | None, settings: Settings, gross: float, homes: float, homes_marked: bool = True, kind: str = "HOUSE") -> Estimate:  # fmt: skip
    out = Estimate(settings=settings, gross=gross, homes=homes, homes_marked=homes_marked, kind=kind)
    lifts = sum(i.part == "LIFT" for i in items)
    for item in items:
        if item.part == "LIFT" and gross > 0:  # published as a price per m² of the whole house
            item = replace(item, sizes={**item.sizes, "m² floor": gross / lifts})
        line = price(item, prices, index, kind)
        if line is None:
            out.unpriced.append(item)
            continue
        if climate is not None:
            _climate(item, line, climate, out.no_climate)
        out.lines.append(line)
        if item.frame is not None:
            own = Item(item.gid, "FRAME", {"pcs": 1}, item.names, file=item.file)
            out.lines.append(Line(own, "Frame as worked out by itself, material", "pcs", 1, item.frame, item.frame, item.frame_guess, "The price list of frames"))  # fmt: skip
    if gross > 0:
        whole = Item("", "INSTALLATIONS", {"m² floor": gross})
        if (line := price(whole, prices, index, kind)) is not None:
            out.lines.append(line)
    return out


def _climate(item: Item, line: Line, climate: Climate, missing: dict) -> None:
    area = item.sizes.get("m²", 0.0)
    if item.part in CLIMATE_OF and area and not words.OTHER_GLASS.search(" ".join(item.names)):
        found = climate.material(CLIMATE_OF[item.part])
        line.co2, line.co2_guess = sum(m.co2 * m.density for m in found) * area, True
    elif item.part in LAYERED and item.layers and area:
        each, line.co2_guess, unknown = climate.per_m2(item.layers, item.timber / area)
        for name in set(unknown):
            missing[name] = missing.get(name, 0) + 1
        if sum(mm for name, mm in item.layers if name in unknown) <= THIN:  # half a wall would look like a good wall
            line.co2 = each * area
    else:
        name = words.shown(item.part).lower() + (" without layers" if item.part in LAYERED else "")
        missing[name] = missing.get(name, 0) + 1


def compared(e: Estimate, statistics: dict, index: Index, region: str, contractor: float = 1.0) -> dict | None:
    """The published price for new homes beside this one, both per m² of home and with VAT.

    contractor: how much of the published price is the contractor's. The rest is the client's own costs, which are not in ours."""
    row = statistics.get((e.kind, region))
    if row is None or e.homes <= 0:
        return None
    year, published, projects, source = row
    now = published * contractor * (index.factor(year, e.kind) or 1.0)
    ours = e.total / e.homes
    return {"year": year, "published": published, "projects": projects, "source": source, "now": now, "ours": ours, "ratio": ours / now}  # fmt: skip
