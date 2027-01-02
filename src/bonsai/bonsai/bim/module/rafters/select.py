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
"""One click takes all rafters of a slope, a second click takes one (fork), as with blocks.

It listens to the active object changing, and looks only at that object: it costs nothing in a large model."""

from __future__ import annotations

import bpy

import bonsai.tool as tool
from bonsai.bim.module.rafters import builder

_owner = object()
_state = {"whole": 0, "inside": 0}  # id of the set that was taken as a whole, and of the one that was gone into


def reset() -> None:
    _state["whole"] = _state["inside"] = 0


def take(group, active=None, context=None) -> None:
    """Select all of them, and nothing else. active: the one that was clicked."""
    context = context or bpy.context
    objects = [o for p in builder.parts_of(group) if (o := tool.Ifc.get_object(p)) is not None]
    for obj in context.selected_objects:
        if obj not in objects:
            obj.select_set(False)
    for obj in objects:
        try:
            obj.select_set(True)
        except RuntimeError:
            pass  # in a collection that is left out of this view layer
    _state["whole"], _state["inside"] = group.id(), 0
    shown = [o for o in objects if o.select_get()]
    if active is None and shown:
        active = shown[0]
    if active is not None:
        context.view_layer.objects.active = active


def _changed(*_args) -> None:
    try:
        _on_changed()
    except Exception as error:  # a click must never fail because of this
        print(f"[Rafters] selecting all of them was skipped: {error!r}")


def _on_changed() -> None:
    obj = bpy.context.view_layer.objects.active if bpy.context.view_layer else None
    element = tool.Ifc.get_entity(obj) if obj is not None and tool.Ifc.get() else None
    if element is None or not element.is_a("IfcMember"):
        reset()
        return
    group = builder.group_of(element)
    if group is None:
        reset()
        return
    if not obj.select_get() or bpy.context.mode != "OBJECT":
        return
    if _state["inside"] == group.id():
        return
    chosen = bpy.context.selected_objects
    if _state["whole"] == group.id():  # a second click: this one alone
        if len(chosen) == 1:
            _state["whole"], _state["inside"] = 0, group.id()
        return
    if len(chosen) != 1:  # a box, Shift, or a script: what was chosen is what is wanted
        return
    take(group, obj)


@bpy.app.handlers.persistent
def _forget_when_deselected(*_args) -> None:
    """After Esc, or a click beside everything, the next click takes all of them again."""
    if not (_state["whole"] or _state["inside"]):
        return
    view_layer = getattr(bpy.context, "view_layer", None)
    obj = view_layer.objects.active if view_layer else None
    if view_layer is not None and (obj is None or not obj.select_get()):
        reset()


def subscribe() -> None:
    """Called at register and after every file that is opened."""
    bpy.msgbus.clear_by_owner(_owner)
    reset()
    bpy.msgbus.subscribe_rna(
        key=(bpy.types.LayerObjects, "active"), owner=_owner, args=(), notify=_changed, options={"PERSISTENT"}
    )
    handlers = bpy.app.handlers.depsgraph_update_post
    if _forget_when_deselected not in handlers:
        handlers.append(_forget_when_deselected)


def unsubscribe() -> None:
    bpy.msgbus.clear_by_owner(_owner)
    handlers = bpy.app.handlers.depsgraph_update_post
    if _forget_when_deselected in handlers:
        handlers.remove(_forget_when_deselected)
