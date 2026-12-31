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
"""Loads after BFS 2024:6 (in force alone since 2026-07-01). Knows nothing of timber or concrete.

Units: kN, m. A load case is one of G (permanent), Q (people and furniture), S (snow), W (wind).
"""

import math

GAMMA_D = {1: 0.83, 2: 0.91, 3: 1.0}  # 3 kap. 2 §
PSI = {"Q": (0.7, 0.5, 0.3), "W": (0.3, 0.2, 0.0)}  # tables 3:5 and 3:6, homes


def psi(case: str, snow_zone: float) -> tuple[float, float, float]:
    if case == "S":
        return (0.6, 0.3, 0.1) if snow_zone <= 1.5 else (0.7, 0.4, 0.2) if snow_zone <= 2.5 else (0.8, 0.6, 0.2)
    return PSI[case]


def ultimate(cases, safety: int, snow_zone: float, uplift: bool = False):
    """Table 3:1: [(name, {case: factor})]. The first is permanent load alone."""
    d = GAMMA_D[safety]
    variable = [c for c in cases if c != "G"]
    out = [("1,35 G", {"G": 1.35 * d})]
    for lead in variable:
        f = {"G": 1.2 * d, lead: 1.5 * d}
        f.update({c: 1.5 * d * psi(c, snow_zone)[0] for c in variable if c != lead})
        out.append((f"1,2 G + 1,5 {lead}", f))
    return out


def service(cases, snow_zone: float):
    """(characteristic combinations, the quasi-permanent one)."""
    variable = [c for c in cases if c != "G"]
    char = [{"G": 1.0, lead: 1.0, **{c: psi(c, snow_zone)[0] for c in variable if c != lead}} for lead in variable]
    return char or [{"G": 1.0}], {"G": 1.0, **{c: psi(c, snow_zone)[2] for c in variable}}


def wind_pressure(z: float, vb: float, terrain: str) -> float:
    """Peak velocity pressure, kN/m2 (4 kap. 38 §)."""
    z0, low = {"0": (0.003, 1), "I": (0.01, 1), "II": (0.05, 2), "III": (0.3, 5), "IV": (1.0, 10)}[terrain]
    z = max(z, low)
    kr = 0.19 * (z0 / 0.05) ** 0.07
    turbulence = 1 / math.log(z / z0)
    return (1 + 6 * turbulence) * (kr * math.log(z / z0)) ** 2 * 0.5 * 1.25 * vb**2 / 1000
