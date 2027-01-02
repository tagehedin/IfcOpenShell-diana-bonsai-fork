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
- Click it again: one step in. A copy of another block in it is selected as a whole, and with the next click
  the element alone, to read its properties or to use Exclude from This Copy. Clicks stay inside the copy until
  something outside it is chosen.
- Tab on a block copy opens Edit Block (tab_into_block, called by Bonsai's Tab operator).
- While a copy is being edited, its elements behave as ordinary elements.
- A room is picked alone with the first click: its number, its function and its apartment are its own in every copy.
- The Blocks panel has a switch to turn the whole-copy click off.

It listens to one thing only: the active object changing (Blender's message bus, the same signal
Bonsai's own panels use), and does nothing unless the new active object is a block element. It
looks at the copy's own children, never at the whole scene, so it costs nothing on large models.
"""

from __future__ import annotations

from typing import Optional

import bpy

import bonsai.tool as tool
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
    """Select a copy's origin and elements, and those of the copies in it, origin active (adds to the selection)."""
    context = context or bpy.context
    queue = [anchor]
    while queue:
        obj = queue.pop()
        queue += [o for o in obj.children if o.library is None and o.get("bim_block_role")]
        if obj.get("bim_block_role") in guard.ANCHOR_ROLES and not obj.visible_get():
            guard.take_home(obj)
        try:
            obj.select_set(True)
        except RuntimeError:
            pass  # hidden, or in a collection excluded from this view layer
    context.view_layer.objects.active = anchor


def select_whole(anchor: bpy.types.Object, context: Optional[bpy.types.Context] = None) -> None:
    """Select a copy as a click on it does, and nothing else."""
    context = context or bpy.context
    for obj in context.selected_objects:
        obj.select_set(False)
    _state["expanded"], _state["inside"] = anchor.as_pointer(), 0
    select_copy(anchor, context)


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
    element = tool.Ifc.get_entity(obj)
    if element is not None and element.is_a("IfcSpace"):
        reset()
        return
    # The copies it lies in, from the outermost one to its own
    from bonsai.bim.module.block import nested

    levels, top = [anchor], nested.top_of(anchor)
    while levels[0] is not top:
        levels.insert(0, nested.outer_of(levels[0]))
    keys = [a.as_pointer() for a in levels]
    if obj is anchor and keys[-1] in (_state["expanded"], _state["inside"]):
        return  # our own change of the active object, or a click on the origin
    if not obj.select_get():
        return  # made active by a script without selecting it
    # How deep the clicks have gone: a click on what is selected as a whole goes one step in
    at = 0
    if _state["inside"] in keys:
        at = keys.index(_state["inside"]) + 1
    if at < len(keys) and _state["expanded"] == keys[at]:
        at += 1
    if at >= len(keys):  # inside its own copy: this element alone
        _state["expanded"], _state["inside"] = 0, keys[-1]
        if obj is anchor:
            select_copy(anchor, context)
        return
    _state["expanded"], _state["inside"] = keys[at], keys[at - 1] if at else 0
    select_copy(levels[at], context)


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


@bpy.app.handlers.persistent
def forget_when_deselected(*args) -> None:
    """After Esc, or a click beside everything, the next click takes the whole copy again. Nothing in Blender tells that
    a selection was emptied, so this looks at one object, and only while a copy has been clicked."""
    if not (_state["expanded"] or _state["inside"]):
        return
    view_layer = getattr(bpy.context, "view_layer", None)
    obj = view_layer.objects.active if view_layer else None
    if view_layer is not None and (obj is None or not obj.select_get()):
        reset()


def unsubscribe() -> None:
    bpy.msgbus.clear_by_owner(_owner)


def tab_into_block(operator: bpy.types.Operator, context: bpy.types.Context) -> Optional[set[str]]:
    """Tab on a selected block copy opens Edit Block. Returns the result, or None to let Bonsai's
    Tab do its normal work (nothing protected is selected)."""
    objs = list(context.selected_objects)
    active = context.active_object
    if active is not None and active not in objs and active.select_get():
        objs.append(active)
    from bonsai.bim.module.block import nested

    anchors = {}
    for obj in objs:
        anchor = guard.copy_anchor(obj)
        if anchor is not None and not guard.is_being_edited(anchor):
            anchor = nested.meant(anchor, active)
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
