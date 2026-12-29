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
"""Choosing panels in a curtain wall (fork, 2026-12-23).

The wall is one object, so its panes can't be selected as objects. "Edit Panels" (or Tab) goes into the wall: panes light
up under the mouse, a click picks one, Shift adds, and the buttons in the panel change what is picked. Esc, Enter or Tab
goes out again. Doors and windows are objects of their own and can also simply be selected.

The picked panes are kept as keys of the wall's grid on the WindowManager (a tool state, not project data)."""

from __future__ import annotations

import math

import bpy
import gpu
import ifcopenshell.util.element
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.curtain_wall import builder, logic

NAVIGATION = {
    "MIDDLEMOUSE",
    "WHEELUPMOUSE",
    "WHEELDOWNMOUSE",
    "WHEELINMOUSE",
    "WHEELOUTMOUSE",
    "TRACKPADPAN",
    "TRACKPADZOOM",
    "MOUSEROTATE",
    "MOUSESMARTZOOM",
    "INBETWEEN_MOUSEMOVE",
    "TIMER",
    "N",
    *(f"NUMPAD_{i}" for i in range(10)),
    "NUMPAD_PERIOD",
    "NUMPAD_PLUS",
    "NUMPAD_MINUS",
}
NEAR_PX, BESIDE = 10.0, 0.05  # from above: this far beside the line counts (px, plus metres of frame)
PICKED = (0.20, 0.55, 1.0, 0.35)
HOVER = (1.0, 0.75, 0.15, 1.0)

_layouts: dict = {}  # (wall id) -> (stored text, layout): asked for on every mouse move and redraw
_hover: tuple | None = None  # (wall id, key)
_handle = None
is_running = False


def _state():
    return bpy.context.window_manager.fork_curtain_wall


def layout_of(wall):
    """The wall's layout, worked out again only when its settings changed. None when they can't be read."""
    text = ifcopenshell.util.element.get_pset(wall, builder.PSET, "Data")
    known = _layouts.get(wall.id())
    if known is None or known[0] != text:
        data = builder.data_of(wall)
        try:
            layout = builder.layout_of(data) if data else None
        except (logic.LayoutError, KeyError, TypeError):
            layout = None
        if len(_layouts) > 50:
            _layouts.clear()
        known = _layouts[wall.id()] = (text, layout)
    return known[1]


def pick(wall, keys) -> None:
    state = _state()
    state.picked_wall = wall.id() if wall is not None else 0
    state.picked = ",".join(dict.fromkeys(keys)) if wall is not None else ""


def picked(wall) -> list[str]:
    """The picked panes that (still) exist in this wall."""
    state = _state()
    if not state.picked or state.picked_wall != wall.id():
        return []
    layout = layout_of(wall)
    if layout is None:
        return []
    there = {p.key for p in layout.parts}
    return [k for k in state.picked.split(",") if k in there]


def pane_at(layout, origin, direction) -> str | None:
    """The panel the ray (in the wall's frame, metres) meets first. Posts and rails count to the panel beside them."""
    best = None
    for seg in range(layout.n_seg):
        (px, py), (dx, dy) = layout.pts[seg], layout.dirs[seg]
        across = -direction.x * dy + direction.y * dx
        if abs(across) < 1e-9:
            continue
        distance = -(-(origin.x - px / 1000) * dy + (origin.y - py / 1000) * dx) / across
        if distance <= 0 or best is not None and distance >= best[0]:
            continue
        hit = origin + direction * distance
        s = ((hit.x - px / 1000) * dx + (hit.y - py / 1000) * dy) * 1000
        z = hit.z * 1000
        for part in layout.parts:
            if part.seg == seg and part.grid:
                s0, s1, z0, z1 = part.grid
                if s0 <= s <= s1 and z0 <= z <= z1:
                    best = (distance, part.key)
                    break
    return best[1] if best else None


def pane_from_above(layout, at, reach: float) -> str | None:
    """The panel a point (in the wall's frame, metres) lies in or beside, at most `reach` away: seen from above the
    panes are lines. Above or below the wall counts as its top or bottom row."""
    parts = [p for p in layout.parts if p.grid]
    if not parts:
        return None
    z = min(max(at.z * 1000, min(p.grid[2] for p in parts)), max(p.grid[3] for p in parts))
    best = None
    for part in parts:
        s0, s1, z0, z1 = part.grid
        if not z0 <= z <= z1:
            continue
        (px, py), (dx, dy) = layout.pts[part.seg], layout.dirs[part.seg]
        x, y = at.x * 1000 - px, at.y * 1000 - py
        s = x * dx + y * dy
        away = math.hypot(max(s0 - s, s - s1, 0.0), y * dx - x * dy)
        if away <= reach * 1000 and (best is None or away < best[0]):
            best = (away, part.key)
    return best[1] if best else None


