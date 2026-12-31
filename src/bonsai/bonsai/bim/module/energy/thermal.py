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
"""Heat through walls, floors and windows, and the balance of a year. Pure arithmetic: no Blender, no country (fork, 2026-12-31).

Metres, m², W, K and kWh. All areas are measured inside. Sources: U-values of layers as in BR 443 and UK Approved Document L1
appendix B (the combined method of ISO 6946); floors on the ground as in SAP 2012 S5; edge insulation Anderson 1993; the monthly
balance as in SAP 2012 and TABULA (EN ISO 13790); sun on a slope BREDEM 2012 section 2.4. Links in notes/energy.md and the report."""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field

AIR = 1.2  # W/K for each l/s of air
DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
RSI = {"WALL": 0.13, "ROOF": 0.10, "FLOOR": 0.17, "WINDOW": 0.13}
RSE = 0.04
CAVITY = 0.18  # m²K/W: a closed cavity of at least 25 mm, BR 443


class NeedsDetail(Exception):
    """The simple method is not allowed for this construction."""


@dataclass(frozen=True)
class Layer:
    """Metres, and what it is made of: [(part of the area, W/mK)]. Or a resistance, for a cavity."""

    thickness: float
    parts: tuple = ()
    resistance: float | None = None

    def paths(self) -> list[tuple[float, float]]:
        """[(part of the area, m²K/W)]"""
        if self.resistance is not None:
            return [(1.0, self.resistance)]
        return [(f, self.thickness / conductivity) for f, conductivity in self.parts if f > 0]


def resistance(layers, rsi: float, rse: float) -> tuple[float, float, float]:
    """(R, its upper limit, its lower limit) in m²K/W."""
    paths = [l.paths() for l in layers]
    flow = 0.0
    for way in itertools.product(*paths):
        flow += math.prod(f for f, _r in way) / (rsi + sum(r for _f, r in way) + rse)
    upper = 1.0 / flow
    lower = rsi + rse + sum(1.0 / sum(f / r for f, r in p) if all(r > 0 for _f, r in p) else 0.0 for p in paths)
    if upper / lower > 1.5:
        raise NeedsDetail("Its parts lead heat too differently for the simple method.")
    return (upper + lower) / 2, upper, lower


def u_value(layers, rsi: float = 0.13, rse: float = RSE) -> float:
    return 1.0 / resistance(layers, rsi, rse)[0]


def air_gaps(u: float, insulation: Layer) -> float:
    """What small gaps in a single layer of insulation add to U: level 1 of ISO 6946 annex F as in BR 443 4.8.1, 0.01 W/m²K
    times the square of the insulation's part of all the resistance."""
    r = 1.0 / sum(f / r for f, r in insulation.paths())
    return 0.01 * min(r * u, 1.0) ** 2


def layers_only(layers) -> float:
    """m²K/W of the layers alone, for a floor on the ground."""
    return resistance(layers, 0.17, 0.04)[0] - 0.21


# ---------------------------------------------------------------- on the ground


def ground_u(area: float, perimeter: float, wall: float, ground: float, layers: float) -> float:
    """A floor on the ground. `ground` W/mK, `layers` m²K/W of all of the floor."""
    if perimeter <= 0:
        raise NeedsDetail("A floor with no edge towards the outside.")
    b = 2 * area / perimeter
    dt = wall + ground * (0.17 + layers + 0.04)
    if dt < b:
        return 2 * ground / (math.pi * b + dt) * math.log(math.pi * b / dt + 1)
    return ground / (0.457 * b + dt)


def edge_psi(width: float, wall: float, ground: float, layers: float, r: float, thick: float, vertical=False) -> float:
    """W/mK that insulation along the edge saves (negative)."""
    dt = wall + ground * (0.17 + layers + 0.04)
    more = r * ground - thick
    d = 2 * width if vertical else width
    return -ground / math.pi * (math.log(d / dt + 1) - math.log(d / (dt + more) + 1))


# ---------------------------------------------------------------- sun

DECLINATION = (-20.7, -12.8, -1.8, 9.8, 18.8, 23.1, 21.2, 13.7, 2.9, -8.7, -18.4, -23.0)
_K = (  # BREDEM 2012, 2.4.1: north, north-east, east, south-east, south
    (26.3, -38.5, 14.8, -16.5, 27.3, -11.9, -1.06, 0.0872, -0.191),
    (0.165, -3.68, 3.0, 6.38, -4.53, -0.405, -4.38, 4.89, -1.99),
    (1.44, -2.36, 1.07, -0.514, 1.89, -1.64, -0.542, -0.757, 0.604),
    (-2.95, 2.89, 1.17, 5.67, -3.54, -4.28, -2.72, -0.25, 3.07),
    (-0.66, -0.106, 2.93, 3.63, -0.374, -7.4, -2.71, -0.991, 4.59),
)


