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
"""Checks of timber after SS-EN 1995-1-1 with the Swedish choices. One material part of the calculation.

Section sizes in mm, strengths in MPa. Every check returns {what: utilisation}, 1.0 = just enough.
"""

import math
from dataclasses import dataclass

from bonsai.bim.module.frame import loads

# Dimensionering av träkonstruktioner del 2, tables 3.3 and 3.4 (SS-EN 338, SS-EN 14080)
GRADES = {
    "C14": dict(fm=14, fc0=16, fc90=2.0, fv=3.0, e=7000, e05=4700, g=440, rho=350, gm=1.3, beta=0.2, kc90=1.25),
    "C24": dict(fm=24, fc0=21, fc90=2.5, fv=4.0, e=11000, e05=7400, g=690, rho=420, gm=1.3, beta=0.2, kc90=1.25),
    "GL24h": dict(fm=24, fc0=24, fc90=2.5, fv=3.5, e=11500, e05=9600, g=650, rho=420, gm=1.25, beta=0.1, kc90=1.5),
    "GL28cs": dict(fm=28, fc0=24, fc90=2.5, fv=3.5, e=12500, e05=10400, g=650, rho=420, gm=1.25, beta=0.1, kc90=1.5),
    "GL28h": dict(fm=28, fc0=28, fc90=2.5, fv=3.5, e=12600, e05=10500, g=650, rho=460, gm=1.25, beta=0.1, kc90=1.5),
    "GL30c": dict(fm=30, fc0=24.5, fc90=2.5, fv=3.5, e=13000, e05=10800, g=650, rho=430, gm=1.25, beta=0.1, kc90=1.5),
    "GL30h": dict(fm=30, fc0=30, fc90=2.5, fv=3.5, e=13600, e05=11300, g=650, rho=480, gm=1.25, beta=0.1, kc90=1.5),
}
KMOD = {"G": 0.6, "Q": 0.8, "S": 0.8, "W": 0.9}  # climate class 1 and 2: permanent, medium, medium, short
KDEF = 0.6  # climate class 1, warm side of the insulation


@dataclass(frozen=True)
class Section:
    b: float
    h: float
    grade: str
    price: float  # kr per metre incl. VAT, of one piece
    pieces: int = 1  # side by side, nailed or screwed together
    guess: bool = False  # the price is worked out, not read
    planed: float = 0.0  # mm that are planed off its height: h is what is left

    @property
    def p(self):
        return GRADES[self.grade]

    @property
    def width(self):
        return self.b * self.pieces

    @property
    def area(self):
        return self.width * self.h

    @property
    def w(self):
        return self.width * self.h**2 / 6

    @property
    def i(self):
        return self.width * self.h**3 / 12

    @property
    def ei(self):
        """kNm2"""
        return self.p["e"] * self.i / 1e9

    @property
    def name(self):
        return (
            f"{self.pieces}x" * (self.pieces > 1)
            + f"{self.b:g}x{self.h:g} {self.grade}"
            + f", hyvlad från {self.h + self.planed:g}" * (self.planed > 0)
        )

    @property
    def weight(self):
        """kN/m"""
        return self.area * 1e-6 * self.p["rho"] * 9.81 / 1000

    def fm(self):
        k = min((150 / self.h) ** 0.2, 1.3) if self.grade.startswith("C") else min((600 / self.h) ** 0.1, 1.1)
        return self.p["fm"] * max(k, 1.0)


def _kmod(factors) -> float:
    return max(KMOD[c] for c, f in factors.items() if f)


def beam(s: Section, span, site, bearing=None, side_support=0.0, limits=(300, 250), sharing=1.0):
    """A beam lying on two supports. side_support: distance between what holds its top edge, m (0 = a deck does).
    bearing: length of the support in mm. sharing: 1.1 when a deck shares the load between several beams."""
    p, out, l = s.p, {}, span.length * 1000
    kcr = min(1.0, 3.0 / p["fv"])
    kcrit = 1.0
    if side_support:
        critical = 0.78 * s.width**2 / (s.h * side_support * 1000 * 0.9) * p["e05"]
        slender = math.sqrt(p["fm"] / critical)
        kcrit = 1.0 if slender <= 0.75 else 1.56 - 0.75 * slender if slender <= 1.4 else 1 / slender**2
    for _, factors in loads.ultimate(span.cases, site.safety, site.snow_zone):
        factors = {c: f for c, f in factors.items() if c in span.moment}
        if not factors:
            continue
        k = _kmod(factors) / p["gm"]
        m, v = span.most("moment", factors), span.most("shear", factors)
        r = max(sum(side.get(c, 0) * f for c, f in factors.items()) for side in (span.left, span.right))
        _most(out, "böjning", m * 1e6 / s.w / (s.fm() * k * kcrit * sharing))
        _most(out, "tvärkraft", 1.5 * v * 1e3 / (s.area * kcr) / (p["fv"] * k * sharing))
        if bearing:
            _most(out, "upplagstryck", r * 1e3 / (s.width * (bearing + 30)) / (p["fc90"] * k * p["kc90"]))
    char, quasi = loads.service(span.cases, site.snow_zone)
    first = max(span.deflection(c, s.ei) for c in char)
    creep = KDEF * span.deflection(quasi, s.ei)
    out["nedböjning direkt"] = first / (l / limits[0])
    out["nedböjning slutlig"] = (first + creep) / (l / limits[1])
    return out


