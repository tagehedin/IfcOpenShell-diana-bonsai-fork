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
# This file was generated with the assistance of an AI coding tool.

"""Draw Floor Area (fork, 2026-12-23): another floor finish in a part of a room, such as the tiles of a shower.

Two clicks make a box, squared to the room. It is cut to the room's outline, so it can be drawn roughly over walls, and
the part that is left is shown while drawing. The room's other floor finishes give way, so the areas in the room
finish schedule add up."""

from __future__ import annotations

import bpy
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.util.element
import numpy as np
import shapely
import shapely.ops
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.cabinets.operator import TwoClicks
from bonsai.bim.module.dim_chain.logic import footprint_all
from bonsai.bim.module.model.polyline import PolylineOperator

from . import operator as finish


def direction(room, start) -> np.ndarray:
    """Unit vector along the longest straight side of a room, of those that the area starts at if there are any: the
    walls of a room may run in more than one direction."""
    from . import logic

    sides, here = logic.merge_collinear(logic.edges(room)), shapely.Point(start[0], start[1])
    beside = [s for s in sides if shapely.LineString([p[:2] for p in s]).distance(here) < 0.05]
    a, b = max(beside or sides, key=lambda e: float(np.linalg.norm(np.subtract(e[1], e[0]))))
    d = np.subtract(b, a)[:2].astype(float)
    return d / np.linalg.norm(d)


def area_in_room(room, a, b):
    """The box with opposite corners a and b, squared to the room and cut to it: its largest piece, or None."""
    u = direction(room, a)
    v = np.array((-u[1], u[0]))
    a, d = np.array(a[:2], float), np.subtract(b[:2], a[:2])
    du, dv = u * (d @ u), v * (d @ v)
    if min(np.linalg.norm(du), np.linalg.norm(dv)) < 0.05:
        return None
    parts = finish.polygons(shapely.Polygon((a, a + du, a + du + dv, a + dv)).intersection(room))
    return max(parts, key=lambda p: p.area) if parts else None


def corner_at(room, a, towards, across, width: float, depth: float) -> np.ndarray:
    """The corner opposite a of a box of this size, squared to the room, on the side of a where towards lies.
    across: the direction to the right on the screen; the width is the side that runs most along it."""
    u = direction(room, a)
    v = np.array((-u[1], u[0]))
    across = np.array(across[:2], float)
    if abs(u @ across) < abs(v @ across):
        u, v = v, u
    d = np.subtract(towards[:2], a[:2])
    near = shapely.ops.nearest_points(room, shapely.Point(a[0], a[1]))[0]
    # a corner of the wall behind the tiles was pointed out: the size counts from where the room begins
    a = np.array(near.coords[0] if near.distance(shapely.Point(a[0], a[1])) < 0.05 else a[:2], float)[:2]
    return a + u * width * (1 if d @ u >= 0 else -1) + v * depth * (1 if d @ v >= 0 else -1)


def read_size(text: str) -> tuple[float, float] | None:
    """(width, depth) in metres of "1500x550", in millimetres."""
    try:
        width, depth = (float(part.replace(",", ".")) / 1000 for part in text.lower().split("x"))
    except ValueError:
        return None
    return (width, depth) if width >= 0.05 and depth >= 0.05 else None


def rooms_of(storey) -> list[tuple]:
    """(space, outline, floor level) of a storey's rooms."""
    from bonsai.bim.module.rooms import rooms_core

    out = []
    for space in rooms_core.storey_spaces(storey) if storey is not None else []:
        obj = tool.Ifc.get_object(space)
        shape = finish._world_mesh(obj) if obj else None
        room = footprint_all(shape) if shape else None
        if room is not None and not room.is_empty:
            out.append((space, max(getattr(room, "geoms", [room]), key=lambda p: p.area), shape["bottom_z"]))
    return out


def best(rooms: list[tuple], a, b):
    """(space, floor level, area) of the room that the box covers most of, or None."""
    found = [(space, z, shape) for space, room, z in rooms if (shape := area_in_room(room, a, b)) is not None]
    return max(found, key=lambda f: f[2].area) if found else None


