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
"""The wind on the whole house: do its walls hold it upright (fork, 2026-12-31).

Every floor and roof is taken as a stiff plate that spreads the wind on the walls under it that lie the same way, and a
turn of the house on all of them. Timber walls hold by boards nailed to the studs, cast ones are always enough here."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from bonsai.bim.module.frame import builder, loads, timber

SHAPE = 1.3  # pressure on one side and suction on the other
NAILS = (150, 100, 75, 50)  # mm between nails along the edge of a board


@dataclass
class Verdict:
    level: str  # the floor or roof that is held
    way: str  # "along" or "across" the longest wall
    need: float  # kN per metre of wall, where it is most
    can: float
    nails: int  # 0: not enough
    metres: float  # solid wall in this direction
    missing: float  # m of wall that would be needed more

    @property
    def text(self) -> str:
        if self.metres < 0.1:
            return f"{self.level}, {self.way}: no wall can take the wind"
        if self.nails:
            return f"{self.level}, {self.way}: holds with boards nailed every {self.nails} mm"
        return (
            f"{self.level}, {self.way}: too little wall, about {math.ceil(self.missing * 10) / 10:.1f} m more is needed"
        )


def nail(cc: int, sides: int = 2) -> float:
    """kN per metre that boards hold with nails 2,8x60 so far apart (EC5 9.2.4)."""
    return sides * timber.nail_in_board(2.8, 11, 60) * 0.9 / 1.3 * 1.2 / (cc / 1000)


def _panels(house, w, deck) -> list[tuple]:
    """[(middle in plan, length)] of the unbroken parts of a wall under a floor."""
    out = []
    for p in house.pieces(w):
        shape = house.wall_shape(w, p)
        u = 0.0
        for o in [*sorted(shape.openings, key=lambda o: o.a), None]:
            end = o.a if o else shape.length
            if end - u > max(0.6, shape.height / 4):
                out.append((w.at(p.a + (u + end) / 2, w.middle), end - u))
            u = max(u, o.b) if o else u
    return out


def check(house) -> list[Verdict]:
    if not house.decks:
        return []
    longest = max(house.walls, key=lambda w: w.length)
    axes = {"along": longest.way, "across": longest.left}
    pressure = 1.5 * loads.GAMMA_D[house.site.safety] * SHAPE * loads.wind_pressure(house.site.height, house.site.vb, house.site.terrain)  # fmt: skip
    out, above = [], {"along": [], "across": []}
    for deck in sorted(house.decks, key=lambda d: -d.high):
        held = house.held_by(deck)
        if any(_is_cast(house, w) for w in held):
            continue
        name = builder.label(deck.element)
        upper = [d for d in house.decks if d.low > deck.high + 1.5 and d.outline.intersects(deck.outline)]
        next_up = min((d.low for d in upper), default=None)
        foot = min(w.foot for w in held)
        top = max(w.high for w in held)
        panels = {way: [] for way in axes}
        for w in held:
            way = "along" if abs(float(w.way @ axes["along"])) > 0.9 else "across" if abs(float(w.way @ axes["across"])) > 0.9 else None  # fmt: skip
            if way:
                panels[way] += _panels(house, w, deck)
        for way, axis in axes.items():
            side = axes["across" if way == "along" else "along"]
            points = np.array([c for w in held for c in w.shape.exterior.coords])
            wide = points @ side
            height = (deck.high - foot) / 2 + ((next_up - deck.high) / 2 if next_up else max(top - deck.high, 0) + 0.3)
            force = pressure * height * float(np.ptp(wide))
            above[way].append((force, float(wide.max() + wide.min()) / 2))
            total = sum(f for f, _m in above[way])
            middle = sum(f * m for f, m in above[way]) / total
            metres = sum(l for _p, l in panels[way])
            if metres < 0.1:
                out.append(Verdict(name, way, 99.0, nail(50), 0, 0.0, total / nail(50)))
                continue
            stiff = sum(float(p @ side) * l for p, l in panels[way]) / metres
            other = "across" if way == "along" else "along"
            cross = sum(l for _p, l in panels[other]) or 1e-9
            stiff_other = sum(float(p @ axis) * l for p, l in panels[other]) / cross
            turn = sum(l * (float(p @ side) - stiff) ** 2 for p, l in panels[way]) + sum(l * (float(p @ axis) - stiff_other) ** 2 for p, l in panels[other])  # fmt: skip
            twist = total * (abs(middle - stiff) + 0.05 * float(np.ptp(wide)))
            need = total / metres + twist * max(abs(float(p @ side) - stiff) for p, _l in panels[way]) / max(turn, 1e-6)
            sideways = max((abs(float(p @ axis) - stiff_other) for p, _l in panels[other]), default=0)
            need = max(need, twist * sideways / max(turn, 1e-6))
            nails = next((cc for cc in NAILS if nail(cc) >= need), 0)
            out.append(Verdict(name, way, need, nail(50), nails, metres, max(need / nail(50) - 1, 0) * metres))
    return out


def _is_cast(house, w) -> bool:
    return (house.walls_chosen or {}).get(w.element.id()) == "CONCRETE"
