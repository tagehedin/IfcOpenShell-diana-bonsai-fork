# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin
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
"""Stairs drawn whole in plans (fork, 2027-01-02, after the office's own sheets).

A plan cuts at about 1200 mm, which is halfway up a stair: one flight ended in a break line and the other hung over the
plan as dash-dotted lines. A working drawing shows the whole stair from its floor to the next one: both flights, the
landing, the handrails, and on each flight a line with a ring where it starts and an arrow where it ends.

The stair is pressed together under the cut, its handrails with it. What lies over what stays the same, so everything
else in the drawing works as before: a wall that is cut, a door that swings in over the first step, and the flight
below that the one above hides.

Chosen for the whole project in Lines and Dimensions; a single drawing may say otherwise (EPset_Drawing.WholeStairs)."""

from __future__ import annotations

import ifcopenshell.util.element as ue
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.cad2 import plan_floor

PSET, PROP = "EPset_DrawingLayerStyles", "WholeStairs"  # on the project; the same name in a drawing's EPset_Drawing
STARTS = 0.35  # m from the floor that its foot may stand
BESIDE = 0.5  # m outside the stair that its handrails may reach
RAIL = 1.2  # m above the last step that a handrail may begin
UNDER = 0.03  # m under the cut
ARROW, RING = 2.5, 0.5  # mm on paper
HATCH = 1.25  # mm on paper between the lines on a contrast mark


def shown() -> bool:
    projects = tool.Ifc.get().by_type("IfcProject") if tool.Ifc.get() else ()
    return bool(projects and ue.get_pset(projects[0], PSET, PROP))


def set_shown(wanted: bool) -> None:
    """Call from a tool.Ifc.Operator."""
    from . import fire_lines

    fire_lines.edit_project({PROP: bool(wanted)})


def is_on(drawing) -> bool:
    own = ue.get_pset(drawing, "EPset_Drawing", PROP) if drawing is not None else None
    return shown() if own is None else bool(own)


def _box(obj) -> tuple[np.ndarray, np.ndarray] | None:
    if obj is None or obj.type != "MESH" or not len(obj.data.vertices):
        return None
    m = np.array(obj.matrix_world)
    c = np.array([tuple(p) for p in obj.bound_box]) @ m[:3, :3].T + m[:3, 3]
    return c.min(0), c.max(0)


def _boxes_of(elements) -> list[tuple]:
    """[(element, object, (low, high))] of those that have a shape"""
    out = ((e, tool.Ifc.get_object(e)) for e in elements)
    return [(e, obj, box) for e, obj in out if (box := _box(obj)) is not None]


def stairs() -> list[tuple[object, list]]:
    """[(IfcStair or a flight of its own, [what has its shape])]"""
    file = tool.Ifc.get()
    out = []
    for stair in file.by_type("IfcStair"):
        out.append((stair, [stair, *ue.get_decomposition(stair)]))
    for flight in file.by_type("IfcStairFlight"):
        whole = ue.get_aggregate(flight)
        if whole is None or not whole.is_a("IfcStair"):
            out.append((flight, [flight]))
    return out


def is_contrast(entity) -> bool:
    """A contrast mark on the steps of a stair."""
    if entity is None or not entity.is_a("IfcCovering"):
        return False
    whole = ue.get_aggregate(entity)
    return whole is not None and whole.is_a("IfcStair")


class Pressed:
    """The stairs of a plan's own floor. matrices: {name of an object: (4, 4) in the world}"""

    def __init__(self, camera, drawing):
        self.matrices: dict[str, np.ndarray] = {}
        self.flights: set[int] = set()  # drawn whole
        floor = plan_floor.of(camera)
        if floor is None or not is_on(drawing):
            return
        found = []
        for stair, parts in stairs():
            boxes = _boxes_of(parts)
            if not boxes:
                continue
            low = np.min([b[0] for _e, _o, b in boxes], axis=0)
            high = np.max([b[1] for _e, _o, b in boxes], axis=0)
            if floor.level - STARTS <= low[2] < floor.cut < high[2]:
                found.append((stair, low, high, boxes))
        if not found:
            return
        rails = _boxes_of(tool.Ifc.get().by_type("IfcRailing"))
        for stair, low, high, boxes in found:
            storey = ue.get_container(stair)
            mine = []
            for rail in rails:
                (x0, y0, z0), (x1, y1, z1) = rail[2]
                if x0 < low[0] - BESIDE or y0 < low[1] - BESIDE or x1 > high[0] + BESIDE or y1 > high[1] + BESIDE:
                    continue
                own = ue.get_container(rail[0])
                # the handrail of the next flight up starts where the last one of this stair ends
                if storey is not None and own is not None and own != storey:
                    continue
                if z1 > floor.cut and low[2] - 0.1 < z0 < high[2] + RAIL:
                    mine.append(rail)
            top = max(float(b[1][2]) for _e, _o, b in (*boxes, *mine))
            base = float(low[2])
            k = (floor.cut - UNDER - base) / (top - base)
            press = np.eye(4)
            press[2, 2], press[2, 3] = k, base * (1 - k)
            for e, obj, _b in (*boxes, *mine):
                self.matrices[obj.name] = press
                self.flights.add(e.id())


def arrivals() -> list[float]:
    """The heights of floors and landings that a flight may arrive at."""
    out = []
    for storey in tool.Ifc.get().by_type("IfcBuildingStorey"):
        if (obj := tool.Ifc.get_object(storey)) is not None:
            out.append(float(obj.matrix_world.translation.z))
    for _stair, parts in stairs():
        for e in parts:
            if e.is_a("IfcSlab") and (box := _box(tool.Ifc.get_object(e))) is not None:
                out.append(float(box[1][2]))
    return out


def is_seen(run, image, press: np.ndarray | None) -> bool:
    """Whether most of the flight is seen from above in this drawing, and not hidden under another one."""
    n = max(len(run.levels), 2)
    t = np.linspace(0.0, 1.0, len(run.path))
    at = np.column_stack([np.interp(np.linspace(0.05, 0.9, n), t, run.path[:, i]) for i in (0, 1)])
    z = np.interp(np.linspace(0.05, 0.9, n), np.linspace(0.0, 1.0, len(run.levels)), run.levels) + run.rise
    points = np.column_stack((at, z, np.ones(n)))
    if press is not None:
        points = points @ press.T
    return bool(np.mean(image.visible_points(points[:, :3])) > 0.6)


def hatch(wco: np.ndarray, tris: np.ndarray, gap: float) -> np.ndarray:
    """(n, 2, 3): lines at 45 degrees over what faces up of a contrast mark, in line with each other all over the
    drawing."""
    import shapely

    from bonsai.bim.module.cad2 import stair_runs

    out = []
    for z, flat in stair_runs.treads(wco, tris):
        shape = shapely.union_all(shapely.polygons(flat), grid_size=1e-4)
        x0, y0, x1, y1 = shape.bounds
        step = gap * np.sqrt(2)
        first, last = np.floor((y0 - x1) / step), np.ceil((y1 - x0) / step)
        lines = [((x0, x0 + c), (x1, x1 + c)) for c in np.arange(first, last + 1) * step]
        kept = shapely.intersection(shapely.linestrings(lines), shape)
        for line in shapely.get_parts(kept):
            if line.geom_type == "LineString" and line.length > 1e-3:
                out.append([(x, y, z) for x, y in np.array(line.coords)[[0, -1]]])
    return np.array(out, float).reshape(-1, 2, 3)
