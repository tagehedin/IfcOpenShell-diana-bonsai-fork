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

"""Anything that is chosen on a sheet of its own: a plan, a view from the front and a section through it, with its measures
(fork, Martin 2027-01-02; the look is that of the office's own sheet A-45-4-201, a canopy). No bpy. Metres in the 3D view,
and millimetres on paper from the lower left front corner of the object."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from bonsai.bim.module.rumsuppstallning import logic as paper
from bonsai.bim.module.rumsuppstallning.marks import DIM, Note
from bonsai.bim.module.stair_sheets.logic import Frame, level_text

PLAN, VIEW, SECTION = "PLAN", "VY A", "SNITT B"
SCALES = (1, 2, 5, 10, 20, 25, 50, 100)
ROW = 9.0  # mm from the object to its dimensions
GAP = 24.0  # between the plan and the section
UNDER = 12.0  # from the plan's title to the view from the front
STANDS = 0.05  # metres over the floor: it stands on it
HANGS = 1.6  # metres over the floor up to which that is dimensioned
TALL = 1.5  # metres: what stands on the floor and is higher is cut as a storey is, and not seen from above
CUT = 1.2  # metres over the floor
LINES = 4.0  # mm between two lines of text
MOST = 6000  # triangles that an outline is worked out of


@dataclass(eq=False)
class Thing:
    parts: list  # [(points (N, 3), triangles (M, 3))] in the 3D view
    frame: Frame  # u to the right and v away from the one who looks at its front, from its left front corner
    floor: float | None = None  # of its storey
    layers: list[str] = field(default_factory=list)  # what it is made of, from above or from outside
    axes: list = field(default_factory=list)  # [(name, one end, other end)] of the grid
    storeys: list = field(default_factory=list)  # [(height, name, storey)]
    cut: float | None = None  # metres from the left where the section goes, when somebody has chosen it

    def __post_init__(self):
        points = np.concatenate([p for p, _t in self.parts])
        x0, y0, x1, y1 = self.frame.box(points[:, :2])
        self.frame = Frame(self.frame.u, self.frame.v, self.frame.world(x0, y0))
        self.low, top = float(points[:, 2].min()), float(points[:, 2].max())
        self.width, self.depth, self.height = x1 - x0, y1 - y0, top - self.low
        self.own = [np.column_stack((self.frame.to(p[:, :2]), p[:, 2] - self.low)) for p, _t in self.parts]
        if self.cut is None or not 0.0 < self.cut < self.width:
            self.cut = self._where_to_cut()

    @property
    def around(self) -> float:
        """How much of what is beside it is drawn."""
        return float(np.clip(0.25 * max(self.width, self.depth, self.height), 0.1, 0.5))

    @property
    def over_floor(self) -> float | None:
        return None if self.floor is None else self.low - self.floor

    @property
    def stands(self) -> bool:
        return self.over_floor is not None and abs(self.over_floor) < STANDS

    @property
    def hangs(self) -> bool:
        """So low that how high it hangs is dimensioned from the floor."""
        return self.over_floor is not None and STANDS <= self.over_floor <= HANGS

    @property
    def from_above(self) -> bool:
        return not (self.over_floor is not None and abs(self.over_floor) < 0.5 and self.height > TALL)

    def body(self, at: float):
        """What is cut so far from the left, seen with the front to the right: x from the back, y up. A shapely shape."""
        import shapely

        found = []
        for own, (_p, faces) in zip(self.own, self.parts):
            lines = [
                shapely.LineString(s) for s in through(own, faces, at, self.depth) if np.ptp(s, axis=0).max() > 1e-6
            ]
            if lines:
                found += shapely.get_parts(shapely.polygonize([shapely.union_all(lines)])).tolist()
        return shapely.union_all(found) if found else shapely.Polygon()

    def _where_to_cut(self) -> float:
        """In the middle, or where there is more of it when there is next to nothing there."""
        middle = self.width / 2 + 0.0013  # not along an edge
        size = lambda at: self.body(at).area
        here, best = size(middle), (0.0, middle)
        for share in (0.44, 0.56, 0.36, 0.64, 0.25, 0.75, 0.12, 0.88):
            best = max(best, (size(share * self.width + 0.0013), share * self.width + 0.0013))
        return middle if here >= 0.5 * best[0] else best[1]


def through(points: np.ndarray, faces: np.ndarray, at: float, depth: float) -> np.ndarray:
    """(N, 2, 2): where the triangles go through the plane x = at, as lines (from the back, up)."""
    corners = points[np.asarray(faces, int).reshape(-1, 3)]
    side = corners[:, :, 0] - at
    hit = corners[(side.min(1) < 0) & (side.max(1) > 0)]
    if not len(hit):
        return np.empty((0, 2, 2))
    a, b = hit, np.roll(hit, -1, axis=1)
    da, db = a[:, :, 0] - at, b[:, :, 0] - at
    crosses = (da < 0) != (db < 0)
    share = np.where(crosses, da / np.where(crosses, da - db, 1.0), 0.0)
    place = a + (b - a) * share[:, :, None]
    two = crosses.sum(1) == 2
    lines = place[two][crosses[two]].reshape(-1, 2, 3)
    return np.round(np.stack((depth - lines[:, :, 1], lines[:, :, 2]), axis=2), 5)


# ---------------------------------------------------------------- which side is the front


def sides(points: np.ndarray, own: np.ndarray) -> list[tuple[np.ndarray, np.ndarray, float]]:
    """[(the way out from the side, its middle, its length)] of the box that fits round the object, in plan. own: the
    way of its own first axis, which is used when a box that way fits about as well as any."""
    import shapely

    flat = points[:, :2]
    own = own / np.linalg.norm(own)
    area = lambda way: np.ptp(flat @ way) * np.ptp(flat @ (-way[1], way[0]))
    best = shapely.minimum_rotated_rectangle(shapely.MultiPoint(flat))
    if best.geom_type == "Polygon" and best.area < 0.97 * area(own):
        ring = np.array(best.exterior.coords)
        own = max(np.diff(ring, axis=0), key=np.linalg.norm)
        own = own / np.linalg.norm(own)
    across = np.array((-own[1], own[0]))
    low, high = [f(flat @ np.column_stack((own, across)), axis=0) for f in (np.min, np.max)]
    middle, size = (low + high) / 2, high - low
    out = []
    for way, axis, sign in ((own, 0, 1), (across, 1, 1), (own, 0, -1), (across, 1, -1)):
        at = middle.copy()
        at[axis] = high[axis] if sign > 0 else low[axis]
        out.append((way * sign, at[0] * own + at[1] * across, float(size[1 - axis])))
    return out


def front(found: list[tuple], free: list[float], down: np.ndarray) -> np.ndarray:
    """The way out from its front. free: metres from each side to what stands nearest, inf for nothing. down: what is
    downwards on the storey's plan. Its back is at a wall, and a long side is its front rather than a short one."""
    longest = max(length for _w, _m, length in found)

    def worth(n: int) -> tuple:
        way, _middle, length = found[n]
        back = (n + 2) % 4
        long = length > 0.8 * longest
        at_wall = free[back] < 0.15 and free[n] > free[back] + 0.05
        return at_wall + long, at_wall and long, min(free[n], 2.0) > 0.3, round(float(way @ down), 2)

    return found[max(range(4), key=worth)][0]