def _floor_items(self, context):
    file = tool.Ifc.get()
    types = finish.finish_types(file, "FLOORING") if file else []
    items = [(str(t.id()), t.Name or "-", "") for t in types]
    items.append(("NEW", "New Finish Type ...", "Create a floor finish with the name below"))
    _floor_items.cache = items  # Blender keeps only pointers to a dynamic enum's strings
    return items


class FloorArea(bpy.types.Operator):
    bl_idname = "bim.fork_floor_area"
    bl_label = "Draw Floor Area"
    bl_description = (
        "Give a part of a room another floor, such as tiles in a shower: choose the finish, then click two opposite "
        "corners. The area is cut to the walls, and the room's other floor gives way"
    )

    finish: bpy.props.EnumProperty(name="Finish", items=_floor_items, update=finish.take_thickness)
    new_name: bpy.props.StringProperty(name="Name", default="Klinker 100x100")
    thickness_mm: bpy.props.FloatProperty(name="Thickness (mm)", default=10.0, min=0.5, max=100.0)

    @classmethod
    def poll(cls, context):
        from bonsai.bim.module.rooms import rooms_core
        from bonsai.bim.module.rooms.operator import current_storey

        if tool.Ifc.get() is None:
            cls.poll_message_set("Open an IFC project first.")
            return False
        storey = current_storey(context)
        if storey is None or not rooms_core.storey_spaces(storey):
            cls.poll_message_set("There are no rooms on this storey. Use Place Rooms first")
            return False
        return True

    def invoke(self, context, event):
        choices = [item[0] for item in _floor_items(self, context)]
        if self.finish not in choices:  # nothing chosen yet, or a finish of another project
            self.finish = choices[0]
        if laid := finish.usual_thickness():  # level with the floor it is laid in
            self.thickness_mm = laid
        return context.window_manager.invoke_props_dialog(self, width=360, confirm_text="Draw")

    def draw(self, context):
        self.layout.prop(self, "finish")
        if self.finish == "NEW":
            self.layout.prop(self, "new_name")
        self.layout.prop(self, "thickness_mm")

    def execute(self, context):
        bpy.ops.bim.fork_floor_area_draw(
            "INVOKE_REGION_WIN", finish=self.finish, new_name=self.new_name, thickness_mm=self.thickness_mm
        )
        return {"FINISHED"}