def _corners(layout, part) -> list[Vector]:
    out = []
    for s, z in ((part.s0, part.z0), (part.s1, part.z0), (part.s1, part.z1), (part.s0, part.z1)):
        x, y = layout.point(part.seg, s)
        out.append(Vector((x / 1000, y / 1000, z / 1000)))
    return out


def _draw() -> None:
    state = _state()
    ifc_file = tool.Ifc.get()
    if ifc_file is None or not state.picked_wall and _hover is None:
        return
    try:
        wall = ifc_file.by_id(state.picked_wall or _hover[0])
    except RuntimeError:
        return
    obj = tool.Ifc.get_object(wall)
    layout = layout_of(wall) if wall.is_a("IfcCurtainWall") and obj is not None and obj.visible_get() else None
    if layout is None:
        return
    chosen = set(picked(wall))
    hovered = _hover[1] if _hover and _hover[0] == wall.id() else None
    matrix = obj.matrix_world
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    line = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
    gpu.state.blend_set("ALPHA")
    gpu.state.depth_test_set("NONE")
    for part in layout.parts:
        if part.key not in chosen and part.key != hovered:
            continue
        corners = [matrix @ c for c in _corners(layout, part)]
        if part.key in chosen:
            shader.bind()
            shader.uniform_float("color", PICKED)
            batch_for_shader(shader, "TRIS", {"pos": corners}, indices=((0, 1, 2), (0, 2, 3))).draw(shader)
        line.bind()
        line.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        line.uniform_float("lineWidth", 2.5)
        line.uniform_float("color", HOVER if part.key == hovered else (*PICKED[:3], 1.0))
        batch_for_shader(line, "LINES", {"pos": corners}, indices=((0, 1), (1, 2), (2, 3), (3, 0))).draw(line)
    gpu.state.blend_set("NONE")
    gpu.state.depth_test_set("LESS_EQUAL")


def _redraw() -> None:
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _start_drawing() -> None:
    global _handle
    if _handle is None and not bpy.app.background:
        _handle = bpy.types.SpaceView3D.draw_handler_add(_draw, (), "WINDOW", "POST_VIEW")


def stop_drawing() -> None:
    global _handle, _hover
    _hover = None
    if _handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle, "WINDOW")
        _handle = None


def _view_under(window, event):
    """(area, region, (x, y)) of the 3D view under the mouse; None over panels, headers and other editors. Read from
    the window, since the operator may have been started from the N-panel."""
    x, y = event.mouse_x, event.mouse_y
    for area in window.screen.areas:
        if area.type != "VIEW_3D":
            continue
        inside = [r for r in area.regions if r.x <= x < r.x + r.width and r.y <= y < r.y + r.height and r.width > 1]
        if inside and all(r.type == "WINDOW" for r in inside):  # panels lie on top of the view
            region = inside[-1]
            return area, region, (x - region.x, y - region.y)
    return None


def _on_a_button(view) -> bool:
    from bonsai.bim.module.simple import overlay

    return overlay.over(view[1], *view[2])


def leave() -> None:
    """Out of the wall again, from a button."""
    global is_running
    is_running = False
    _redraw()