def frame(way_out: np.ndarray) -> Frame:
    v = -np.asarray(way_out, float)
    return Frame(np.array((v[1], -v[0])), v)


# ---------------------------------------------------------------- what is written on the views


def plan_notes(one: Thing, k: float) -> list[Note]:
    w, d, edge = one.width / k, one.depth / k, one.around / k
    axes = _axes(one, k, PLAN, (-edge, -edge, w + edge, d + edge))
    row = _clear(w, axes)
    out = [
        Note("DIMENSION", [(0.0, -ROW), (w, -ROW)], name="längd", measures=[None, None]),
        Note("DIMENSION", [(row, 0.0), (row, d)], name="djup", measures=[None, None]),
        *_outline(one, k, 1),
    ]
    at, below = one.cut / k, max(edge, ROW + 20.0) + 2.0
    out.append(Note("SECTION", [(at, d + edge + 2.0), (at, -below)], SECTION))
    x = at / 2 if at > 34.0 else at - 17.0  # clear of the section's arrow
    out.append(Note("VIEW", [(x, -ROW - 11.0)], VIEW))
    return out + axes


def view_notes(one: Thing, k: float, low: float, high: float) -> list[Note]:
    """low, high: of what is drawn, metres from its underside"""
    w, edge = one.width / k, one.around / k
    stops = [0.0, one.height]
    if one.hangs:
        stops.insert(0, -one.over_floor)
    axes = _axes(one, k, VIEW, (-edge, low / k, w + edge, high / k))
    row = _clear(w, axes)
    out = [Note("DIMENSION", [(row, z / k) for z in stops], name="höjd", measures=[None] * len(stops))]
    out += _outline(one, k, 2)
    parts = part_stops(one)
    if len(parts) > 2:
        out.append(Note("DIMENSION", [(x / k, -ROW) for x in parts], name="delar", measures=[None] * len(parts)))
    return out + axes


