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
"""One door or window as lines: seen from its front, and from above with a stub of its wall on each side.

Drawn straight from the type's shape. Nothing is placed in the model."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace

import ifcopenshell.util.element as ue
import numpy as np
import shapely

from bonsai.bim.module.cad2 import drawing_export, drawing_view
from bonsai.bim.module.model import window_leaves
from bonsai.bim.module.type_legend import logic as legend
from bonsai.bim.module.uppstallning import gather, layout, looks

STUB = 0.2  # m of wall on each side
PIXEL = 0.003  # m
INSIDE = 0.06  # m: a frame's outside is at most this far inside the opening
PANE = 0.1  # m: smaller pieces of glass get no mark
SMALL = 0.3  # m: what is smaller than this on a door is a handle, a lock or a hinge
GLASS, METAL, KICK = "#ecf0ef", "#7f7f7f", "#cdd2d8"
KICK_FROM = 0.01  # m over the floor
ROSE, CYLINDER_UP, TURN_DOWN = 0.02, 0.105, 0.075  # m: radius of the lock's plate, and its place from the handle
WHITE = 0.85  # a colour this light is white paper
MM = 1000.0 / layout.SCALE  # metres -> mm on paper


class _Depth(drawing_export.DepthImage):
    """The same visibility test as for drawings, with the image made by the processor: works without a window."""

    def __init__(self, triangles: np.ndarray):
        lo, hi = triangles.reshape(-1, 3).min(0), triangles.reshape(-1, 3).max(0)
        self.axis_x, self.axis_y = np.array((1.0, 0.0, 0.0)), np.array((0.0, 0.0, 1.0))
        self.normal = np.array((0.0, 1.0, 0.0))
        self.origin = (lo + hi) / 2
        self.point = np.array((0.0, lo[1], 0.0))
        self.half_x, self.half_y = (hi[0] - lo[0]) / 2 + 0.01, (hi[2] - lo[2]) / 2 + 0.01
        self.pixel = max(PIXEL, max(self.half_x, self.half_y) / 1500)
        self.width = int(np.ceil(2 * self.half_x / self.pixel))
        self.height = int(np.ceil(2 * self.half_y / self.pixel))
        self.image = self._render(triangles)

    def _render(self, triangles: np.ndarray) -> np.ndarray:
        image = np.full((self.height, self.width), 1e6, np.float32)
        u = (triangles[:, :, 0] - self.origin[0]) / self.pixel + self.width / 2 - 0.5
        v = (triangles[:, :, 2] - self.origin[2]) / self.pixel + self.height / 2 - 0.5
        d = triangles[:, :, 1] - self.point[1]
        area = (u[:, 1] - u[:, 0]) * (v[:, 2] - v[:, 0]) - (u[:, 2] - u[:, 0]) * (v[:, 1] - v[:, 0])
        for i in np.nonzero(np.abs(area) > 1e-9)[0]:
            x0, x1 = int(max(0, np.ceil(u[i].min()))), int(min(self.width - 1, np.floor(u[i].max())))
            y0, y1 = int(max(0, np.ceil(v[i].min()))), int(min(self.height - 1, np.floor(v[i].max())))
            if x1 < x0 or y1 < y0:
                continue
            x, y = np.arange(x0, x1 + 1)[None, :], np.arange(y0, y1 + 1)[:, None]
            a, b, c = ((u[i, k], v[i, k]) for k in range(3))
            w1 = ((x - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (y - a[1])) / area[i]
            w2 = ((b[0] - a[0]) * (y - a[1]) - (x - a[0]) * (b[1] - a[1])) / area[i]
            inside = (w1 >= -1e-6) & (w2 >= -1e-6) & (w1 + w2 <= 1 + 1e-6)
            depth = np.where(inside, d[i, 0] + w1 * (d[i, 1] - d[i, 0]) + w2 * (d[i, 2] - d[i, 0]), 1e6)
            part = image[y0 : y1 + 1, x0 : x1 + 1]
            np.minimum(part, depth, out=part)
        padded = np.pad(image, 1, mode="edge")  # lenient against edges, as in drawings
        return np.max([padded[j : j + self.height, i : i + self.width] for j in (0, 1, 2) for i in (0, 1, 2)], axis=0)


@dataclass
class Figure:
    """Millimetres on paper; x from the opening's middle, up is positive."""

    item: gather.Item  # the first of them
    width: float
    height: float
    sill: float = 0.0
    top: float = 0.0  # over the floor line, dimensions left out
    plan_up: float = 0.0  # from the wall's outside face, or from the frame where no wall is shown
    plan_down: float = 0.0
    front: np.ndarray = field(default_factory=lambda: np.zeros((0, 2, 2)))
    plan: np.ndarray = field(default_factory=lambda: np.zeros((0, 2, 2)))
    wall: np.ndarray = field(default_factory=lambda: np.zeros((0, 2, 2)))
    hole: np.ndarray = field(default_factory=lambda: np.zeros((0, 2, 2)))  # the opening's sides in the wall, in plan
    equal: bool = False  # a double door with equal leaves
    frame: tuple = ()  # (left, right, bottom, top) of the frame's outside where it is smaller than the opening
    panes: list = field(default_factory=list)  # (left, bottom, right, top) of each piece of glass
    mark: str = ""  # SG, HG
    look: looks.Look = looks.LOOKS["DOORS"]
    fills: list = field(default_factory=list)  # [(colour, [rings])], what is farthest away first
    ways: np.ndarray = field(default_factory=lambda: np.zeros((0, 2, 2)))  # how it opens
    items: list = field(default_factory=list)  # every type this figure stands for
    headings: list = field(default_factory=list)  # the marks over it
    family: str = ""
    kicks: list = field(default_factory=list)  # (left, bottom, right, top) of the kick plate on each leaf
    locks: list = field(default_factory=list)  # (x, y, radius)
    code: str = ""  # the BIP code
    clear: float = 0.0  # the opening's height, without the plate over the frame
    cover: float = 0.0  # that plate

    @property
    def opening(self) -> float:
        return self.item.shown.width / layout.SCALE


