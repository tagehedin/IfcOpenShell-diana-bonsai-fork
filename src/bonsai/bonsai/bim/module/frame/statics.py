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
"""A beam on two supports, or a column with hinged ends: moments, shear and deflection. kN, m in; kNm, kN out."""

import numpy as np

N = 201


class Span:
    """loads: [(case, "line", kN/m, from, to) or (case, "point", kN, at)], positions in m from the left support."""

    def __init__(self, length: float, loads):
        self.length, self.x = length, np.linspace(0, length, N)
        self.moment, self.shear, self.left, self.right = {}, {}, {}, {}
        for load in loads:
            case, kind, size = load[:3]
            m, v = np.zeros(N), np.zeros(N)
            if kind == "line":
                a, b = load[3:] if len(load) > 3 else (0.0, length)
                total, centre = size * (b - a), (a + b) / 2
                left = total * (length - centre) / length
                part = np.clip(self.x, a, b) - a
                v += left - size * part
                m += left * self.x - size * part * (self.x - a - part / 2)
            else:
                at, total = load[3], size
                left = total * (length - at) / length
                v += left - size * (self.x > at)
                m += left * self.x - size * np.maximum(self.x - at, 0)
            for store, value in ((self.moment, m), (self.shear, v)):
                store[case] = store.get(case, np.zeros(N)) + value
            self.left[case] = self.left.get(case, 0) + left
            self.right[case] = self.right.get(case, 0) + total - left
        self.cases = tuple(self.moment)
        self._most: dict = {}  # the same for every section that is tried

    def sum(self, store, factors) -> np.ndarray:
        return sum((store[c] * f for c, f in factors.items() if c in store), np.zeros(N))

    def most(self, what: str, factors) -> float:
        """The greatest "moment" (kNm) or "shear" (kN)."""
        key = (what, *factors.items())
        if key not in self._most:
            self._most[key] = float(np.abs(self.sum(getattr(self, what), factors)).max())
        return self._most[key]

    def deflection(self, factors, ei: float) -> float:
        """mm, with ei in kNm2."""
        key = ("sag", *factors.items())
        if key not in self._most:
            self._most[key] = self._sag(factors)
        return self._most[key] / ei

    def _sag(self, factors) -> float:
        curve = self.sum(self.moment, factors)
        step = self.length / (N - 1)
        slope = np.concatenate(([0], np.cumsum((curve[1:] + curve[:-1]) / 2 * step)))
        w = np.concatenate(([0], np.cumsum((slope[1:] + slope[:-1]) / 2 * step)))
        return float(np.abs(w - w[-1] * self.x / self.length).max() * 1000)
