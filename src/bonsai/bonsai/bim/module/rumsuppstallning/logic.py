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
"""Rumsuppställning: per room a 1:50 plan with a letter in every corner and one view per wall side (fork, larger
items, proposal 29, 2026-12-22; after the office's pyRevit tool, BIM/pyRevit/docs/rumsuppstallning.md). No bpy.

Corners: the room outline, clockwise. Pieces in line are one side, jogs shorter than 150 mm and corners cut by less
than 1200 mm do not count. A is the corner nearest the room's upper left, then clockwise. Sides shorter than 300 mm get
no view, and a corner with only short sides gets no letter. Views are seen from inside the room with the side's first
letter on the left (VY A-B: A left), from 100 mm below the floor to 100 mm below the storey above (or the room's
top + 100 when it reaches higher or there is no storey above), side +- 100 mm wide, cut 900 mm from the wall and seen to
100 mm behind it.
"""

from __future__ import annotations

import re

import numpy as np
import shapely
from shapely.geometry import Polygon

JOG = 0.15
CHAMFER = 1.2
MIN_OFFSET = 0.01
MIN_SIDE = 0.3
MARGIN = 0.1
CUT = 0.9  # the section's distance from the wall
# millimetres on paper
LETTER = 3.5
LETTER_GAP = 1.5
VIEW_GAP, ROW_GAP = 30.0, 27.0
TITLE = 15.0
TITLE_WIDTH = 50.0  # a narrow view must not get its title under the next one
TABLE_GAP = 12.0
BLOCK_GAP = (25.0, 12.0)

KITCHEN = {"KÖK", "PENTRY", "PANTRY", "KOK", "TEKÖK", "KOKVRÅ"}
WET = set("WC BAD BADRUM DUSCH DU TOA VÅTRUM HWC RWC WCD DUSCHRUM KLK KLÄDVÅRD BASTU STÄD STÄDRUM RWCD".split())
OTHER = "RUMSUPPSTÄLLNING"
SERIES = {OTHER: 1, "VÅTRUM": 2, "KÖK/PENTRY": 3, "TVÄTTSTUGOR": 4}  # the hundreds of the sheet number


def group_of(name: str) -> str:
    """The sheet a room goes on by its name, unless the user says otherwise."""
    words = re.findall(r"[^\W\d_]+", (name or "").upper())
    if any(w.startswith("TVÄTT") for w in words):
        return "TVÄTTSTUGOR"
    if any(w in KITCHEN or w.startswith("KÖK") for w in words):
        return "KÖK/PENTRY"
    if any(w in WET or w.startswith(("BAD", "DUSCH")) or "WC" in w for w in words):
        return "VÅTRUM"
    return OTHER


def _cross(a, b) -> float:
    return float(a[0] * b[1] - a[1] * b[0])


def _straight(pts: list[np.ndarray]) -> list[np.ndarray]:
    """Without corners that lie on the line between their neighbours, the flattest first."""
    pts = list(pts)
    while len(pts) > 3:
        n = len(pts)
        off = []
        for i in range(n):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
            ac = c - a
            off.append(abs(_cross(ac, b - a)) / max(float(np.linalg.norm(ac)), 1e-9))
        i = int(np.argmin(off))
        if off[i] >= MIN_OFFSET:
            break
        del pts[i]
    return pts


def _meet(a, u, b, v):
    """Where the lines a + t u and b + s v cross; None when they are nearly parallel."""
    sine = _cross(u, v)
    if abs(sine) < 0.2:
        return None
    return a + u * (_cross(b - a, v) / sine)


def _without_jog(pts: list[np.ndarray]) -> list[np.ndarray] | None:
    """Shortest jog out: the side after it moves sideways into line, so that sides keep their directions."""
    n = len(pts)
    if n <= 4:
        return None
    length = [float(np.linalg.norm(pts[(i + 1) % n] - pts[i])) for i in range(n)]
    for i in sorted(range(n), key=length.__getitem__):
        if length[i] >= JOG:
            return None
        before, a, b, after = pts[i - 1], pts[i], pts[(i + 1) % n], pts[(i + 2) % n]
        u, v = (a - before) / max(length[i - 1], 1e-9), (after - b) / max(length[(i + 1) % n], 1e-9)
        if abs(_cross(u, v)) > 0.2 or u @ v < 0:  # a small bevel, or a slit: not a jog
            continue
        # the longer of the two sides stays where it is
        if length[i - 1] >= length[(i + 1) % n]:
            corner = _meet(a, u, after, pts[(i + 3) % n] - after)
            if corner is not None:
                pts[(i + 2) % n] = corner
                return [p for k, p in enumerate(pts) if k not in (i, (i + 1) % n)]
        else:
            corner = _meet(b, v, before, before - pts[i - 2])
            if corner is not None:
                pts[i - 1] = corner
                return [p for k, p in enumerate(pts) if k not in (i, (i + 1) % n)]
    return None