def _turned(points: np.ndarray, member: gather.Member) -> np.ndarray:
    """Seen from the other side."""
    points = points * (-1.0, -1.0, 1.0)
    points[:, 0] += member.width / 1000.0 + 2 * member.left
    return points


def _front(points: np.ndarray, faces: np.ndarray) -> np.ndarray:
    if not len(faces):
        return np.zeros((0, 2, 2))
    edges, _elem = drawing_view.feature_edges(points, faces, np.zeros(len(faces), np.int64), np.array((0.0, 1.0, 0.0)))
    seen = _Depth(points[faces]).visible_parts(edges)
    flat = seen[:, :, (0, 2)]
    return flat[np.hypot(*(flat[:, 1] - flat[:, 0]).T) > 1e-4]


def _frame(front: np.ndarray, half: float, sill: float, top: float) -> tuple:
    """The outermost long lines a little inside the opening. A frame as wide as the opening has none."""

    def edge(axis: int, at: float, inwards: float, long: float) -> float:
        across = np.abs(front[:, 0, axis] - front[:, 1, axis]) < 0.01
        lines = front[across & (np.abs(front[:, 0, 1 - axis] - front[:, 1, 1 - axis]) > long)][:, 0, axis]
        inside = (lines - at) * inwards
        inside = inside[(inside > -0.02) & (inside <= INSIDE * 1000 / layout.SCALE)]
        return at + inwards * float(inside.min()) if len(inside) else at

    wide, high = 0.9 * half, 0.45 * (top - sill)  # a post may cut a line in two halves
    found = edge(0, -half, 1, high), edge(0, half, -1, high), edge(1, sill, 1, wide), edge(1, top, -1, wide)
    gaps = np.abs(np.array(found) - (-half, half, sill, top)) * layout.SCALE
    return found if gaps.max() >= 1.0 else ()


