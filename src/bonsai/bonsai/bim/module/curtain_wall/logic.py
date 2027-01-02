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
"""Curtain wall / glasparti: the grid (fork, 2026-12-22). No bpy, no ifcopenshell; millimetres throughout.

The wall is drawn as a line (the path: corners allowed, straight pieces only, may be closed). Seen along the drawing
direction, local +X runs along a segment, +Y is to the left of it, +Z up. From the settings this module works out every
part of the wall:

- posts: a mullion on every vertical grid line. End posts stand inside the drawn length (so the drawn length is the
  outer size), the others are centred on their line. A corner gets one mitred post reaching along both segments;
- rails: horizontal pieces between the posts, at the bottom, at the top and centred on every horizontal line;
- cells: glass, solid panel, door, window or open, exactly filling the clear opening between posts and rails.

Without posts (balcony glazing, shop fronts) there is a rail only at the bottom and at the top, the free ends have
nothing, and glass and rails are mitred round a corner. Between two panes stands a thin joint as deep as the glass; or the
glass is unbroken and slim square bars stand outside it (to the right of the line), one in every corner too.

Cells can be merged to rectangles; posts and rails inside a merged cell disappear. A cell that differs from plain glass
is stored by its POSITION (mm along the segment and up), not by its number, so it stays where it is when the grid
changes. What no longer fits is returned in `dropped`, never lost silently.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

KINDS = ("GLASS", "FROSTED", "BLOCKS", "GRATING", "SOLID", "WINDOW", "DOOR", "SOLID_DOOR", "DOUBLE_DOOR", "OPEN")
DOORS = ("DOOR", "SOLID_DOOR", "DOUBLE_DOOR")
MAX_BLOCKS = 4000  # glass blocks in one panel; more is a typing mistake
MAX_BARS = 1000  # bars in one grating panel; more is a typing mistake
MIN_CLEAR = 50.0  # smallest clear width/height of a cell
MAX_LINES = 400  # grid lines per segment; more is a typing mistake
MIN_DOOR = {"DOOR": (500.0, 1500.0), "SOLID_DOOR": (500.0, 1500.0), "DOUBLE_DOOR": (900.0, 1500.0)}
EPS = 0.01

DEFAULTS = {
    "height": 2700.0,
    "frame_width": 50.0,
    "frame_depth": 100.0,
    "glass_thickness": 30.0,
    "between": "POSTS",  # POSTS, JOINTS as deep as the glass, or BARS outside unbroken glass
    "joint_width": 10.0,
    "bottom_rail": 0.0,  # height; 0: as wide as the frame
    "top_rail": 0.0,
    "line": "CENTER",  # which part of the frame the drawn line is: CENTER, LEFT face, RIGHT face
    "columns": "MAX",  # MAX: equal bays, none wider than column_max. LIST: column_list
    "column_max": 1200.0,
    "column_list": "",
    "rows": "LIST",
    "row_max": 1200.0,
    "row_list": "2100",
    "is_external": True,
    "frame_material": "Aluminium",
    "solid_material": "Fyllning",
    "block_size": 200.0,  # glass blocks: centre to centre of the joints
    "block_joint": 10.0,
    "grating_mesh": 60.0,  # grating: centre to centre of the bars
    "grating_bar": 5.0,  # thickness of a bar
}


def block_grid(width: float, height: float, size: float, joint: float) -> list[tuple]:
    """Glass blocks filling a panel: (x0, z0, x1, z1) each. The panel's own frame stands for the joint around it, so
    blocks start at its edge. Whole blocks only: their size gives way a little so they always fit."""
    nx, nz = (max(1, round((v + joint) / size)) for v in (width, height))
    if nx * nz > MAX_BLOCKS:
        raise LayoutError(f"{nx * nz} glass blocks in one panel; at most {MAX_BLOCKS} are drawn. Use larger blocks.")
    w, h = (width - (nx - 1) * joint) / nx, (height - (nz - 1) * joint) / nz
    if min(w, h) < 20:
        raise LayoutError("The joints leave no room for the glass blocks.")
    return [
        (i * (w + joint), k * (h + joint), i * (w + joint) + w, k * (h + joint) + h)
        for k in range(nz)
        for i in range(nx)
    ]


def grating_bars(width: float, height: float, mesh: float, bar: float) -> tuple[list, list]:
    """Where the bars of a grating start: (x of the upright ones, z of the level ones). The panel's own frame stands
    for the outermost bars. The mesh gives way a little so that all openings are equal."""

    def starts(length):
        n = max(1, round(length / mesh))
        return [i * length / n - bar / 2 for i in range(1, n)]

    xs, zs = starts(width), starts(height)
    if len(xs) + len(zs) > MAX_BARS:
        raise LayoutError(f"{len(xs) + len(zs)} bars in one grating; at most {MAX_BARS} are drawn. Use a wider mesh.")
    if not xs and not zs:
        raise LayoutError("The grating's mesh is wider than the panel.")
    return xs, zs


class LayoutError(ValueError):
    """The settings can't make a wall; the message is for the user."""


