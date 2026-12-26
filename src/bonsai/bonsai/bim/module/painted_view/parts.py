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
"""What a building is made of, in the order it is put up: for pictures that show it step by step, and for an exploded
view by building part (fork, 2026-12-26)."""

import bonsai.tool as tool

# key: (name, IFC classes, step it comes in, level it is lifted to in an exploded view; None: left out there)
PARTS = {
    "GROUND": ("Ground", ("IfcGeographicElement", "IfcSite"), 1, 0),
    "OTHER": ("Surroundings and Other Objects", (), 1, None),
    "FLOORS": ("Floors and Stairs", ("IfcSlab", "IfcFooting", "IfcStair", "IfcRamp", "IfcRailing"), 1, 0),
    "WALLS": ("Walls, Windows and Doors", ("IfcWall", "IfcCurtainWall", "IfcWindow", "IfcDoor"), 1, 1),
    "FURNITURE": ("Furniture", ("IfcFurni", "IfcSystemFurniture", "IfcSanitary", "IfcElectricAppliance"), 2, 0),
    "FRAME": ("Columns and Beams", ("IfcColumn", "IfcBeam", "IfcMember", "IfcPlate"), 3, 2),
    "ROOF": ("Roofs and Ceilings", ("IfcRoof", "IfcCovering"), 4, 3),
    "PLANTS": ("Plants and People", (), 4, None),
    "LINKED": ("Linked Models", (), 1, None),
}  # fmt: skip


def part_of(obj) -> str:
    """The key in PARTS, "" for what belongs to no model."""
    entity = tool.Ifc.get_entity(obj)
    if entity is None:
        return "LINKED" if "guids" in obj else ""
    kind = entity.is_a()
    if kind in ("IfcGeographicElement", "IfcBuildingElementProxy", "IfcFurniture") and _grows_or_walks(entity):
        return "PLANTS"
    if kind == "IfcSlab" and entity.PredefinedType == "ROOF":
        return "ROOF"
    return next((key for key, part in PARTS.items() if part[1] and kind.startswith(part[1])), "OTHER")


def _grows_or_walks(entity) -> bool:
    from bonsai.bim.module.cad2 import surface_colours

    return surface_colours._kind_of_piece(entity) in (2.0, 6.0)


def present(objects) -> dict[str, list]:
    """{key: its objects}, in the order of PARTS."""
    found: dict[str, list] = {}
    for obj in objects:
        if key := part_of(obj):
            found.setdefault(key, []).append(obj)
    return {key: found[key] for key in PARTS if key in found}
