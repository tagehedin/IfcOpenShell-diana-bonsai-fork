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

"""Divide a room with a line: where the hall ends and the kitchen begins there is no wall.

The line is an IfcVirtualElement, a thin band on the floor. Rooms take its middle as their edge, so nothing is lost
between them, and it stays when the walls move. A room it goes across is divided at once: the larger part keeps its
number, name and function."""

from __future__ import annotations

import math

import ifcopenshell.api.style
import shapely
from mathutils import Matrix, Vector

import bonsai.tool as tool
from bonsai.bim.module.cabinets import builder as cabinets
from bonsai.bim.module.material import material_styles

from . import operator as rooms
from . import rooms_core as rc

NAME = "Rumsgräns"
WIDE, HIGH = 20.0, 5.0  # mm
BLUE = (0.05, 0.35, 0.95)


def _style():
    ifc_file = tool.Ifc.get()
    if (style := next((s for s in ifc_file.by_type("IfcSurfaceStyle") if s.Name == NAME), None)) is None:
        style = ifcopenshell.api.style.add_style(ifc_file, name=NAME)
        colour = {"Name": None, **dict(zip(("Red", "Green", "Blue"), BLUE))}
        about = {"SurfaceColour": colour, **({} if ifc_file.schema == "IFC2X3" else {"Transparency": 0.0})}
        ifcopenshell.api.style.add_surface_style(
            ifc_file, style=style, ifc_class="IfcSurfaceStyleShading", attributes=about
        )
    material_styles.link_style(style)
    return style


def put(points: list, storey) -> list:
    """One line between every two points, (x, y) in Blender's coordinates."""
    maker = cabinets.Maker({})
    height = tool.Ifc.get_object(storey).matrix_world.translation.z
    made = []
    for a, b in zip(points, points[1:]):
        a, b = Vector(a), Vector(b)
        if (b - a).length < 0.01:
            continue
        matrix = Matrix.Translation((*a, height)) @ Matrix.Rotation(math.atan2(b.y - a.y, b.x - a.x), 4, "Z")
        element, obj = maker._element(NAME, matrix, storey, "IfcVirtualElement")
        half = WIDE / 2
        outline = [(0.0, -half), ((b - a).length * 1000, -half), ((b - a).length * 1000, half), (0.0, half)]
        mm, make = maker.shapes.mm, maker.shapes.builder
        profile = make.profile(make.polyline([(x * mm, y * mm) for x, y in outline], closed=True))
        item = make.extrude(profile, HIGH * mm, position=(0.0, 0.0, 0.0))
        ifcopenshell.api.style.assign_item_style(tool.Ifc.get(), item=item, style=_style())
        tool.Model.replace_object_ifc_representation(maker.body, obj, make.get_representation(maker.body, [item]))
        made.append(element)
    return made


def split(storey, lines: list) -> list:
    """The rooms that the lines go across become two or more. Returns the new ones."""
    ifc_file = tool.Ifc.get()
    tool.Spatial._geom_cache.clear()
    geometry = rooms.StoreyGeometry(storey)
    drawn = shapely.union_all([rc.middle_line(geometry.wall_shapes[e.id()]) for e in lines])
    changed, created = [], []
    for space, (old, base) in list(geometry.footprints.items()):
        if old is None or not rc.follows_walls(space) or old.intersection(drawn).length < 0.05:
            continue
        parts = [rc.clean_outline(p) for p in geometry.regions.rooms() if p.intersection(old).area > 0.5 * p.area]
        if len(parts) < 2:
            continue
        parts.sort(key=lambda p: -p.area)
        error = rooms.reshape_room(geometry, space, rc.RoomMatch(rc.RoomMatch.MOVED, old, parts[0], base))
        if error:
            continue
        geometry.footprints[space] = (parts[0], base)
        changed.append(space)
        for part in parts[1:]:
            new = rooms.PlaceRooms.create_room(None, geometry, part, base)
            geometry.spaces.append(new)
            geometry.footprints[new] = (part, base)
            created.append(new)
    if created:
        code = rc.storey_code(ifc_file, storey, ifc_file.by_type("IfcBuildingStorey"))
        points = geometry.reading_points()
        rooms.rename_space_objects(rc.assign_numbers(ifc_file, storey, geometry.spaces, code, points, only=created))
    for space in changed + created:
        rc.write_room_data(ifc_file, space, geometry.room_data(space, *geometry.footprints[space]))
    rooms.refresh_space_objects(changed + created)
    return created
