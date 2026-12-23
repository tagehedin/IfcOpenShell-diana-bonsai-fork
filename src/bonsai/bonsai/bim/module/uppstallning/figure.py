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

from dataclasses import dataclass, field

import ifcopenshell.util.element as ue
import numpy as np

from bonsai.bim.module.cad2 import drawing_export, drawing_view
from bonsai.bim.module.type_legend import logic as legend
from bonsai.bim.module.uppstallning import gather, layout

STUB = 0.23  # m of wall on each side
PIXEL = 0.003  # m
INSIDE = 0.06  # m: a frame's outside is at most this far inside the opening
PANE = 0.1  # m: smaller pieces of glass get no mark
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

    item: gather.Item
    width: float
    height: float
    sill: float = 0.0
    top: float = 0.0  # over the floor line, dimensions left out
    plan_up: float = 0.0  # from the wall's outside face
    plan_down: float = 0.0
    front: np.ndarray = field(default_factory=lambda: np.zeros((0, 2, 2)))
    plan: np.ndarray = field(default_factory=lambda: np.zeros((0, 2, 2)))
    wall: np.ndarray = field(default_factory=lambda: np.zeros((0, 2, 2)))
    equal: bool = False  # a double door with equal leaves
    frame: tuple = ()  # (left, right, bottom, top) of the frame's outside where it is smaller than the opening
    panes: list = field(default_factory=list)  # (left, bottom) of each piece of glass
    mark: str = ""  # SG, HG


def _front(member: gather.Member, turned: bool) -> np.ndarray:
    points, faces = member.shape()
    if not len(faces):
        return np.zeros((0, 2, 2))
    if turned:
        points = points * (-1.0, -1.0, 1.0)
        points[:, 0] += member.width / 1000.0 + 2 * member.left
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

    wide, high = half, (top - sill) / 2
    found = edge(0, -half, 1, high), edge(0, half, -1, high), edge(1, sill, 1, wide), edge(1, top, -1, wide)
    gaps = np.abs(np.array(found) - (-half, half, sill, top)) * layout.SCALE
    return found if gaps.max() >= 1.0 else ()


def _panes(member: gather.Member, turned: bool) -> list:
    """[(x0, z0, x1, z1)] in metres of the pieces of glass, seen from the front. Glass behind glass is one."""
    import shapely

    points, faces = member.shape()
    if member.glass is None or not member.glass.any():
        return []
    flat = shapely.polygons((points * (-1.0 if turned else 1.0, 1.0, 1.0))[faces[member.glass]][:, :, (0, 2)])
    whole = shapely.union_all(shapely.buffer(flat[shapely.area(flat) > 1e-6], 1e-4))
    shift = member.width / 1000.0 + 2 * member.left if turned else 0.0
    boxes = [shapely.bounds(p) + (shift, 0, shift, 0) for p in shapely.get_parts(whole)]
    return [b for b in boxes if b[2] - b[0] >= PANE and b[3] - b[1] >= PANE]


def of(item: gather.Item, kind: str, turned: bool = False) -> Figure:
    """turned: seen from the side it opens towards."""
    m = item.shown
    width, height = m.width / 1000.0, m.height / 1000.0
    sill = m.sill / 1000.0
    front = _front(m, turned)
    out = Figure(item, width * MM, height * MM, sill * MM)
    if len(front):
        out.front = (front - (m.left + width / 2, 0.0) + (0.0, sill)) * MM
        out.top = float(out.front[:, :, 1].max())
        out.width = max(out.width, 2 * float(np.abs(out.front[:, :, 0]).max()))
        out.mark = gather.mark_of(m)
        out.panes = [tuple((np.array(b[:2]) - (m.left + width / 2, -sill)) * MM) for b in _panes(m, turned)]
        if kind == "WINDOWS" and m.width and m.height:
            out.frame = _frame(out.front, width * MM / 2, out.sill, out.sill + out.height)
    out.top = max(out.top, out.height + out.sill)
    if (getattr(m.type, "OperationType", "") or "").startswith("DOUBLE_DOOR") and _equal_leaves(m.type):
        out.equal = True

    # plan: the outside downwards on the sheet
    faces = gather.wall_faces(m)
    plan = np.array(legend.symbol_lines(m.file, m.type), float).reshape(-1, 2, 2)
    if turned:
        plan = plan * (-1.0, -1.0) + (width + 2 * m.left, 0.0)
        faces = sorted(-f for f in faces)
    outside = faces[0] if faces else (float(plan[:, :, 1].min()) if len(plan) else 0.0)
    move = np.array((width / 2, outside))
    if len(plan):
        out.plan = (plan - move - (m.left, 0.0)) * MM
    if faces:
        lines = []
        for y in faces:
            lines += [((-STUB, y), (0.0, y)), ((width, y), (width + STUB, y))]
        lines += [((x, faces[0]), (x, faces[-1])) for x in (0.0, width)]
        out.wall = (np.array(lines, float) - move) * MM
        out.width = max(out.width, (width + 2 * STUB) * MM)
    if m.mirrored:
        out.panes = [(-(b[2] - m.left - width / 2) * MM, (b[1] + sill) * MM) for b in _panes(m, turned)]
        if out.frame:
            out.frame = (-out.frame[1], -out.frame[0], *out.frame[2:])
        out.front, out.plan = out.front * (-1.0, 1.0), out.plan * (-1.0, 1.0)
    heights = np.concatenate([a[:, :, 1].reshape(-1) for a in (out.plan, out.wall)])
    if len(heights):
        out.plan_up, out.plan_down = max(0.0, float(heights.max())), max(0.0, -float(heights.min()))
    return out


def _equal_leaves(element_type) -> bool:
    import json

    data = ue.get_pset(element_type, "BBIM_Door", "Data")
    try:
        # Bonsai gives both leaves half the opening times this
        return bool(data) and abs(json.loads(data)["panel_properties"]["panel_width_ratio"] - 1.0) < 0.01
    except (ValueError, KeyError):
        return False