def _panes(member: gather.Member, points: np.ndarray, faces: np.ndarray) -> list:
    """[(x0, z0, x1, z1)] in metres of the pieces of glass, seen from the front. Glass behind glass is one."""
    if member.glass is None or not member.glass.any():
        return []
    flat = shapely.polygons(points[faces[member.glass]][:, :, (0, 2)])
    whole = shapely.union_all(shapely.buffer(flat[shapely.area(flat) > 1e-6], 1e-4))
    boxes = [shapely.bounds(p) for p in shapely.get_parts(whole)]
    return [b for b in boxes if b[2] - b[0] >= PANE and b[3] - b[1] >= PANE]


def _boxes(member: gather.Member, points: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """(x0, z0, x1, z1) of every board and bar that isn't glass."""
    if member.pieces is None:
        return np.zeros((0, 4))
    found = []
    for piece in np.unique(member.pieces[~member.glass]):
        corners = points[faces[member.pieces == piece]].reshape(-1, 3)
        found.append((*corners.min(0)[[0, 2]], *corners.max(0)[[0, 2]]))
    return np.array(found).reshape(-1, 4)


def _around(box, boxes: np.ndarray) -> tuple:
    """The smallest of the boxes round this one: a pane's sash, else the pane."""
    x0, z0, x1, z1 = box
    near = 0.002
    round_it = boxes[(boxes[:, 0] < x0 + near) & (boxes[:, 1] < z0 + near) & (boxes[:, 2] > x1 - near) & (boxes[:, 3] > z1 - near)]  # fmt: skip
    return tuple(min(round_it, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))) if len(round_it) else tuple(box)


def _in_order(panes: list, positions: tuple) -> list | None:
    """The panes in the order of the window's lights. None when they aren't the same number."""
    if len(panes) != len(positions):
        return None
    left = sorted(panes, key=lambda b: (b[0] + b[2], -(b[1] + b[3])))
    if len(panes) == 1:
        return left
    out = {}
    at = {
        "LEFT": lambda b: b[0] + b[2],
        "RIGHT": lambda b: -(b[0] + b[2]),
        "TOP": lambda b: -(b[1] + b[3]),
        "BOTTOM": lambda b: b[1] + b[3],
    }
    alone = {"TRIPLE_BOTTOM": ("LEFT", "RIGHT", "BOTTOM"), "TRIPLE_TOP": ("TOP", "LEFT", "RIGHT"), "TRIPLE_LEFT": ("LEFT", "TOP", "BOTTOM"), "TRIPLE_RIGHT": ("TOP", "RIGHT", "BOTTOM")}  # fmt: skip
    first = {"TRIPLE_BOTTOM": "BOTTOM", "TRIPLE_TOP": "TOP", "TRIPLE_LEFT": "LEFT", "TRIPLE_RIGHT": "RIGHT"}
    order = [first[k] for k, v in alone.items() if v == positions]
    for position in [*order, *(p for p in positions if p not in order and p != "MIDDLE")]:
        out[position] = min(left, key=at[position])
        left.remove(out[position])
    if "MIDDLE" in positions:
        out["MIDDLE"] = left.pop()
    return [out[p] for p in positions]


def _triangle(box, hung: str) -> list:
    """Dashed from the corners at the hinges to the middle of the handle's side."""
    x0, z0, x1, z1 = box
    x, z = (x0 + x1) / 2, (z0 + z1) / 2
    corners, point = {
        "LEFT": (((x0, z0), (x0, z1)), (x1, z)),
        "RIGHT": (((x1, z0), (x1, z1)), (x0, z)),
        "TOP": (((x0, z1), (x1, z1)), (x, z0)),
        "BOTTOM": (((x0, z0), (x1, z0)), (x, z1)),
    }[hung]
    return [(corner, point) for corner in corners]


