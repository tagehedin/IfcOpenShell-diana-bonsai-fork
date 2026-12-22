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

Corners: the room outline, clockwise; jogs shorter than 50 mm and corners less than 10 mm off the line between
their neighbours are not corners. A is the corner nearest the room's upper left, then clockwise. Sides shorter than
300 mm get no view, and a corner with only short sides gets no letter. Views are seen from inside the room with the
side's first letter on the left (VY A-B: A left), from 100 mm below the floor to 100 mm below the storey above (or
the room's top + 100 when it reaches higher or there is no storey above), side ± 100 mm wide, deep from the room's
centre to 100 mm behind the wall. The plan shows the room + 100 mm.
"""

from __future__ import annotations

import numpy as np
import shapely
from shapely.geometry import Polygon

MIN_JOG = 0.05
MIN_OFFSET = 0.01
MIN_SIDE = 0.3
MARGIN = 0.1
LETTER_OUT = 0.3  # 6 mm on paper at 1:50

GROUPS = (
    ("VÅTRUM", ("WC", "BAD", "DUSCH", "DU", "TOA", "VÅTRUM", "HWC", "RWC", "BADRUM", "DUSCHRUM")),
    ("KÖK", ("KÖK", "PENTRY", "KOK")),
    ("TVÄTTSTUGOR", ("TVÄTT", "TVÄTTSTUGA", "TVÄTTRUM")),
)


def group_of(name: str) -> str:
    words = [w.strip(".,/-") for w in (name or "").upper().replace("/", " ").split()]
    for group, keys in GROUPS:
        if any(w in keys or any(w.startswith(k) for k in keys if len(k) >= 4) for w in words):
            return group
    return "RUMSUPPSTÄLLNING"


def corners(poly: Polygon) -> list[np.ndarray]:
    """The room's corners, clockwise, without jogs and nearly straight corners."""
    poly = shapely.geometry.polygon.orient(poly, sign=-1.0)
    pts = [np.array(p[:2], float) for p in list(poly.exterior.coords)[:-1]]
    changed = True
    while changed and len(pts) > 3:
        changed = False
        n = len(pts)
        for i in range(n):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
            ac = c - a
            off = abs(np.cross(ac, b - a)) / max(np.linalg.norm(ac), 1e-9)
            if off < MIN_OFFSET or np.linalg.norm(b - a) < 1e-6:
                del pts[i]
                changed = True
                break
        if changed:
            continue
        for i in range(n):  # a short jog: its two corners become one, between them
            a, b = pts[i], pts[(i + 1) % n]
            if np.linalg.norm(b - a) < MIN_JOG:
                pts[i] = (a + b) / 2
                del pts[(i + 1) % n]
                changed = True
                break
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


def letter_position(pts, i) -> np.ndarray:
    n = len(pts)
    a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
    out = outward(a, b) + outward(b, c)
    norm = np.linalg.norm(out)
    out = out / norm if norm > 1e-9 else outward(b, c)
    return b + out * LETTER_OUT


def heights(floor_z: float, room_top: float, storey_above_z: float | None) -> tuple[float, float]:
    bottom = floor_z - MARGIN
    if storey_above_z is not None and room_top <= storey_above_z + 1e-3:
        return bottom, storey_above_z - MARGIN
    return bottom, room_top + MARGIN


def section_camera(a, b, centre, bottom: float, top: float) -> tuple[np.ndarray, float, float, float]:
    """(4x4 world matrix of a camera looking at side a->b from inside, width, height, depth)."""
    n = outward(a, b)
    mid = (a + b) / 2
    reach = max(float((mid - centre) @ n), MIN_SIDE)
    eye = mid - n * reach
    z_axis = np.array([-n[0], -n[1], 0.0])  # a camera looks along its -Z
    y_axis = np.array([0.0, 0.0, 1.0])
    x_axis = np.cross(y_axis, z_axis)
    m = np.eye(4)
    m[:3, 0], m[:3, 1], m[:3, 2] = x_axis, y_axis, z_axis
    m[:3, 3] = (eye[0], eye[1], (bottom + top) / 2)
    return m, float(np.linalg.norm(b - a)) + 2 * MARGIN, top - bottom, reach + MARGIN


def plan_box(poly: Polygon) -> tuple[float, float, float, float]:
    """(centre x, centre y, width, height) of the room + margin."""
    x0, y0, x1, y1 = poly.bounds
    return (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0 + 2 * MARGIN, y1 - y0 + 2 * MARGIN


def pack(blocks: list[list[tuple[float, float]]], area_w: float, area_h: float, gap=12.0, block_gap=25.0) -> list:
    """Place room blocks on sheets. A block = its views' paper sizes (w, h) in mm, the plan last: the sections in a
    row (wrapping), the plan below. Returns per sheet a list of (block index, [(x, y) top left per view])."""
    sheets, current = [], []
    x = y = 0.0
    row_h = 0.0
    for bi, views in enumerate(blocks):
        sections, plan = views[:-1], views[-1]
        local, cx, cy, line_h, bw = [], 0.0, 0.0, 0.0, 0.0
        width_limit = max(area_w * 0.6, max([w for w, _h in views] + [0.0]))
        for w, h in sections:
            if cx and cx + w > width_limit:
                cx, cy = 0.0, cy + line_h + gap
                line_h = 0.0
            local.append((cx, cy))
            cx += w + gap
            line_h = max(line_h, h)
            bw = max(bw, cx - gap)
        py = cy + line_h + (15.0 if sections else 0.0)
        local.append((0.0, py))
        bw = max(bw, plan[0])
        bh = py + plan[1] + 15.0
        if x and x + bw > area_w:
            x, y, row_h = 0.0, y + row_h + gap, 0.0
        if current and y + bh > area_h:
            sheets.append(current)
            current, x, y, row_h = [], 0.0, 0.0, 0.0
        current.append((bi, [(x + lx, y + ly) for lx, ly in local]))
        x += bw + block_gap
        row_h = max(row_h, bh)
    if current:
        sheets.append(current)
    return sheets