def springiness(s: Section, length: float, spacing: float, mass: float, width: float, deck_ei: float):
    """Floor in a home (EC5 7.3.3, a = 1,5 mm/kN and b = 100). spacing, length, width in m, mass kg/m2,
    deck_ei kNm2/m across the joists. A load spreads over the width b_ef = l/1,1 (EI_b/EI_l)^(1/4)."""
    along = s.ei / spacing
    spread = max(spacing, length / 1.1 * (deck_ei / along) ** 0.25)
    sag = length**3 / (48 * along * spread) * 1000
    f1 = math.pi / (2 * length**2) * math.sqrt(along * 1000 / mass)
    n40 = max(0.0, ((40 / f1) ** 2 - 1) * (width / length) ** 4 * along / deck_ei) ** 0.25
    v = 4 * (0.4 + 0.6 * n40) / (mass * width * length + 200)
    return {"svikt 1 kN": sag / 1.5, "egenfrekvens": 8 / f1, "impuls": v / 100 ** (f1 * 0.01 - 1)}


def column(s: Section, height: float, axial, span=None, site=None, weak_height=0.0, bearing_factor=None):
    """A stud or post with hinged ends. axial {case: kN}; span: sideways load (wind) as a Span over its height.
    weak_height: m between what holds it in its thin direction (0 = boards do). Ends rest on a sill."""
    p, out = s.p, {}
    cases = tuple(dict.fromkeys((*axial, *(span.cases if span else ()))))

    def buckling(le, depth):
        rel = le * 1000 / (depth / math.sqrt(12)) / math.pi * math.sqrt(p["fc0"] / p["e05"])
        if rel <= 0.3:
            return 1.0
        k = 0.5 * (1 + p["beta"] * (rel - 0.3) + rel**2)
        return 1 / (k + math.sqrt(k**2 - rel**2))

    ky, kz = buckling(height, s.h), buckling(weak_height, s.b) if weak_height else 1.0
    for _, factors in loads.ultimate(cases, site.safety, site.snow_zone):
        k = _kmod(factors) / p["gm"]
        n = sum(axial.get(c, 0) * f for c, f in factors.items())
        m = span.most("moment", factors) if span else 0.0
        fc, fm = p["fc0"] * k, s.fm() * k
        sc, sm = n * 1e3 / s.area, m * 1e6 / s.w
        _most(out, "knäckning + böjning", sc / (ky * fc) + sm / fm)
        _most(out, "knäckning veka", sc / (kz * fc) + 0.7 * sm / fm)
        if bearing_factor:
            sill = GRADES["C24"]["fc90"] * _kmod(factors) / 1.3 * 1.25
            _most(out, "tryck mot syll", n * 1e3 / ((s.width + bearing_factor) * s.h) / sill)
    if span:
        char, _ = loads.service(span.cases, site.snow_zone)
        out["utböjning vind"] = max(span.deflection(c, s.ei) for c in char) / (height * 1000 / 300)
    return out


def _most(out, key, value):
    out[key] = max(out.get(key, 0.0), float(value))


def nail_in_board(d: float, t: float, length: float, rho_board=550, rho_k=350) -> float:
    """Characteristic shear of a smooth nail through an OSB board (EC5 8.2.2, one shear plane), kN."""
    fh1 = 65 * d**-0.7 * t**0.1
    fh2 = 0.082 * rho_k * d**-0.3
    t2, b = length - t, fh2 / fh1
    my = 0.3 * 600 * d**2.6
    a = fh1 * t * d
    c = a / (1 + b) * (math.sqrt(b + 2 * b**2 * (1 + t2 / t + (t2 / t) ** 2) + b**3 * (t2 / t) ** 2) - b * (1 + t2 / t))
    e = 1.05 * a / (2 + b) * (math.sqrt(2 * b * (1 + b) + 4 * b * (2 + b) * my / (fh1 * d * t**2)) - b)
    f = (
        1.05
        * fh1
        * t2
        * d
        / (1 + 2 * b)
        * (math.sqrt(2 * b**2 * (1 + b) + 4 * b * (1 + 2 * b) * my / (fh1 * d * t2**2)) - b)
    )
    g = 1.15 * math.sqrt(2 * b / (1 + b)) * math.sqrt(2 * my * fh1 * d)
    return min(a, fh2 * t2 * d, c, e, f, g) / 1000
