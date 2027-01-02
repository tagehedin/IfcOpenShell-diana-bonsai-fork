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
"""Rumsuppställning: per room a plan and four views, A up, B to the right, C down and D to the left on the paper (fork,
2026-12-22; since 2027-01-02 as the office's own sheets A-46-4-401 and 402 have it, no longer one view for each piece of
wall). No bpy.

A room that stands at an angle is laid straight on the paper. A view shows the room from wall to wall and from floor to
ceiling, seen from as far back as possible without cutting through what stands in the room.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry import Polygon

JOG = 0.15
CHAMFER = 1.2
MIN_OFFSET = 0.01
MIN_SIDE = 0.3
MARGIN = 0.1
EDGE = (
    0.006  # metres outside the room's faces that a view shows: the line of the wall and the floor, not what is in them
)

TITLE = 15.0
# from the floor to the picture of the title, whose capitals begin 2.5 further down, under the dots of an Ö
TITLE_UNDER = 6.5
TITLE_WIDTH = 40.0  # a narrow view must not get its title under the next one
VIEW_GAP, PLAN_GAP, ROW_GAP = 6.3, 22.0, 9.0
BLOCK_GAP = (20.0, 10.0)
AROUND = 0.25  # metres of a plan outside the room's walls

KITCHEN = {"KÖK", "PENTRY", "PANTRY", "KOK", "TEKÖK", "KOKVRÅ"}
WET = set("WC BAD BADRUM DUSCH DU TOA VÅTRUM HWC RWC WCD DUSCHRUM KLK KLÄDVÅRD BASTU STÄD STÄDRUM RWCD".split())
OTHER = "RUMSUPPSTÄLLNING"
SERIES = {OTHER: 1, "KÖK/PENTRY": 2, "TVÄTTSTUGOR": 3, "VÅTRUM": 4}  # the hundreds of the sheet number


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


def turn_of(pts: list[np.ndarray]) -> float:
    """How far the room is turned from the axes of the model, in radians from -45 to 45 degrees, by its longest walls."""
    sums: dict[int, list[float]] = {}
    for a, b in zip(pts, [*pts[1:], pts[0]]):
        long = float(np.linalg.norm(b - a))
        angle = np.degrees(np.arctan2(b[1] - a[1], b[0] - a[0])) % 90.0
        angle -= 90.0 if angle > 45.0 else 0.0
        found = sums.setdefault(round(angle), [0.0, 0.0])
        found[0] += long
        found[1] += long * angle
    long, total = max(sums.values())
    return 0.0 if abs(total / long) < 0.05 else float(np.radians(total / long))


OUT = {
    "A": (0.0, 1.0),
    "B": (1.0, 0.0),
    "C": (0.0, -1.0),
    "D": (-1.0, 0.0),
}  # on the plan's paper: up, right, down, left
RIGHT = {"A": (1.0, 0.0), "B": (0.0, -1.0), "C": (-1.0, 0.0), "D": (0.0, 1.0)}  # what is to the right in each view


class Frame:
    """The room laid straight on the paper. u is to the right, v is up."""

    def __init__(self, poly: Polygon, turn: float):
        c, s = np.cos(turn), np.sin(turn)
        self.turn = turn
        self.axes = np.array(((c, s), (-s, c)))  # u and v in the model
        uv = np.array([p[:2] for p in poly.exterior.coords], float) @ self.axes.T
        self.low, self.high = uv.min(0), uv.max(0)
        self.outline = uv

    def uv(self, points) -> np.ndarray:
        return np.asarray(points, float)[..., :2] @ self.axes.T

    def world(self, uv) -> np.ndarray:
        return np.asarray(uv, float) @ self.axes

    def seen(self, points, name: str) -> np.ndarray:
        """(..., 2): (to the right from the room's left side in this view, from the wall looked at towards the viewer)"""
        uv, out, right = self.uv(points), np.array(OUT[name]), np.array(RIGHT[name])
        left = min(self.low @ right, self.high @ right, key=float)
        wall = max(self.low @ out, self.high @ out, key=float)
        return np.stack((uv @ right - left, wall - uv @ out), axis=-1)

    def wall_behind(self, uv, name: str) -> float:
        """How far it is from a place in the room to the nearest wall in the direction of a view. In a room with an
        L-shape that need not be the wall farthest away."""
        out, right = np.array(OUT[name]), np.array(RIGHT[name])
        a, b = self.outline[:-1] - uv, self.outline[1:] - uv
        side, other, ahead, beyond = a @ right, b @ right, a @ out, b @ out
        meets = (side > 0) != (other > 0)
        if not meets.any():
            return np.inf
        t = side[meets] / (side[meets] - other[meets])
        far = ahead[meets] + (beyond[meets] - ahead[meets]) * t
        return float(far[far > 0].min(initial=np.inf))

    def size(self, name: str) -> tuple[float, float]:
        """(width, depth) of the room in this view"""
        w, h = self.high - self.low
        return (float(w), float(h)) if name in "AC" else (float(h), float(w))

    def side(self, name: str) -> tuple[np.ndarray, np.ndarray]:
        """The wall looked at, from left to right, in the model."""
        out, right = np.array(OUT[name]), np.array(RIGHT[name])
        middle, half = (self.low + self.high) / 2, (self.high - self.low) / 2
        wall = middle + out * (half @ np.abs(out))
        along = right * (half @ np.abs(right))
        return self.world(wall - along), self.world(wall + along)


# ---------------------------------------------------------------- where the viewer stands


@dataclass
class Body:
    """Something in the room as one view sees it, metres. far and near: from the wall looked at."""

    far: float
    near: float
    profile: dict[int, tuple[float, float]]  # {step to the right: (lowest, highest)}
    at_wall: bool = False  # it stands against the wall looked at
    loose: bool = False


STEP = 0.025  # metres, of a profile


def profile(points: np.ndarray, faces: np.ndarray) -> dict[int, tuple[float, float]]:
    """points (n, 2): to the right and up. What a body covers, step by step."""
    edges = np.concatenate((faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]))
    a, b = points[edges[:, 0]], points[edges[:, 1]]
    n = int(np.ceil(np.abs(b[:, 0] - a[:, 0]).max(initial=0.0) / STEP)) + 1
    t = np.linspace(0.0, 1.0, n + 1)[:, None, None]
    every = (a + (b - a) * t).reshape(-1, 2)
    steps = np.floor(every[:, 0] / STEP).astype(int)
    first = steps.min()
    low, high = np.full(np.ptp(steps) + 1, np.inf), np.full(np.ptp(steps) + 1, -np.inf)
    np.minimum.at(low, steps - first, every[:, 1])
    np.maximum.at(high, steps - first, every[:, 1])
    return {int(first + i): (float(l), float(h)) for i, (l, h) in enumerate(zip(low, high)) if h >= l}


