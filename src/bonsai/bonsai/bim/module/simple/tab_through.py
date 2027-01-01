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
"""Tab steps through everything under the pointer: what lies behind, beside or on top of something else. Each press
selects the next one, so nothing has to be confirmed; a small label tells which one it is, and of how many. Shift Tab
goes back. Only where Simple is: elsewhere Tab edits the shape, as in Blender (fork).

What is under the pointer: thin things (symbols, dimensions, texts) first, then doors and windows in a cut wall, then
what the drawing cuts, and then what a ray meets, from the front to the back."""

import time

import bpy
import numpy as np
from bpy_extras.view3d_utils import location_3d_to_region_2d, region_2d_to_origin_3d, region_2d_to_vector_3d

import bonsai.tool as tool

NEAR_PX = 8.0
SAME_PLACE_PX = 6.0
MOST_HITS = 40
SHOWN_FOR = 4.0  # s

_found: list[str] = []
_at: tuple[float, float] = (-1e6, -1e6)
_number = 0
_when = 0.0


def _line_distance(points: np.ndarray, edges: np.ndarray, mouse: np.ndarray) -> float:
    a, b = points[edges[:, 0]], points[edges[:, 1]]
    way = b - a
    part = np.clip(((mouse - a) * way).sum(axis=1) / np.maximum((way**2).sum(axis=1), 1e-12), 0, 1)
    return float(np.linalg.norm(a + way * part[:, None] - mouse, axis=1).min())


def is_inside(points: np.ndarray, edges: np.ndarray, mouse: np.ndarray) -> bool:
    """Is the pointer within these closed outlines? In a hole of them it is not."""
    a, b = points[edges[:, 0]], points[edges[:, 1]]
    over = (a[:, 1] > mouse[1]) != (b[:, 1] > mouse[1])
    with np.errstate(divide="ignore", invalid="ignore"):
        x = a[:, 0] + (mouse[1] - a[:, 1]) * (b[:, 0] - a[:, 0]) / (b[:, 1] - a[:, 1])
    return int((over & (x > mouse[0])).sum()) % 2 == 1


def _seen(context, points: np.ndarray) -> np.ndarray | None:
    """Places in the world as pixels. None if one of them is behind the eye."""
    matrix = np.array(context.region_data.perspective_matrix)
    seen = points @ matrix[:, :3].T + matrix[:, 3]
    if (seen[:, 3] <= 1e-9).any():
        return None
    return (seen[:, :2] / seen[:, 3:] + 1) * 0.5 * (context.region.width, context.region.height)


def _outline(obj) -> tuple[np.ndarray, np.ndarray] | None:
    """The lines of an object without faces."""
    data = obj.data
    if obj.type == "MESH" and not len(data.polygons) and len(data.edges):
        points = np.empty(len(data.vertices) * 3)
        data.vertices.foreach_get("co", points)
        edges = np.empty(len(data.edges) * 2, dtype=int)
        data.edges.foreach_get("vertices", edges)
        return points.reshape(-1, 3), edges.reshape(-1, 2)
    if obj.type == "CURVE":
        points, edges = [], []
        for spline in data.splines:
            of = spline.bezier_points if spline.type == "BEZIER" else spline.points
            edges += [(len(points) + i, len(points) + i + 1) for i in range(len(of) - 1)]
            points += [tuple(p.co)[:3] for p in of]
        if edges:
            return np.array(points, dtype=float), np.array(edges)
    return None


def _thin(context, mouse: np.ndarray, others: float = NEAR_PX) -> list[bpy.types.Object]:
    """Lines and texts near the pointer. ``others``: how near those that are not the drawing's own must be."""
    near = []
    for obj in context.visible_objects:
        if obj.library or obj.type not in {"MESH", "CURVE", "EMPTY"} or not tool.Ifc.get_entity(obj):
            continue
        if obj.type == "EMPTY":  # a text, a block, the place of a storey
            at = location_3d_to_region_2d(context.region, context.region_data, obj.matrix_world.translation)
            far = float(np.linalg.norm(np.array(at) - mouse)) if at else 1e9
        else:
            if (lines := _outline(obj)) is None:
                continue
            matrix = np.array(obj.matrix_world)
            seen = _seen(context, lines[0] @ matrix[:3, :3].T + matrix[:3, 3])
            far = _line_distance(seen, lines[1], mouse) if seen is not None else 1e9
        if far <= NEAR_PX and (far <= others or tool.Ifc.get_entity(obj).is_a("IfcAnnotation")):
            near.append((far, obj))
    return [obj for _far, obj in sorted(near, key=lambda n: n[0])]


def _cut(context, event, mouse: np.ndarray) -> list[bpy.types.Object]:
    """What an open drawing cuts here."""
    from bonsai.bim.module.drawing import fork_cut_near
    from bonsai.bim.module.drawing.data import DecoratorData
    from bonsai.bim.module.model import plan_host

    if context.region_data.view_perspective != "CAMERA":
        return []
    found = []
    if (at := plan_host.wall_at(context, event)) is not None:
        found.append(at[0])
    for element_id in fork_cut_near.near(context, event, DecoratorData.cut_cache, DecoratorData.fill_cache):
        verts, edges = DecoratorData.cut_cache.get(element_id, (False, False))
        element = tool.Ifc.get_entity_by_id(element_id)
        obj = tool.Ifc.get_object(element) if element and verts and edges else None
        if obj is None or not obj.visible_get():
            continue
        seen = _seen(context, np.asarray(verts, dtype=float))
        if seen is None:
            continue
        lines = np.asarray(edges, dtype=int)
        inside = is_inside(seen, lines, mouse)
        if inside or _line_distance(seen, lines, mouse) <= NEAR_PX:
            found.append(obj)
    return found


