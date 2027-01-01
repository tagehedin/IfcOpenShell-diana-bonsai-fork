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
"""Putting copies of a block down with the mouse, and moving the point they are held by (fork, 2027-01-01).

The copy is seen as lines under the pointer before it is put down. R turns it a quarter, M mirrors it."""

from __future__ import annotations

import math

import bpy
import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector

import bonsai.tool as tool
from bonsai.bim.module.block import copies, guard, ifc_store, nested
from bonsai.bim.module.block import members as block_members
from bonsai.bim.module.block import mirror as block_mirror
from bonsai.bim.module.block.copies import BlockError
from bonsai.bim.module.pool.operator import DrawOutline

SHARP = 0.94  # edges between faces that lie flatter than this to each other are not shown (cosine)
COLOUR = (1.0, 0.55, 0.1, 0.9)
_ghost: dict = {}  # "batch", "level": what is under the pointer now
_handles: list = []


def names() -> list[str]:
    """The blocks of this project, in the order they were made."""
    if tool.Ifc.get() is None:
        return []
    return [b.name for b in bpy.context.scene.BIMBlockProperties.block_definitions]


def props():
    return bpy.context.window_manager.fork_block


def chosen() -> str:
    """The block the tool puts down: the one that was taken last, or the newest."""
    found = names()
    return props().name if props().name in found else (found[-1] if found else "")


def degrees(matrix: Matrix) -> float:
    """How far a copy is turned in the plan."""
    way = matrix.col[0]
    return _tidy(math.degrees(math.atan2(way.y, way.x)))


def _tidy(angle: float) -> float:
    angle = round((angle + 180.0) % 360.0 - 180.0, 3)
    return 180.0 if angle == -180.0 else angle + 0.0


def choose(name: str) -> None:
    """Take a block. It stands as its original does until it is turned or mirrored."""
    own = props()
    if own.name == name:
        return
    own.name = name
    original = nested.Tree().original(name)
    if original is not None:
        own.angle = degrees(original.matrix_world)
        own.mirrored = is_mirrored(original)


def is_mirrored(anchor: bpy.types.Object) -> bool:
    return len(block_mirror.mirror_axes(anchor)) == 1


