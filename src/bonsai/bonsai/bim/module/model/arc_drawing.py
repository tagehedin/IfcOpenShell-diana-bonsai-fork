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

"""Curved walls in the Draw Wall tool, and Curve Wall for walls that exist (geometry: curved_wall.py).

While drawing, R switches arcs on. The next click then sets the arc's end and one more click (or a typed radius) how
much it bends: Revit's start-end-radius arc. R again goes back to straight walls. The polyline itself keeps only the
end points; ``arcs`` holds the bend of its segments, for the tool and for the preview.
"""

from __future__ import annotations

import math

import bpy
import numpy as np
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.model import curved_wall
from bonsai.bim.module.model.curved_wall import ArcAxis

ROUND = 0.05  # radius steps for the mouse, metres; snapping to a point and typing are exact
TANGENT_PULL = math.radians(4)  # a bend this close to running straight on from the last wall becomes tangent

arcs: dict[int, ArcAxis] = {}  # segment number -> arc in world coordinates
is_bending = False  # the mouse sets how much an arc bends, not where the next wall ends


def start(op) -> None:
    arcs.clear()
    op.arc_mode = False
    op.arc_bend = None  # number of the segment that waits for its bend
    op.arc_typed = ""
    op.arc_message = ""


def _points() -> list[Vector]:
    line = tool.Model.get_polyline_props().insertion_polyline
    return [Vector((p.x, p.y, p.z)) for p in line[0].polyline_points] if line else []


def _label(lines=()) -> None:
    from bonsai.bim.module.model.decorator import PolylineDecorator

    PolylineDecorator.wall_text = tuple(lines)


def stop(op) -> None:
    global is_bending
    is_bending = False
    arcs.clear()
    op.arc_bend = None
    _label()


def bend(start, end, radius: float, right: bool, long_way: bool) -> ArcAxis | None:
    """The arc from start to end with this radius, bulging to the right or left, short or long way round."""
    half = math.dist(start[:2], end[:2]) / 2
    if half - 1e-4 < radius < half:  # a half circle, but for the rounding of its end points
        radius = half
    arc = ArcAxis.from_radius(start, end, radius if right else -radius)
    if arc is None or not long_way:
        return arc
    middle = (np.array(start[:2]) + np.array(end[:2])) / 2
    mirrored = 2 * middle - arc.center  # the other circle through both points; its long side bulges the same way
    out = arc.from_flat([(arc.length / 2, 0.0)])[0] - middle
    top = mirrored + out / max(float(np.linalg.norm(out)), 1e-12) * arc.radius
    return ArcAxis.from_points(start, top, end)


def _shape(start, end, arc: ArcAxis) -> tuple[bool, bool]:
    """(bulges to the right of start-end, goes the long way round)"""
    return arc.sense > 0, abs(arc.sweep) > math.pi


def _tangent_arc(points, index) -> ArcAxis | None:
    """The arc that goes on in the direction the wall before it ends in."""
    if index == 0:
        return None
    a, b = points[index], points[index + 1]
    before = arcs.get(index - 1)
    along = before.direction(before.length) if before else np.array((a - points[index - 1]).to_2d().normalized())
    chord = np.array((b - a).to_2d())
    cross, dot = along[0] * chord[1] - along[1] * chord[0], float(along @ chord)
    if abs(math.atan2(cross, dot)) < math.radians(0.5) or abs(math.atan2(cross, dot)) > math.radians(175):
        return None
    radius = float(chord @ chord) / (2 * abs(cross))
    return bend(a, b, radius, cross > 0, dot < 0)


def _bent_to(points, index, mouse: Vector, exact: bool) -> tuple[ArcAxis | None, bool]:
    a, b = points[index], points[index + 1]
    arc = ArcAxis.from_points(a, mouse, b)
    if arc is None or arc.radius > 1000:
        return None, False
    if exact:
        return arc, False
    tangent = _tangent_arc(points, index)
    if tangent is not None and tangent.sense == arc.sense:
        turn = arc.direction(0.0) @ tangent.direction(0.0)
        if math.acos(max(-1.0, min(1.0, float(turn)))) < TANGENT_PULL:
            return tangent, True
    radius = max(round(arc.radius / ROUND) * ROUND, (b - a).to_2d().length / 2)
    return bend(a, b, radius, *_shape(a, b, arc)), False


