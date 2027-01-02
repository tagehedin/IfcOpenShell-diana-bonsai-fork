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
"""The stairs of the open file and of linked models, as stair_sheets/logic.py wants them (fork, 2027-01-02)."""

from __future__ import annotations

import ifcopenshell.util.element as ue
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.cad2 import stair_runs, whole_stairs
from bonsai.bim.module.rooms import rooms_core
from bonsai.bim.module.rumsuppstallning import rooms
from bonsai.bim.module.stair_sheets import logic
from bonsai.bim.module.uppstallning import linked

CLASSES = "IFCSTAIR|IFCSTAIRFLIGHT"


def _shapes(file, elements: list, to_view) -> dict[int, tuple]:
    """{id: (points in the 3D view, triangles, its own axes there)}. From the IFC and not from Blender, where a stair may
    be hidden or shown as a symbol; a stair that has been moved since is taken where it stands in Blender."""
    scale = ifcopenshell.util.unit.calculate_unit_scale(file)
    out = {}
    shapes = rooms_core.build_shapes(file, elements)
    for e in elements:
        shape = shapes.get(e.id())
        if shape is None or e.ObjectPlacement is None:
            continue
        own = ifcopenshell.util.placement.get_local_placement(e.ObjectPlacement).astype(float)
        own[:3, 3] *= scale
        if to_view is None:
            if (obj := tool.Ifc.get_object(e)) is None:
                continue
            world = np.array(obj.matrix_world)
        else:
            world = to_view @ own
        m = world @ np.linalg.inv(own)
        out[e.id()] = shape["verts"] @ m[:3, :3].T + m[:3, 3], np.asarray(shape["faces"]), world
    return out


def _stairs_in(file) -> list[tuple]:
    """[(IfcStair or a flight of its own, flights, landings)]"""
    out = []
    for stair in file.by_type("IfcStair"):
        parts = ue.get_decomposition(stair)
        flights = [p for p in parts if p.is_a("IfcStairFlight")]
        out.append((stair, flights or [stair], [p for p in parts if p.is_a("IfcSlab")]))
    for flight in file.by_type("IfcStairFlight"):
        whole = ue.get_aggregate(flight)
        if whole is None or not whole.is_a("IfcStair"):
            out.append((flight, [flight], []))
    return out


def _read(file, source: str, key: str, to_view, levels: list[float], problems: list[str]) -> list[logic.Stair]:
    found = _stairs_in(file)
    shapes = _shapes(file, [e for _s, flights, slabs in found for e in (*flights, *slabs)], to_view)
    out = []
    for stair, flights, slabs in found:
        mark = stair.GlobalId + key
        landings = []
        for slab in slabs:
            if (shape := shapes.get(slab.id())) is not None:
                treads = stair_runs.treads(*shape[:2])
                if treads:
                    z, flat = max(treads, key=lambda t: stair_runs._middle(t[1])[1])
                    landings.append(logic.Landing(flat.reshape(-1, 2), z, mark))
        there = [*levels, *(one.top for one in landings)]
        runs = []
        for flight in flights:
            if (shape := shapes.get(flight.id())) is None:
                continue
            if (run := stair_runs.read(shape[0], shape[1], there)) is None:
                problems.append(f"{stair.Name or flight.Name or 'A stair'}: a flight without even steps is left out")
                continue
            runs.append(logic.Flight(run, flight, mark, source, shape[2]))
        if not runs:
            continue
        points = np.concatenate([*(logic._corners(f.run) for f in runs), *(one.corners for one in landings)])
        storey = ue.get_container(stair)
        out.append(
            logic.Stair(
                mark,
                stair.Name or "",
                runs,
                landings,
                (*points.min(0), *points.max(0)),
                min(f.run.foot for f in runs),
                max(f.run.top for f in runs),
                (storey.Name if storey is not None else "") or "",
                stair,
            )
        )
    return out


def stairs(with_links: bool = True) -> tuple[list[logic.Stair], list[str]]:
    """(stairs, what could not be read)"""
    problems: list[str] = []
    levels = whole_stairs.arrivals()
    out = _read(tool.Ifc.get(), "", "", None, levels, problems)
    for place in linked.placements() if with_links else ():
        try:
            file = linked.open_file(place.path, CLASSES)
        except (OSError, RuntimeError) as e:
            problems.append(f"{place.name} could not be read, its stairs are missing: {e}")
            continue
        if file is not None:
            out += _read(file, place.name, f"@{place.key}", linked.to_view(place, file), levels, problems)
    return out, problems


def rails(bounds: tuple, low: float, high: float) -> list[np.ndarray]:
    """The points of each railing and handrail in the open file that stands at the stairs."""
    x0, y0, x1, y1 = bounds
    near = []
    for e, _obj, (a, b) in whole_stairs._boxes_of(tool.Ifc.get().by_type("IfcRailing")):
        if b[0] > x0 - 0.5 and b[1] > y0 - 0.5 and a[0] < x1 + 0.5 and a[1] < y1 + 0.5 and b[2] > low and a[2] < high + 1.3:  # fmt: skip
            near.append(e)
    return [s[0] for s in _shapes(tool.Ifc.get(), near, None).values()]


def room_at(flights: list[logic.Flight]) -> tuple[np.ndarray, str] | None:
    """(the corners, the name) of the smallest room that the flights stand in. Rooms of any storey will do: a stairwell
    is the same all the way up."""
    import shapely

    from bonsai.bim.module.dim_chain.logic import footprint_all

    ground = shapely.union_all([shapely.MultiPoint(logic._corners(f.run)).convex_hull for f in flights]).convex_hull
    low, high = min(f.run.foot for f in flights), max(f.run.top for f in flights)
    best = None
    for space in tool.Ifc.get().by_type("IfcSpace"):
        obj = tool.Ifc.get_object(space)
        if obj is None or obj.type != "MESH" or not len(obj.data.vertices):
            continue
        m = np.array(obj.matrix_world)
        box = np.array([tuple(p) for p in obj.bound_box]) @ m[:3, :3].T + m[:3, 3]
        (x0, y0, z0), (x1, y1, z1) = box.min(0), box.max(0)
        if not ground.intersects(shapely.box(x0, y0, x1, y1)) or z1 < low or z0 > high:
            continue
        shape = rooms._shape(rooms.Room(space.GlobalId, space, tool.Ifc.get(), "", None))
        poly = footprint_all(shape) if shape is not None else None
        # the holes in the floor for the flights may be no part of it
        if poly is None or poly.is_empty or poly.distance(ground) > 0.15:
            continue
        if not poly.convex_hull.buffer(0.3).contains(ground.centroid):
            continue
        if poly.geom_type == "MultiPolygon":
            poly = max(poly.geoms, key=lambda p: p.area)
        if best is None or poly.area < best[0].area:
            best = poly, getattr(space, "LongName", None) or space.Name or ""
    if best is None:
        return None
    return np.array(best[0].exterior.coords)[:-1], best[1]