def _covered(one: Body, other: Body) -> float:
    """How much of one that other hides, 0 to 1."""
    whole = sum(h - l for l, h in one.profile.values())
    hidden = sum(
        max(0.0, min(h, other.profile[i][1]) - max(l, other.profile[i][0]))
        for i, (l, h) in one.profile.items()
        if i in other.profile
    )
    return hidden / whole if whole > 1e-9 else 0.0


def stand(depth: float, bodies: list[Body]) -> float:
    """How far from the wall the viewer stands: as far back as possible without cutting through anything, and without
    something in between that hides what stands at the wall."""
    last = depth - 0.02
    least = min(0.6, depth / 2)
    places = {last, *(b.near + 0.01 for b in bodies), *(b.far - 0.01 for b in bodies)}
    best = None
    for d in sorted((d for d in places if least <= d <= last), reverse=True):
        cut = [b for b in bodies if b.far < d < b.near]
        seen = [b for b in bodies if b.near <= d + 1e-6]
        hidden = sum(
            1
            for one in seen
            if one.at_wall
            and any(o.far > one.far + 0.05 and o.near > one.near and _covered(one, o) > 0.5 for o in seen)
        )
        cost = sum(1 for b in cut if not b.loose), hidden + sum(1 for b in cut if b.loose)
        if best is None or cost < best[0]:
            best = cost, d
    return best[1] if best else last


def heights(floor_z: float, room_top: float, storey_above_z: float | None) -> tuple[float, float]:
    bottom = floor_z - MARGIN
    if storey_above_z is not None and room_top <= storey_above_z + 1e-3:
        return bottom, storey_above_z - MARGIN
    return bottom, room_top + MARGIN


