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
"""Which rooms there are, in the open file and in linked models, and what is stored about their sheets (fork).

A model that is linked three times has its rooms three times: every room is its own (Martin 2026-12-23)."""

from __future__ import annotations

import json
from dataclasses import dataclass

import ifcopenshell.api.pset
import ifcopenshell.util.element as ue
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.rooms import rooms_core
from bonsai.bim.module.rumsuppstallning import logic
from bonsai.bim.module.uppstallning import linked

PSET = "AS_Rumsuppstallning"


@dataclass
class Room:
    key: str  # GlobalId, and @ the linked model's placement
    space: object
    file: object
    source: str  # "" for the open file
    to_view: np.ndarray | None  # None: the open file, whose objects are in the view

    @property
    def number(self) -> str:
        return self.space.Name or ""

    @property
    def name(self) -> str:
        return getattr(self.space, "LongName", None) or ""

    @property
    def label(self) -> str:
        return " ".join(x for x in (self.number, self.name) if x).upper() or f"RUM {self.space.id()}"

    @property
    def storey(self):
        return rooms_core.get_storey(self.space)

    @property
    def area(self) -> str:
        value = ue.get_pset(self.space, "Qto_SpaceBaseQuantities", "NetFloorArea")
        return f"{value:.1f}" if isinstance(value, (int, float)) else ""


def find(with_links: bool = True) -> tuple[list[Room], list[str]]:
    """(rooms, what could not be read)"""
    ifc_file = tool.Ifc.get()
    indoors = lambda file: [s for s in file.by_type("IfcSpace") if not rooms_core.is_outdoor(s)]
    rooms = [Room(s.GlobalId, s, ifc_file, "", None) for s in indoors(ifc_file)]
    problems = []
    for place in linked.placements() if with_links else ():
        try:
            file = linked.open_file(place.path, "IFCSPACE")
        except (OSError, RuntimeError) as e:
            problems.append(f"{place.name} could not be read, its rooms are missing: {e}")
            continue
        if file is not None:
            to_view = linked.to_view(place, file)
            rooms += [Room(f"{s.GlobalId}@{place.key}", s, file, place.name, to_view) for s in indoors(file)]
    return sorted(rooms, key=lambda r: (r.number == "", _natural(r.number), r.source, r.key)), problems


def _natural(text: str) -> tuple:
    from bonsai.bim.module.uppstallning.layout import natural_key

    return natural_key(text)


def _shape(room: Room) -> dict | None:
    if room.to_view is None:
        from bonsai.bim.module.room_finish.operator import _world_mesh

        obj = tool.Ifc.get_object(room.space)
        return _world_mesh(obj) if obj is not None else None
    shape = rooms_core.build_shapes(room.file, [room.space]).get(room.space.id())
    if shape is None:
        return None
    verts = shape["verts"] @ room.to_view[:3, :3].T + room.to_view[:3, 3]
    return {
        "verts": verts,
        "faces": shape["faces"],
        "bottom_z": float(verts[:, 2].min()),
        "top_z": float(verts[:, 2].max()),
    }


def own_storeys() -> list[tuple[float, object]]:
    """[(z in the view, storey)] of the open file, from below."""
    found = [(o.matrix_world.translation.z, s) for s in tool.Ifc.get().by_type("IfcBuildingStorey")
             if (o := tool.Ifc.get_object(s)) is not None]  # fmt: skip
    return sorted(found, key=lambda f: f[0])


def _storeys_z(room: Room) -> list[float]:
    if room.to_view is None:
        return [z for z, _s in own_storeys()]
    zs = (rooms_core.storey_z(room.file, s) for s in room.file.by_type("IfcBuildingStorey"))
    return sorted(float((room.to_view @ (0.0, 0.0, z, 1.0))[2]) for z in zs)


def measure(room: Room) -> dict | None:
    """What the views need, in the 3D view's metres. None when the room has no shape."""
    from bonsai.bim.module.dim_chain.logic import footprint_all

    shape = _shape(room)
    poly = footprint_all(shape) if shape is not None else None
    if poly is None or poly.is_empty:
        return None
    if poly.geom_type == "MultiPolygon":
        poly = max(poly.geoms, key=lambda p: p.area)
    floor = shape["bottom_z"]
    turn = logic.turn_of(logic.corners(poly))
    # the storey the room stands on: its own, else the one in the open file that is closest under its floor
    own = own_storeys()
    storey = room.storey if room.to_view is None else None
    if storey is None and own:
        storey = next((s for z, s in reversed(own) if z <= floor + 0.5), own[0][1])
    base = room.storey
    if base is None:
        here = floor
    elif room.to_view is None:
        here = next((z for z, s in own if s == base), floor)
    else:
        here = float((room.to_view @ (0.0, 0.0, rooms_core.storey_z(room.file, base), 1.0))[2])
    above = next((z for z in _storeys_z(room) if z > here + 0.5), None)
    bottom, top = logic.heights(floor, shape["top_z"], above)
    return {
        "key": room.key,
        "label": room.label,
        "storey": storey.id() if storey is not None else None,
        "storey_z": next((z for z, s in own if s == storey), floor),
        "poly": poly,
        "frame": logic.Frame(poly, turn),
        "bottom": bottom,
        "top": top,
        "floor": floor,
        "ceiling": shape["top_z"],
    }


# ---------------------------------------------------------------- stored on the project, for everyone


def stored(name: str) -> dict:
    """ "Val": the choices, "Rum": {key: {"grupp", "eget"}}, "Ark": {group: [sheet ids]}"""
    raw = ue.get_pset(tool.Ifc.get().by_type("IfcProject")[0], PSET, name)
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def store(name: str, data: dict) -> None:
    if data == stored(name):
        return
    ifc_file = tool.Ifc.get()
    project = ifc_file.by_type("IfcProject")[0]
    pset = ue.get_pset(project, PSET)
    pset = ifc_file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(ifc_file, product=project, name=PSET)
    text = ifc_file.createIfcText(json.dumps(data, ensure_ascii=False))
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={name: text})
