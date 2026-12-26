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
"""The storeys of a building lifted apart, seen from above in parallel projection (fork, 2026-12-24).

An element goes with its storey in the IFC. A linked model's objects hold whole parts of a building without their
own storeys here, so they go with the storey whose level lies under their middle."""

from __future__ import annotations

import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.painted_view import painter, parts

TILT = 32.0  # degrees above the horizon
GUIDE = (0.62, 0.03, 0.02, 1.0)  # the thin lines from storey to storey
MARGIN = 1.05


def _storeys(ifc_file) -> list:
    """(level in metres, storey), lowest first."""
    unit = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
    found = [
        (ifcopenshell.util.placement.get_storey_elevation(s) * unit, s) for s in ifc_file.by_type("IfcBuildingStorey")
    ]
    return sorted(found, key=lambda f: (f[0], f[1].id()))


def levels_of(objects) -> dict[str, int]:
    """{building part: how many gaps it is lifted}, without gaps in the row where a part is missing."""
    there = parts.present(objects)
    wanted = {key: parts.PARTS[key][3] for key in there if parts.PARTS[key][3] is not None}
    row = sorted(set(wanted.values()))
    return {key: row.index(level) for key, level in wanted.items()}


def usual_gap(objects) -> float:
    """Metres between building parts: the larger the house, the further apart, or they hide each other."""
    boxes = [
        np.array([o.matrix_world @ Vector(c) for c in o.bound_box])[:, :2]
        for key, found in parts.present(objects).items()
        if key not in ("GROUND", "OTHER", "PLANTS")
        for o in found
    ]
    if not boxes:
        return 4.0
    points = np.concatenate(boxes)
    return float(np.hypot(*np.ptp(points, axis=0))) * 0.25


def gather(context, gap: float, around: float, by: str = "STOREYS", objects=None):
    """(what painter.gather gives, all corners to frame), None when there is nothing to take apart.
    gap, around: metres. by: STOREYS or PARTS. objects: instead of the visible ones."""
    if by == "PARTS":
        return _gather_parts(context, gap, around, list(context.visible_objects) if objects is None else objects)
    ifc_file = tool.Ifc.get()
    storeys = _storeys(ifc_file)
    if not storeys:
        return None
    levels = np.array([z for z, _ in storeys]) - _offset(ifc_file)
    number = {s.id(): i for i, (_, s) in enumerate(storeys)}
    reach: dict[int, list] = {}
    ground = []

    def lifted(obj):
        entity = tool.Ifc.get_entity(obj)
        corners = np.array([obj.matrix_world @ Vector(c) for c in obj.bound_box])
        if entity is None:
            if "guids" not in obj:
                return None  # not part of any model
            storey = max(0, int(np.searchsorted(levels, corners[:, 2].mean(), "right")) - 1)
        elif entity.is_a("IfcGeographicElement") or entity.is_a("IfcSite"):
            ground.append(obj.name)
            return 0.0
        else:
            container = ifcopenshell.util.element.get_container(entity, ifc_class="IfcBuildingStorey")
            if container is None or container.id() not in number:
                return None
            storey = number[container.id()]
        reach.setdefault(storey, []).append((corners.min(axis=0), corners.max(axis=0)))
        return (storey + 1) * gap

    seen = painter.gather(context, lifted, None, objects)
    if seen is None or not reach:
        return None
    seen = _without(seen, bool(ground))
    low = np.min([lo for r in reach.values() for lo, _ in r], axis=0)
    high = np.max([hi for r in reach.values() for _, hi in r], axis=0)
    top = max(max(hi[2] for _, hi in r) + (i + 1) * gap for i, r in reach.items())
    inside = _within(seen, low[:2] - around, high[:2] + around)
    if gap > 0:
        inside = _with_guides(inside, low, high, top)
    return inside, _frame(low, high, top, around if ground else 0.0)


def _gather_parts(context, gap: float, around: float, objects):
    levels, reach, ground = levels_of(objects), [], []

    def lifted(obj):
        key = parts.part_of(obj)
        if key not in levels:
            return None
        if key == "GROUND":
            ground.append(obj.name)
        else:
            corners = np.array([obj.matrix_world @ Vector(c) for c in obj.bound_box])
            reach.append((corners.min(axis=0), corners.max(axis=0), levels[key] * gap))
        return levels[key] * gap

    seen = painter.gather(context, lifted, None, objects)
    if seen is None or not reach:
        return None
    low, high = np.min([r[0] for r in reach], axis=0), np.max([r[1] for r in reach], axis=0)
    inside = _within(_without(seen, bool(ground)), low[:2] - around, high[:2] + around)
    return inside, _frame(low, high, max(r[1][2] + r[2] for r in reach), around if ground else 0.0)


def _frame(low, high, top: float, around: float) -> np.ndarray:
    corners = [(x, y, z) for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], top)]
    if around:
        corners += [
            (x, y, low[2]) for x in (low[0] - around, high[0] + around) for y in (low[1] - around, high[1] + around)
        ]
    return np.array(corners)