def _drawn_faces(op) -> tuple[float, float]:
    if faces := getattr(op, "arc_faces", None):  # another tool than Draw Wall
        return faces
    props = tool.Model.get_model_props()
    thickness = tool.Model.get_material_layer_parameters(op.relating_type)["thickness"]
    offset = props.offset * op.unit_scale
    return offset, offset + (thickness if props.direction_sense == "POSITIVE" else -thickness)


def _typed_radius(op) -> float | None:
    text = op.arc_typed.strip()
    if not text:
        return None
    try:
        valid, value = tool.Polyline.validate_input(text, "D")
        value = float(value) if valid else 0.0
    except Exception:
        return None
    return value if value > 0 else None


def handle(op, context, event) -> bool:
    """Called for every event of the wall tool. True: the event was for the bend and the tool must not see it."""
    global is_bending
    handled = _handle(op, context, event)
    is_bending = op.arc_bend is not None
    return handled


def _handle(op, context, event) -> bool:
    if op.arc_bend is None:
        points = len(_points())
        for index in [i for i in arcs if i >= points - 1]:
            del arcs[index]  # its end point was removed
        if event.type == "R" and event.value == "RELEASE" and not op.tool_state.is_input_on:
            op.arc_mode = not op.arc_mode
        return False

    points, index = _points(), op.arc_bend
    if len(points) < index + 2:
        op.arc_bend = None
        _label()
        return False
    a, b = points[index], points[index + 1]
    if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
        op.handle_mouse_move(context, event)
    mouse = tool.Model.get_polyline_props().snap_mouse_point
    arc, tangent = (None, False)
    if mouse:
        arc, tangent = _bent_to(points, index, Vector((mouse[0].x, mouse[0].y, 0.0)), op._snapped_to_a_point())

    if event.value == "PRESS" and event.type == "BACK_SPACE" and op.arc_typed:
        op.arc_typed = op.arc_typed[:-1]
        op.arc_erasing = True
    elif event.value == "PRESS" and event.ascii and event.ascii in "0123456789.,'\"/ " and event.ascii.strip():
        op.arc_typed += event.ascii.replace(",", ".")
    typed = _typed_radius(op)
    message = ""
    if typed is not None:
        right, long_way = _shape(a, b, arc) if arc else (True, False)
        tangent = False
        arc = bend(a, b, typed, right, long_way)
        if arc is None:
            smallest = tool.Polyline.format_input_ui_units((b - a).to_2d().length / 2)
            message = f"The radius must be at least {smallest}"
    if arc is not None and not curved_wall.fits(arc, _drawn_faces(op)):
        message = "The radius is too small for the thickness of the wall"
    if arc is not None:
        arcs[index] = arc
    else:
        arcs.pop(index, None)
    shown = tool.Polyline.format_input_ui_units(arc.radius) if arc else ("Straight" if typed is None else op.arc_typed)
    lines = [f"Radius: {op.arc_typed or shown}"]
    lines += ["Tangent"] if tangent else []
    lines += [message] if message else []
    _label(lines)

    accept = event.value == "RELEASE" and event.type in {"LEFTMOUSE", "RET", "NUMPAD_ENTER", "RIGHTMOUSE"}
    if accept and message:
        op.report({"WARNING"}, message)
    elif accept or (event.value == "RELEASE" and event.type == "ESC"):
        if event.type == "ESC":
            arcs.pop(index, None)  # a straight wall after all
        op.arc_bend, op.arc_typed = None, ""
        _label()
    elif event.value == "RELEASE" and event.type == "BACK_SPACE" and not op.arc_typed:
        if not getattr(op, "arc_erasing", False):  # nothing typed: take the end point back
            arcs.pop(index, None)
            tool.Polyline.remove_last_polyline_point()
            op.arc_bend = None
            _label()
        op.arc_erasing = False
    tool.Blender.update_viewport()
    return True