@dataclass
class Part:
    key: str  # stable name of the part inside the wall
    kind: str  # POST, RAIL or one of KINDS
    seg: int
    # Horizontal outline(s) in the wall's frame and a height range; a rail has one outline per piece
    outlines: list = field(default_factory=list)
    z0: float = 0.0
    z1: float = 0.0
    # cells only
    s0: float = 0.0
    s1: float = 0.0
    cell: dict | None = None
    span: tuple = ()  # c0, c1, r0, r1 (c1/r1 exclusive)
    grid: tuple = ()  # the cell on the grid lines: s0, s1, z0, z1

    def signature(self):
        c = self.cell or {}
        return (
            self.kind,
            tuple(tuple((round(x, 2), round(y, 2)) for x, y in o) for o in self.outlines),
            round(self.z0, 2),
            round(self.z1, 2),
            c.get("hand"),
            c.get("side"),
        )


def parse_list(text: str, total: float, what: str) -> list[float]:
    """'900, 3x1000, 900' -> grid lines from 0 to total. The last bay takes whatever is left; '*' repeats the bay
    before it for as long as it fits."""
    sizes: list[float] = []
    fill = None
    for token in re.split(r"[,;\s]+", text.strip()):
        if not token:
            continue
        if fill is not None:
            raise LayoutError(f"{what}: '*' has to come last.")
        if token == "*":
            if not sizes:
                raise LayoutError(f"{what}: write a size before '*'.")
            fill = sizes[-1]
            continue
        m = re.fullmatch(r"(?:(\d+)[xX×])?(\d+(?:\.\d+)?)", token)
        if not m:
            raise LayoutError(f"{what}: can't read '{token}'. Write sizes in mm, e.g. 900, 3x1000, 900.")
        n = int(m.group(1) or 1)
        if n > MAX_LINES:
            raise LayoutError(f"{what}: {n} bays is too many.")
        if float(m.group(2)) < MIN_CLEAR:
            raise LayoutError(f"{what}: {token} mm is too small.")
        sizes += [float(m.group(2))] * n
    if fill:
        while sum(sizes) + fill < total - EPS and len(sizes) <= MAX_LINES:
            sizes.append(fill)
    lines = [0.0]
    for size in sizes:
        if lines[-1] + size >= total - EPS:
            break
        lines.append(lines[-1] + size)
    return lines + [total]


def grid_lines(mode: str, maximum: float, text: str, total: float, what: str) -> list[float]:
    if mode == "LIST":
        lines = parse_list(text, total, what)
    else:
        if maximum < MIN_CLEAR:
            raise LayoutError(f"{what}: the largest size is too small.")
        n = max(1, math.ceil((total - EPS) / maximum))
        if n > MAX_LINES:
            raise LayoutError(f"{what}: {n} bays is too many.")
        lines = [total * i / n for i in range(n + 1)]
    if len(lines) > MAX_LINES:
        raise LayoutError(f"{what}: {len(lines)} bays is too many.")
    return lines


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def _unit(v):
    n = math.hypot(*v)
    return (v[0] / n, v[1] / n)


