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

"""'Why can't I see it?' and 'Show Hidden' (fork, batch 7a-4, 2026-12-21).

Many things hide an element: its own hide flags, a hidden storey, Hide IFC Class / Hide / Isolate / BCF viewpoints
in linked models, the Work Area, the plan-drawing 2D swap, a clip box, Bonsai's clipping planes, local view.
The user cannot tell which one, so this module asks each of them. Checkers are registered in a list:
**every new hiding feature must register one here** (memory note), otherwise the answer is incomplete; the answer
always ends with a short list of what else to look at.

A reason may carry a fix that undoes only that one cause; causes that belong to a drawing are explained only.
'Show Hidden' draws the outline boxes of hidden building elements in magenta through everything, without
unhiding anything (no depsgraph cost). Nothing is written to the IFC.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Optional

import bpy
import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.project import hidden_list, link_storeys, link_visibility


@dataclass
class Target:
    """What the user asks about: an element of the open IFC (obj may be None) or of a linked model."""

    guid: str
    label: str = ""
    obj: Optional[bpy.types.Object] = None
    element: object = None
    link: object = None  # project prop Link
    handle: Optional[bpy.types.Object] = None
    chunk: Optional[bpy.types.Object] = None
    index: int = -1

    @property
    def is_linked(self) -> bool:
        return self.link is not None


@dataclass
class Reason:
    text: str
    fix: str = ""  # key into FIXES; empty = explanation only
    fix_label: str = ""
    args: dict = field(default_factory=dict)


Checker = Callable[[Target, bpy.types.Context], Optional[Reason]]
_checkers: list[tuple[str, Checker]] = []
FIXES: dict[str, Callable[[bpy.types.Context, Target, dict], str]] = {}


def register_checker(name: str, fn: Checker) -> None:
    """Add a checker (name, fn(target, context) -> Reason or None). Re-registering a name replaces it."""
    for i, (n, _) in enumerate(_checkers):
        if n == name:
            _checkers[i] = (name, fn)
            return
    _checkers.append((name, fn))


def register_fix(key: str, fn: Callable[[bpy.types.Context, Target, dict], str]) -> None:
    FIXES[key] = fn


FALLBACK = (
    "If none of these fits: the element may be outside the view (Frame it), inside another element, "
    "filtered by a drawing (Include/Exclude, phase), or not exported with 3D geometry."
)


# --- finding the target ---------------------------------------------------------------------------


def find_target(guid: str) -> Optional[Target]:
    guid = guid.strip()
    if not guid:
        return None
    ifc_file = tool.Ifc.get()
    if ifc_file is not None:
        try:
            element = ifc_file.by_guid(guid)
        except RuntimeError:
            element = None
        if element is not None:
            obj = tool.Ifc.get_object(element)
            return Target(guid, _element_label(element), obj=obj, element=element)
    for link in tool.Project.get_project_props().links:
        handle = tool.Project.get_link_empty_handle(link)
        if not link.is_loaded or handle is None or handle.instance_collection is None:
            continue
        hit = link_visibility._entry(link, handle)["lookup"].get(guid)
        if hit:
            chunk, index = hit
            return Target(guid, f"{guid} in {_link_name(link)}", link=link, handle=handle, chunk=chunk, index=index)
    # in a link that is not loaded, or without geometry
    for link in tool.Project.get_project_props().links:
        if not link.is_loaded:
            return Target(guid, guid, link=link)
    return Target(guid, guid)


def target_from_selection(context) -> Optional[str]:
    """GlobalId of the queried linked element, else of the active object."""
    props = tool.Project.get_project_props()
    if props.queried_guid:
        return props.queried_guid
    if guid := hidden_list.queried(context.scene):  # an element of the open model
        return guid
    obj = context.active_object
    element = tool.Ifc.get_entity(obj) if obj else None
    return getattr(element, "GlobalId", None) if element is not None else None


def _link_name(link) -> str:
    return os.path.basename(link.filepath.replace("\\", "/")) or link.name or "the link"


def _element_label(element) -> str:
    name = getattr(element, "Name", None) or ""
    return f"{element.is_a()} {name}".strip()


def diagnose(target: Target, context) -> list[Reason]:
    reasons = []
    for name, fn in _checkers:
        try:
            reason = fn(target, context)
        except Exception as e:  # one broken checker must not hide the others' answers
            print(f"[Visibility] checker {name} failed: {e!r}")
            continue
        if reason is not None:
            reasons.append(reason)
    return reasons


# --- geometry helpers -----------------------------------------------------------------------------


def world_points(target: Target) -> Optional[np.ndarray]:
    """World-space points of the target's geometry (bounding box corners for own objects, vertices for a linked
    element), or None."""
    if target.obj is not None:
        m = np.array(target.obj.matrix_world)
        corners = np.array([list(c) + [1.0] for c in target.obj.bound_box])
        return (m @ corners.T).T[:, :3]
    if target.chunk is not None and target.handle is not None:
        indices = link_visibility._element_verts(target.chunk, [target.index])
        if not indices:
            return None
        co = np.empty(len(target.chunk.data.vertices) * 3)
        target.chunk.data.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3)[indices]
        m = np.array(target.handle.matrix_world) @ np.array(target.chunk.matrix_world)
        return (m @ np.c_[co, np.ones(len(co))].T).T[:, :3]
    return None


def _all_outside(points: np.ndarray, planes) -> bool:
    """True when every point lies outside at least one common plane (a, b, c, d; kept side >= 0)."""
    for a, b, c, d in planes:
        if np.all(points @ np.array([a, b, c]) + d < -1e-6):
            return True
    return False


# --- checkers: own elements -------------------------------------------------------------------------


def _check_loaded(target: Target, context) -> Optional[Reason]:
    if target.is_linked:
        if not target.link.is_loaded:
            return Reason(f"The linked model {_link_name(target.link)} is not loaded.")
        if target.chunk is None:
            return Reason("The linked model has no 3D geometry for this element (it may only have 2D or no shape).")
        return None
    if target.element is None:
        return Reason("No element with this GlobalId in the open model or in a loaded link.")
    if target.obj is None:
        return Reason("The element has no object in Blender (not loaded, or it has no 3D geometry).")
    return None


def _check_object_hidden(target: Target, context) -> Optional[Reason]:
    obj = target.obj
    if obj is None or obj.name not in context.view_layer.objects:
        return None
    if obj.hide_viewport:
        return Reason("The object is disabled in viewports (monitor icon in the Outliner).", "show_object", "Show It")
    if obj.hide_get():
        return Reason("The object is hidden (H, Hide IFC Class, Isolate or a saved view).", "show_object", "Show It")
    return None


def _storey_of_collection(col) -> Optional[str]:
    obj = bpy.data.objects.get(col.name)
    element = tool.Ifc.get_entity(obj) if obj else None
    if element is not None and element.is_a("IfcBuildingStorey"):
        return element.Name or col.name
    return None


def _layer_collection_path(layer_col, target_col, path=()):
    if layer_col.collection == target_col:
        return path + (layer_col,)
    for child in layer_col.children:
        found = _layer_collection_path(child, target_col, path + (layer_col,))
        if found:
            return found
    return None


def _check_collection(target: Target, context) -> Optional[Reason]:
    obj = target.obj
    if obj is None:
        return None
    root = context.view_layer.layer_collection
    for col in obj.users_collection:
        path = _layer_collection_path(root, col)
        if not path:
            continue
        for lc in path[1:]:
            storey = _storey_of_collection(lc.collection)
            if lc.exclude:
                return Reason(
                    f"The collection {lc.collection.name} is excluded from the view layer.",
                    "include_collection",
                    "Include It",
                    {"name": lc.collection.name},
                )
            if lc.collection.hide_viewport or lc.hide_viewport:
                if storey:
                    return Reason(
                        f"The storey {storey} is hidden (Storey Visibility).",
                        "show_collection",
                        "Show Storey",
                        {"name": lc.collection.name},
                    )
                return Reason(
                    f"The collection {lc.collection.name} is hidden.",
                    "show_collection",
                    "Show It",
                    {"name": lc.collection.name},
                )
    return None


def _check_local_view(target: Target, context) -> Optional[Reason]:
    space = context.space_data
    if space is None or getattr(space, "type", "") != "VIEW_3D" or space.local_view is None:
        return None
    obj = target.obj or target.handle
    if obj is not None and not obj.local_view_get(space):
        return Reason("This 3D view is in Local View (numpad /) without it.", "exit_local_view", "Leave Local View")
    return None


def _check_clip_box(target: Target, context) -> Optional[Reason]:
    planes = tool.ClipBox.get_active_planes()
    if not planes:
        return None
    points = world_points(target)
    if points is not None and len(points) and _all_outside(points, planes):
        return Reason("It lies outside the active clip box.", "disable_clip_box", "Turn Clip Box Off")
    return None


def _check_clipping_planes(target: Target, context) -> Optional[Reason]:
    normals = tool.Project.get_clipping_planes_normals()
    if not normals:
        return None
    points = world_points(target)
    if points is None or not len(points):
        return None
    for origin, normal in normals:
        o, n = np.array(origin), np.array(normal)
        if np.all((points - o) @ n < 0):
            return Reason("A clipping plane cuts it away.", "", "")
    return None


# --- checkers: linked elements ------------------------------------------------------------------------


def _check_link_handle(target: Target, context) -> Optional[Reason]:
    if not target.is_linked or target.handle is None:
        return None
    spec = link_visibility.current()
    if spec["only"] is not None and (spec["only_scope"] is None or target.link.filepath in spec["only_scope"]):
        return None  # isolation hides the handle on purpose; the isolation checker answers
    if target.handle.hide_get() or target.handle.hide_viewport:
        return Reason(
            f"The linked model {_link_name(target.link)} is hidden.", "show_object", "Show Link", {"handle": True}
        )
    return None


def _check_link_spec(target: Target, context) -> Optional[Reason]:
    if not target.is_linked:
        return None
    spec = link_visibility.current()
    if target.guid in spec["hidden"]:
        return Reason(
            "It is hidden in the linked model (Hide, Hide IFC Class or a BCF viewpoint).", "unhide_linked", "Show It"
        )
    if spec["only"] is not None and target.guid not in spec["only"]:
        if spec["only_scope"] is None or target.link.filepath in spec["only_scope"]:
            return Reason(
                "Only other elements are shown (Hide All Except / a BCF viewpoint).", "add_to_isolation", "Show It Too"
            )
    return None


def _check_work_area(target: Target, context) -> Optional[Reason]:
    if not target.is_linked or target.chunk is None or link_visibility.get_area() is None:
        return None
    if target.chunk.as_pointer() in link_visibility._area_hidden:
        return Reason(
            "It lies outside the Work Area (Link Speed). Clearing the Work Area makes moving slower again.",
            "clear_work_area",
            "Clear Work Area",
        )
    return None


def _check_2d_swap(target: Target, context) -> Optional[Reason]:
    if not target.is_linked or target.chunk is None or target.handle is None:
        return None
    entry = link_visibility._entry(target.link, target.handle)
    storey = entry["plan_3d"].get(target.chunk)
    if storey and storey in set(target.handle.get("bim_2d_swapped_storeys") or ()):
        return Reason(f"A plan drawing is active: on {storey} the linked model shows its 2D plan symbols instead.")
    return None


def _check_link_storey(target: Target, context) -> Optional[Reason]:
    if not target.is_linked or target.chunk is None or target.handle is None:
        return None
    root = target.handle.instance_collection
    parents = {}
    stack = [root]
    while stack:
        c = stack.pop()
        for child in c.children:
            parents[child] = c
            stack.append(child)
    for c in target.chunk.users_collection:
        while c is not None and c is not root:
            if link_storeys.is_hidden(target.handle, c) and not c.name.endswith(" (2D)"):
                return Reason(f"The storey {c.name} of the linked model is hidden (Storey Visibility).")
            c = parents.get(c)
    return None


def _check_plan_floor(target: Target, context) -> Optional[Reason]:
    """A plan leaves out the doors and windows of the storeys below it."""
    from bonsai.bim.module.cad2 import plan_floor

    camera, element = context.scene.camera, target.element
    drawing = tool.Ifc.get_entity(camera) if camera else None
    if target.obj is None or element is None or drawing is None or drawing.ObjectType != "DRAWING":
        return None
    if plan_floor.without_those_below(camera, {element}):
        return None
    return Reason(
        f"The plan {drawing.Name} shows the doors and windows of its own floor; this one is on a storey below."
    )


def _check_unmaskable(target: Target, context) -> Optional[Reason]:
    if not target.is_linked or target.chunk is None:
        return None
    if target.guid in link_visibility.current()["hidden"] and target.chunk.data.users > 1:
        return Reason("Note: this element shares its mesh with others, so it cannot be hidden alone; it stays visible.")
    return None


for _name, _fn in (
    ("loaded", _check_loaded),
    ("object", _check_object_hidden),
    ("collection", _check_collection),
    ("local_view", _check_local_view),
    ("link_handle", _check_link_handle),
    ("link_spec", _check_link_spec),
    ("link_storey", _check_link_storey),
    ("work_area", _check_work_area),
    ("plan_2d", _check_2d_swap),
    ("plan_floor", _check_plan_floor),
    ("clip_box", _check_clip_box),
    ("clipping_planes", _check_clipping_planes),
    ("unmaskable", _check_unmaskable),
):
    register_checker(_name, _fn)


# --- fixes ----------------------------------------------------------------------------------------------


def _fix_show_object(context, target: Target, args: dict) -> str:
    obj = target.handle if args.get("handle") else target.obj
    obj.hide_viewport = False
    obj.hide_set(False)
    return f"{obj.name} shown."


def _fix_show_collection(context, target: Target, args: dict) -> str:
    col = bpy.data.collections.get(args["name"])
    if col is None:
        return "The collection no longer exists."
    col.hide_viewport = False
    path = _layer_collection_path(context.view_layer.layer_collection, col)
    if path:
        path[-1].hide_viewport = False
    return f"{col.name} shown."


def _fix_include_collection(context, target: Target, args: dict) -> str:
    col = bpy.data.collections.get(args["name"])
    path = _layer_collection_path(context.view_layer.layer_collection, col) if col else None
    if not path:
        return "The collection no longer exists."
    path[-1].exclude = False
    return f"{col.name} included."


def _fix_unhide_linked(context, target: Target, args: dict) -> str:
    spec = dict(link_visibility.current())
    spec["hidden"] = spec["hidden"] - {target.guid}
    link_visibility._commit(context, spec, "Show Element")
    return "Shown in the linked model."


def _fix_add_to_isolation(context, target: Target, args: dict) -> str:
    spec = dict(link_visibility.current())
    spec["only"] = spec["only"] | {target.guid}
    link_visibility._commit(context, spec, "Show Element Too")
    return "Added to what is shown."


def _fix_clear_work_area(context, target: Target, args: dict) -> str:
    link_visibility.set_area(context, None)
    return "Work Area cleared."


def _fix_disable_clip_box(context, target: Target, args: dict) -> str:
    tool.ClipBox.get_scene_props().enabled = False  # its update callback clears the viewport clip
    return "Clip box turned off."


def _fix_exit_local_view(context, target: Target, args: dict) -> str:
    bpy.ops.view3d.localview()
    return "Left Local View."


for _key, _fix in (
    ("show_object", _fix_show_object),
    ("show_collection", _fix_show_collection),
    ("include_collection", _fix_include_collection),
    ("unhide_linked", _fix_unhide_linked),
    ("add_to_isolation", _fix_add_to_isolation),
    ("clear_work_area", _fix_clear_work_area),
    ("disable_clip_box", _fix_disable_clip_box),
    ("exit_local_view", _fix_exit_local_view),
):
    register_fix(_key, _fix)


# --- results kept for the panel -------------------------------------------------------------------------

last_target: Optional[Target] = None
last_reasons: list[Reason] = []


def run(context, guid: str) -> tuple[Optional[Target], list[Reason]]:
    global last_target, last_reasons
    target = find_target(guid)
    last_target = target
    last_reasons = diagnose(target, context) if target else []
    return target, last_reasons


# --- Show Hidden overlay -------------------------------------------------------------------------------

_EDGES = ((0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7))
_handle = None
_batch = None
_shader = None
_dirty = True
COLOR = (1.0, 0.0, 1.0, 0.9)


def _box_lines(points: np.ndarray) -> list[tuple[float, float, float]]:
    lo, hi = points.min(axis=0), points.max(axis=0)
    c = [
        (lo[0], lo[1], lo[2]),
        (hi[0], lo[1], lo[2]),
        (hi[0], hi[1], lo[2]),
        (lo[0], hi[1], lo[2]),
        (lo[0], lo[1], hi[2]),
        (hi[0], lo[1], hi[2]),
        (hi[0], hi[1], hi[2]),
        (lo[0], hi[1], hi[2]),
    ]
    out = []
    for a, b in _EDGES:
        out += [c[a], c[b]]
    return out


def hidden_boxes(context) -> list[np.ndarray]:
    """Point sets of hidden building elements: own IfcElement occurrences (not openings and other features) whose
    object is not visible, and linked elements hidden by Hide / isolation."""
    out = []
    ifc_file = tool.Ifc.get()
    if ifc_file is not None:
        for element in ifc_file.by_type("IfcElement"):
            if element.is_a("IfcFeatureElement"):
                continue
            obj = tool.Ifc.get_object(element)
            if obj is None or obj.type != "MESH" or obj.name not in context.view_layer.objects:
                continue
            if not obj.visible_get():
                m = np.array(obj.matrix_world)
                corners = np.array([list(c) + [1.0] for c in obj.bound_box])
                out.append((m @ corners.T).T[:, :3])
    spec = link_visibility.current()
    if spec["hidden"] or spec["only"] is not None:
        for link, handle in link_visibility._loaded_links():
            entry = link_visibility._entry(link, handle)
            isolated = spec["only"] is not None and (spec["only_scope"] is None or link.filepath in spec["only_scope"])
            by_chunk = {}
            for guid, (chunk, index) in entry["lookup"].items():
                if guid in spec["hidden"] or (isolated and guid not in spec["only"]):
                    by_chunk.setdefault(chunk, []).append(index)
            for chunk, indices in by_chunk.items():
                out += _chunk_boxes(handle, chunk, indices)
    return out


def _chunk_boxes(handle, chunk, indices: list) -> list:
    """fork review 12-22: the hidden elements of one link chunk, reading the chunk's vertices once (was: two
    whole-chunk reads per hidden element, seconds of freeze for thousands of hidden elements)."""
    mesh = chunk.data
    co = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    m = np.array(handle.matrix_world) @ np.array(chunk.matrix_world)
    n_faces = len(mesh.polygons)
    corner_vert = None
    if len(mesh.loops) == 3 * n_faces and ".corner_vert" in mesh.attributes:
        corner_vert = np.empty(len(mesh.loops), dtype=np.int32)
        mesh.attributes[".corner_vert"].data.foreach_get("value", corner_vert)
        corner_vert = corner_vert.reshape(-1, 3)
        ends = np.asarray(chunk["guid_ids"], dtype=np.int64)
        starts = np.concatenate(([0], ends[:-1]))
    boxes = []
    for index in indices:
        if corner_vert is not None:
            verts = corner_vert[starts[index] : ends[index]].ravel()
        else:
            verts = link_visibility._element_verts(chunk, [index])
        if not len(verts):
            continue
        pts = co[verts]
        lo, hi = pts.min(axis=0), pts.max(axis=0)
        corners = np.array([[x, y, z, 1.0] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
        boxes.append((m @ corners.T).T[:, :3])
    return boxes


def invalidate() -> None:
    """Something hid or showed elements: rebuild the overlay on its next draw."""
    global _dirty
    _dirty = True


def _draw() -> None:
    global _batch, _shader, _dirty
    context = bpy.context
    if not getattr(context.scene, "BIMProjectProperties", None):
        return
    if _dirty or _batch is None:
        lines = []
        for points in hidden_boxes(context):
            lines += _box_lines(points)
        _shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        _batch = batch_for_shader(_shader, "LINES", {"pos": lines}) if lines else None
        _dirty = False
    if _batch is None:
        return
    region = context.region
    gpu.state.depth_test_set("NONE")
    gpu.state.blend_set("ALPHA")
    _shader.uniform_float("viewportSize", (region.width, region.height))
    _shader.uniform_float("lineWidth", 2.0)
    _shader.uniform_float("color", COLOR)
    _batch.draw(_shader)
    gpu.state.blend_set("NONE")


def set_overlay(on: bool) -> None:
    global _handle, _batch
    if on and _handle is None:
        invalidate()
        _handle = bpy.types.SpaceView3D.draw_handler_add(_draw, (), "WINDOW", "POST_VIEW")
    elif not on and _handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle, "WINDOW")
        _handle = None
        _batch = None
    for window in bpy.context.window_manager.windows if bpy.context.window_manager else []:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def overlay_on() -> bool:
    return _handle is not None


# --- operators and panel ---------------------------------------------------------------------------------


class BIM_OT_why_hidden(bpy.types.Operator):
    bl_idname = "bim.why_hidden"
    bl_label = "Why Can't I See It?"
    bl_description = (
        "Find out what hides the element: the GlobalId typed below, or else the queried linked element or the "
        "active object"
    )
    bl_options = {"REGISTER"}

    def execute(self, context):
        props = tool.Project.get_project_props()
        guid = props.why_hidden_guid.strip() or target_from_selection(context) or ""
        if not guid:
            self.report({"ERROR"}, "Type a GlobalId, query a linked element, or select an object first.")
            return {"CANCELLED"}
        props.why_hidden_guid = guid
        target, reasons = run(context, guid)
        if not reasons:
            self.report({"INFO"}, "Nothing hides it. It may be outside the view: use Frame It.")
        else:
            self.report({"INFO"}, reasons[0].text)
        return {"FINISHED"}


class BIM_OT_why_hidden_fix(bpy.types.Operator):
    bl_idname = "bim.why_hidden_fix"
    bl_label = "Fix"
    bl_description = "Undo only this cause; other hidden things stay hidden"
    bl_options = {"REGISTER", "UNDO"}

    index: bpy.props.IntProperty()

    def execute(self, context):
        if last_target is None or not (0 <= self.index < len(last_reasons)):
            return {"CANCELLED"}
        reason = last_reasons[self.index]
        fix = FIXES.get(reason.fix)
        if fix is None:
            return {"CANCELLED"}
        # fork review 12-22: the stored target holds Blender objects; after an undo or a link reload they are gone
        target = find_target(last_target.guid)
        if target is None:
            self.report({"WARNING"}, "The element is no longer found: run the check again.")
            return {"CANCELLED"}
        message = fix(context, target, reason.args)
        invalidate()
        run(context, last_target.guid)
        self.report({"INFO"}, message)
        return {"FINISHED"}


class BIM_OT_why_hidden_frame(bpy.types.Operator):
    bl_idname = "bim.why_hidden_frame"
    bl_label = "Frame It"
    bl_description = "Turn the 3D view to the element"
    bl_options = {"REGISTER"}

    def execute(self, context):
        target = find_target(last_target.guid) if last_target is not None else None  # fork review 12-22: fresh objects
        if target is None or (points := world_points(target)) is None or not len(points):
            self.report({"ERROR"}, "Nothing to frame.")
            return {"CANCELLED"}
        lo, hi = points.min(axis=0), points.max(axis=0)
        for area in context.screen.areas if context.screen else []:
            if area.type == "VIEW_3D":
                rv3d = area.spaces.active.region_3d
                rv3d.view_location = Vector(((lo + hi) / 2).tolist())
                rv3d.view_distance = max(2.0, float(np.linalg.norm(hi - lo)) * 1.5)
                area.tag_redraw()
        return {"FINISHED"}


class BIM_OT_toggle_show_hidden(bpy.types.Operator):
    bl_idname = "bim.toggle_show_hidden"
    bl_label = "Show Hidden"
    bl_description = (
        "Draw the outlines of hidden building elements in magenta, through everything. Nothing is unhidden. "
        "Press again to turn it off"
    )
    bl_options = {"REGISTER"}

    def execute(self, context):
        set_overlay(not overlay_on())
        return {"FINISHED"}


class BIM_PT_why_hidden(bpy.types.Panel):
    bl_label = "Why Can't I See It?"
    bl_idname = "BIM_PT_why_hidden"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None or len(tool.Project.get_project_props().links) > 0

    def draw(self, context):
        layout = self.layout
        props = tool.Project.get_project_props()
        row = layout.row(align=True)
        row.prop(props, "why_hidden_guid", text="", icon="VIEWZOOM", placeholder="GlobalId (or selection)")
        row.operator("bim.why_hidden", text="", icon="QUESTION")
        if last_target is not None and last_target.guid == props.why_hidden_guid.strip():
            box = layout.box()
            box.label(text=last_target.label or last_target.guid)
            if not last_reasons:
                box.label(text="Nothing hides it.", icon="CHECKMARK")
            for i, reason in enumerate(last_reasons):
                col = box.column(align=True)
                _wrap(col, reason.text, "HIDE_ON" if i == 0 else "DOT")
                if reason.fix:
                    col.operator("bim.why_hidden_fix", text=reason.fix_label or "Fix", icon="HIDE_OFF").index = i
            box.operator("bim.why_hidden_frame", icon="ZOOM_SELECTED")
            _wrap(box.column(align=True), FALLBACK, "INFO")
        on = overlay_on()
        layout.operator(
            "bim.toggle_show_hidden",
            text="Show Hidden" if not on else "Hide Outlines",
            icon="GHOST_ENABLED" if on else "GHOST_DISABLED",
            depress=on,
        )


def _wrap(layout, text: str, icon: str, width: int = 42) -> None:
    words, line, first = text.split(), "", True
    for word in words:
        if len(line) + len(word) + 1 > width and line:
            layout.label(text=line, icon=icon if first else "BLANK1")
            line, first = word, False
        else:
            line = f"{line} {word}".strip()
    if line:
        layout.label(text=line, icon=icon if first else "BLANK1")


classes = (
    BIM_OT_why_hidden,
    BIM_OT_why_hidden_fix,
    BIM_OT_why_hidden_frame,
    BIM_OT_toggle_show_hidden,
    BIM_PT_why_hidden,
)


def unregister() -> None:
    set_overlay(False)
