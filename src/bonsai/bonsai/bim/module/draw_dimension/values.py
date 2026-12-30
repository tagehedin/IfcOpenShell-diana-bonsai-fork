# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin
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

"""With one element selected in a drawing, the distances measured to it can be typed: the element moves there."""

from __future__ import annotations

import bpy
import numpy as np
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Matrix, Vector

import bonsai.tool as tool

from . import locks, references, wall_length

typing: tuple | None = None  # (annotation id, number of the part) whose number is open
text = ""
wrong = False


def forget() -> None:
    global typing, text, wrong
    typing, text, wrong = None, "", False


def chosen(context):
    """The one element that is selected."""
    some = context.selected_objects if context.mode == "OBJECT" else ()
    return tool.Ifc.get_entity(some[0]) if len(some) == 1 else None


def parts(context) -> list[tuple]:
    """(annotation id, number of the part, from, to, does the far end move) of the distances that can be typed."""
    if (measured := references.of_drawing()) and (element := chosen(context)) is not None:
        guid = getattr(element, "GlobalId", None)
        out = []
        for annotation_id, points in measured.items():
            mine = [bool(p) and p[0] == guid for p in points]
            if not any(mine) or (now := references.line(annotation_id)) is None or len(now[1]) != len(points):
                continue
            for i in range(len(points) - 1):
                if mine[i] != mine[i + 1]:  # both: that is the size of the element itself
                    out.append((annotation_id, i, now[1][i], now[1][i + 1], mine[i + 1]))
        return out
    return []


def _placed(context, u: float) -> list[tuple]:
    """(annotation id, number of the part, distance, middle of the line, place of the button) of those in view."""
    out = []
    for annotation_id, i, a, b, _far in parts(context):
        ends = [location_3d_to_region_2d(context.region, context.region_data, Vector(p)) for p in (a, b)]
        if None in ends or (ends[1] - ends[0]).length < 1:
            continue
        way, middle = (ends[1] - ends[0]).normalized(), (ends[0] + ends[1]) / 2
        at = middle + Vector((way.y, -way.x)) * 18 * u  # the dimension's own number is on the other side
        if 0 < at.x < context.region.width and 0 < at.y < context.region.height:
            out.append((annotation_id, i, float(np.linalg.norm(b - a)), middle, at))
    return out


def boxes(context, u: float) -> list[tuple[float, float, float, float]]:
    """Where the numbers that can be typed are, with the dimension's own beside them: the card keeps off them."""
    half = 42 * u
    return [(m.x - half, m.y - half, m.x + half, m.y + half) for *_rest, m, _at in _placed(context, u)]


def draw(s, context) -> None:
    """In Simple: a button on each number that can be typed."""
    from bonsai.bim.module.simple import overlay as o

    from . import lock_view

    typed = {}
    u, size, found = s.u, 12 * s.u, _placed(context, s.u)
    if typing and typing not in [p[:2] for p in parts(context)]:
        found = []
    for annotation_id, i, distance, _middle, at in found:
        open_ = typing == (annotation_id, i)
        shown = f"{distance * 1000:.0f}"
        words = (text or shown) if open_ else shown
        wide = max(o._width(words, size), 28 * u) + 14 * u
        typed[annotation_id, i] = wide / 2
        box = (at.x - wide / 2, at.y - 11 * u, at.x + wide / 2, at.y + 11 * u)
        o._card(
            box[0] - 2 * u, box[1] - 2 * u, box[2] + 2 * u, box[3] + 2 * u, o.HOT if wrong and open_ else o.CARD, 6 * u
        )
        s.button(*box, ("distance", annotation_id, i), o.LIGHT if open_ else None)
        colour = (o.DARK if text else o.OFF) if open_ else o.TEXT
        o._write(words, at.x - o._width(words, size) / 2, at.y - 4 * u, size, colour)
    lock_view.draw(s, context, typed)


class TypeDistance(bpy.types.Operator):
    bl_idname = "bim.fork_type_distance"
    bl_label = "Type the Distance"
    bl_options = {"INTERNAL"}

    annotation: bpy.props.IntProperty(options={"SKIP_SAVE"})
    part: bpy.props.IntProperty(options={"SKIP_SAVE"})

    def invoke(self, context, event):
        global typing
        forget()
        typing, self.area = (self.annotation, self.part), context.area
        self.element = chosen(context)
        context.window_manager.modal_handler_add(self)
        self.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def end(self):
        forget()
        self.area.tag_redraw()
        return {"FINISHED"}

    def cancel(self, context):
        forget()

    def modal(self, context, event):
        global text, wrong
        from bonsai.bim.module.simple import card

        if self.element is None or chosen(context) != self.element:
            return self.end()
        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE", "TIMER", "MOUSEMOVE"}:
            return {"PASS_THROUGH"}
        if event.value != "PRESS":
            return {"RUNNING_MODAL"}
        if event.type in {"ESC", "RIGHTMOUSE"}:
            return self.end()
        if event.type in {"RET", "NUMPAD_ENTER", "LEFTMOUSE"}:
            if text:
                distance = card.metres(text)
                if wrong := distance is None:
                    self.area.tag_redraw()
                    return {"RUNNING_MODAL"}
                bpy.ops.bim.fork_move_to_distance(
                    "EXEC_DEFAULT", True, annotation=self.annotation, part=self.part, distance=distance * 1000
                )
            return self.end()
        if event.type == "BACK_SPACE":
            text, wrong = text[:-1], False
        elif new := card.typed(context, event):
            text, wrong = text + new, False
        self.area.tag_redraw()
        return {"RUNNING_MODAL"}