def _without_chamfer(pts: list[np.ndarray]) -> list[np.ndarray] | None:
    n = len(pts)
    if n <= 4:
        return None
    length = [float(np.linalg.norm(pts[(i + 1) % n] - pts[i])) for i in range(n)]
    for i in sorted(range(n), key=length.__getitem__):
        if length[i] >= CHAMFER:
            return None
        a, b = pts[i], pts[(i + 1) % n]
        if length[i - 1] <= length[i] or length[(i + 1) % n] <= length[i]:
            continue
        # a niche has parallel neighbours and a shaft in the corner a short one: both stay
        u, v = (a - pts[i - 1]) / length[i - 1], (pts[(i + 2) % n] - b) / length[(i + 1) % n]
        corner = _meet(a, u, b, v)
        reach = max(2 * length[i], CHAMFER)
        if corner is None or max(np.linalg.norm(corner - a), np.linalg.norm(corner - b)) > reach:
            continue
        pts[i] = corner
        del pts[(i + 1) % n]
        return pts
    return None


def corners(poly: Polygon) -> list[np.ndarray]:
    """The room's corners, clockwise, without jogs, cut corners and nearly straight corners."""
    poly = shapely.geometry.polygon.orient(poly, sign=-1.0)
    pts = _straight([np.array(p[:2], float) for p in list(poly.exterior.coords)[:-1]])
    for simpler in (_without_jog, _without_chamfer):
        while (found := simpler(list(pts))) is not None:
            pts = _straight(found)
    return pts


def lettered(pts: list[np.ndarray]) -> tuple[list[np.ndarray], dict, list[tuple]]:
    """(corners starting at the upper left, {corner index: letter}, [(i, j, 'A-B') per side with a view])."""
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    top_left = np.array([min(xs), max(ys)])
    start = min(range(len(pts)), key=lambda i: np.linalg.norm(pts[i] - top_left))
    pts = pts[start:] + pts[:start]
    n = len(pts)
    long = [np.linalg.norm(pts[(i + 1) % n] - pts[i]) >= MIN_SIDE for i in range(n)]
    letters = {}
    for i in range(n):
        if long[i] or long[i - 1]:
            letters[i] = chr(ord("A") + len(letters)) if len(letters) < 26 else f"A{len(letters) - 25}"
    sides = [(i, (i + 1) % n, f"{letters[i]}-{letters[(i + 1) % n]}") for i in range(n) if long[i]]
    return pts, letters, sides


def outward(a, b) -> np.ndarray:
    """Outward normal of side a->b of a clockwise outline (the inside is on the right of the direction of travel)."""
    d = (b - a) / np.linalg.norm(b - a)
    return np.array([-d[1], d[0]])


def letter_reach(scale: float) -> float:
    """From the wall's face to a letter's middle, metres in the model."""
    return MARGIN + (LETTER / 2 + LETTER_GAP) * scale / 1000


def letter_position(pts, i, scale: float) -> np.ndarray:
    """Outside the corner, as far from both its sides."""
    a, b, c = pts[i - 1], pts[i], pts[(i + 1) % len(pts)]
    n1, n2 = outward(a, b), outward(b, c)
    return b + (n1 + n2) * letter_reach(scale) / max(1.0 + float(n1 @ n2), 0.3)


def heights(floor_z: float, room_top: float, storey_above_z: float | None) -> tuple[float, float]:
    bottom = floor_z - MARGIN
    if storey_above_z is not None and room_top <= storey_above_z + 1e-3:
        return bottom, storey_above_z - MARGIN
    return bottom, room_top + MARGIN


