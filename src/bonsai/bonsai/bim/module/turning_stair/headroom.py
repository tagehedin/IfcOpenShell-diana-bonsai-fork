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
"""Head height above a stair, measured in the model (fork, 2026-12-22).

Straight up from points on every tread to the nearest building part. Hidden storeys count too: the floor above is often
hidden while the stair is drawn, and then a check of only what is visible would wrongly say that all is well. Links are
measured as they are shown."""

from __future__ import annotations

from mathutils import Vector
from mathutils.bvhtree import BVHTree

import bonsai.tool as tool
from bonsai.bim.module.turning_stair import builder, logic

REACH = 10.0  # metres
# what one can hit one's head on; furniture, doors, rooms and annotations are left out
CLASSES = (
    "IfcSlab",
    "IfcRoof",
    "IfcWall",
    "IfcBeam",
    "IfcMember",
    "IfcPlate",
    "IfcCovering",
    "IfcStairFlight",
    "IfcRampFlight",
    "IfcFlowSegment",
    "IfcBuildingElementProxy",
)
_results: dict[str, tuple] = {}  # stair GlobalId -> (place, height mm or None, tread number, low treads)


def _obstacles(stair, low: Vector, high: Vector) -> list:
    own = {e.id() for k, e in builder.parts_of(stair).items() if k not in ("flight", "landing", "flight2")}
    trees = []
    ifc_file = tool.Ifc.get()
    for ifc_class in CLASSES:
        try:
            elements = ifc_file.by_type(ifc_class)
        except RuntimeError:  # not in this schema
            continue
        for element in elements:
            obj = tool.Ifc.get_object(element)
            if element.id() in own or obj is None or obj.type != "MESH" or not obj.data.polygons:
                continue
            matrix = obj.matrix_world
            box = [matrix @ Vector(c) for c in obj.bound_box]
            if any(min(c[i] for c in box) > high[i] or max(c[i] for c in box) < low[i] for i in range(3)):
                continue
            points = [matrix @ v.co for v in obj.data.vertices]
            trees.append(BVHTree.FromPolygons(points, [tuple(p.vertices) for p in obj.data.polygons]))
    return trees


def measure(context, stair) -> tuple | None:
    """(lowest head height in mm or None when nothing is above, its tread, treads with too little). Remembered."""
    data, obj = builder.data_of(stair), tool.Ifc.get_object(stair)
    if data is None or obj is None:
        return None
    context.view_layer.update()
    matrix = obj.matrix_world.copy()
    points = [(i, matrix @ Vector((x / 1000, y / 1000, z / 1000))) for i, x, y, z in logic.stair(data).samples()]
    low = Vector([min(p[k] for _, p in points) for k in range(3)])
    high = Vector([max(p[k] for _, p in points) for k in range(3)])
    trees = _obstacles(stair, low, high + Vector((0, 0, REACH)))
    depsgraph = context.evaluated_depsgraph_get()
    up, best, short = Vector((0, 0, 1)), None, set()
    for tread, point in points:
        start = point + up * 0.002
        hits = [hit[3] for tree in trees if (hit := tree.ray_cast(start, up, REACH))[0] is not None]
        nearest = min(hits, default=REACH)
        at = 0.0
        for _ in range(50):  # linked models: past rooms and lamps of this model, up to the first linked object
            found, place, _, _, hit_obj, _ = context.scene.ray_cast(depsgraph, start + up * at, up, distance=REACH - at)
            if not found or (at := (place - start).length + 0.001) >= nearest:
                break
            if hit_obj is not None and tool.Ifc.get_entity(hit_obj.original) is None and hit_obj.library:
                hits.append(at - 0.001)
                break
        if not hits:
            continue
        height = (min(hits) + 0.002) * 1000
        if height < logic.HEAD_HEIGHT - 1:
            short.add(tread)
        if best is None or height < best[0]:
            best = (height, tread)
    result = (*(best or (None, 0)), sorted(short))
    _results[stair.GlobalId] = (matrix, repr(sorted(data.items())), result)
    return result


def known(stair) -> tuple | None:
    """The last result, if the stair is still the same and in the same place."""
    data, obj = builder.data_of(stair), tool.Ifc.get_object(stair)
    entry = _results.get(stair.GlobalId)
    if entry is None or data is None or obj is None:
        return None
    matrix, settings, result = entry
    same = repr(sorted(data.items())) == settings
    return (
        result
        if same and all(abs(a - b) < 1e-5 for r, q in zip(matrix, obj.matrix_world) for a, b in zip(r, q))
        else None
    )


def text(result) -> tuple[str, bool]:
    """(message, is a warning)."""
    height, tread, short = result
    if height is None:
        return "Head height: nothing above the stair", False
    if short:
        where = f"step {short[0]}" if len(short) == 1 else f"steps {short[0]}-{short[-1]}"
        return f"Head height {height / 1000:.2f} m, min 2.00: {where}", True
    return f"Head height {height / 1000:.2f} m (step {tread})", False