def _fitted(points: np.ndarray, member: gather.Member, all_round: bool) -> np.ndarray:
    """The frame moved in from the opening's edges by the gap it is fitted with, when the type says how large it is and
    the shape fills the opening. A door's leaf keeps its place: only the outside of its frame moves, and the gap is under
    it too only where it is all_round, as for a hatch and a balcony door."""
    side, over = (v / 1000.0 for v in gather.gap_of(member))
    if not (side or over) or not len(points) or not (member.width and member.height):
        return points
    wide, high = member.width / 1000.0, member.height / 1000.0
    x, z = points[:, 0] - member.left, points[:, 2]
    near = 0.002
    if x.min() > near or x.max() < wide - near or z.max() < high - near:  # it is smaller already
        return points
    x, z = x.copy(), z.copy()
    if gather.is_door(member.type):
        under = over if all_round else 0.0
        over = 0.0 if gather.cover_of(member) else over  # the plate covers the gap
        x = np.where(x < near, side, np.where(x > wide - near, wide - side, x))
        z = np.where(z > high - near, high - over, np.where(z < near, under, z))
    else:  # a window has the gap under it too
        under = over
        x = side + x * (wide - 2 * side) / wide
        z = under + z * (high - over - under) / high
    return np.column_stack([x + member.left, points[:, 1], z])


def _without_strays(m: gather.Member) -> gather.Member:
    """Without the pieces that lie outside the opening, as a door's handle a metre over the sill of a low hatch."""
    points, faces = m.shape()
    if m.pieces is None or not len(faces) or not m.height:
        return m
    keep, high = np.ones(len(faces), bool), m.height / 1000.0
    for piece in np.unique(m.pieces):
        mine = m.pieces == piece
        z = points[faces[mine]][:, :, 2]
        if z.min() > high + 0.02 or z.max() < -0.02:
            keep &= ~mine
    if keep.all():
        return m
    return replace(m, _shape=(points, faces[keep]), glass=m.glass[keep], colours=m.colours[keep], pieces=m.pieces[keep])