class DrawFloorArea(bpy.types.Operator, TwoClicks, finish.FinishBuilder, tool.Ifc.Operator):
    prompts = ("Click a Corner of the Area", "Click the Opposite Corner")
    bl_idname = "bim.fork_floor_area_draw"
    bl_label = "Draw Floor Area"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}
    more_keys = {"Or Type Its Size, as 1500x550": {"icons": True, "keys": ["EVENT_X"]}}

    finish: bpy.props.StringProperty(options={"HIDDEN"})
    new_name: bpy.props.StringProperty(options={"HIDDEN"})
    thickness_mm: bpy.props.FloatProperty(default=10.0, options={"HIDDEN"})

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)

    def _invoke(self, context, event):
        from bonsai.bim.module.rooms.operator import current_storey

        self.rooms = rooms_of(current_storey(context))
        self.outline: list = []
        self.size = ""  # as it is typed, from the x on
        self.at = (0, 0)
        self.writer = bpy.types.SpaceView3D.draw_handler_add(self._write_size, (), "WINDOW", "POST_PIXEL")
        self.handler = bpy.types.SpaceView3D.draw_handler_add(self._draw_outline, (), "WINDOW", "POST_VIEW")
        try:
            return super()._invoke(context, event)
        except Exception:
            self._stop_drawing()
            raise

    def _opposite(self, context):
        """The corner that the typed size leads to, or the place under the pointer."""
        start, pointer, size = self._points()[0], self.snapping_points[0]["point"], read_size(self.size)
        if size is None:
            return pointer
        towards, across = pointer, context.region_data.view_rotation @ Vector((1, 0, 0))
        found = best(self.rooms, start, towards)
        if found is None:  # the pointer is still on the first corner: the room that it is a corner of
            nearby = [start + Vector((x, y, 0.0)) for x in (0.3, -0.3) for y in (0.3, -0.3)]
            tried = [(b[2].area, p, b) for p in nearby if (b := best(self.rooms, start, p))]
            if not tried:
                return pointer
            _area, towards, found = max(tried, key=lambda t: t[0])
        room = next(room for space, room, _z in self.rooms if space == found[0])
        return Vector((*corner_at(room, start, towards, across, *size), 0.0))

    def _type_size(self, context, event):
        """Once there is an x in what is typed, it is a size. Returns a result for modal, or None."""
        if not self.size:
            typed = "".join(self.number_input) if self.tool_state.is_input_on and self.input_type == "D" else ""
            if event.value != "PRESS" or event.ascii.lower() not in ("x", "*") or not self._points():
                return None
            if not typed.strip().replace(",", ".").replace(".", "", 1).isdigit():
                return None
            self.size = typed.strip() + "x"
            self.at = event.mouse_region_x, event.mouse_region_y
            tool.Blender.update_viewport()
            return {"RUNNING_MODAL"}
        self.at = event.mouse_region_x, event.mouse_region_y
        if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE", "MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            self.handle_mouse_move(context, event)
            return {"RUNNING_MODAL"} if "MOVE" in event.type else {"PASS_THROUGH"}
        if event.value != "PRESS":
            return {"RUNNING_MODAL"}
        tool.Blender.update_viewport()
        if event.type == "BACK_SPACE":
            self.size = self.size[:-1] if not self.size.endswith("x") else ""
        elif event.type in {"RET", "NUMPAD_ENTER", "SPACE", "LEFTMOUSE"} and read_size(self.size):
            start, end = self._points()[0], self._opposite(context)
            self.tool_state.plane_method = None
            self.cleanup(context)
            self.stop_drawing()
            return self.build(context, start, end)
        elif event.type in {"ESC", "RIGHTMOUSE"}:
            self.size = ""
        elif event.ascii and event.ascii in "0123456789.,":
            self.size += event.ascii
        return {"RUNNING_MODAL"}

    def _write_size(self):
        try:
            text, at = self.size, self.at
        except ReferenceError:  # the operator is gone
            return
        if text:
            import blf

            u = bpy.context.preferences.system.ui_scale
            blf.size(0, 16 * u)
            blf.color(0, 0.1, 0.45, 0.95, 1.0)
            blf.position(0, at[0] + 18 * u, at[1] + 18 * u, 0)
            blf.draw(0, f"{text.replace('x', ' x ')} mm")

    def _modal(self, context, event):
        result = {"CANCELLED"}  # also when an error stops the tool
        try:
            result = self._type_size(context, event) or super()._modal(context, event)
            points = self._points() if "RUNNING_MODAL" in result or "PASS_THROUGH" in result else []
            found = best(self.rooms, points[0], self._opposite(context)) if points else None
            self.outline = []
            if found and "RUNNING_MODAL" in result:
                _, z, shape = found
                for ring in (shape.exterior, *shape.interiors):
                    line = [(x, y, z + 0.02) for x, y in ring.coords]
                    self.outline += [p for pair in zip(line, line[1:]) for p in pair]
        finally:
            if not result & {"RUNNING_MODAL", "PASS_THROUGH"}:
                self._stop_drawing()
        return result

    def _stop_drawing(self):
        for kept in ("handler", "writer"):
            if getattr(self, kept, None) is not None:
                bpy.types.SpaceView3D.draw_handler_remove(getattr(self, kept), "WINDOW")
                setattr(self, kept, None)

    def _draw_outline(self):
        try:
            outline = self.outline
        except ReferenceError:  # the operator is gone
            return
        if not outline:
            return
        import gpu
        from gpu_extras.batch import batch_for_shader

        shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        shader.uniform_float("lineWidth", 3.0)
        shader.uniform_float("color", (0.2, 0.75, 1.0, 1.0))
        gpu.state.depth_test_set("NONE")
        batch_for_shader(shader, "LINES", {"pos": outline}).draw(shader)

    def build(self, context, start, end):
        found = best(self.rooms, start, end)
        if found is None:
            self.report({"ERROR"}, "The area lies outside the rooms of this storey, or is too small")
            return {"CANCELLED"}
        space, z, shape = found
        file = tool.Ifc.get()
        covering = self.make(context, file, space, z, shape, self._type(file, "FLOORING"), self.thickness_mm / 1000)
        for obj in context.selected_objects:
            obj.select_set(False)
        obj = tool.Ifc.get_object(covering)
        if context.view_layer.objects.get(obj.name) and obj.visible_get():
            obj.select_set(True)
            context.view_layer.objects.active = obj
        area = f"{shape.area:.1f}".replace(".", ",")
        self.report({"INFO"}, f"{covering.Name}: {area} m² in room {space.Name or space.LongName or ''}")
        return {"FINISHED"}

    def make(self, context, file, space, z, shape, covering_type, t):
        """The new area, after the room's other floors have given way to it."""
        for old in finish.coverings_of(space, "FLOORING"):
            before = finish.plan_shape(old)
            if before is None or before.intersection(shape).area < 1e-4:
                continue
            self._cut(context, file, space, old, before.difference(shape))
        z = finish.finish_base(context, shape, z, t)
        (covering,) = self._place(context, file, space, covering_type, [_piece(shape, z, t)], t)
        _mark(file, covering)
        finish._drop_empty_rels(file)
        return covering

    def _cut(self, context, file, space, old, rest) -> None:
        old_type, guid, area = ifcopenshell.util.element.get_type(old), old.GlobalId, finish.is_area(old)
        obj = tool.Ifc.get_object(old)
        mesh = finish._world_mesh(obj)
        z, t = mesh["bottom_z"], mesh["top_z"] - mesh["bottom_z"]
        if old_type is None:  # from another program: its shape is not ours to rebuild
            self.report({"WARNING"}, f"{old.Name} has no type and still lies under the new area")
            return
        if not _is_flat(mesh):
            self.report({"WARNING"}, f"{old.Name} is not a flat floor and still lies under the new area")
            return
        parts = sorted(finish.polygons(rest), key=lambda p: -p.area)
        new = self._place(context, file, space, old_type, [_piece(p, z, t) for p in parts], t)
        for covering in new:
            _inherit(file, old, covering)
        ifcopenshell.api.root.remove_product(file, product=old)
        bpy.data.objects.remove(obj)
        if new:
            new[0].GlobalId = guid  # the same floor, smaller
        for covering in new if area else ():
            if not finish.is_area(covering):
                _mark(file, covering)