def _clear(edge: float, axes: list[Note]) -> float:
    """Where the dimensions to the right of something stand: not on a line of the grid. edge: of what is measured"""
    row = edge + ROW
    for x in sorted(n.points[0][0] for n in axes if n.points[0][0] == n.points[1][0]):
        if -2.5 < x - row < 5.5:  # their figures stand to the left of them
            row = x - 2.5 if x - 2.5 >= edge + 6.0 else x + 6.0
    return row


def _outline(one: Thing, k: float, up: int) -> list[Note]:
    """The object itself stands out from what is round it. up: 1 from above, 2 from its front"""
    import shapely

    found = []
    for own, (_p, faces) in zip(one.own, one.parts):
        flat = np.round(own[:, [0, up]], 4)[np.asarray(faces, int).reshape(-1, 3)]
        turned = (flat[:, 1, 0] - flat[:, 0, 0]) * (flat[:, 2, 1] - flat[:, 0, 1]) - (flat[:, 2, 0] - flat[:, 0, 0]) * (flat[:, 1, 1] - flat[:, 0, 1])  # fmt: skip
        found += shapely.polygons(flat[np.abs(turned) > 1e-7]).tolist()
    if not found or len(found) > MOST:
        return []
    whole = shapely.union_all(found).buffer(0.0005, join_style="mitre").buffer(-0.0005, join_style="mitre")
    rings = [r for p in shapely.get_parts(whole) for r in (p.exterior, *p.interiors) if shapely.Polygon(r).area > 1e-4]
    rings = [np.array(r.simplify(0.0005).coords) for r in rings]
    if sum(len(r) for r in rings) > MOST // 20:
        return []  # a railing, a tree: its own lines say enough
    return [
        Note("LINE", [(float(x) / k, float(y) / k) for x, y in r], name=f"kontur {n}", pen="thick")
        for n, r in enumerate(rings, 1)
    ]


def part_stops(one: Thing) -> list[float]:
    """Where its parts begin and end along its front, when they are so few that it can be read."""
    if not 1 < len(one.own) <= 12:
        return []
    ends = sorted(v for own in one.own for v in (float(own[:, 0].min()), float(own[:, 0].max())))
    stops = [ends[0]]
    for v in ends[1:]:
        if v - stops[-1] > 0.012:
            stops.append(v)
    stops[-1] = ends[-1]
    return stops if len(stops) <= 14 else []


