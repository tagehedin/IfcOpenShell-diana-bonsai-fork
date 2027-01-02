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

"""Blender's Apply menu (Ctrl+A) with IFC objects selected.

Apply Location moves an object's own zero point to the origin and its mesh the other way. On the screen nothing changes,
but the IFC file keeps the shape and is given the new place: at the next opening the object stands at the origin. The
same goes for rotation, scale and the rest of the menu, so the menu tells this instead of offering it."""

import bpy

import bonsai.tool as tool

_original = None


def _ifc_objects(context) -> int:
    if tool.Ifc.get() is None:
        return 0
    return sum(1 for o in context.selected_objects if (e := tool.Ifc.get_entity(o)) is not None and e.is_a("IfcObject"))


def draw(self, context):
    n = _ifc_objects(context)
    if not n:
        _original(self, context)
        return
    layout = self.layout
    layout.label(text="1 IFC object is selected" if n == 1 else f"{n} IFC objects are selected", icon="LOCKED")
    layout.label(text="Apply would move " + ("it" if n == 1 else "them") + " to the origin in the IFC file")
    layout.label(text="Nothing to do here: place and size are already saved")


def register():
    global _original
    menu = bpy.types.VIEW3D_MT_object_apply
    if _original is None:
        _original = menu.draw
        menu.draw = draw


def unregister():
    global _original
    if _original is not None:
        bpy.types.VIEW3D_MT_object_apply.draw = _original
        _original = None