def _leaves(boxes: np.ndarray, panes: list, high: float) -> list:
    """(x0, z0, x1, z1) of each leaf of a door, from the left."""
    leaves = sorted({_around(p, boxes[boxes[:, 3] - boxes[:, 1] > 0.5 * high]) for p in panes})
    if not leaves and len(boxes):  # a solid leaf: the largest thing inside the frame
        largest = max(boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
        inner = [b for b in boxes if b[0] > largest[0] + 0.005 and b[2] < largest[2] - 0.005 and b[3] - b[1] > 0.5 * (largest[3] - largest[1])]  # fmt: skip
        leaves = sorted(map(tuple, inner))[:2]
    return leaves


def _handle(boxes: np.ndarray, leaves: list, high: float) -> tuple | None:
    """(x, z) of the axle of the handle: at the end of it that is nearest a leaf's edge."""
    small = [b for b in boxes if max(b[2] - b[0], b[3] - b[1]) < SMALL and 0.3 * high < (b[1] + b[3]) / 2 < 0.7 * high]
    edges = [x for leaf in leaves for x in (leaf[0], leaf[2])]
    if not small or not edges:
        return None
    x0, x1 = min(b[0] for b in small), max(b[2] for b in small)
    left, right = (min(abs(x - e) for e in edges) for x in (x0, x1))
    return (x0 + ROSE if left <= right else x1 - ROSE), sum(b[1] + b[3] for b in small) / 2 / len(small)


def _ways(member: gather.Member, points, faces, panes: list, turned: bool) -> np.ndarray:
    boxes, lines = _boxes(member, points, faces), []
    if gather.is_door(member.type):
        operation = getattr(member.type, "OperationType", None) or ""
        high = member.height / 1000.0
        leaves = _leaves(boxes, panes, high)
        hung = ["LEFT", "RIGHT"] if operation.startswith("DOUBLE_DOOR") else ["RIGHT" if "RIGHT" in operation else "LEFT"]  # fmt: skip
        if turned:
            hung = [window_leaves.OTHER_SIDE[h] for h in reversed(hung)]
        if said := gather.hung_of(member):
            return np.array([line for leaf in leaves for line in _triangle(leaf, said)]).reshape(-1, 2, 2)
        if "SWING" in operation and len(leaves) == len(hung):
            for leaf, side in zip(leaves, hung):
                lines += _triangle(leaf, side)
        return np.array(lines).reshape(-1, 2, 2)
    opening = window_leaves.opening_of(member.type)
    if opening is None or not opening.opens:
        return np.zeros((0, 2, 2))
    data = window_leaves.data_of(member.type) or {}
    kind = data.get("window_type") or getattr(member.type, "PartitioningType", None) or getattr(member.type, "OperationType", "")  # fmt: skip
    lights = _in_order(panes, window_leaves.POSITIONS.get(kind, ("NOTDEFINED",)))
    for pane, light in zip(lights or (), opening.lights):
        box = _around(pane, boxes)
        for hung in {"TILT_LEFT": ("LEFT", "BOTTOM"), "TILT_RIGHT": ("RIGHT", "BOTTOM")}.get(light, (light,)):
            if hung in ("LEFT", "RIGHT", "TOP", "BOTTOM"):
                lines += _triangle(box, hung)
    return np.array(lines).reshape(-1, 2, 2)


def _fills(member: gather.Member, points: np.ndarray, faces: np.ndarray) -> list:
    """[(colour, [rings in metres])] of what faces the viewer, farthest first, so each hides what is behind it.
    What is white or has no colour is white paper, and handles and thresholds are grey metal."""
    if member.colours is None or not len(faces):
        return []
    corners = points[faces]
    normal = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    length = np.linalg.norm(normal, axis=1)
    ahead = (length > 1e-9) & (np.abs(normal[:, 1]) > 0.95 * np.maximum(length, 1e-9))
    metal = np.zeros(len(faces), bool)
    for piece in np.unique(member.pieces):
        mine = member.pieces == piece
        size = np.ptp(corners[mine].reshape(-1, 3), axis=0)
        metal |= mine & (max(size[0], size[2]) < SMALL or (size[2] < 0.04 and size[0] > 0.4))
    coloured = np.nan_to_num(member.colours, nan=1.0)
    groups: dict[tuple, list[int]] = {}
    for i in np.nonzero(ahead)[0]:
        if member.glass[i]:
            colour = GLASS
        elif metal[i]:
            colour = METAL
        else:
            colour = "#{:02x}{:02x}{:02x}".format(*(int(round(255 * min(1.0, max(0.0, c)))) for c in coloured[i]))
            if coloured[i].min() >= WHITE:
                colour = "#ffffff"
        groups.setdefault((round(float(corners[i, :, 1].mean()), 3), colour), []).append(i)
    out = []
    for (_depth, colour), mine in sorted(groups.items(), key=lambda g: -g[0][0]):
        flat = shapely.polygons(corners[mine][:, :, (0, 2)])
        whole = shapely.union_all(shapely.buffer(flat[shapely.area(flat) > 1e-7], 1e-5, join_style="mitre"))
        rings = [np.array(r.coords) for p in shapely.get_parts(whole) if p.geom_type == "Polygon" for r in (p.exterior, *p.interiors)]  # fmt: skip
        if rings:
            out.append((colour, rings))
    return out if any(colour != "#ffffff" for colour, _r in out) else []


def _closed(m: gather.Member) -> np.ndarray:
    """A hatch in plan that doesn't open to a side: its frame and the closed leaf between, in the type's own axes."""
    wide, deep, side = m.width / 1000.0, gather.frame_depth(m) or 0.1, 0.05
    leaf = min(0.06, deep)
    boxes = [(0.0, 0.0, side, deep), (wide - side, 0.0, wide, deep), (side, 0.0, wide - side, leaf)]
    corners = [[(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)] for x0, y0, x1, y1 in boxes]
    return np.array([line for c in corners for line in zip(c, c[1:])], float) + (m.left, 0.0)


def _fittings(out: Figure, m: gather.Member, points: np.ndarray, faces: np.ndarray, panes: list, move) -> None:
    """The kick plate and the lock, which the shape doesn't have."""
    kick, lock = gather.kick_plate_of(m) / 1000.0, gather.lock_of(m)
    if not kick and not lock:
        return
    boxes, high = _boxes(m, points, faces), m.height / 1000.0
    leaves = _leaves(boxes, panes, high)
    over = lambda b: tuple((np.array(b) - (*move, *move)) * MM)
    if kick > KICK_FROM:
        out.kicks = [over((x0, KICK_FROM, x1, kick)) for x0, _z0, x1, _z1 in leaves]
    if lock and (at := _handle(boxes, leaves, high)):
        x, z = at[0] - move[0], at[1] - move[1] + (CYLINDER_UP if lock == "CYLINDER" else -TURN_DOWN)
        out.locks = [(x * MM, z * MM, ROSE * MM)]


def of(item: gather.Item, kind: str) -> Figure:
    """One type, drawn as types with its BIP code are."""
    m = item.shown
    group = layout.group_of(item.littera)
    look = looks.look_of(kind, group)
    width, height = m.width / 1000.0, m.height / 1000.0
    sill = m.sill / 1000.0
    # a door is seen from the side it opens towards, and a balcony door from outside
    ahead = gather.outside_ahead(m) if look.outside and gather.is_door(m.type) else None
    turned = gather.is_door(m.type) and ahead is not False
    m = _without_strays(m)
    points, faces = m.shape()
    points = _fitted(points, m, look.outside or look.table == "HATCHES")
    if turned and len(faces):
        points = _turned(points, m)
    front = _front(points, faces)
    move = np.array((m.left + width / 2, -sill))
    out = Figure(item, width * MM, height * MM, sill * MM, look=look, items=[item])
    out.code = group
    out.family, _stem = looks.family(item.littera)
    out.clear, out.cover = gather.opening_height(m) * MM / 1000.0, gather.cover_of(m) * MM / 1000.0
    if len(front):
        out.front = (front - move) * MM
        out.top = float(out.front[:, :, 1].max())
        out.width = max(out.width, 2 * float(np.abs(out.front[:, :, 0]).max()))
        out.mark = gather.mark_of(m)
        panes = _panes(m, points, faces)
        out.panes = [tuple((np.array(b) - (*move, *move)) * MM) for b in panes]
        if m.width and m.height:
            out.frame = _frame(out.front, width * MM / 2, out.sill, out.sill + out.clear)
        if look.ways:
            out.ways = (_ways(m, points, faces, panes, turned) - move) * MM
        if look.fills:
            out.fills = [(colour, [(ring - move) * MM for ring in rings]) for colour, rings in _fills(m, points, faces)]
        if gather.is_door(m.type) and not look.outside and look.fills:
            _fittings(out, m, points, faces, panes, move)
        if m.mirrored:
            out.kicks = [(-b[2], b[1], -b[0], b[3]) for b in out.kicks]
            out.locks = [(-x, y, r) for x, y, r in out.locks]
            out.panes = [(-b[2], b[1], -b[0], b[3]) for b in out.panes]
            if out.frame:
                out.frame = (-out.frame[1], -out.frame[0], *out.frame[2:])
            over = np.array((-1.0, 1.0))
            out.front, out.ways = out.front * over, out.ways * over
            out.fills = [(colour, [ring * over for ring in rings]) for colour, rings in out.fills]
    out.top = max(out.top, out.height + out.sill)
    if (getattr(m.type, "OperationType", "") or "").startswith("DOUBLE_DOOR") and _equal_leaves(m.type):
        out.equal = True

    # plan: a window's outside and the side a door opens towards downwards on the sheet
    lines = gather.wall_faces(m) if look.wall else []
    plan = np.array(legend.symbol_lines(m.file, m.type), float).reshape(-1, 2, 2)
    if gather.is_door(m.type) and gather.hung_of(m):
        plan = _closed(m)
    if turned:
        plan = plan * (-1.0, -1.0) + (width + 2 * m.left, 0.0)
        lines = sorted(-f for f in lines)
    if lines:
        edge = lines[0]
    else:  # the frame's side that the door doesn't open towards, or the outside of a window
        edge = float(plan[:, :, 1].max() if turned else plan[:, :, 1].min()) if len(plan) else 0.0
    move = np.array((width / 2, edge))
    if len(plan):
        if not lines and gather.is_door(m.type) and (deep := gather.frame_depth(m)):  # the frame over the opening
            low, high = (edge - deep, edge) if turned else (edge, edge + deep)
            head = [((m.left, y), (m.left + width, y)) for y in (low, high)]
            plan = np.concatenate([plan, np.array(head)])
        out.plan = (plan - move - (m.left, 0.0)) * MM
    if lines:
        low, high = lines[0], lines[-1]
        sides = [((-STUB, y), (0.0, y)) for y in (low, high)] + [((width, y), (width + STUB, y)) for y in (low, high)]
        out.wall = (np.array(sides, float) - move) * MM
        hole = [((0.0, low), (0.0, high)), ((width, low), (width, high))]
        if kind == "WINDOWS" and not gather.is_door(m.type):  # its sill and the edge of the wall under it
            hole += [((0.0, y), (width, y)) for y in (low, high)]
        out.hole = (np.array(hole, float) - move) * MM
        out.width = max(out.width, (width + 2 * STUB) * MM)
    if m.mirrored:
        out.plan = out.plan * (-1.0, 1.0)
    heights = np.concatenate([a[:, :, 1].reshape(-1) for a in (out.plan, out.wall)])
    if len(heights):
        out.plan_up, out.plan_down = max(0.0, float(heights.max())), max(0.0, -float(heights.min()))
    return out


# ---------------------------------------------------------------- variants of a type


def _alike(a: np.ndarray, b: np.ndarray) -> bool:
    """Whether two drawings are the same but for the odd short piece: lines are cut where a pixel ends."""

    def ends(lines):
        long = lines[np.hypot(*(lines[:, 1] - lines[:, 0]).T) > 0.6] if len(lines) else lines.reshape(-1, 2, 2)
        turn = (long[:, 0, 0] > long[:, 1, 0] + 1e-3) | (np.abs(long[:, 0, 0] - long[:, 1, 0]) <= 1e-3) & (long[:, 0, 1] > long[:, 1, 1])  # fmt: skip
        long = np.where(turn[:, None, None], long[:, ::-1], long)
        return long.reshape(-1, 4)

    a, b = ends(a), ends(b)
    if not len(a) or not len(b):
        return len(a) == len(b)
    apart = np.abs(a[:, None, :] - b[None, :, :]).max(2)
    return bool((apart.min(1) < 0.2).mean() > 0.95 and (apart.min(0) < 0.2).mean() > 0.95)


def _same(a: Figure, b: Figure) -> bool:
    if a.family != b.family or a.look != b.look or a.mark != b.mark or (a.sill > 0) != (b.sill > 0):
        return False
    if max(abs(a.width - b.width), abs(a.height - b.height), abs(a.sill - b.sill)) > 0.05:
        return False
    if [c for c, _r in a.fills] != [c for c, _r in b.fills]:
        return False
    if [k[3] for k in a.kicks] != [k[3] for k in b.kicks] or len(a.locks) != len(b.locks):
        return False
    return any(_alike(a.front, b.front * over) and _alike(a.ways, b.ways * over) for over in ((1.0, 1.0), (-1.0, 1.0)))


def together(figures: list[Figure], apart=lambda item: None) -> list[Figure]:
    """One figure for the variants of a type that look the same: F1a, F1b and F1c under the heading F1. apart(item): two
    with different answers are not put together."""
    out: list[Figure] = []
    for f in figures:
        for other in out:
            if f.item.littera and apart(f.item) == apart(other.item) and _same(other, f):
                other.items += f.items
                break
        else:
            out.append(f)
    of_family = Counter(f.family for f in out)
    for f in out:
        stem, alone = looks.family(f.item.littera)
        f.headings = [stem] if alone and of_family[f.family] == 1 else [i.littera for i in f.items]
        if alone and of_family[f.family] > 1:
            f.headings = [", ".join(f.headings)]
    return out


def _equal_leaves(element_type) -> bool:
    import json

    data = ue.get_pset(element_type, "BBIM_Door", "Data")
    try:
        # Bonsai gives both leaves half the opening times this
        return bool(data) and abs(json.loads(data)["panel_properties"]["panel_width_ratio"] - 1.0) < 0.01
    except (ValueError, KeyError):
        return False