def section_notes(one: Thing, k: float, low: float, high: float, measure) -> list[Note]:
    """Its depth under it, its heights beside its front, how steep it is, how high it hangs and what it is made of.
    measure: how wide a text is on paper"""
    import shapely

    w, h, edge = one.depth / k, one.height / k, one.around / k
    body = one.body(one.cut)
    out = [Note("DIMENSION", [(0.0, -ROW), (w, -ROW)], name="djup", measures=[None, None])]
    axes = _axes(one, k, SECTION, (-edge, low / k, w + edge, high / k))
    row = _clear(w, axes)
    sloping = slope(body, one.depth)
    at_front = _upright(body, one.depth - 0.0005)
    if sloping and at_front and abs(at_front[1] - at_front[0] - one.height) > 0.004:
        out.append(Note("DIMENSION", [(row, z / k) for z in at_front], name="höjd fram", measures=[None, None]))
        row += DIM
    stops = [0.0, one.height]
    if one.hangs:
        stops.insert(0, -one.over_floor)
    out.append(Note("DIMENSION", [(row, z / k) for z in stops], name="höjd", measures=[None] * len(stops)))
    if not one.stands and not one.hangs:  # so high up that only its level says anything
        x = row + 5.0
        out.append(Note("LINE", [(w + 1.5, 0.0), (x + 9.0, 0.0)], name="underkant"))
        out.append(Note("HEIGHT", [(x, 0.0)], level_text(one.low), name="underkant"))
    if sloping:
        turned, text, (x, z) = sloping
        up = np.array((-np.sin(np.radians(turned)), np.cos(np.radians(turned)))) * 3.0
        out.append(Note("TEXT", [(x / k + up[0], z / k + up[1])], text, turned=turned, name="lutning"))
    if one.layers and not body.is_empty:
        big = max(shapely.get_parts(body), key=lambda p: p.area)
        target = big.representative_point()
        x = w + ROW / 2
        bottom = h + max(ROW + 2.0, edge * 0.35)
        for n, text in enumerate(one.layers[:-1]):
            y = bottom + LINES * (len(one.layers) - 1 - n)
            out.append(Note("TEXT", [(x, y)], text, name=f"skikt {n + 1}", align="middle-left"))
        aim = (target.x / k, target.y / k)
        out.append(Note("LEADER", [(x, bottom), aim], one.layers[-1], name="skikt", align="middle-left"))
    return out + axes


def _upright(body, x: float) -> tuple[float, float] | None:
    import shapely

    if body.is_empty:
        return None
    _x0, low, _x1, high = body.bounds
    hit = body.intersection(shapely.LineString(((x, low - 1), (x, high + 1))))
    return None if hit.is_empty else (hit.bounds[1], hit.bounds[3])


def slope(body, depth: float) -> tuple[float, str, tuple[float, float]] | None:
    """(degrees on paper, what is written, where) when its upper side is one straight slope."""
    tops = [(x, top[1]) for x in np.linspace(0.12, 0.88, 9) * depth if (top := _upright(body, x))]
    if len(tops) < 7:
        return None
    xs, zs = np.array(tops).T
    rise, zero = np.polyfit(xs, zs, 1)
    off = np.sort(np.abs(zs - (rise * xs + zero)))
    if off[-2] > 0.004 or not 0.004 < abs(rise) < 3.0:  # one of them may have met a fold
        return None
    turned = float(np.degrees(np.arctan(rise)))
    parts = 1 / abs(rise)
    if parts > 2.5:
        near = round(parts) if abs(parts - round(parts)) < 0.06 * parts else round(parts, 1)
        text = f"1:{near:g}".replace(".", ",")
    else:
        text = f"{abs(turned):.0f}°"
    x = depth * 0.5
    return turned, text, (x, rise * x + zero)