def clean_path(points, closed: bool) -> tuple[list, bool]:
    """Drop repeated and in-line points; a path ending where it began is closed."""
    pts = []
    for p in points:
        if not pts or math.dist(p, pts[-1]) > 1.0:
            pts.append((float(p[0]), float(p[1])))
    if len(pts) > 2 and math.dist(pts[0], pts[-1]) <= 1.0:
        pts.pop()
        closed = True
    if len(pts) < 3:
        closed = False
    changed = True
    while changed and len(pts) > 2:
        changed = False
        for i in range(len(pts)) if closed else range(1, len(pts) - 1):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % len(pts)]
            u, v = _unit(_sub(b, a)), _unit(_sub(c, b))
            if abs(u[0] * v[1] - u[1] * v[0]) < 1e-4 and u[0] * v[0] + u[1] * v[1] > 0:
                del pts[i]
                changed = True
                break
    if len(pts) < 2:
        raise LayoutError("The line is too short.")
    return pts, closed and len(pts) > 2


def _turns(pts, closed):
    """The signed turn at every point (0 at free ends)."""
    n = len(pts)
    out = [0.0] * n
    for i in range(n):
        if not closed and i in (0, n - 1):
            continue
        u, v = _unit(_sub(pts[i], pts[i - 1])), _unit(_sub(pts[(i + 1) % n], pts[i]))
        out[i] = math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1])
        if abs(out[i]) > math.radians(150):
            raise LayoutError("A corner is too sharp: at least 30° between the two sides.")
    return out


def offset_path(pts, closed, distance):
    """The path moved sideways (+ = to the left), corners mitred."""
    if abs(distance) < EPS:
        return list(pts)
    n = len(pts)
    turns = _turns(pts, closed)
    out = []
    for i in range(n):
        d = _unit(_sub(pts[(i + 1) % n], pts[i])) if (closed or i < n - 1) else _unit(_sub(pts[i], pts[i - 1]))
        normal = (-d[1], d[0])
        along = distance * math.tan(turns[i] / 2)  # the mitre, along the segment after the corner
        out.append((pts[i][0] + normal[0] * distance + d[0] * along, pts[i][1] + normal[1] * distance + d[1] * along))
    return out


def _match(stored, col_lines, row_lines):
    """The cells a stored cell covers on this grid. A single cell stays single (the one its middle lies in; a door
    keeps to the bottom row); a merged one covers the cells whose middle lies inside it. None when outside the grid."""

    def span(a, b, n, lines):
        hit = [i for i in range(len(lines) - 1) if n > 1 and a - 1 < (lines[i] + lines[i + 1]) / 2 < b + 1]
        if not hit:
            mid = (a + b) / 2
            hit = [i for i in range(len(lines) - 1) if lines[i] <= mid < lines[i + 1]]
        return (hit[0], hit[-1] + 1) if hit else None

    n_cols, n_rows = stored.get("n", (1, 1))
    cols, rows = span(*stored["s"], n_cols, col_lines), span(*stored["z"], n_rows, row_lines)
    if stored["kind"] in DOORS and n_rows == 1 and stored["z"][0] < 1:  # a door that stood on the floor stays there
        rows = (0, 1)
    return (*cols, *rows) if cols and rows else None


def first_bay(settings: dict) -> float:
    """The bay size an arc is divided by: the widest bay, or the first size in the list."""
    if settings["columns"] == "LIST":
        lines = parse_list(settings["column_list"].split("|")[0], 1e9, "Columns")
        if len(lines) > 2:
            return lines[1]
    return float(settings["column_max"])