def _through(context, event) -> list[bpy.types.Object]:
    """What a ray meets, from the front to the back. Linked files are not ours to select."""
    mouse = (event.mouse_region_x, event.mouse_region_y)
    origin = region_2d_to_origin_3d(context.region, context.region_data, mouse)
    way = region_2d_to_vector_3d(context.region, context.region_data, mouse)
    origin = tool.Raycast.from_camera(context.region_data, origin, way)
    depsgraph, found = context.evaluated_depsgraph_get(), []
    for _ in range(MOST_HITS):
        hit, place, _normal, _index, obj, _matrix = tool.Raycast.visible_ray_cast(context, depsgraph, origin, way)
        if not hit or obj is None:
            break
        obj = obj.original
        if not obj.library and tool.Ifc.get_entity(obj) and obj.visible_get():
            found.append(obj)
        origin = place + way * 0.0005
    return found


def under(context, event) -> list[bpy.types.Object]:
    from . import pick_in_plan

    mouse = np.array((event.mouse_region_x, event.mouse_region_y), dtype=float)
    door = pick_in_plan.filling_at(context, event)
    found = [door] if door else []
    found += _thin(context, mouse) + _cut(context, event, mouse) + _through(context, event)
    return [o for o in dict.fromkeys(found) if not o.hide_select]


def _still_here(event) -> bool:
    far = max(abs(event.mouse_region_x - _at[0]), abs(event.mouse_region_y - _at[1]))
    return bool(_found) and far <= SAME_PLACE_PX and all(name in bpy.data.objects for name in _found)


class TabThrough(bpy.types.Operator):
    bl_idname = "bim.fork_simple_tab_through"
    bl_label = "Next Object Here"
    bl_description = "Select the next object under the pointer. Shift: the one before"
    bl_options = {"INTERNAL", "UNDO"}

    back: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        from . import card, modes

        if context.mode != "OBJECT" or context.region is None or context.region.type != "WINDOW" or card.typing:
            return False
        return bool(modes.mode_of(context.workspace)) and tool.Ifc.get() is not None and not _in_items()

    def invoke(self, context, event):
        global _found, _at, _number, _when
        chosen = context.active_object if context.selected_objects else None
        if not _still_here(event):
            _found = [obj.name for obj in under(context, event)]
            _at = (event.mouse_region_x, event.mouse_region_y)
        if not _found:
            self.report({"INFO"}, "Nothing here to select")
            return {"CANCELLED"}
        if chosen and chosen.select_get() and chosen.name in _found:  # a click has chosen one already: the next
            _number = (_found.index(chosen.name) + (-1 if self.back else 1)) % len(_found)
        else:
            _number = len(_found) - 1 if self.back else 0
        tool.Blender.select_and_activate_single_object(context, bpy.data.objects[_found[_number]])
        _when = time.monotonic()
        if not bpy.app.timers.is_registered(_redraw):
            bpy.app.timers.register(_redraw, first_interval=SHOWN_FOR + 0.1)
        context.area.tag_redraw()
        return {"FINISHED"}


def takes(context, event) -> bool:
    """Is this press of Tab ours? Not when a block or a glazed wall was clicked: Tab goes into those, as always. One
    that Tab itself came to is stepped past."""
    if event.type != "TAB" or event.value != "PRESS" or not bpy.ops.bim.fork_simple_tab_through.poll():
        return False
    chosen = context.active_object if len(context.selected_objects) == 1 else None
    if chosen is None or _still_here(event):
        return True
    from bonsai.bim.module.block import guard
    from bonsai.bim.module.curtain_wall import operator as curtain_wall

    in_block = guard.is_protected(chosen) or (
        chosen.get("bim_block_role") in guard.ANCHOR_ROLES and not guard.is_being_edited(chosen)
    )
    element = tool.Ifc.get_entity(chosen)
    is_glazed = element is not None and element.is_a("IfcCurtainWall") and curtain_wall.active_wall(context) is not None
    return not in_block and not is_glazed


def _in_items() -> bool:
    return tool.Geometry.get_geometry_props().mode == "ITEM"


def _redraw() -> float | None:
    if (left := _when + SHOWN_FOR - time.monotonic()) > 0:
        return left + 0.1
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()
    return None


def draw(s, context) -> None:
    """Which one it is, beside the pointer, while one steps."""
    from . import overlay

    if not _found or time.monotonic() - _when > SHOWN_FOR or _number >= len(_found):
        return
    obj = bpy.data.objects.get(_found[_number])
    if obj is None or not obj.select_get() or (element := tool.Ifc.get_entity(obj)) is None:
        return
    u, size = s.u, 11 * s.u
    kind = element.is_a()[3:]
    name = element.Name if element.Name and element.Name != kind else ""
    count = f"{_number + 1} of {len(_found)}" + ("  Tab: next" if len(_found) > 1 else "")
    parts = [(kind, overlay.TEXT), (overlay._short(name, size, 220 * u), overlay.TEXT), (count, overlay.DIM)]
    parts = [(text, colour, overlay._width(text, size)) for text, colour in parts if text]
    wide = sum(p[2] for p in parts) + 10 * u * (len(parts) - 1) + 24 * u
    x = min(max(_at[0] - wide - 14 * u, 6 * u), context.region.width - wide - 6 * u)
    y = _at[1] + 14 * u
    overlay._card(x, y, x + wide, y + 26 * u, overlay.CARD, 7 * u)
    x += 12 * u
    for text, colour, width in parts:
        overlay._write(text, x, y + 9 * u, size, colour)
        x += width + 10 * u