class ForkBlockProperties(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty(name="Block")
    angle: bpy.props.FloatProperty(name="Angle", description="How far the next copy is turned, in degrees")
    mirrored: bpy.props.BoolProperty(name="Mirrored", description="The next copy is the mirror image")


def _edges(obj: bpy.types.Object) -> np.ndarray:
    """The lines an object is recognised by, as pairs of points in the world."""
    mesh = obj.data
    if not isinstance(mesh, bpy.types.Mesh) or not mesh.edges:
        return np.zeros((0, 3))
    points = np.empty(len(mesh.vertices) * 3, np.float32)
    mesh.vertices.foreach_get("co", points)
    ends = np.empty(len(mesh.edges) * 2, np.int32)
    mesh.edges.foreach_get("vertices", ends)
    keep = np.ones(len(mesh.edges), bool)
    if mesh.polygons:
        normals = np.empty(len(mesh.polygons) * 3, np.float32)
        mesh.polygons.foreach_get("normal", normals)
        normals = normals.reshape(-1, 3)
        counts = np.empty(len(mesh.polygons), np.int32)
        mesh.polygons.foreach_get("loop_total", counts)
        of_loop = np.empty(len(mesh.loops), np.int32)
        mesh.loops.foreach_get("edge_index", of_loop)
        face = np.repeat(np.arange(len(counts)), counts)
        order = np.argsort(of_loop, kind="stable")
        edge, face = of_loop[order], face[order]
        pair = np.flatnonzero(edge[1:] == edge[:-1])
        flat = np.einsum("ij,ij->i", normals[face[pair]], normals[face[pair + 1]]) > SHARP
        keep[edge[pair[flat]]] = False
    points = points.reshape(-1, 3)[ends.reshape(-1, 2)[keep].ravel()]
    world = np.array(obj.matrix_world)
    return points @ world[:3, :3].T + world[:3, 3]


def _flip(mirrored: bool) -> Matrix:
    return Matrix.Diagonal((-1.0 if mirrored else 1.0, 1.0, 1.0, 1.0))


def design(anchor: bpy.types.Object) -> Matrix:
    """From the block as it was drawn to this copy, its mirroring included."""
    axes = block_mirror.mirror_axes(anchor)
    return anchor.matrix_world @ Matrix.Diagonal((-1.0 if "x" in axes else 1.0, -1.0 if "y" in axes else 1.0, 1.0, 1.0))


def _level(original: bpy.types.Object) -> float:
    """Where the origin of the next copy comes: as high over the active storey as the original's over its own."""
    storey = tool.Root.get_default_container_elevation()
    for obj in nested.Tree().all_elements(original):
        element = tool.Ifc.get_entity(obj)
        own = tool.Ifc.get_object(s) if element is not None and (s := block_members.get_storey(element)) else None
        if own is not None:
            return storey + original.matrix_world.translation.z - own.matrix_world.translation.z
    return storey


def along(snap: dict, angle: float) -> float:
    """The angle nearest to this one at which a copy lies along, or across, the edge that is snapped to."""
    ends = snap.get("edge_verts") or ()
    if len(ends) != 2:
        return angle
    way = (Vector(ends[1]) - Vector(ends[0])).to_2d()
    if way.length < 1e-4:
        return angle
    line = math.degrees(math.atan2(way.y, way.x))
    return _tidy(line + 90 * round((angle - line) / 90))


def place_at(point: Vector, level: float) -> Matrix:
    own = props()
    return Matrix.Translation((point.x, point.y, level)) @ Matrix.Rotation(math.radians(own.angle), 4, "Z")


def _draw() -> None:
    try:
        mouse = next(iter(tool.Model.get_polyline_props().snap_mouse_point), None)
        if mouse is None or not (batch := _ghost.get("batch")):
            return
        shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        gpu.state.blend_set("ALPHA")
        with gpu.matrix.push_pop():
            gpu.matrix.multiply_matrix(place_at(mouse, _ghost["level"]) @ _flip(props().mirrored))
            shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
            shader.uniform_float("lineWidth", 1.5)
            shader.uniform_float("color", COLOUR)
            batch.draw(shader)
        gpu.state.blend_set("NONE")
    except Exception as error:  # a drawing error must not repeat itself for ever
        print(f"Blocks: the copy can't be shown before it is put down: {error!r}")
        _ghost.clear()


def _show(original: bpy.types.Object) -> None:
    stop_showing()
    back = np.array(design(original).inverted())
    found = [_edges(o) for o in nested.Tree().all_elements(original) if not _is_room(o)]
    points = np.concatenate(found) if found else np.zeros((0, 3))
    if len(points):
        points = points @ back[:3, :3].T + back[:3, 3]
        shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        _ghost["batch"] = batch_for_shader(shader, "LINES", {"pos": points.astype(np.float32)})
    _ghost["level"] = _level(original)
    _handles.append(bpy.types.SpaceView3D.draw_handler_add(_draw, (), "WINDOW", "POST_VIEW"))


def _is_room(obj: bpy.types.Object) -> bool:
    element = tool.Ifc.get_entity(obj)
    return element is not None and element.is_a("IfcSpace")


def stop_showing() -> None:
    _ghost.clear()
    while _handles:
        bpy.types.SpaceView3D.draw_handler_remove(_handles.pop(), "WINDOW")


def _in_a_view(context) -> bool:
    return tool.Ifc.get() is not None and context.space_data is not None and context.space_data.type == "VIEW_3D"


class DrawBlock(DrawOutline, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_block_draw"
    bl_label = "Put Down a Block"
    bl_description = "Click where the copy goes. R turns it a quarter, M mirrors it"
    bl_options = {"REGISTER", "UNDO"}

    asks = "Put It Down"
    rounds = False
    more_steps = {
        "Turn": {"icons": True, "keys": ["EVENT_R"]},
        "Mirror": {"icons": True, "keys": ["EVENT_M"]},
        "Lie Along the Line Under the Pointer": {"icons": True, "keys": ["EVENT_T"]},
    }

    @classmethod
    def poll(cls, context):
        if not _in_a_view(context):
            return False
        if not names():
            cls.poll_message_set("There are no blocks yet. Select what belongs together and choose Make Block")
            return False
        return True

    def _invoke(self, context, event):
        choose(chosen())
        original = nested.Tree().original(chosen())
        if original is None:
            self.report({"ERROR"}, f"The block '{chosen()}' has no original. It cannot be placed.")
            return {"CANCELLED"}
        result = super()._invoke(context, event)
        _show(original)
        return result

    def cleanup(self, context):
        stop_showing()
        super().cleanup(context)

    def cancel(self, context):
        stop_showing()
        if hasattr(super(), "cancel"):
            super().cancel(context)

    def _modal(self, context, event):
        if (
            event.type in {"R", "M", "T"}
            and not self.tool_state.is_input_on
            and not (event.ctrl or event.alt or event.oskey)
        ):
            if event.value == "PRESS":
                own = props()
                if event.type == "M":
                    own.mirrored = not own.mirrored
                elif event.type == "T":
                    own.angle = along(self.snapping_points[0], own.angle)
                else:
                    own.angle = _tidy(own.angle + (-90 if event.shift else 90))
                context.area.tag_redraw()
            return {"RUNNING_MODAL"}
        result = super()._modal(context, event)
        if result == {"RUNNING_MODAL"} and not self.tool_state.is_input_on and self._points():
            return self._finish(context)
        return result

    def _finish(self, context):
        if not (points := self._points()):
            self.report({"INFO"}, "Click where it goes")
            return {"RUNNING_MODAL"}
        level, name = _ghost.get("level", 0.0), chosen()
        self.tool_state.plane_method = None
        self.cleanup(context)
        try:
            world = place_at(Vector((*points[0], 0.0)), level)
            anchor, _copies, skipped = copies.place(context, name, world, props().mirrored)
        except BlockError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        ifc_store.write_blocks()
        from bonsai.bim.module.block import selection

        selection.select_whole(anchor, context)
        count = len(nested.Tree().copies(name))
        self.report(
            {"INFO"},
            f"'{name}' is in {count} places now" + (f". {len(skipped)} things could not be copied" if skipped else ""),
        )
        return {"FINISHED"}


def origin_to_move(context) -> bpy.types.Object | None:
    anchor = guard.copy_anchor(context.active_object)
    return nested.meant(anchor, context.active_object) if anchor is not None else None


class MoveOrigin(DrawOutline, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_block_origin"
    bl_label = "Move Origin"
    bl_description = "Click the point the block is held by when it is put down, then the direction it lies in. Enter after the first click keeps the direction. No copy moves"
    bl_options = {"REGISTER", "UNDO"}

    asks = "Point It Is Held By, Then Direction"
    rounds = False

    @classmethod
    def poll(cls, context):
        return _in_a_view(context) and origin_to_move(context) is not None

    def _invoke(self, context, event):
        self.block_copy = origin_to_move(context).name
        return super()._invoke(context, event)

    def _modal(self, context, event):
        result = super()._modal(context, event)
        if result == {"RUNNING_MODAL"} and not self.tool_state.is_input_on and len(self._points()) > 1:
            return self._finish(context)
        return result

    def _finish(self, context):
        if not (points := self._points()):
            self.report({"INFO"}, "Click the point it is held by")
            return {"RUNNING_MODAL"}
        self.tool_state.plane_method = None
        self.cleanup(context)
        anchor = bpy.data.objects.get(self.block_copy)
        if anchor is None:
            return {"CANCELLED"}
        angle = math.radians(degrees(anchor.matrix_world))
        if len(points) > 1:
            angle = math.atan2(points[1][1] - points[0][1], points[1][0] - points[0][0])
        world = Matrix.Translation((*points[0], anchor.matrix_world.translation.z)) @ Matrix.Rotation(angle, 4, "Z")
        try:
            copies.move_origin(context, anchor, world)
        except BlockError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        ifc_store.write_blocks()
        props().name = ""  # its angle is another one now
        self.report({"INFO"}, f"'{anchor.get('bim_block')}' is held by this point now, in every copy")
        return {"FINISHED"}


class TurnBlock(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_block_turn"
    bl_label = "Turn 90"
    bl_description = "Turn the selected copies a quarter about the point they are held by"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and guard.copy_anchor(context.active_object) is not None

    def _execute(self, context):
        from bonsai.bim.module.block.operator import chosen_copies

        try:
            anchors = chosen_copies(context)
        except BlockError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        if not anchors:
            self.report({"ERROR"}, "Select a copy of a block first")
            return {"CANCELLED"}
        for anchor in anchors:
            place = Matrix.Translation(anchor.matrix_world.translation)
            anchor.matrix_world = place @ Matrix.Rotation(math.pi / 2, 4, "Z") @ place.inverted() @ anchor.matrix_world
        context.view_layer.update()
        tree = nested.Tree()
        for anchor in anchors:
            block_members.write_moved(tree.all_elements(anchor))
        ifc_store.write_blocks()
        return {"FINISHED"}
