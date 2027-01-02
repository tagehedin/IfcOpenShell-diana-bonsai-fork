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

"""What is drawn by hand in a room belongs to that room: the place of a possible door, the line between kitchen and hall.
On a storey where the room at that place is another one it would stand in the middle of somebody's bedroom."""

from __future__ import annotations

import bpy
import ifcopenshell.util.element
import numpy as np
import shapely

from bonsai.bim.module.draw_dimension import guides
from bonsai.bim.module.link_alike import flat

ALIKE = 0.9  # of the floor of both together: they are the same room
COVERS = 0.1  # of the room: less than this, and nothing is known of what is there on the other storey
MOST = 0.5  # of a note: it stands there
ALL = 0.98  # of a turning circle: there is room for it


def _rooms(storey) -> list[tuple[str, shapely.Geometry]]:
    out = []
    for element in ifcopenshell.util.element.get_decomposition(storey):
        if element.is_a("IfcSpace") and (obj := flat._object(element)) is not None:
            if (outline := flat._outline(obj)).area > 0.01:
                out.append(((element.LongName or element.Name or "").strip().lower(), outline))
    return out


def _drawn(obj: bpy.types.Object) -> shapely.Geometry:
    """A note seen from above: its lines, or the place of a text."""
    world = np.array(obj.matrix_world, dtype=np.float64)
    pieces = []
    if obj.type == "CURVE":
        for spline in obj.data.splines:
            points = [p.co[:3] for p in (spline.bezier_points if spline.type == "BEZIER" else spline.points)]
            pieces += list(zip(points, points[1:])) + ([(points[-1], points[0])] if spline.use_cyclic_u else [])
    elif obj.type == "MESH":
        pieces = [[obj.data.vertices[v].co[:] for v in e.vertices] for e in obj.data.edges]
    if not pieces:
        return shapely.Point(world[:2, 3])
    flat_pieces = (np.array(pieces, dtype=np.float64) @ world[:3, :3].T + world[:3, 3])[:, :, :2]
    lines = shapely.linestrings(flat_pieces)
    lines = lines[shapely.length(lines) > 1e-5]
    return shapely.union_all(lines) if len(lines) else shapely.Point(world[:2, 3])


def elsewhere(notes: list, here, there) -> set:
    """The notes of one storey that stand in rooms which are other rooms on the other storey."""
    if here is None or there is None or here == there or not notes:
        return set()
    ours, theirs = _rooms(here), _rooms(there)
    if not ours or not theirs:
        return set()
    tree = shapely.STRtree([outline for _n, outline in theirs])

    def is_another(name: str, outline) -> bool:
        shared = [(theirs[i][1].intersection(outline).area, i) for i in tree.query(outline)]
        if not shared:
            return False
        area, i = max(shared)
        if area < COVERS * outline.area:
            return False
        return theirs[i][0] != name or area < ALIKE * theirs[i][1].union(outline).area

    def has_room(note, drawn, name: str) -> bool:
        """A turning circle asks for a free floor in a hall, and not for the same hall."""
        classes = ifcopenshell.util.element.get_pset(note, "EPset_Annotation", "Classes") or ""
        if guides.CIRCLE not in classes.split():
            return False
        return any(
            theirs[i][0] == name and drawn.intersection(theirs[i][1]).length >= ALL * drawn.length
            for i in tree.query(drawn)
        )

    others: dict[int, bool] = {}
    around = shapely.STRtree([outline for _n, outline in ours])
    out = set()
    for note in notes:
        if (obj := flat._object(note)) is None:
            continue
        drawn, inside, strange, stands = _drawn(obj), 0.0, 0.0, ("", 0.0)
        for i in around.query(drawn):
            share = 1.0 if drawn.geom_type == "Point" else drawn.intersection(ours[i][1]).length
            if drawn.geom_type == "Point" and not ours[i][1].intersects(drawn):
                continue
            if i not in others:
                others[i] = is_another(*ours[i])
            stands = max(stands, (ours[i][0], share), key=lambda s: s[1])
            inside += share
            strange += share * others[i]
        if strange > 1e-3 and strange >= MOST * inside and not has_room(note, drawn, stands[0]):
            out.add(note)
    return out
