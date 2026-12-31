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
"""Checks of concrete after SS-EN 1992-1-1 with the Swedish choices. The other material part (fork, 2026-12-31).

C25/30 and K500C, indoor or behind the insulation. mm, MPa, kN, m. Every check returns {what: utilisation}."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from bonsai.bim.module.frame import loads

GRADE = "C25/30"
FCK, FCTM, ECM = 25.0, 2.6, 31000.0
FCD, FCD_PLAIN = FCK / 1.5, 0.8 * FCK / 1.5
FYK, FYD = 500.0, 500 / 1.15
COVER, STIRRUP = 25, 8
STEEL, RHO = 7850.0, 25.0  # kg/m3, kN/m3
BARS = (8, 10, 12, 16, 20, 25)


@dataclass(frozen=True)
class Section:
    """A beam or a post of concrete, with the same names as one of timber."""

    b: float
    h: float
    bars: str  # what lies in it
    steel: float  # kg per metre
    price: float  # kr per metre
    guess: bool = True
    pieces: int = 1
    grade: str = GRADE

    @property
    def width(self):
        return self.b

    @property
    def area(self):
        return self.b * self.h

    @property
    def name(self):
        return f"{self.b:g}x{self.h:g} {self.grade}"

    @property
    def weight(self):
        return self.area * 1e-6 * RHO


@dataclass(frozen=True)
class Plate:
    """A wall or a floor."""

    thickness: float
    bars: str
    steel: float  # kg per m2
    price: float  # kr per m2
    guess: bool = True
    grade: str = GRADE

    @property
    def name(self):
        return f"{self.thickness:g} mm {self.grade}"


def bending(m: float, b: float, d: float) -> tuple[float, float]:
    """(steel that is needed in mm2, how much of the pressed concrete is used). m in kNm."""
    mu = m * 1e6 / (b * d**2 * FCD)
    if mu >= 0.5:
        return math.inf, 9.0
    lever = d * (1 + math.sqrt(1 - 2 * mu)) / 2
    least = max(0.26 * FCTM / FYK, 0.0013) * b * d
    return max(m * 1e6 / (lever * FYD), least), mu / 0.372  # ductile up to here


def shear_plain(b: float, d: float, steel: float) -> float:
    """kN without stirrups (6.2.2)."""
    k = min(1 + math.sqrt(200 / d), 2.0)
    v = max(0.12 * k * (100 * min(steel / (b * d), 0.02) * FCK) ** (1 / 3), 0.035 * k**1.5 * math.sqrt(FCK))
    return v * b * d / 1000


def slender(length: float, d: float, needed: float, given: float, b: float) -> float:
    """Deflection by the ratio of span to depth (7.4.2)."""
    rho, rho0 = max(needed / (b * d), 1e-5), math.sqrt(FCK) / 1000
    if rho <= rho0:
        r = rho0 / rho
        limit = 11 + 1.5 * math.sqrt(FCK) * r + 3.2 * math.sqrt(FCK) * (r - 1) ** 1.5
    else:
        limit = 11 + 1.5 * math.sqrt(FCK) * rho0 / rho
    limit = min(limit * min(given / needed, 1.5), 60)
    if length > 7:
        limit *= 7 / length
    return length * 1000 / d / limit


def _worst(span, site):
    """(greatest moment, greatest shear, greatest support) at the ultimate limit."""
    m = v = 0.0
    for _name, factors in loads.ultimate(span.cases, site.safety, site.snow_zone):
        m = max(m, float(np.abs(span.sum(span.moment, factors)).max()))
        v = max(v, float(np.abs(span.sum(span.shear, factors)).max()))
    return m, v


def _mesh(needed: float) -> tuple[str, float]:
    """Bars side by side for so many mm2 per metre."""
    best = None
    for bar in BARS[:5]:
        for cc in (300, 250, 200, 150, 125, 100):
            given = math.pi * bar**2 / 4 * 1000 / cc
            if given >= needed and (best is None or given < best[1]):
                best = (f"ø{bar} s{cc}", given)
    return best or ("", 0.0)


def slab(thickness: float, span, site, prices) -> tuple[Plate, dict] | None:
    """A strip one metre wide, on two supports, with its own weight already among the loads."""
    d = thickness - COVER - 6
    m, v = _worst(span, site)
    needed, pressed = bending(m, 1000, d)
    bars, given = _mesh(needed)
    if not given:
        return None
    use = {
        "tryck i betongen": pressed,
        "armering": needed / given,
        "tvärkraft": v / shear_plain(1000, d, given),
        "nedböjning": slender(span.length, d, needed, given, 1000),
    }
    cross = max(0.2 * given, 0.0013 * 1000 * d)
    steel = (given * 1.1 + cross * 1.15 + 0.35 * given) * 1e-6 * STEEL  # below, across, and above the supports
    price = thickness / 1000 * prices.other["betong"] + steel * prices.other["armering"] + prices.other["form valv"]
    return Plate(thickness, f"{bars} i underkant, ø8 s{_cross(cross)} tvärs", round(steel, 1), price), use


def _cross(needed: float) -> int:
    return next((cc for cc in (300, 250, 200, 150, 100) if 50.3 * 1000 / cc >= needed), 100)


def beam(b: float, h: float, span, site, prices) -> tuple[Section, dict] | None:
    d = h - COVER - STIRRUP - 10
    m, v = _worst(span, site)
    needed, pressed = bending(m, b, d)
    choice = None
    for bar in BARS[2:]:
        n = max(2, math.ceil(needed / (math.pi * bar**2 / 4))) if needed < 1e5 else 99
        if n * bar + (n - 1) * max(bar, 25) <= b - 2 * (COVER + STIRRUP):
            given = n * math.pi * bar**2 / 4
            if choice is None or given < choice[2]:
                choice = (n, bar, given)
    if choice is None:
        return None
    n, bar, given = choice
    lean = 2.5  # the pressed struts at 21.8 degrees
    stirrups = max(v * 1000 / (0.9 * d * FYD * lean), 0.08 * math.sqrt(FCK) / FYK * b)  # mm2 per mm
    cc = int(min(100.5 / stirrups, 0.75 * d, 300) // 25 * 25)
    if cc < 75:
        return None
    crush = b * 0.9 * d * 0.6 * (1 - FCK / 250) * FCD / (lean + 1 / lean) / 1000
    use = {
        "tryck i betongen": pressed,
        "armering": needed / given,
        "tvärkraft": v / crush,
        "nedböjning": slender(span.length, d, needed, given, b),
    }
    steel = ((given * 1.1 + 2 * 113) + 50.3 * (2 * (b + h) - 100) / cc) * 1e-6 * STEEL
    forms = (b + 2 * h) / 1000 * prices.other["form balk och pelare"]
    price = b * h / 1e6 * prices.other["betong"] + steel * prices.other["armering"] + forms
    return Section(b, h, f"{n}ø{bar} i underkant, bygel ø8 s{cc}", round(steel, 2), price), use


def post(side: float, height: float, axial: dict, site, prices) -> tuple[Section, dict]:
    """A square post, checked as unreinforced against buckling and given the least reinforcement."""
    n = max(sum(axial.get(c, 0) * f for c, f in factors.items()) for _n, factors in loads.ultimate(tuple(axial), site.safety, site.snow_zone))  # fmt: skip
    use = {"knäckning": _plain(n, 0.0, side, height, side)}
    steel = (4 * 113 + 28.3 * 4 * (side - 60) / 150) * 1e-6 * STEEL
    price = side**2 / 1e6 * prices.other["betong"] + steel * prices.other["armering"] + 4 * side / 1000 * prices.other["form balk och pelare"]  # fmt: skip
    return Section(side, side, "4ø12, bygel ø6 s150", round(steel, 2), price), use


def _plain(n: float, m: float, b: float, height: float, t: float) -> float:
    """12.6.5.2: kN and kNm on the width b mm."""
    slender_ = height * 1000 / t
    if slender_ > 25:
        return 9.0
    e = (m / n * 1000 if n else 0.0) + max(t / 30, 20) + height * 1000 / 400
    phi = min(1.14 * (1 - 2 * e / t) - 0.02 * slender_, 1 - 2 * e / t)
    return n * 1000 / (b * t * FCD_PLAIN * phi) if phi > 0 else 9.0


def wall(thickness: float, height: float, axial: dict, wind, site, prices) -> tuple[Plate, dict]:
    """One metre of a wall held at floor and ceiling. wind: a Span over its height, or None."""
    cases = tuple(dict.fromkeys((*axial, *(wind.cases if wind else ()))))
    steel = max(0.002 * thickness * 1000, 2 * 50.3 * 1000 / 300)  # mm2/m upright, half on each side
    d = thickness - COVER - 8
    use = {"tryck och knäckning": 0.0, "böjning": 0.0}
    for _name, factors in loads.ultimate(cases, site.safety, site.snow_zone):
        n = sum(axial.get(c, 0) * f for c, f in factors.items())
        m = float(np.abs(wind.sum(wind.moment, factors)).max()) if wind else 0.0
        needed, _pressed = bending(max(m, 1e-6), 1000, d)
        if m:
            real = m * 1e6 / (0.95 * d * FYD)
            use["böjning"] = max(use["böjning"], real / (steel / 2))
        use["tryck och knäckning"] = max(use["tryck och knäckning"], _plain(n, 0.0, 1000, height, thickness))
    cc = int(min(300, 50.3 * 1000 / (steel / 2)) // 25 * 25)
    kilos = (steel + max(steel * 0.5, 335)) * 1.15 * 1e-6 * STEEL
    price = thickness / 1000 * prices.other["betong"] + kilos * prices.other["armering"] + 2 * prices.other["form vägg"]
    return Plate(thickness, f"ø8 s{cc} på båda sidor, båda riktningar", round(kilos, 1), price), use