def after_insert(op, count_before: int) -> None:
    """Called after the tool has handled a click: a new segment in arc mode waits for its bend."""
    global is_bending
    count = len(_points())
    if op.arc_mode and op.arc_bend is None and count > count_before and count >= 2:
        op.arc_bend = count - 2
        is_bending = True
        op.arc_typed = ""


def chords(points, bay: float) -> list[tuple[float, float]]:
    """The drawn line in plan, each arc as equal straight pieces no longer than `bay`."""
    out = [(points[0].x, points[0].y)] if points else []
    for i, point in enumerate(points[1:]):
        if arc := arcs.get(i):
            half = min(bay / 2 / arc.radius, 1.0)
            count = max(2, math.ceil(arc.length / arc.radius / (2 * math.asin(half)) - 1e-6))
            flat = [(arc.length * k / count, 0.0) for k in range(1, count)]
            out += [(float(x), float(y)) for x, y in arc.from_flat(flat)]
        out.append((point.x, point.y))
    return out


def point_count() -> int:
    return len(_points())


def info(op) -> list[str]:
    if op.arc_bend is not None:
        return ["Arc: move and click, or type the radius"]
    return ["Arc: click the end point"] if op.arc_mode else ["Arc: off"]


def preview_points(points: list[Vector]) -> list[Vector]:
    """The polyline with its arcs drawn as short straight pieces."""
    if not arcs:
        return points
    out = points[:1]
    for i, point in enumerate(points[1:]):
        if arc := arcs.get(i):
            xs = arc.stations(0.0, arc.length)[1:-1]
            out += [Vector((float(x), float(y), point.z)) for x, y in arc.from_flat([(x, 0.0) for x in xs])]
        out.append(point)
    return out


def _to_local(arc: ArcAxis, obj: bpy.types.Object) -> ArcAxis:
    inverse = obj.matrix_world.inverted()
    points = arc.from_flat([(0.0, 0.0), (arc.length / 2, 0.0), (arc.length, 0.0)])
    return ArcAxis.from_points(*[(inverse @ Vector((float(x), float(y), 0.0))).to_2d() for x, y in points])


def bend_drawn_walls(walls: list[dict]) -> None:
    """Give the walls just made from the polyline their arcs; their bodies are redrawn by the tool right after."""
    for index, arc in arcs.items():
        if index < len(walls) and walls[index]:
            obj = walls[index]["obj"]
            element = tool.Ifc.get_entity(obj)
            curved_wall.set_axis(element, _to_local(arc, obj))
            slope = tool.Wall.get_x_angle(element) or 0.0
            if abs(slope) > 1e-4:  # curved walls stand upright; a slanted wall's body is longer than the wall is high
                extrusion = tool.Model.get_extrusion(tool.Geometry.get_body_representation(element))
                extrusion.Depth *= math.cos(slope)
                curved_wall.warn(obj, "Curved walls can't lean: this one was made upright.")


