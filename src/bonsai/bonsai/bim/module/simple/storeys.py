# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2020, 2021 Dion Moult <dion@thinkmoult.com>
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

"""The ladder's work: choose the storey to draw on and what is shown of the building."""

import bpy
import ifcopenshell.util.unit

import bonsai.tool as tool
from bonsai.bim.module.spatial import storey_order

_scale: tuple = (None, 1.0)


def _millimetres(value: float) -> int:
    global _scale
    ifc_file = tool.Ifc.get()
    if _scale[0] != id(ifc_file):
        _scale = (id(ifc_file), ifcopenshell.util.unit.calculate_unit_scale(ifc_file))
    return round(value * _scale[1] * 1000)


def _collection(storey):
    obj = tool.Ifc.get_object(storey)
    return tool.Blender.get_object_bim_props(obj).collection if obj else None


def active_id() -> int:
    return tool.Spatial.get_spatial_props().default_container


def rows() -> list[tuple[int, str, str, bool, bool]]:
    """(id, name, height, active, shown), the highest first."""
    out, active = [], active_id()
    for storey in storey_order.sorted_storeys(tool.Ifc.get(), reverse=True):
        if (col := _collection(storey)) is None:
            continue
        height = f"{_millimetres(storey_order.elevation(storey)):+,}".replace(",", " ")
        name = storey.Name or f"Storey {storey.id()}"
        out.append((storey.id(), name, height, storey.id() == active, col.bim_storey_is_visible))
    return out


def by_guid(guid: str):
    try:
        return tool.Ifc.get().by_guid(guid)
    except RuntimeError:  # removed, or another project
        return None


def hidden() -> list[str]:
    found = [(s, _collection(s)) for s in storey_order.sorted_storeys(tool.Ifc.get())]
    return [s.GlobalId for s, col in found if col is not None and not col.bim_storey_is_visible]


def hide(guids: list[str]) -> None:
    """Hide these storeys and show all others. An empty list shows the whole building."""
    for storey in storey_order.sorted_storeys(tool.Ifc.get()):
        col = _collection(storey)
        shown = storey.GlobalId not in guids
        if col is not None and col.bim_storey_is_visible != shown:
            col.bim_storey_is_visible = shown
    links_too()


def links_too() -> None:
    """The same storeys in the linked models, now. Otherwise they follow when Blender has worked out the whole scene, and
    then it has to be worked out once more: seconds in a large project."""
    from bonsai.bim.module.spatial import operator

    operator.sync_linked_storeys(bpy.context.scene, None)


def go(storey_id: int, show: str) -> bool:
    """See GoToStorey. A function, because Blender works out the whole scene before and after every operator."""
    found = [s for s in storey_order.sorted_storeys(tool.Ifc.get()) if _collection(s) is not None]
    ids, at = [s.id() for s in found], -1
    if show != "ALL":
        if storey_id not in ids:
            return False
        at = ids.index(storey_id)
        if active_id() != storey_id:
            tool.Spatial.set_default_container(found[at])
    if show == "ONLY" and _collection(found[at]).bim_storey_is_visible:
        if not any(_collection(s).bim_storey_is_visible for s in found if s != found[at]):
            show = "ALL"  # the same button again: the others come back
    for i, storey in enumerate(found):
        col = _collection(storey)
        if show == "HERE":  # to draw on; clipping planes are for looking into the building
            shown = i == at or col.bim_storey_is_visible
        else:
            shown = show == "ALL" or i == at
        if col.bim_storey_is_visible != shown:
            col.bim_storey_is_visible = shown
    links_too()
    return True


class GoToStorey(bpy.types.Operator):
    bl_idname = "bim.fork_simple_storey"
    bl_label = "Go to Storey"
    bl_description = "Draw on this storey. Nothing is hidden"
    bl_options = {"REGISTER", "UNDO"}

    storey: bpy.props.IntProperty(options={"HIDDEN"})
    show: bpy.props.EnumProperty(
        name="Show",
        items=(
            ("HERE", "Draw Here", "Everything that is shown stays so"),
            ("ONLY", "Only This", "Hide all other storeys, or show them again"),
            ("ALL", "Whole Building", "Show every storey"),
        ),
    )

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def execute(self, context):
        if not go(self.storey, self.show):
            self.report({"ERROR"}, "This storey is no longer in the project")
            return {"CANCELLED"}
        return {"FINISHED"}
