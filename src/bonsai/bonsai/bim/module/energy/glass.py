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
"""What the windows have to be: the highest U with which the rules hold, what the sun's heat through them (g) saves in winter, and how much of it
each room can take in summer. Daylight (LT) sets the other end: its answer is read from the window types. No Blender."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field, replace

import numpy as np
import shapely
from shapely.affinity import translate

from .rules import Summer

GLAZED = ("WINDOW", "CURTAIN")
REACH = 0.9  # m from the middle of a window in to the room behind it
LEAST_U = 0.6  # W/m²K. No ordinary window is better than this


@dataclass
class Sunny:
    """A room, and the glass that the sun reaches."""

    guid: str
    name: str
    floor: float
    glass: dict = field(default_factory=lambda: defaultdict(float))  # {E, S or W: m² of glass}
    through: dict = field(default_factory=lambda: defaultdict(float))  # the same, times the g of each window
    keys: set = field(default_factory=set)  # of the windows

    def _heat(self, glass: dict, sun: Summer) -> float:
        e, s, w = (glass.get(k, 0.0) for k in "ESW")
        return max(sun.one * max(e, s, w), sun.two * (e + s), sun.two * (s + w)) / max(self.floor, 1.0)

    def load(self, sun: Summer) -> float:
        """W/m² of floor on a sunny day, with nothing drawn before the glass."""
        return self._heat(self.through, sun)

    def highest_g(self, sun: Summer) -> float:
        """Of glass and shading together."""
        return sun.most / max(self._heat(self.glass, sun), 1e-9)


@dataclass
class Needs:
    area: float = 0.0  # m² of windows and glass walls
    now: float = 0.0  # their U, all together
    known: bool = True  # every one of them has a U-value
    ids: list = field(default_factory=list)
    u: dict = field(
        default_factory=dict
    )  # {"Um": the highest U with which it holds, or None: not even the best will do}
    g_saves: float | None = None  # kWh/m² of floor and year that 0.1 more g takes from the heating
    u_saves: float = 0.0  # the same for 0.1 less U
    g_now: float = 0.0
    g_known: bool = True
    rooms: list = field(default_factory=list)  # [Sunny], the one that gets hottest first
    sun: Summer | None = None
    roomless: float = 0.0  # m² of sunny glass that no room lies behind
    light: dict = field(default_factory=dict)  # {name of the type: the least LT, from Daylight}

    @property
    def highest(self) -> float | None:
        """The U that everything holds with, rounded down."""
        return None if not self.u or None in self.u.values() else math.floor(min(self.u.values()) * 20) / 20

    @property
    def coolest(self) -> float | None:
        """The g that the hottest room can take, with shading; None when no room gets too hot."""
        some = [r.highest_g(self.sun) for r in self.rooms if r.load(self.sun) > self.sun.most]
        return round(min(some), 2) if some else None


def side(azimuth: float) -> str:
    """azimuth: degrees from north, the way the glass looks. E, S, W, or nothing: the sun is weak there."""
    a = azimuth % 360
    if not 89.0 <= a <= 271.0:
        return ""
    return "E" if a < 135 else "S" if a <= 225 else "W"


def sunny_rooms(parts, solids: dict, rooms: list, north: float, glass_of, sun: Summer) -> tuple[list[Sunny], float]:
    """([room], m² of sunny glass without one). parts: of the envelope. rooms: [(guid, name, Solid)]. north: radians in the 3D view.
    glass_of(part): (the part of it that is glass, its g)."""
    lost = 0.0
    found = {guid: Sunny(guid, name, solid.shape.area) for guid, name, solid in rooms}
    for part in parts:
        solid = solids.get(part.key)
        towards = side(math.degrees(north - part.azimuth))
        if part.kind not in GLAZED or solid is None or not towards or not 60 <= part.tilt <= 120:
            continue
        # the room behind the glass: what the window covers when it is moved into the house
        in_x, in_y = -math.cos(part.azimuth), -math.sin(part.azimuth)
        behind = shapely.union_all([translate(solid.shape, in_x * d, in_y * d) for d in np.arange(0.1, REACH, 0.2)])
        met = []
        for guid, _name, room in rooms:
            tall = min(solid.high, room.high) - max(solid.low, room.low)
            if tall > 0.1 and (m2 := behind.intersection(room.shape).area) > 0.01:
                met.append((guid, m2 * tall))
        if not met and (below := _open_down_to(solid, behind, rooms, solids)):
            met = [(below, 1.0)]
        share, g = glass_of(part)
        most = max((m2 for _g, m2 in met), default=0.0)
        met = [(guid, m2) for guid, m2 in met if m2 > 0.05 * most]
        whole = sum(m2 for _g, m2 in met)
        if not met:
            lost += part.area * share
        for guid, m2 in met:
            room, area = found[guid], part.area * share * m2 / whole
            room.glass[towards] += area
            room.through[towards] += area * g
            room.keys.add(part.key)
    return sorted((r for r in found.values() if r.glass), key=lambda r: -r.load(sun)), lost


def _open_down_to(window, behind, rooms: list, solids: dict) -> str:
    """The room under a high window, when there is open air all the way down to it."""
    under = [(room.low, guid, room) for guid, _n, room in rooms if room.low < window.low and behind.intersection(room.shape).area > 0.01]  # fmt: skip
    if not under:
        return ""
    low, guid, room = max(under, key=lambda u: u[:2])
    here = behind.intersection(room.shape)
    for deck in solids.values():
        if deck.kind == "DECK" and low + 1.0 < deck.high < window.low + 0.5 and deck.shape.intersection(here).area > 0.5 * here.area:  # fmt: skip
            return ""
    return guid


def highest_u(at, limit: float, now: float) -> float | None:
    """at(u): the number that has a limit, with that U in every window. Nearly a straight line, so three steps are enough."""
    low, high = LEAST_U, max(now, 1.2)
    f_low, f_high = at(low) - limit, at(high) - limit
    if f_low > 0:
        return None
    for _i in range(3):
        if f_high - f_low < 1e-6:
            return high
        u = low - f_low * (high - low) / (f_high - f_low)
        if u >= 3.0:
            return 3.0
        f = at(u) - limit
        if abs(f) < 1e-3 * limit:
            return u
        if f > 0:
            high, f_high = u, f
        else:
            low, f_low = u, f
    return low


def with_glass(things: dict, keys, u: float | None = None, g: float | None = None) -> dict:
    """The same building with other windows."""
    out = dict(things)
    for key in keys:
        thing = things[key]
        out[key] = replace(thing, declared=thing.declared if u is None else u, g=thing.g if g is None else g)
    return out


def best(kinds, need: Needs, light: float | None, g: float | None, share: float):
    """(the kind of glass that saves the most energy and lets enough light in, the best one that needs no shading in summer or None)."""
    some = [k for k in kinds if light is None or k.lt >= light]
    energy = lambda k: (need.u_saves * share * k.ug - (need.g_saves or 0.0) * k.g, k.g)
    cool = [k for k in some if g is None or k.g <= g]
    return min(some, key=energy, default=None), min(cool, key=energy, default=None)