def _axes(one: Thing, k: float, view: str, box: tuple) -> list[Note]:
    """The lines of the grid that go through a picture, each with its ring at the left or at the top."""
    x0, y0, x1, y1 = box
    out = []
    for name, a, b in one.axes:
        (ax, ay), (bx, by) = one.frame.to(a)[0], one.frame.to(b)[0]
        if view == PLAN:
            for (p, q), (r, s), level in (((ax, ay), (bx, by), False), ((ay, ax), (by, bx), True)):
                at, low, high = (p + r) / 2 / k, min(q, s) / k, max(q, s) / k
                near, far, from_, to = (x0, x1, y0, y1) if not level else (y0, y1, x0, x1)
                if abs(p - r) > 0.002 * max(abs(q - s), 0.1) or not near < at < far or low > to or high < from_:
                    continue
                ends = [(at, to + 3.0), (at, from_ - 1.0)] if not level else [(from_ - 3.0, at), (to + 1.0, at)]
                out.append(Note("AXIS", ends, name))
            continue
        across = (ax, bx) if view == VIEW else (one.depth - ay, one.depth - by)
        if abs(across[0] - across[1]) < 0.005 and x0 < across[0] / k < x1:
            out.append(Note("AXIS", [(across[0] / k, y1 + 3.0), (across[0] / k, y0 - 1.0)], name))
    return out


# ---------------------------------------------------------------- names, numbers, and the sheet


def title_block(name: str, there: list[str], others: tuple[str, ...]) -> str:
    """Of the project's title blocks ("Kontoret A1 Skärmtak") the one for such things, else for others like it."""
    words = {m[1]: full for full in there if (m := re.search(r"\bA1 (.+)$", full))}
    said = name.lower()
    for word in sorted(words, key=len, reverse=True):
        stem = word.lower()
        stem = re.sub(r"(er|or|ar|r)$", "", stem) if len(stem) > 5 else stem
        if stem in said:
            return words[word]
    return next((words[w] for w in others if w in words), "")


def plan_title(name: str, room: float, measure) -> str:
    """ "SKÄRMTAK SK1 PLAN": of a long name no more than there is room for."""
    fits = lambda text: measure(f"{text.upper()} {PLAN}") <= room
    parts = name.split(",")
    while len(parts) > 1 and not fits(",".join(parts)):
        parts.pop()
    words = ",".join(parts).split()
    while len(words) > 1 and not fits(" ".join(words)):
        words.pop()
    return f"{' '.join(words).rstrip(',').upper()} {PLAN}"


def title_under(picture) -> float:
    """From a picture's lower edge to its title."""
    return paper.title_under([picture])


def arrange(pictures: dict) -> tuple[dict, tuple[float, float]]:
    """({name: (x, y) of the picture's upper left corner}, (width, height)): the view from the front stands under the
    plan, and the section beside the view, on the same line."""
    at = {}
    below = lambda p: title_under(p) + paper.TITLE - paper.TITLE_UNDER
    column = [pictures[n] for n in (PLAN, VIEW) if n in pictures]
    left = max((p.left for p in column), default=0.0)
    right = height = 0.0
    line = None
    for name in (PLAN, VIEW):
        if (p := pictures.get(name)) is None:
            continue
        y = height + (UNDER if at else 0.0)
        at[name] = left - p.left, y
        line = y + p.top + p.height
        right, height = max(right, left + max(p.width + p.right, paper.TITLE_WIDTH)), line + below(p)
    if (p := pictures.get(SECTION)) is not None:
        x = right + GAP if at else 0.0
        y = 0.0 if line is None else line - p.top - p.height
        if y < 0.0:  # higher than what it stands beside: everything else goes down
            at = {n: (ax, ay - y) for n, (ax, ay) in at.items()}
            height, y = height - y, 0.0
        at[SECTION] = x, y
        right = x + p.left + max(p.width + p.right, paper.TITLE_WIDTH)
        height = max(height, y + p.top + p.height + below(p))
    return at, (right, height)