class CurveWall(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.curve_wall"
    bl_label = "Curve Wall"
    bl_description = (
        "Bend the selected walls to an arc, or change the radius of curved walls. The ends stay where they are, "
        "and the wall keeps its type, layers, doors and windows"
    )
    bl_options = {"REGISTER", "UNDO"}

    straight: bpy.props.BoolProperty(name="Straight", description="Make the wall straight again", default=False)
    radius: bpy.props.FloatProperty(
        name="Radius",
        subtype="DISTANCE",
        unit="LENGTH",
        min=0.01,
        default=5.0,
        description="Radius to the wall's reference line",
    )
    right: bpy.props.BoolProperty(name="Other Side", description="Bend the wall to the other side", default=False)
    long_way: bpy.props.BoolProperty(name="More Than Half a Circle", default=False)

    @classmethod
    def poll(cls, context):
        if not cls._walls(context):
            cls.poll_message_set("Select one or more walls with layers")
            return False
        return True

    @staticmethod
    def _walls(context) -> list[bpy.types.Object]:
        return [
            o
            for o in context.selected_objects
            if (e := tool.Ifc.get_entity(o)) and e.is_a("IfcWall") and tool.Model.get_usage_type(e) == "LAYER2"
        ]

    def invoke(self, context, event):
        walls = self._walls(context)
        obj = context.active_object if context.active_object in walls else walls[0]
        element = tool.Ifc.get_entity(obj)
        self.straight = False
        if arc := curved_wall.arc_of(element):
            self.radius, (self.right, self.long_way) = arc.radius, _shape(None, None, arc)
        else:
            a, b = curved_wall._world_ends(element)
            self.radius, self.long_way = max(round(float(np.linalg.norm(b - a)), 2), 0.01), False
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        self.layout.use_property_split = True
        self.layout.prop(self, "straight")
        column = self.layout.column()
        column.enabled = not self.straight
        for name in ("radius", "right", "long_way"):
            column.prop(self, name)

    def _execute(self, context):
        from bonsai.bim.module.model.wall import DumbWallJoiner, _resync_walls_after_mutation

        changed, refused = [], []
        for obj in self._walls(context):
            element = tool.Ifc.get_entity(obj)
            if reason := self._refusal(obj, element):
                refused.append(f"{obj.name}: {reason}")
                continue
            tool.Geometry.commit_placement_if_moved(obj)
            arc, (a, b) = curved_wall.arc_of(element), self._ends(element)
            with curved_wall.KeepFillings(element, obj):
                if self.straight:
                    unit = curved_wall._unit()
                    DumbWallJoiner().set_axis(element, np.array(a) / unit, np.array(b) / unit)
                else:
                    curved_wall.set_axis(element, bend(a, b, self.radius, self.right, self.long_way))
            if not (self.straight and arc is None):
                changed.append(obj)
        if changed:
            tool.Model.recalculate_walls(changed)
            _resync_walls_after_mutation(changed)
        if refused:
            self.report({"WARNING"}, "; ".join(refused[:3]))
        return {"FINISHED"} if changed else {"CANCELLED"}

    @staticmethod
    def _ends(element) -> tuple[tuple[float, float], tuple[float, float]]:
        """Start and end in the wall's own coordinates."""
        if arc := curved_wall.arc_of(element):
            points = arc.from_flat([(0.0, 0.0), (arc.length, 0.0)])
        else:
            unit = curved_wall._unit()
            points = [
                np.array(p) * unit for p in curved_wall.ifcopenshell.util.representation.get_reference_line(element)
            ]
        return tuple(tuple(float(v) for v in p[:2]) for p in points)

    def _refusal(self, obj, element) -> str | None:
        if tool.Parametric.is_fillet_corner_wall(element):
            return "change a rounded corner with its own radius handle"
        if abs(tool.Wall.get_x_angle(element) or 0.0) > 1e-4:
            return "a slanted wall cannot be curved"
        body = tool.Geometry.get_body_representation(element)
        if not body or not tool.Model.get_extrusion(body):
            return "its shape is not made from its layers, so it cannot be curved"
        if not curved_wall.is_curved(element) and not tool.Wall.is_straight_axis(element):
            return "its reference line is not one straight line or arc"
        a, b = self._ends(element)
        if self.straight:
            if curved_wall.is_curved(element) and (abs(a[1]) > 1e-3 or abs(b[1]) > 1e-3 or b[0] <= a[0]):
                return "this arc comes from other software and cannot be made straight"
            return None
        arc = bend(a, b, self.radius, self.right, self.long_way)
        if arc is None:
            smallest = tool.Polyline.format_input_ui_units(math.dist(a, b) / 2)
            return f"the radius must be at least {smallest}"
        if not curved_wall.fits(arc, curved_wall.faces_y(element)):
            return "the radius is too small for the thickness of the wall"
        return None