def _piece(shape, z: float, t: float) -> tuple:
    return shape, z, z + t, None, shape.area, shape.area


def _is_flat(mesh) -> bool:
    """A slab of even thickness: what is left of it can be drawn again from its outline."""
    v, f = mesh["verts"] - mesh["verts"].mean(0), mesh["faces"]
    volume = abs(float(np.einsum("ij,ij->", v[f[:, 0]], np.cross(v[f[:, 1]], v[f[:, 2]])))) / 6
    prism = footprint_all(mesh).area * (mesh["top_z"] - mesh["bottom_z"])
    return abs(volume - prism) <= 0.02 * prism


def _inherit(file, old, new) -> None:
    """What the user or another program has written on the old floor goes on to each part that is left."""
    for name in ("Name", "Description", "ObjectType", "Tag"):
        if (value := getattr(old, name, None)) is not None:
            setattr(new, name, value)
    obj = tool.Ifc.get_object(new)
    if obj is not None:
        tool.Root.set_object_name(obj, new)
    has = set(ifcopenshell.util.element.get_psets(new, should_inherit=False))
    own_material = any(r.is_a("IfcRelAssociatesMaterial") for r in new.HasAssociations)
    for rel in file.get_inverse(old):
        if rel.is_a("IfcRelDefinesByProperties"):
            if rel.RelatingPropertyDefinition.Name in has:
                continue
        elif rel.is_a("IfcRelAssociatesMaterial"):
            if own_material:
                continue
        elif not rel.is_a("IfcRelAssociates") and not rel.is_a("IfcRelAssignsToGroup"):
            continue
        rel.RelatedObjects = [*rel.RelatedObjects, new]


def _mark(file, covering) -> None:
    pset = ifcopenshell.api.pset.add_pset(file, product=covering, name=finish.AREA_PSET)
    ifcopenshell.api.pset.edit_pset(file, pset=pset, properties={"Delyta": True})
