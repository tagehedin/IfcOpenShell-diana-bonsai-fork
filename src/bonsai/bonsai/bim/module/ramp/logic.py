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
"""Ramp: pure geometry in millimetres, no Blender and no IFC (fork, 2026-12-24).

The ramp starts in the origin, in the middle of its lower end, and climbs along +X. A U ramp has a landing at the end of
the first run and comes back beside it. Everything is a side view (x, z) with a thickness across (y0, y1)."""

from __future__ import annotations

import math

DEFAULTS = {
    "shape": "U",  # STRAIGHT or U
    "rise": 3000.0,
    "run": 8000.0,  # level length of the first slope
    "run_back": 0.0,  # of the second; 0 = as long as the first
    "width": 1200.0,
    "gap": 100.0,  # between the runs of a U ramp
    "landing": 1200.0,  # depth of the landing
    "turn": "RIGHT",
    "thickness": 200.0,  # of the slab, measured straight down
    "outer_guard": 0.0,  # height above the ramp; 0 = none
    "landing_guard": True,  # the outer guard goes round the landing too
    "inner_guard": 900.0,
    "guard_thickness": 80.0,  # of the outer guards; the two inner ones share the gap
    "material": "Betong",
    "guard_material": "Vit puts",
}


class RampError(ValueError):
    """The settings can't make a ramp; the message is for the user."""


class Ramp:
    def __init__(self, settings: dict):
        s = dict(DEFAULTS, **settings)
        self.s = s
        self.u = s["shape"] == "U"
        self.run = float(s["run"])
        self.back = (float(s["run_back"]) or self.run) if self.u else 0.0
        if self.run < 300 or (self.u and self.back < 300):
            raise RampError("Each slope of the ramp has to be at least 300 mm long.")
        if s["rise"] < 50:
            raise RampError("The ramp needs a height.")
        if s["width"] < 300:
            raise RampError("The ramp has to be at least 300 mm wide.")
        if s["thickness"] < 20:
            raise RampError("The slab has to be at least 20 mm thick.")
        if self.u and s["landing"] < 300:
            raise RampError("The landing has to be at least 300 mm deep.")
        if self.u and s["inner_guard"] > 0 and s["gap"] < 20:
            raise RampError("There is no room for the inner guards: make the gap at least 20 mm.")
        if s["outer_guard"] > 0 and s["guard_thickness"] < 10:
            raise RampError("The guards have to be at least 10 mm thick.")
        self.middle = s["rise"] * self.run / (self.run + self.back)  # the same slope up and back
        self.across = float(s["width"] + s["gap"]) if self.u else 0.0
        self.side = 1.0 if s["turn"] == "LEFT" else -1.0  # which way (y) the second run lies

    @property
    def slope(self) -> float:
        return self.s["rise"] / (self.run + self.back)

    def facts(self) -> str:
        return f"Slope 1:{1 / self.slope:.1f} ({math.degrees(math.atan(self.slope)):.1f}°)"

    def _y(self, a: float, b: float) -> tuple[float, float]:
        a, b = a * self.side, b * self.side
        return min(a, b), max(a, b)

    def _band(self, x0, z0, x1, z1, up, down):
        """Side view of a strip along a slope, from `down` under it to `up` over it, never under the floor."""
        if x0 > x1:
            x0, z0, x1, z1 = x1, z1, x0, z0
        low = [(x0, z0 - down), (x1, z1 - down)]
        if low[0][1] < 0 < low[1][1]:
            t = -low[0][1] / (low[1][1] - low[0][1])
            low = [(x0, 0.0), (x0 + t * (x1 - x0), 0.0), low[1]]
            if z0 + up < 1e-6:  # the slab's thin end: a point, not an edge
                low = low[1:]
        else:
            low = [(x, max(z, 0.0)) for x, z in low]
        return [*low, (x1, z1 + up), (x0, z0 + up)]

    def slab(self):
        """[(side view, y0, y1)]"""
        s, half, t = self.s, self.s["width"] / 2, self.s["thickness"]
        out = [(self._band(0, 0, self.run, self.middle, 0, t), -half, half)]
        if self.u:
            end = self.run + s["landing"]
            out.append((self._band(self.run, self.middle, end, self.middle, 0, t), *self._y(-half, self.across + half)))
            over = self._band(self.run, self.middle, self.run - self.back, s["rise"], 0, t)
            out.append((over, *self._y(self.across - half, self.across + half)))
        return out

    def guards(self):
        s, half, t, g = self.s, self.s["width"] / 2, self.s["thickness"], self.s["guard_thickness"]
        out = []
        h = s["outer_guard"]
        if h > 0:
            out.append((self._band(0, 0, self.run, self.middle, h, t), *self._y(-half - g, -half)))
            far = self.across + half
            if self.u and s["landing_guard"]:
                end = self.run + s["landing"]
                level = self._band(self.run, self.middle, end + g, self.middle, h, t)
                out += [(level, *self._y(-half - g, -half)), (level, *self._y(far, far + g))]
                out.append((self._band(end, self.middle, end + g, self.middle, h, t), *self._y(-half, far)))
            if self.u:
                over = self._band(self.run, self.middle, self.run - self.back, s["rise"], h, t)
                out.append((over, *self._y(far, far + g)))
            else:
                out.append((self._band(0, 0, self.run, self.middle, h, t), *self._y(half, half + g)))
        h = s["inner_guard"]
        if h > 0 and self.u:
            mid = half + s["gap"] / 2
            out.append((self._band(0, 0, self.run, self.middle, h, t), *self._y(half, mid)))
            over = self._band(self.run, self.middle, self.run - self.back, s["rise"], h, t)
            out.append((over, *self._y(mid, self.across - half)))
        return out


def area(outline) -> float:
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(outline, outline[1:] + outline[:1])) / 2


def volume(pieces) -> float:
    return sum(abs(area(o)) * (y1 - y0) for o, y0, y1 in pieces)
