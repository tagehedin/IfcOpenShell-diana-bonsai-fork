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

"""Blender's Apply (Ctrl+A) with things of the IFC project selected.

Apply Location moves an object's own zero point to the origin and its mesh the other way. On the screen nothing changes,
but the IFC file keeps the shape and is given the new place: at the next opening the object stands at the origin. A
storey, a building, a block's origin or a linked model has no mesh: it is at the origin at once, and a storey has lost
its height. The same goes for rotation, scale and the rest of the menu, so the menu tells this instead of offering it.

The menu is not the only way: F3, Repeat Last, a pie menu or a shortcut of one's own start the same commands. Blender
has no way to forbid them, so one that was started with things of the project selected is undone at once."""

import bpy
from bpy.app.handlers import persistent

import bonsai.tool as tool

HARMFUL = ("OBJECT_OT_transform_apply", "OBJECT_OT_transforms_to_deltas", "OBJECT_OT_anim_transforms_to_deltas")

_original = None
_seen = 0  # the command that was taken back last, by its address: undo may leave it in Blender's list


def _is_of_project(obj: bpy.types.Object) -> bool:
    """Elements, storeys, types, origins of blocks and linked models."""
    if tool.Ifc.get_entity(obj) is not None or obj.get("bim_block_role"):
        return True
    return obj.instance_collection is not None and obj.instance_collection.library is not None


def _of_project(objs) -> int:
    return sum(1 for o in objs if _is_of_project(o)) if tool.Ifc.get() is not None else 0


def draw(self, context):
    n = _of_project(context.selected_objects)
    if not n:
        _original(self, context)
        return
    layout = self.layout
    layout.label(text="1 IFC object is selected" if n == 1 else f"{n} IFC objects are selected", icon="LOCKED")
    layout.label(text="Apply would move " + ("it" if n == 1 else "them") + " to the origin in the IFC file")
    layout.label(text="Nothing to do here: place and size are already saved")


@persistent
def watch(scene, depsgraph=None) -> None:
    """Runs at every update of anything, so it only asks for a look afterwards: Blender lists a command after the update
    that the command causes."""
    if not bpy.app.background and not bpy.app.timers.is_registered(_look):
        bpy.app.timers.register(_look, first_interval=0.0)


def _last_command() -> bpy.types.Operator | None:
    operators = bpy.context.window_manager.operators
    return operators[-1] if len(operators) else None


def _look() -> None:
    take_back()


def take_back() -> bool:
    """Undo the last command if it was an Apply on things of the project. Also asked by what would otherwise answer to the
    move first, see model/fill_autoregen.py."""
    global _seen
    last = _last_command()
    if last is None or last.bl_idname not in HARMFUL:
        _seen = 0
        return False
    window = bpy.context.window or next(iter(bpy.context.window_manager.windows), None)
    if last.as_pointer() == _seen or window is None or bpy.app.background:
        return False
    _seen = last.as_pointer()
    with bpy.context.temp_override(window=window):
        if not _of_project(bpy.context.view_layer.objects.selected) or not bpy.ops.ed.undo.poll():
            return False
        bpy.ops.ed.undo()
        bpy.ops.ed.undo_push(message="Apply Taken Back")  # else Redo does the harm after all
        last = _last_command()
        _seen = last.as_pointer() if last is not None else 0
        bpy.context.window_manager.popup_menu(_tell, title="Apply was taken back", icon="LOCKED")
    return True


def _tell(self, _context) -> None:
    self.layout.label(text="It would have moved storeys and elements to the origin in the IFC file")
    self.layout.label(text="Nothing is changed. To apply it to other objects, select those alone")


def register():
    global _original
    menu = bpy.types.VIEW3D_MT_object_apply
    if _original is None:
        _original = menu.draw
        menu.draw = draw
    if watch not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(watch)


def unregister():
    global _original
    if _original is not None:
        bpy.types.VIEW3D_MT_object_apply.draw = _original
        _original = None
    if watch in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(watch)
    if bpy.app.timers.is_registered(_look):
        bpy.app.timers.unregister(_look)