def _without(seen, ground: bool) -> list:
    """No trees and people."""
    seen = [part[~seen[3]] for part in seen]
    if ground:  # nor the underside of the ground, which would lie there like a second one
        up = np.cross(seen[0][:, 1] - seen[0][:, 0], seen[0][:, 2] - seen[0][:, 0])
        lowest = seen[0][:, :, 2].max(axis=1) < seen[0][:, :, 2].min() + 0.01
        seen = [part[~(lowest & (np.abs(up[:, 2]) > 0.99 * np.linalg.norm(up, axis=1)))] for part in seen]
    return seen


def _offset(ifc_file) -> float:
    """Metres the model was moved down when it was opened (Bonsai's own origin)."""
    props = tool.Georeference.get_georeference_props()
    if not getattr(props, "has_blender_offset", False):
        return 0.0
    return float(props.blender_offset_z or 0) * ifcopenshell.util.unit.calculate_unit_scale(ifc_file)


def _within(seen, low, high):
    """The triangles cut off at a rectangle in plan."""
    tris, *others = seen
    for axis, limit, side in ((0, low[0], 1), (0, high[0], -1), (1, low[1], 1), (1, high[1], -1)):
        d = (tris[:, :, axis] - limit) * side
        within = d >= 0
        count = within.sum(axis=1)
        whole = count == 3
        parts, belongs = [tris[whole]], [np.nonzero(whole)[0]]
        for wanted in (1, 2):
            which = np.nonzero(count == wanted)[0]
            if not len(which):
                continue
            # turned so that the corner that differs from the other two comes first
            odd = np.argmax(within[which] == (wanted == 1), axis=1)
            order = (odd[:, None] + np.arange(3)) % 3
            t = np.take_along_axis(tris[which], order[:, :, None], axis=1)
            e = np.take_along_axis(d[which], order, axis=1)
            ab = t[:, 0] + (t[:, 1] - t[:, 0]) * (e[:, 0] / (e[:, 0] - e[:, 1]))[:, None]
            ac = t[:, 0] + (t[:, 2] - t[:, 0]) * (e[:, 0] / (e[:, 0] - e[:, 2]))[:, None]
            if wanted == 1:
                parts.append(np.stack((t[:, 0], ab, ac), axis=1))
                belongs.append(which)
            else:
                parts += [np.stack((ab, t[:, 1], t[:, 2]), axis=1), np.stack((ab, t[:, 2], ac), axis=1)]
                belongs += [which, which]
        tris, belongs = np.concatenate(parts).astype(np.float32), np.concatenate(belongs)
        others = [o[belongs] for o in others]
    return [tris, *others]


def _with_guides(seen, low, high, top: float):
    """Thin dashed posts at the building's corners, from the lowest storey to the highest."""
    half, dash, posts = 0.02, 0.45, []
    for x in (low[0], high[0]):
        for y in (low[1], high[1]):
            for z in np.arange(low[2], top, 2 * dash):
                for ax, ay in ((half, 0.0), (0.0, half)):
                    a, b = (x - ax, y - ay), (x + ax, y + ay)
                    lower, upper = (*a, z), (*b, z)
                    posts += [(lower, upper, (*b, z + dash)), (lower, (*b, z + dash), (*a, z + dash))]
    posts = np.array(posts, np.float32)
    n = len(posts)
    tris, colours, kinds, ghosts = seen
    return [
        np.concatenate((tris, posts)),
        np.concatenate((colours, np.tile(np.array(GUIDE, np.float32), (n, 1)))),
        np.concatenate((kinds, np.zeros(n, np.float32))),
        np.concatenate((ghosts, np.zeros(n, bool))),
    ]


def camera(corners: np.ndarray, ahead: np.ndarray):
    """(world to eye, projection, width / height) of a parallel view that holds the corners. ahead: looked along now."""
    turn = np.arctan2(ahead[1], ahead[0]) if np.hypot(ahead[0], ahead[1]) > 0.05 else np.radians(45)
    tilt = np.radians(TILT)
    ahead = np.array((np.cos(turn) * np.cos(tilt), np.sin(turn) * np.cos(tilt), -np.sin(tilt)))
    right = np.array((np.sin(turn), -np.cos(turn), 0.0))
    up = np.cross(right, ahead)
    flat = corners @ np.column_stack((right, up, ahead))
    low, high = flat.min(axis=0), flat.max(axis=0)
    mid, half = (low + high) / 2, np.maximum((high - low) / 2 * MARGIN, 0.5)
    eye = right * mid[0] + up * mid[1] + ahead * (low[2] - 200.0)
    to_eye = np.eye(4)
    to_eye[:3, :3] = np.stack((right, up, -ahead))
    to_eye[:3, 3] = -to_eye[:3, :3] @ eye
    near, far = 1.0, high[2] - low[2] + 400.0
    projection = np.diag((1 / half[0], 1 / half[1], -2 / (far - near), 1.0))
    projection[2, 3] = -(far + near) / (far - near)
    return to_eye, projection, half[0] / half[1]