class Layout:
    def __init__(self, settings: dict, path, closed: bool, cells: list[dict]):
        s = dict(DEFAULTS, **settings)
        self.settings = s
        self.w, self.d = float(s["frame_width"]), float(s["frame_depth"])
        self.h = float(s["height"])
        if self.w < 10 or self.d < 10:
            raise LayoutError("The frame has to be at least 10 mm wide and deep.")
        self.joints, self.bars = s["between"] != "POSTS", s["between"] == "BARS"
        self.joint = float(s["joint_width"])
        if self.joints and not 1 <= self.joint <= 200:
            raise LayoutError("The joint between two panes has to be 1 to 200 mm wide.")
        if self.bars and self.joint > (self.d - s["glass_thickness"]) / 2:
            raise LayoutError(
                "There is no room for the bars outside the glass: make the frame deeper or the bars thinner."
            )
        self.gap = 0.0 if self.bars else self.joint if self.joints else self.w
        self.bottom, self.top = float(s["bottom_rail"]) or self.w, float(s["top_rail"]) or self.w
        if self.h < self.bottom + self.top + MIN_CLEAR:
            raise LayoutError("The wall is too low for its frame.")
        if s["glass_thickness"] > self.d:
            raise LayoutError("The glass is thicker than the frame is deep.")
        if s["block_size"] < 50 or not 0 < s["block_joint"] < s["block_size"] / 2:
            raise LayoutError("Glass blocks: at least 50 mm, with a joint thinner than half a block.")
        if s["grating_mesh"] < 10 or not 0 < s["grating_bar"] < s["grating_mesh"] / 2:
            raise LayoutError("Grating: a mesh of at least 10 mm, with bars thinner than half the mesh.")
        pts, self.closed = clean_path(path, closed)
        shift = {"LEFT": -self.d / 2, "RIGHT": self.d / 2}.get(s["line"], 0.0)
        self.pts = offset_path(pts, self.closed, shift)
        self.turns = _turns(self.pts, self.closed)
        n = len(self.pts)
        self.n_seg = n if self.closed else n - 1
        self.rows = grid_lines(s["rows"], s["row_max"], s["row_list"], self.h, "Rows")
        self.cols, self.dirs = [], []
        texts = [t.strip() for t in s["column_list"].split("|")]
        for i in range(self.n_seg):
            a, b = self.pts[i], self.pts[(i + 1) % n]
            text = texts[i] if i < len(texts) else texts[-1]
            length = math.dist(a, b)
            first, last = self._bar_shift(i), self._bar_shift(i + 1)  # with bars the bays are from bar to bar
            lines = grid_lines(s["columns"], s["column_max"], text, length - first - last, "Columns")
            self.cols.append([0.0, *(line + first for line in lines[1:-1]), length])
            self.dirs.append(_unit(_sub(b, a)))
        self._check()
        self.dropped: list[str] = []
        self._place(cells)
        self.parts = self._posts() + self._rails() + self._cells()
        for p in self.parts:  # too many blocks is told before anything is changed
            if p.kind == "BLOCKS":
                block_grid(p.s1 - p.s0, p.z1 - p.z0, s["block_size"], s["block_joint"])
            elif p.kind == "GRATING":
                grating_bars(p.s1 - p.s0, p.z1 - p.z0, s["grating_mesh"], s["grating_bar"])

    # ---- geometry helpers -------------------------------------------------------------------------------------

    def point(self, seg, s, y=0.0):
        (px, py), (dx, dy) = self.pts[seg], self.dirs[seg]
        return (px + dx * s - dy * y, py + dy * s + dx * y)

    def _bar_line(self) -> float:
        """How far from the middle of the frame the bars stand: between the glass and the face of the frame."""
        return -(self.d + self.settings["glass_thickness"]) / 4

    def _bar_shift(self, point) -> float:
        """How much further along the wall the bar of a corner stands than the corner of the path."""
        point %= len(self.pts)
        return math.tan(self.turns[point] / 2) * self._bar_line() if self.bars and self._is_corner(point) else 0.0

    def _rect(self, seg, s0, s1, depth):
        return [self.point(seg, *c) for c in ((s0, -depth / 2), (s1, -depth / 2), (s1, depth / 2), (s0, depth / 2))]

    def _corner_of(self, seg, j):
        """The path point a segment's first/last grid line stands on, or None for a line in between."""
        if j == 0:
            return seg
        if j == len(self.cols[seg]) - 1:
            return (seg + 1) % len(self.pts)
        return None

    def _is_corner(self, point) -> bool:
        return self.closed or 0 < point < len(self.pts) - 1

    def mitre(self, seg, j, y) -> float:
        """How far the end of a segment (its first or last grid line) moves along it at the depth y, at a corner."""
        point = self._corner_of(seg, j)
        if point is None or not self._is_corner(point):
            return 0.0
        return math.tan(self.turns[point] / 2) * (y if j == 0 else -y)

    def _mitred(self, seg, c0, c1, depth):
        """From grid line to grid line, as _rect, but mitred where the wall turns. For walls with joints."""
        y, last = depth / 2, len(self.cols[seg]) - 1
        (_, a), (b, _) = self.post_range(seg, c0), self.post_range(seg, c1)
        a, b = self.cols[seg][0] if c0 == 0 else a, self.cols[seg][last] if c1 == last else b
        at = ((a, c0, -y), (b, c1, -y), (b, c1, y), (a, c0, y))
        return [self.point(seg, s + self.mitre(seg, j, side), side) for s, j, side in at]

    def corner_leg(self, point):
        return self.d / 2 * math.tan(abs(self.turns[point]) / 2) + self.w / 2

    def post_range(self, seg, j):
        """From-to along the segment that the post on grid line j takes up."""
        line = self.cols[seg][j]
        point = self._corner_of(seg, j)
        if self.joints:
            if point is None:
                return line - self.gap / 2, line + self.gap / 2
            reach = self.d / 2 * math.tan(abs(self.turns[point]) / 2) if self._is_corner(point) else 0.0
            return (line, line + reach) if j == 0 else (line - reach, line)
        if point is None:
            return line - self.w / 2, line + self.w / 2
        reach = self.corner_leg(point) if self._is_corner(point) else self.w
        return (line, line + reach) if j == 0 else (line - reach, line)

    def rail_range(self, k):
        z = self.rows[k]
        if k == 0:
            return 0.0, self.bottom
        if k == len(self.rows) - 1:
            return self.h - self.top, self.h
        half = self.gap / 2
        return z - half, z + half

    def _check(self):
        for seg, cols in enumerate(self.cols):
            for j in range(len(cols) - 1):
                clear = self.post_range(seg, j + 1)[0] - self.post_range(seg, j)[1]
                if clear < MIN_CLEAR - EPS:
                    where = f" on side {seg + 1}" if self.n_seg > 1 else ""
                    raise LayoutError(
                        f"Column {j + 1}{where} is too narrow: {max(clear, 0):.0f} mm of glass between the posts."
                    )
        for k in range(len(self.rows) - 1):
            clear = self.rail_range(k + 1)[0] - self.rail_range(k)[1]
            if clear < MIN_CLEAR - EPS:
                raise LayoutError(f"Row {k + 1} is too low: {max(clear, 0):.0f} mm of glass between the rails.")

    # ---- cells ------------------------------------------------------------------------------------------------

    def _place(self, cells):
        self.owner = {}  # (seg, col, row) -> placed cell
        self.placed = []
        for stored in cells:
            label = stored["kind"].replace("_", " ").lower()
            seg = stored["seg"]
            span = _match(stored, self.cols[seg], self.rows) if seg < self.n_seg else None
            if span is None:
                self.dropped.append(f"{label}: outside the wall")
                continue
            c0, c1, r0, r1 = span
            keys = [(seg, c, r) for c in range(c0, c1) for r in range(r0, r1)]
            if any(k in self.owner for k in keys):
                self.dropped.append(f"{label}: another panel is in the same place")
                continue
            if stored["kind"] in DOORS:
                need_w, need_h = MIN_DOOR[stored["kind"]]
                width = self.post_range(seg, c1)[0] - self.post_range(seg, c0)[1]
                height = self.rail_range(r1)[0]
                if r0 != 0:
                    self.dropped.append(f"{label}: a door has to stand on the floor (bottom row)")
                    continue
                if width < need_w or height < need_h:
                    self.dropped.append(
                        f"{label}: the opening is {width:.0f} x {height:.0f} mm, at least {need_w:.0f} x {need_h:.0f} is needed"
                    )
                    continue
            if stored["kind"] == "GLASS" and len(keys) == 1:
                continue  # plain glass is the default
            cell = dict(
                stored,
                s=[self.cols[seg][c0], self.cols[seg][c1]],
                z=[self.rows[r0], self.rows[r1]],
                n=[c1 - c0, r1 - r0],
                span=(c0, c1, r0, r1),
            )
            self.placed.append(cell)
            for k in keys:
                self.owner[k] = cell

    def stored_cells(self) -> list[dict]:
        return [{k: v for k, v in c.items() if k != "span"} for c in self.placed]

    def _same_cell(self, a, b) -> bool:
        ca, cb = self.owner.get(a), self.owner.get(b)
        return ca is not None and ca is cb

    def _post_at(self, seg, j, r) -> bool:
        """Is there a post on grid line j in row r (not swallowed by a merged cell)?"""
        if self._corner_of(seg, j) is not None:
            return True
        return not self._same_cell((seg, j - 1, r), (seg, j, r))

    def _posts(self):
        parts = []
        last_row = len(self.rows) - 1
        if self.bars:
            return self._bars()
        for p in range(len(self.pts)):
            if self._is_corner(p) and not self.joints:
                parts.append(Part(f"corner:{p}", "POST", p % self.n_seg, [self._corner_outline(p)], 0.0, self.h))
        for seg, cols in enumerate(self.cols):
            for j in range(len(cols)):
                point = self._corner_of(seg, j)
                if point is not None and (self.joints or self._is_corner(point)):
                    continue
                depth = self.settings["glass_thickness"] if self.joints else self.d
                outline = self._rect(seg, *self.post_range(seg, j), depth)
                r = 0
                while r < last_row:
                    if not self._post_at(seg, j, r):
                        r += 1
                        continue
                    r0 = r
                    while r < last_row and self._post_at(seg, j, r):
                        r += 1
                    z0 = 0.0 if r0 == 0 else self.rail_range(r0)[1]
                    z1 = self.h if r == last_row else self.rail_range(r)[0]
                    parts.append(Part(f"post:{seg}:{j}:{r0}", "POST", seg, [outline], z0, z1))
        return parts

    def _bars(self):
        """Square bars in the middle of what the frame is deeper than the glass on its outside."""
        half, y = self.joint / 2, self._bar_line()
        z0, z1, parts = self.bottom, self.h - self.top, []

        def bar(key, seg, s):
            corners = ((s - half, y - half), (s + half, y - half), (s + half, y + half), (s - half, y + half))
            parts.append(Part(key, "POST", seg, [[self.point(seg, *c) for c in corners]], z0, z1))

        for seg, cols in enumerate(self.cols):
            last = len(cols) - 1
            for j in range(1, last):
                doors = [c for c in (self.owner.get((seg, j - 1, 0)), self.owner.get((seg, j, 0))) if c]
                if not any(c["kind"] in DOORS for c in doors) and self._post_at(seg, j, 0):
                    bar(f"post:{seg}:{j}:0", seg, cols[j])
            if self._is_corner(self._corner_of(seg, last)):
                bar(f"corner:{self._corner_of(seg, last)}", seg, cols[last] + self.mitre(seg, last, y))
        return parts

    def unbroken(self):
        """[(pane, outline)] of the glass: one for every pane, but where it runs on past the bars one for all of it."""
        out, at = [], {}
        for p in self.parts:
            if p.kind not in ("GLASS", "FROSTED") or not p.span:
                continue
            c0, c1, r0, r1 = p.span
            before = at.get((p.seg, p.kind, c0, r0, r1)) if self.bars else None
            if before is not None:  # the pane before it in the same rows: they are one
                before[1] = c1
                at[(p.seg, p.kind, c1, r0, r1)] = before
                continue
            pane = [c0, c1, p]
            out.append(pane)
            at[(p.seg, p.kind, c1, r0, r1)] = pane
        t = self.settings["glass_thickness"]
        return [(p, self._mitred(p.seg, c0, c1, t) if self.bars else p.outlines[0]) for c0, c1, p in out]

    def _corner_outline(self, p):
        """A mitred post: the frame's band around the corner, `corner_leg` long on both sides."""
        n, leg, turn = len(self.pts), self.corner_leg(p), self.turns[p]
        before, after = (p - 1) % n, p % self.n_seg
        end = math.dist(self.pts[before], self.pts[p])
        t = self.d / 2 * math.tan(turn / 2)
        return [
            self.point(before, end - leg, -self.d / 2),
            self.point(before, end + t, -self.d / 2),
            self.point(after, leg, -self.d / 2),
            self.point(after, leg, self.d / 2),
            self.point(before, end - t, self.d / 2),
            self.point(before, end - leg, self.d / 2),
        ]

    def _rail_at(self, seg, c, k) -> bool:
        if k == 0:
            cell = self.owner.get((seg, c, 0))
            return cell is None or cell["kind"] not in DOORS
        if k == len(self.rows) - 1:
            return True
        if self.joints:
            return False
        return not self._same_cell((seg, c, k - 1), (seg, c, k))

    def _rails(self):
        parts = []
        last = len(self.rows) - 1
        for seg, cols in enumerate(self.cols):
            for k in range(last + 1):
                pieces, c, n = [], 0, len(cols) - 1
                while c < n:
                    if not self._rail_at(seg, c, k):
                        c += 1
                        continue
                    c0 = c
                    c += 1
                    # A rail runs on past a line where no post passes through
                    while c < n and self._rail_at(seg, c, k) and not self._post_through(seg, c, k, last):
                        c += 1
                    if self.joints:
                        pieces.append(self._mitred(seg, c0, c, self.d))
                        continue
                    pieces.append(self._rect(seg, self.post_range(seg, c0)[1], self.post_range(seg, c)[0], self.d))
                if pieces:
                    parts.append(Part(f"rail:{seg}:{k}", "RAIL", seg, pieces, *self.rail_range(k)))
        return parts

    def _post_through(self, seg, j, k, last) -> bool:
        if self.joints:  # they stand between the rails
            return False
        below = k > 0 and self._post_at(seg, j, k - 1)
        above = k < last and self._post_at(seg, j, k)
        if k == 0:
            return above
        if k == last:
            return below
        return below and above

    def _cells(self):
        parts = []
        thickness = self.settings["glass_thickness"]
        for seg, cols in enumerate(self.cols):
            for c in range(len(cols) - 1):
                for r in range(len(self.rows) - 1):
                    cell = self.owner.get((seg, c, r))
                    span = cell["span"] if cell else (c, c + 1, r, r + 1)
                    if (c, r) != (span[0], span[2]):
                        continue
                    kind = cell["kind"] if cell else "GLASS"
                    c0, c1, r0, r1 = span
                    s0, s1 = self.post_range(seg, c0)[1], self.post_range(seg, c1)[0]
                    z0 = 0.0 if kind in DOORS else self.rail_range(r0)[1]
                    z1 = self.rail_range(r1)[0]
                    depth = thickness if kind in ("GLASS", "FROSTED", "SOLID") else self.d
                    if self.joints and kind in ("GLASS", "FROSTED", "SOLID"):
                        outline = self._mitred(seg, c0, c1, depth)
                    else:
                        outline = self._rect(seg, s0, s1, depth)
                    grid = (cols[c0], cols[c1], self.rows[r0], self.rows[r1])
                    parts.append(Part(f"cell:{seg}:{c0}:{r0}", kind, seg, [outline], z0, z1, s0, s1, cell, span, grid))
        return parts

    # ---- edits ------------------------------------------------------------------------------------------------

    def cell_part(self, key):
        return next((p for p in self.parts if p.key == key and p.key.startswith("cell:")), None)

    def _others(self, parts):
        gone = [p.cell for p in parts if p.cell is not None]
        return [{k: v for k, v in c.items() if k != "span"} for c in self.placed if not any(c is g for g in gone)]

    def with_kind(self, keys, kind, hand="H", side="RIGHT") -> list[dict]:
        """Stored cells after the chosen cells become `kind`."""
        parts = [p for key in keys if (p := self.cell_part(key))]
        new = []
        for p in parts:
            cell = p.cell if p.kind in (*DOORS, "WINDOW") and p.cell else {}  # it opens as it did
            hands = cell.get("hand", hand), cell.get("side", side)
            new.append(self._store(p.seg, p.grid, self._n(p.span), kind, *hands))
        return self._others(parts) + new

    def merged(self, keys) -> list[dict]:
        parts = [p for key in keys if (p := self.cell_part(key))]
        if len(parts) < 2:
            raise LayoutError("Select at least two panels of the same curtain wall.")
        if len({p.seg for p in parts}) > 1:
            raise LayoutError("Panels can't be merged around a corner.")
        c0, c1 = min(p.span[0] for p in parts), max(p.span[1] for p in parts)
        r0, r1 = min(p.span[2] for p in parts), max(p.span[3] for p in parts)
        area = sum((p.span[1] - p.span[0]) * (p.span[3] - p.span[2]) for p in parts)
        if area != (c1 - c0) * (r1 - r0):
            raise LayoutError("The selected panels don't form a rectangle.")
        seg = parts[0].seg
        special = {p.kind for p in parts} - {"GLASS"}
        if len(special) > 1:
            raise LayoutError("The selected panels are of different kinds; make them the same first.")
        source = next((p.cell for p in parts if p.kind in special), None) or {}
        kind = special.pop() if special else "GLASS"
        cols, rows = self.cols[seg], self.rows
        grid = (cols[c0], cols[c1], rows[r0], rows[r1])
        return self._others(parts) + [
            self._store(
                seg, grid, self._n((c0, c1, r0, r1)), kind, source.get("hand", "H"), source.get("side", "RIGHT")
            )
        ]

    def split(self, keys) -> list[dict]:
        """Merged cells back to the grid's own cells, keeping glass/solid; a door or window goes to the bottom left one."""
        parts = [p for key in keys if (p := self.cell_part(key))]
        new = []
        for p in parts:
            c0, c1, r0, r1 = p.span
            for c in range(c0, c1):
                for r in range(r0, r1):
                    if p.kind in ("GLASS", "FROSTED", "BLOCKS", "GRATING", "SOLID", "OPEN") or (c, r) == (c0, r0):
                        grid = (self.cols[p.seg][c], self.cols[p.seg][c + 1], self.rows[r], self.rows[r + 1])
                        cell = p.cell or {}
                        hand, side = cell.get("hand", "H"), cell.get("side", "RIGHT")
                        new.append(self._store(p.seg, grid, [1, 1], p.kind, hand, side))
        return self._others(parts) + new

    @staticmethod
    def _n(span):
        return [span[1] - span[0], span[3] - span[2]]

    @staticmethod
    def _store(seg, grid, n, kind, hand, side):
        return {
            "seg": seg,
            "s": [grid[0], grid[1]],
            "z": [grid[2], grid[3]],
            "n": n,
            "kind": kind,
            "hand": hand,
            "side": side,
        }
