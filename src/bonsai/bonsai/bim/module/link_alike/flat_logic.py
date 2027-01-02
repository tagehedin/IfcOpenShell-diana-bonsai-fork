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

"""What belongs to an apartment, by outlines in the plan. Pure geometry (shapely), no model.

A wall belongs to the flat when it stands between its rooms: the flat is on both sides of it. A lining - a thin wall close
against a thicker one - belongs to it when the flat is on its free side. All other walls are shared, or outer walls."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import shapely

BEYOND = 0.04  # m outside a wall's face: there its room begins
APART = 0.1  # m between the points looked at along a wall
MOSTLY = 0.8  # of a side of a wall, or of the area of a floor
WITHIN = 0.9  # of a wall
THIN = 0.13  # m: a lining is no thicker
CLOSE = 0.07  # m between a lining and the wall behind it
THROUGH = 0.25  # m: half the thickest wall between two rooms of a flat

INSIDE, SHARED, AWAY = "inside", "shared", "away"  # of a wall: in the flat, at its edge, or nothing to do with it


@dataclass
class Plan:
    """One storey of a flat."""

    rooms: shapely.Geometry  # its rooms, balconies not counted
    outdoors: shapely.Geometry  # its balconies
    others: shapely.Geometry  # all rooms that are not its own
    low: float
    high: float

    def __post_init__(self):
        full = self.rooms.buffer(THROUGH, join_style="mitre").buffer(-THROUGH, join_style="mitre")
        holes = [shapely.Polygon(r) for p in shapely.get_parts(full) for r in p.interiors]
        own = [hole for hole in holes if hole.intersection(self.others).area < 0.05]  # a shaft that is only its own
        # with the walls between its rooms, and a hair more: rooms are not always drawn close to the walls
        self.whole = shapely.union_all([full, *own]).difference(self.others).buffer(0.02, join_style="mitre")
        self.near = self.rooms.buffer(0.02)
        self.all = shapely.union_all([self.whole, self.outdoors])

    def reaches(self, low: float, high: float) -> bool:
        """Whether something of this height stands on the storey: not the slab under it, or what stands above."""
        return min(high, self.high + 0.35) - max(low, self.low - 0.1) >= 0.5 * (high - low)

    def share(self, outline: shapely.Geometry, outdoors: bool = False) -> float:
        """How much of an outline (0 to 1) is in the flat."""
        area = self.all if outdoors else self.whole
        if outline.area < 1e-6:
            return float(outline.intersects(area))
        return outline.intersection(area).area / outline.area

    def touches(self, outline: shapely.Geometry, near: float = 0.1) -> bool:
        return outline.distance(self.rooms) < near


def straight(outline: shapely.Geometry) -> tuple | None:
    """(start, direction along, direction across, length, thickness) of the rectangle round a wall."""
    box = shapely.minimum_rotated_rectangle(outline)
    if box.geom_type != "Polygon":
        return None
    a, b, c, d = np.array(box.exterior.coords)[:4]
    if np.linalg.norm(b - a) < np.linalg.norm(c - b):
        a, b, c = b, c, d
    length, thick = float(np.linalg.norm(b - a)), float(np.linalg.norm(c - b))
    if length < 1e-4 or thick < 1e-4:
        return None
    return a, (b - a) / length, (c - b) / thick, length, thick


def is_lining(outline: shapely.Geometry, plan: Plan, others: list) -> bool:
    """Thin, with the flat along one side of it and a thicker wall close behind the other. others: outlines of walls."""
    own = straight(outline)
    if own is None or own[4] > THIN:
        return False
    start, along, across, length, thick = own
    n = max(3, int(length / APART))
    at = start + np.outer((np.arange(n) + 0.5) / n * length, along)
    for begin, way in ((at, across), (at + across * thick, -across)):  # its back, and the way from there to its front
        free = shapely.points(begin + way * (thick + BEYOND))
        taken = np.zeros(n, dtype=bool)
        for other in others:
            taken |= shapely.intersects(other, free)  # where another wall ends against it there is nothing to see
        if taken.all() or shapely.intersects(plan.near, free[~taken]).mean() < MOSTLY:
            continue
        behind = shapely.linestrings(np.stack((begin, begin - way * CLOSE), axis=1))
        for other in others:
            that = straight(other)
            if that is None or that[4] <= thick + 0.005 or abs(float(that[1] @ along)) < 0.99:
                continue
            if shapely.intersects(other, behind).mean() >= 0.5:
                return True
    return False


def place_of_wall(outline: shapely.Geometry, plan: Plan, others: list) -> str:
    """INSIDE, SHARED or AWAY. others: the outlines of the other walls near it, those of linked models too."""
    if plan.share(outline) >= WITHIN or is_lining(outline, plan, others):
        return INSIDE
    return SHARED if plan.touches(outline) else AWAY
