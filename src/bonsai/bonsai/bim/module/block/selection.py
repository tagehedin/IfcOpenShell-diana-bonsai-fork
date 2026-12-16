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

"""A click on a block selects the whole copy (fork, 2026-12-16), as in Revit and SketchUp.

- Click an element of a block copy: the whole copy is selected (its origin active), so G/R move
  and turn the copy as one and Delete deletes the copy.
- Click an element of that copy again: only that element is selected, to read its properties or
  to use Exclude from This Copy. Clicks stay inside the copy until something outside it is chosen.
- Tab on a block copy opens Edit Block (tab_into_block, called by Bonsai's Tab operator).
- While a copy is being edited, its elements behave as ordinary elements.
- The Blocks panel has a switch to turn the whole-copy click off.

It listens to one thing only: the active object changing (Blender's message bus, the same signal
Bonsai's own panels use), and does nothing unless the new active object is a block element. It
looks at the copy's own children, never at the whole scene, so it costs nothing on large models.
"""

from __future__ import annotations

from typing import Optional

import bpy

from bonsai.bim.module.block import guard

_owner = object()
# The copy whose elements were selected as a whole by the last click, and the copy the user has
# "gone into" with a second click (origins' pointers; 0 = none).
_state = {"expanded": 0, "inside": 0}


def reset() -> None:
    _state["expanded"] = 0
    _state["inside"] = 0


def _enabled() -> bool:
    props = guard.props()
    return props is not None and props.select_whole_copy


def select_copy(anchor: bpy.types.Object, context: Optional[bpy.types.Context] = None) -> None:
    """Select a copy's origin and elements, origin active (adds to the selection)."""
    context = context or bpy.context
    for obj in [anchor] + guard.children_elements(anchor):
        try:
            obj.select_set(True)
        except RuntimeError:
            pass  # hidden, or in a collection excluded from this view layer
    context.view_layer.objects.active = anchor


def on_active_changed(*args) -> None:
    """Message-bus callback: the active object changed."""
    try:
        _on_active_changed()
    except Exception as error:  # never break selection for the user
        print(f"Blocks: whole-copy selection skipped: {error}")


def _on_active_changed() -> None:
    if not _enabled():
        return
    context = bpy.context
    view_layer = getattr(context, "view_layer", None)
    obj = view_layer.objects.active if view_layer else None
    if obj is None:
        return
    anchor = guard.copy_anchor(obj)
    if anchor is None or guard.is_being_edited(anchor):
        reset()
        return
    key = anchor.as_pointer()
    if obj is anchor:
        if _state["expanded"] == key or _state["inside"] == key:
            return  # our own change of the active object, or a click on the origin
        if not obj.select_get():
            return
        _state["expanded"] = key
        _state["inside"] = 0
        select_copy(anchor, context)
        return
    if _state["inside"] == key:
        return  # picking single elements inside this copy
    if _state["expanded"] == key:
        # A second click on the copy that is selected as a whole: pick this element alone.
        _state["expanded"] = 0
        _state["inside"] = key
        return
    if not obj.select_get():
        return  # made active by a script without selecting it
    _state["expanded"] = key
    _state["inside"] = 0
    select_copy(anchor, context)


def subscribe() -> None:
    """(Re)subscribe to active-object changes. Called at register and after every file load."""
    bpy.msgbus.clear_by_owner(_owner)
    reset()
    bpy.msgbus.subscribe_rna(
        key=(bpy.types.LayerObjects, "active"),
        owner=_owner,
        args=(),
        notify=on_active_changed,
        options={"PERSISTENT"},
    )


def unsubscribe() -> None:
    bpy.msgbus.clear_by_owner(_owner)


def tab_into_block(operator: bpy.types.Operator, context: bpy.types.Context) -> Optional[set[str]]:
    """Tab on a selected block copy opens Edit Block. Returns the result, or None to let Bonsai's
    Tab do its normal work (nothing protected is selected)."""
    objs = list(context.selected_objects)
    active = context.active_object
    if active is not None and active not in objs and active.select_get():
        objs.append(active)
    anchors = {}
    for obj in objs:
        if guard.is_protected(obj) or (
            obj.get("bim_block_role") in guard.ANCHOR_ROLES and not guard.is_being_edited(obj)
        ):
            anchor = guard.copy_anchor(obj)
            if anchor is not None:
                anchors[anchor.as_pointer()] = anchor
    if not anchors:
        return None
    if len(anchors) > 1:
        operator.report({"ERROR"}, "Several block copies are selected. Select one copy to edit it.")
        return {"CANCELLED"}
    props = guard.props()
    if props is not None and props.is_editing:
        operator.report({"ERROR"}, "Finish editing the current block first (Blocks panel: Finish Editing Block).")
        return {"CANCELLED"}
    anchor = next(iter(anchors.values()))
    context.view_layer.objects.active = anchor
    reset()
    bpy.ops.bim.enter_block_edit()
    return {"FINISHED"}