def section_camera(a, b, poly: Polygon, bottom: float, top: float) -> tuple[np.ndarray, float, float, float]:
    """(4x4 world matrix of a camera looking at side a->b from inside, width, height, depth)."""
    n = outward(a, b)
    mid = (a + b) / 2
    room = float(max(np.dot(a - np.array(p[:2]), n) for p in poly.exterior.coords))
    reach = CUT if room > CUT else room / 2
    eye = mid - n * reach
    z_axis = np.array([-n[0], -n[1], 0.0])  # a camera looks along its -Z
    y_axis = np.array([0.0, 0.0, 1.0])
    x_axis = np.cross(y_axis, z_axis)
    m = np.eye(4)
    m[:3, 0], m[:3, 1], m[:3, 2] = x_axis, y_axis, z_axis
    m[:3, 3] = (eye[0], eye[1], (bottom + top) / 2)
    return m, float(np.linalg.norm(b - a)) + 2 * MARGIN, top - bottom, reach + MARGIN


def plan_box(poly: Polygon, scale: float) -> tuple[float, float, float, float]:
    """(centre x, centre y, width, height) of the room with its letters."""
    x0, y0, x1, y1 = poly.bounds
    out = letter_reach(scale) + (LETTER / 2 + 1.0) * scale / 1000
    return (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0 + 2 * out, y1 - y0 + 2 * out


def match_sides(old: dict[str, tuple], new: dict[str, tuple]) -> dict[str, str]:
    """{new name: old name} of the views that look at the same wall. A room that gets another corner gets other
    letters, and what is drawn on a view must stay with its wall. A side is (ax, ay, bx, by)."""
    pairs = []
    for name, side in new.items():
        a, b = np.array(side[:2]), np.array(side[2:])
        for other, before in old.items():
            c, d = np.array(before[:2]), np.array(before[2:])
            u, v = (b - a) / np.linalg.norm(b - a), (d - c) / np.linalg.norm(d - c)
            shared = min(float((b - a) @ u), float((d - a) @ u)) - max(0.0, float((c - a) @ u))
            if u @ v > 0.999 and shared > 0.0:
                pairs.append((abs(_cross(u, c - a)), -shared, name, other))
    out = {}
    for off, _shared, name, other in sorted(pairs):
        if off < 2.0 and name not in out and other not in out.values():
            out[name] = other
    return out


# ---------------------------------------------------------------- on paper, millimetres, y downwards


def block(sides: list[tuple[float, float]], plan: tuple[float, float], table: tuple | None, width: float) -> tuple:
    """([(x, y) of each side, the plan and the table], (width, height)): the views in rows, the plan under them and
    the table beside the plan, or under it when it is too wide."""
    at, x, y, row, right = [], 0.0, 0.0, 0.0, 0.0
    for w, h in sides:
        if x and x + max(w, TITLE_WIDTH) > width:
            x, y, row = 0.0, y + row + ROW_GAP, 0.0
        at.append((x, y))
        right, row = max(right, x + max(w, TITLE_WIDTH)), max(row, h)
        x += max(w + VIEW_GAP, TITLE_WIDTH + 5.0)
    y += row + TITLE + 4.0 if sides else 0.0
    at.append((0.0, y))
    right, bottom = max(right, plan[0], TITLE_WIDTH), y + plan[1] + TITLE
    if table:
        beside = plan[0] + TABLE_GAP + table[0] <= width
        at.append((plan[0] + TABLE_GAP, y) if beside else (0.0, bottom))
        right = max(right, at[-1][0] + table[0])
        bottom = max(bottom, at[-1][1] + table[1])
    return at, (right, bottom)


def free_spot(size: tuple[float, float], taken: list[tuple], area: tuple) -> tuple[float, float] | None:
    """The first place, row by row, where a block fits without touching anything. taken: (x, y, w, h);
    area: (x, y, w, h) of the sheet."""
    ax, ay, aw, ah = area
    gx, gy = BLOCK_GAP
    xs = sorted({ax, *(x + w + gx for x, _y, w, _h in taken)})
    ys = sorted({ay, *(y + h + gy for _x, y, _w, h in taken)})
    for y in ys:
        for x in xs:
            if x < ax or y < ay or x + size[0] > ax + aw + 0.01 or y + size[1] > ay + ah + 0.01:
                continue
            if all(
                x >= tx + tw + gx - 0.01 or tx >= x + size[0] + gx - 0.01 or y >= ty + th + gy - 0.01
                or ty >= y + size[1] + gy - 0.01
                for tx, ty, tw, th in taken
            ):  # fmt: skip
                return x, y
    return None