def _slope(k, f: float, c: float) -> float:
    a = k[0] * f**3 + k[1] * f**2 + k[2] * f
    b = k[3] * f**3 + k[4] * f**2 + k[5] * f
    return a * c * c + b * c + k[6] * f**3 + k[7] * f**2 + k[8] * f + 1


def sun(horizontal, latitude: float, azimuth: float, tilt: float = 90.0) -> list[float]:
    """kWh/m² each month on a surface. azimuth: degrees from north, clockwise. tilt: 90 is a wall."""
    away = abs((azimuth + 180) % 360 - 180) / 45.0  # 0 north, 4 south
    low = min(int(away), 3)
    share = away - low
    f = math.sin(math.radians(tilt) / 2)
    out = []
    for h, d in zip(horizontal, DECLINATION):
        c = math.cos(math.radians(latitude - d))
        out.append(max(h * ((1 - share) * _slope(_K[low], f, c) + share * _slope(_K[low + 1], f, c)), 0.0))
    return out


# ---------------------------------------------------------------- the year


def used_gains(gamma: float, a: float) -> float:
    """How much of the free heat is of use."""
    if gamma <= 0:
        return 1.0
    if abs(gamma - 1) < 1e-9:
        return a / (a + 1)
    return (1 - gamma**a) / (1 - gamma ** (a + 1))


@dataclass
class Glass:
    """Windows that let in sun. through: the part of the sun that comes in, all factors multiplied."""

    area: float
    azimuth: float
    through: float
    tilt: float = 90.0


@dataclass
class Year:
    heating: list[float]
    """kWh each month"""
    loss: float = 0.0
    sun: float = 0.0
    inner: float = 0.0
    """kWh of the free heat that is of use"""
    hours: float = 0.0
    """the time constant"""

    @property
    def total(self) -> float:
        return sum(self.heating)


def year(h: float, area: float, inside: float, temperatures, horizontal, latitude: float, inner: float, glass, capacity: float) -> Year:  # fmt: skip
    """h: W/K of the whole building. inner: W/m² from people and appliances. capacity: Wh/m²K."""
    if h <= 0 or area <= 0:
        raise ValueError("no heat loss or no floor area")
    rays = [(g.area * g.through, sun(horizontal, latitude, g.azimuth, g.tilt)) for g in glass]
    hours = capacity * area / h
    a = 1 + hours / 15
    out = Year([], hours=hours)
    for m, days in enumerate(DAYS):
        loss = 0.024 * h * (inside - temperatures[m]) * days
        if loss <= 0:
            out.heating.append(0.0)
            continue
        free = 0.024 * inner * area * days
        light = sum(k * i[m] for k, i in rays)
        eta = used_gains((free + light) / loss, a)
        out.heating.append(max(0.0, loss - eta * (free + light)))
        out.loss += loss
        out.inner += eta * free
        out.sun += eta * light
    return out


def coldest(hours: float, table) -> float:
    """The design temperature: table holds the values for 1, 2, 3 and 4 days."""
    return table[min(max(int(hours // 24), 1), 4) - 1]


# ---------------------------------------------------------------- the whole envelope


@dataclass
class Losses:
    """W/K"""

    parts: float
    bridges: float
    area: float
    """m² of the envelope, inside"""
    ventilation: float = 0.0
    leakage: float = 0.0
    notes: list[str] = field(default_factory=list)

    @property
    def through(self) -> float:
        return self.parts + self.bridges

    @property
    def mean(self) -> float:
        return self.through / self.area

    @property
    def total(self) -> float:
        return self.through + self.ventilation + self.leakage


def ventilation(flow: float, area: float, recovered: float) -> float:
    """W/K. flow in l/s for each m² of floor."""
    return AIR * flow * area * (1 - recovered)


def leakage(q50: float, envelope: float, exhausted: float = 0.0) -> float:
    """W/K. q50 in l/s for each m² of envelope at 50 Pa. A twentieth of it in ordinary weather: SAP 2012 section 2.3 (there from
    m³/h m² to air changes, here straight to l/s, which is a little more).
    exhausted: l/s that fans only draw out. That air comes in through the leaks, so they are counted only for what they give
    beyond half of it (SAP 2012 worksheet line 24c)."""
    return AIR * max(q50 / 20 * envelope - 0.5 * exhausted, 0.0)