def wall_camera(frame: Frame, name: str, reach: float, box: tuple) -> np.ndarray:
    """4x4 world matrix of a camera that looks at a wall from reach metres away. box: (x0, z0, x1, z1) that it shows, x
    from the room's left side, z in the model."""
    a, b = frame.side(name)
    right = (b - a) / np.linalg.norm(b - a)
    out = np.array((-right[1], right[0]))
    eye = a + right * (box[0] + box[2]) / 2 - out * reach
    m = np.eye(4)
    m[:3, 0], m[:3, 1], m[:3, 2] = (*right, 0.0), (0.0, 0.0, 1.0), (*-out, 0.0)
    m[:3, 3] = (*eye, (box[1] + box[3]) / 2)
    return m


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


@dataclass
class Picture:
    """A view on paper, mm: the room itself and how far the picture goes outside it."""

    width: float
    height: float
    left: float = 0.0
    top: float = 0.0
    right: float = 0.0
    bottom: float = 0.0


def title_under(pictures: list[Picture]) -> float:
    """From the floor to the titles of a room's pictures, which stand in line: under everything that is drawn."""
    return max(TITLE_UNDER, max((p.bottom for p in pictures), default=0.0) - 0.5)


def block(plan: Picture, views: list[Picture], table: tuple | None, width: float) -> tuple:
    """([(x, y) of the upper left corner of the plan's, the views' and the table's pictures], (width, height)). The plan
    and the views stand in a row on the same floor line. When they don't fit, the views stand under the plan."""
    whole = plan.left + plan.width + max(plan.right, PLAN_GAP)
    gaps = [max(VIEW_GAP, a.right + b.left + 1.5) for a, b in zip(views, views[1:])]
    row = (
        (views[0].left if views else 0.0)
        + sum(v.width for v in views)
        + sum(gaps)
        + (views[-1].right if views else 0.0)
    )
    rows, at = [[plan]], []
    if whole + row <= width:
        rows[0] += views
    else:
        for v in views:
            used = sum(o.width + o.left + o.right + VIEW_GAP for o in rows[-1]) if len(rows) > 1 else width
            if used + v.left + v.width + v.right > width:
                rows.append([])
            rows[-1].append(v)
    y = right = 0.0
    for pictures in rows:
        over = max(p.top + p.height for p in pictures)
        under = title_under([plan, *views]) + TITLE - TITLE_UNDER
        x, before = pictures[0].left, None
        for p in pictures:
            if before is plan:
                x = max(x, plan.left + plan.width + max(plan.right, PLAN_GAP) + p.left)
            elif before is not None:
                x += max(VIEW_GAP, before.right + p.left + 1.5)
            at.append((x - p.left, y + over - p.height - p.top))
            right = max(right, x + max(p.width + p.right, TITLE_WIDTH if p is plan else 10.0))
            x += p.width
            before = p
        y += over + under + ROW_GAP
    bottom = y - ROW_GAP
    if table:
        at.append((0.0, bottom + ROW_GAP))
        right, bottom = max(right, table[0]), bottom + ROW_GAP + table[1]
    return at, (right, bottom)


def free_spot(size: tuple[float, float], taken: list[tuple], area: tuple) -> tuple[float, float] | None:
    """The first place, column by column, where a block fits without touching anything. taken: (x, y, w, h);
    area: (x, y, w, h) of the sheet."""
    ax, ay, aw, ah = area
    gx, gy = BLOCK_GAP
    xs = sorted({ax, *(x + w + gx for x, _y, w, _h in taken)})
    ys = sorted({ay, *(y + h + gy for _x, y, _w, h in taken)})
    for x in xs:  # down the sheet first, as the office's sheets are
        for y in ys:
            if x < ax or y < ay or x + size[0] > ax + aw + 0.01 or y + size[1] > ay + ah + 0.01:
                continue
            if all(
                x >= tx + tw + gx - 0.01 or tx >= x + size[0] + gx - 0.01 or y >= ty + th + gy - 0.01
                or ty >= y + size[1] + gy - 0.01
                for tx, ty, tw, th in taken
            ):  # fmt: skip
                return x, y
    return None