class MoveToDistance(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_move_to_distance"
    bl_label = "Move to a Distance"
    bl_description = "Move the selected element so that the dimension gets this length. Measured to the end of a wall: the wall gets longer or shorter"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    annotation: bpy.props.IntProperty(options={"HIDDEN"})
    part: bpy.props.IntProperty(options={"HIDDEN"})
    distance: bpy.props.FloatProperty(name="Distance", description="mm", min=1.0)

    def _execute(self, context):
        references.follow()  # what was moved by another tool: the line can still be where it was
        found = next((p for p in parts(context) if p[:2] == (self.annotation, self.part)), None)
        if found is None:
            self.report({"WARNING"}, "Select what the dimension measures to first")
            return {"CANCELLED"}
        _id, _part, a, b, far = found
        element, way = chosen(context), b - a
        now = float(np.linalg.norm(way))
        step = way / now * (self.distance / 1000 - now) * (1 if far else -1)
        point = references.of_drawing()[self.annotation][self.part + 1 if far else self.part]
        end = wall_length.end_of(element, point, Vector(way))
        given = {element.GlobalId: np.zeros(3) if end else np.array(step)}
        ends = {}
        if end:
            along = locks.Thing(element).along if locks.of_file() else np.zeros(3)
            ends[element.GlobalId, end] = float(step @ along)
        held = locks.is_locked(self.annotation, self.part)
        key = (self.annotation, self.part, self.part + 1)
        try:  # what the locks make of it, before anything is moved
            following = locks.plan(given, ends, {key: self.distance / 1000} if held else None)
        except locks.Refused as no:
            locks.show(str(no), no.those)
            self.report({"WARNING"}, str(no))
            return {"CANCELLED"}
        if end:
            reason = wall_length.set_end(element, end, Vector(step))
        else:
            reason = move(context, element, Vector(step))
        if reason:
            self.report({"WARNING"}, reason)  # an error would end the typing with a traceback
            return {"CANCELLED"}
        if held:
            locks.set_distance(self.annotation, self.part, self.distance / 1000)
        if count := locks.carry_out(following):
            self.report({"INFO"}, f"Locked dimensions: {count} followed")
        references.follow()
        if (after := references.line(self.annotation)) is not None and len(after[1]) > self.part + 1:
            is_now = float(np.linalg.norm(after[1][self.part + 1] - after[1][self.part])) * 1000
            if abs(is_now - self.distance) > 1:
                self.report({"WARNING"}, f"It could not go all the way: the distance is {is_now:.0f}")
        return {"FINISHED"}


def move(context, element, step: Vector) -> str | None:
    """Moves the element, with what follows from it. Returns why it cannot be moved."""
    from bonsai.bim.module.model import fill_autoregen, fill_rehost

    obj = tool.Ifc.get_object(element)
    if obj is None or element.is_a("IfcAnnotation"):
        return "This cannot be moved from here"
    if fill_rehost.is_block_element(obj):
        return "It is part of a block: edit the block to move it"
    if any(obj.lock_location) or tool.Geometry.is_locked(element):
        return "It is locked"
    fillings = [
        tool.Ifc.get_object(fills.RelatedBuildingElement)
        for rel in getattr(element, "HasOpenings", None) or ()
        for fills in rel.RelatedOpeningElement.HasFillings or ()
    ]
    for one in dict.fromkeys(o for o in (obj, *fillings) if o is not None):
        one.matrix_world = Matrix.Translation(step) @ one.matrix_world
    context.view_layer.update()
    if getattr(element, "FillsVoids", None):
        before = obj.matrix_world.copy()
        fill_autoregen.update_fillings([obj], allow_rehost=False)
        context.view_layer.update()
        if (obj.matrix_world.translation - before.translation).length > 0.001:
            return "It would leave its wall, so it stays where it was"
    elif element.is_a("IfcWall"):
        tool.Model.recalculate_walls([obj])  # with the walls it is joined to
    else:
        tool.Geometry.commit_placement_if_moved(obj)
        for one in fillings:
            if one is not None:
                tool.Geometry.commit_placement_if_moved(one)
    context.view_layer.update()
    return None