class EditPanels(bpy.types.Operator):
    bl_idname = "bim.fork_curtain_wall_panels"
    bl_label = "Edit Panels"
    bl_description = (
        "Go into the curtain wall: click a panel to pick it, Shift-click for more, then change it with the buttons in "
        "the Curtain Wall panel. Esc or Tab goes out"
    )
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        from bonsai.bim.module.curtain_wall import operator

        if operator.active_wall(context) is None:
            cls.poll_message_set("Select a curtain wall made with this tool.")
            return False
        return True

    def invoke(self, context, event):
        global is_running
        from bonsai.bim.module.curtain_wall import operator

        if is_running:  # pressed again: go out
            is_running = False
            return {"FINISHED"}
        wall = operator.active_wall(context)
        if layout_of(wall) is None:
            self.report({"ERROR"}, "This curtain wall's settings can't be read.")
            return {"CANCELLED"}
        obj = tool.Ifc.get_object(wall)
        tool.Blender.select_and_activate_single_object(context, obj)
        self.wall_id, self.guid, self.ifc = wall.id(), wall.GlobalId, tool.Ifc.get()
        if _state().picked_wall != wall.id():
            pick(wall, [])
        is_running = True
        _start_drawing()
        context.window_manager.modal_handler_add(self)
        context.workspace.status_text_set(
            "Click a panel   |   Shift: add or remove   |   A: all   |   Esc, Enter or Tab: done"
        )
        _redraw()
        return {"RUNNING_MODAL"}

    def _wall(self):
        """The wall, looked up anew: undo gives other entities and objects."""
        if tool.Ifc.get() is not self.ifc:
            return None, None
        try:
            wall = self.ifc.by_id(self.wall_id)
        except RuntimeError:
            return None, None
        if not wall.is_a("IfcCurtainWall") or wall.GlobalId != self.guid:
            return None, None
        return wall, tool.Ifc.get_object(wall)

    def _leave(self, context):
        global is_running
        is_running = False
        pick(None, [])
        stop_drawing()
        context.workspace.status_text_set(None)
        _redraw()
        return {"FINISHED"}

    def modal(self, context, event):
        global _hover
        wall, obj = self._wall()
        if not is_running or wall is None or obj is None or context.mode != "OBJECT":
            return {"PASS_THROUGH"} | self._leave(context)
        active = context.view_layer.objects.active
        if active is not None and active != obj and active.select_get():
            if (
                builder.host_of(tool.Ifc.get_entity(active)) != wall
            ):  # something else was selected, e.g. in the Outliner
                return {"PASS_THROUGH"} | self._leave(context)
        view = _view_under(context.window, event)
        if view is None:
            if _hover is not None:
                _hover = None
                _redraw()
            return {"PASS_THROUGH"}
        if event.type in {"MOUSEMOVE", "LEFTMOUSE"} and _on_a_button(view):  # Simple's card with what the panes can be
            if _hover is not None:
                _hover = None
                _redraw()
            return {"PASS_THROUGH"}
        if event.type in NAVIGATION or event.ctrl and event.type in {"Z", "S", "Y"}:
            return {"PASS_THROUGH"}
        if event.type in {"ESC", "TAB", "RET", "NUMPAD_ENTER"}:
            return self._leave(context) if event.value == "PRESS" else {"RUNNING_MODAL"}
        if event.type == "A" and event.value == "PRESS":
            pick(wall, [] if event.alt else [p.key for p in layout_of(wall).parts if p.grid])
            _redraw()
        elif event.type in {"MOUSEMOVE", "LEFTMOUSE"}:
            area, region, point = view
            key = self._key_under(wall, obj, area, region, point)
            now = (wall.id(), key) if key else None
            if now != _hover:
                _hover = now
                _redraw()
            if event.type == "LEFTMOUSE" and event.value == "PRESS":
                keys = picked(wall)
                if event.shift:
                    keys = [k for k in keys if k != key] if key in keys else [*keys, *([key] if key else [])]
                else:
                    keys = [key] if key else []
                pick(wall, keys)
                _redraw()
        return {"RUNNING_MODAL"}  # the rest (X, G ...) would act on the whole wall

    @staticmethod
    def _key_under(wall, obj, area, region, point):
        layout, region_3d = layout_of(wall), area.spaces.active.region_3d
        if layout is None or region_3d is None:
            return None
        origin = view3d_utils.region_2d_to_origin_3d(region, region_3d, point)
        direction = view3d_utils.region_2d_to_vector_3d(region, region_3d, point)
        if not region_3d.is_perspective:  # an orthographic view's origin can lie in front of the wall
            origin = origin - direction * 10000
        inverse = obj.matrix_world.inverted_safe()
        if not region_3d.is_perspective and abs(direction.z) > 0.999:
            camera = bpy.context.scene.camera
            if region_3d.view_perspective == "CAMERA" and camera is not None:  # a plan: where it is cut
                origin.z = camera.matrix_world.translation.z
            metre_per_px = 2.0 / (abs(region_3d.window_matrix[0][0]) * max(region.width, 1))
            return pane_from_above(layout, inverse @ origin, NEAR_PX * metre_per_px + BESIDE)
        return pane_at(layout, inverse @ origin, inverse.to_3x3() @ direction)


def tab_into_wall(context) -> bool:
    """Tab on a curtain wall of this tool goes into its panels: editing its mesh would be lost at the next change."""
    from bonsai.bim.module.curtain_wall import operator

    obj = context.active_object
    if obj is None or context.selected_objects != [obj]:
        return False
    element = tool.Ifc.get_entity(obj)
    if element is None or not element.is_a("IfcCurtainWall") or operator.active_wall(context) is None:
        return False
    bpy.ops.bim.fork_curtain_wall_panels("INVOKE_DEFAULT")
    return True


@bpy.app.handlers.persistent
def _loaded(*_args) -> None:
    global is_running
    is_running = False
    _layouts.clear()
    stop_drawing()


def register():
    bpy.app.handlers.load_pre.append(_loaded)


def unregister():
    _loaded()
    if _loaded in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_loaded)
