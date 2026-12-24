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

# This file was generated with the assistance of an AI coding tool.
"""The parts of a curtain wall or turning stair follow when its position is typed (fork).

Bonsai's G, R and D take the parts of an assembly along. A number typed in a Location or Rotation field moves only the
assembly's own object, and the parts stayed behind. Blender notifies about typed values only, so nothing runs while
moving with the mouse and there is no cost per frame. The parts' places inside the assembly are known from its settings,
so they are put where they belong instead of guessed from how far it moved."""

import traceback

import bpy
import numpy as np
from bpy.app.handlers import persistent

import bonsai.tool as tool
from bonsai.bim.module.curtain_wall import builder, logic
from bonsai.bim.module.turning_stair import builder as stair_builder

_owner = object()


def reseat(obj) -> int:
    """Put the parts of the assembly `obj` back in their places in it. Returns how many moved."""
    element = tool.Ifc.get_entity(obj)
    if element is None:
        return 0
    if element.is_a("IfcCurtainWall") and (data := builder.data_of(element)):
        frames = {p.key: builder._frame(layout, p) for layout in [builder.layout_of(data)] for p in layout.parts}
        parts = builder.parts_of(element)
    elif element.is_a("IfcStair") and stair_builder.data_of(element):
        frames, parts = None, stair_builder.parts_of(element)
    else:
        return 0
    base = obj.matrix_world.copy()
    places = []
    for key, part in parts.items():
        part_obj = tool.Ifc.get_object(part)
        if part_obj is not None and (frames is None or key in frames):
            places.append((part_obj, base @ frames[key] if frames is not None else base))
    if not places:
        return 0
    # The move that brings most parts to their places. A part the user has moved by hand makes the same move, and
    # nothing moves when most are in place already (undoing something else, with the assembly selected).
    moves = [place @ part_obj.matrix_world.inverted_safe() for part_obj, place in places]
    flat = np.array([[v for row in m for v in row] for m in moves])
    votes = [(np.abs(flat - row).max(axis=1) < 1e-3).sum() for row in flat[:: max(1, len(flat) // 25)]]
    best = int(np.argmax(votes)) * max(1, len(flat) // 25)
    move, together = moves[best], np.abs(flat - flat[best]).max(axis=1) < 1e-3
    if np.abs(flat[best] - np.eye(4).ravel()).max() < 1e-5:
        return 0
    moved = 0
    for (part_obj, place), belongs in zip(places, together):
        moved += builder._place(part_obj, place if belongs else move @ part_obj.matrix_world)
    return moved


def _typed(*_args, refresh: bool = True) -> None:
    if tool.Ifc.get() is None:
        return
    context = bpy.context
    objects = set(getattr(context, "selected_objects", None) or ())
    if active := context.view_layer.objects.active:
        objects.add(active)
    objects = [o for o in objects if o.type == "EMPTY" or (e := tool.Ifc.get_entity(o)) and e.is_a("IfcCurtainWall")]
    if not objects:
        return
    if refresh:
        context.view_layer.update()  # matrix_world still holds the old place
    for obj in objects:
        try:
            reseat(obj)
        except logic.LayoutError:
            pass  # settings that can't be read: leave the parts alone
        except Exception:
            traceback.print_exc()


def _after_undo() -> None:
    _typed(refresh=False)  # Blender has done it by now; asking for it straight after an undo has crashed


@persistent
def _undone(*_args) -> None:
    """Undoing a typed position brings back the assembly but not the parts, which moved after Blender's undo step was
    stored. Run a moment later: Bonsai's own undo handler first has to find its objects again."""
    if tool.Ifc.get() is not None and not bpy.app.timers.is_registered(_after_undo):
        bpy.app.timers.register(_after_undo, first_interval=0.1)


@persistent
def _subscribe(*_args) -> None:
    bpy.msgbus.clear_by_owner(_owner)
    for name in ("location", "rotation_euler"):
        bpy.msgbus.subscribe_rna(key=(bpy.types.Object, name), owner=_owner, args=(), notify=_typed)


def register():
    _subscribe()
    bpy.app.handlers.load_post.append(_subscribe)  # Blender drops all subscriptions when a file is opened
    bpy.app.handlers.undo_post.append(_undone)
    bpy.app.handlers.redo_post.append(_undone)


def unregister():
    handlers = bpy.app.handlers
    for handler, where in (
        (_subscribe, handlers.load_post),
        (_undone, handlers.undo_post),
        (_undone, handlers.redo_post),
    ):
        if handler in where:
            where.remove(handler)
    if bpy.app.timers.is_registered(_after_undo):
        bpy.app.timers.unregister(_after_undo)
    bpy.msgbus.clear_by_owner(_owner)
