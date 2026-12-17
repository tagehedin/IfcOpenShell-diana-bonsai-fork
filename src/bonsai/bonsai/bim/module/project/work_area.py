# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Dion Moult <dion@thinkmoult.com>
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

"""Link Speed panel (diana-bonsai-fork, audit 2026-12 proposal 26): Lean links and Work Area.

Lean (lean_links.py): a per-link setting; switching it rebuilds the link's cache in the background.

Work Area: a plan rectangle around the selected objects plus a margin. Linked pieces (chunks) lying
completely outside it are switched off whole (hide_viewport, which also frees their GPU data), so the
viewport draws less on every redraw. The state and the switching live in link_visibility.py (its
_apply), so storey/element hiding, isolation, the plan-drawing 2D swap, link reloads, save/reopen and
the simplified navigation model all agree with it. It is not an undo step, and BCF viewpoints never
carry it (link_visibility.area_hides).

Measured (memory feature_lean_links_work_area): hiding objects does NOT make moving things cheaper,
Blender keeps hidden objects in its dependency graph. Only Lean does that. The Work Area saves drawing
(GPU) time, which can't be measured headless; Martin tests it on the laptop.
"""

from __future__ import annotations

import contextlib
from typing import Optional

import bpy
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.project import lean_links, link_visibility

_pieces_cache: dict[int, int] = {}


def _pieces(link) -> Optional[int]:
    """Number of objects (pieces) a loaded link puts in the scene; None when not loaded."""
    if not link.is_loaded:
        return None
    handle = tool.Project.get_link_empty_handle(link)
    col = handle.instance_collection if handle else None
    if col is None:
        return None
    key = col.as_pointer()
    if key not in _pieces_cache:
        if len(_pieces_cache) > 64:
            _pieces_cache.clear()
        _pieces_cache[key] = sum(1 for o in col.all_objects if o.type == "MESH")
    return _pieces_cache[key]


def _wrap(layout, text: str, width: int, icon: str = "NONE") -> None:
    chars = max(20, int(width / 7))
    words, line, first = text.split(), "", True
    col = layout.column(align=True)
    for word in words:
        if len(line) + len(word) + 1 > chars and line:
            col.label(text=line, icon=icon if first else "BLANK1" if icon != "NONE" else "NONE")
            line, first = word, False
        else:
            line = f"{line} {word}".strip()
    if line:
        col.label(text=line, icon=icon if first else "BLANK1" if icon != "NONE" else "NONE")


# --- operators ----------------------------------------------------------------------------------


class BIM_OT_set_link_lean(bpy.types.Operator):
    bl_idname = "bim.set_link_lean"
    bl_label = "Lean Link"
    bl_description = (
        "Lean: the link's cache merges its elements into a few large pieces per storey, so moving and editing "
        "stay fast while the link is shown. Picking, hiding and clash detection still work per element. "
        "Switching rebuilds the link's cache in the background"
    )
    bl_options = {"REGISTER"}

    link_index: bpy.props.IntProperty(default=-1)
    lean: bpy.props.BoolProperty(default=True)

    def execute(self, context):
        from bonsai.bim.module.project.link_jobs import LinkJobs

        props = tool.Project.get_project_props()
        if not (0 <= self.link_index < len(props.links)):
            self.report({"ERROR"}, "Choose a link first.")
            return {"CANCELLED"}
        link = props.links[self.link_index]
        name = link.name.replace("\\", "/").rsplit("/", 1)[-1]
        path = _ifc_path(link)
        if lean_links.wanted(path) == self.lean:
            return {"FINISHED"}
        if not bpy.app.background and LinkJobs.is_busy(link.filepath):
            self.report({"WARNING"}, f"'{name}' is being reloaded. Switch it when that has finished.")
            return {"CANCELLED"}
        lean_links.request(path, self.lean)
        mode = "Lean" if self.lean else "normal"
        if not bpy.app.background:
            LinkJobs.queue([self.link_index])  # loaded or not: the cache is rebuilt in the background
            self.report({"INFO"}, f"'{name}' is rebuilt as {mode} in the background. Keep working.")
            return {"FINISHED"}
        if not link.is_loaded:
            self.report({"INFO"}, f"'{name}' is made {mode} when it is next loaded.")
            return {"FINISHED"}
        return bpy.ops.bim.reload_link(link_index=self.link_index) or {"FINISHED"}


def _ifc_path(link) -> str:
    try:
        return tool.Ifc.resolve_uri(link.filepath)
    except Exception:
        return link.filepath


def _selection_area(context, margin: float) -> Optional[tuple[float, float, float, float]]:
    xs, ys = [], []
    for obj in context.selected_objects:
        if obj.library is not None:
            continue
        if obj.type in {"MESH", "CURVE", "EMPTY", "FONT", "SURFACE", "META", "LATTICE", "POINTCLOUD", "CURVES"}:
            if obj.type == "EMPTY" and obj.instance_type == "COLLECTION":
                continue  # a link handle: its box would be the whole linked model
            for corner in obj.bound_box:
                p = obj.matrix_world @ Vector(corner)
                xs.append(p.x)
                ys.append(p.y)
    if not xs:
        return None
    return (min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin)


@contextlib.contextmanager
def suspended(context):
    """Clear the Work Area for the duration of a drawing, then set it again (review WA-2: drawings read what is
    shown, so a drawing made with a Work Area on silently missed the linked pieces it switched off). Costs two
    switches (measured ~0.15-0.25 s each on 821 normal pieces, negligible with Lean links). Nested use is free."""
    area = link_visibility.get_area()
    if area is None:
        yield
        return
    print("[Links] Work Area cleared while the drawing is made, so no linked content is left out")
    link_visibility.set_area(context, None)
    try:
        yield
    finally:
        try:
            link_visibility.set_area(context, area)
        except Exception as e:  # never let restoring a view setting fail the drawing
            print(f"[Links] Could not set the Work Area again after the drawing: {e!r}")


class BIM_OT_set_work_area(bpy.types.Operator):
    bl_idname = "bim.set_work_area"
    bl_label = "Work Area From Selection"
    bl_description = (
        "Show linked models only around the selected objects (plus the margin), seen from above. Linked pieces "
        "outside are switched off, so the view draws less. Your own model is not affected"
    )
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        if not any(link.is_loaded for link in tool.Project.get_project_props().links):
            cls.poll_message_set("Load a link first.")
            return False
        if not context.selected_objects:
            cls.poll_message_set("Select the objects you are working on first.")
            return False
        return True

    def execute(self, context):
        props = tool.Project.get_project_props()
        area = _selection_area(context, props.work_area_margin)
        if area is None:
            self.report({"ERROR"}, "Select objects of your own model, not a whole link.")
            return {"CANCELLED"}
        stats = link_visibility.set_area(context, area)
        hidden, shown = stats.get("area_hidden", 0), stats.get("shown", 0)
        if not shown:
            self.report({"WARNING"}, "No linked piece lies inside the Work Area. Clear it to see the links again.")
        else:
            self.report({"INFO"}, f"Work Area set: {shown} linked pieces shown, {hidden} switched off.")
        _tag_redraw(context)
        return {"FINISHED"}


class BIM_OT_clear_work_area(bpy.types.Operator):
    bl_idname = "bim.clear_work_area"
    bl_label = "Clear Work Area"
    bl_description = "Show the whole linked models again"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        if link_visibility.get_area() is None:
            cls.poll_message_set("No Work Area is set.")
            return False
        return True

    def execute(self, context):
        link_visibility.set_area(context, None)
        self.report({"INFO"}, "Work Area cleared: linked models are shown whole again.")
        _tag_redraw(context)
        return {"FINISHED"}


def _tag_redraw(context) -> None:
    for window in context.window_manager.windows if context.window_manager else []:
        for area in window.screen.areas:
            if area.type in {"VIEW_3D", "PROPERTIES"}:
                area.tag_redraw()


# --- panel --------------------------------------------------------------------------------------

MANY_PIECES = 500  # a link with more pieces than this slows every move noticeably on a slow laptop


class BIM_PT_link_speed(bpy.types.Panel):
    bl_label = "Link Speed"
    bl_idname = "BIM_PT_link_speed"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_parent_id = "BIM_PT_links"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return bool(tool.Project.get_project_props().links)

    def draw(self, context):
        from bonsai.bim.module.project.link_jobs import LinkJobs

        layout = self.layout
        props = tool.Project.get_project_props()
        width = context.region.width if context.region else 400

        total = 0
        box = layout.box()
        for i, link in enumerate(props.links):
            row = box.row(align=True)
            name = link.name.replace("\\", "/").rsplit("/", 1)[-1]
            n = _pieces(link)
            if n is not None and not link.is_hidden:
                total += n
            busy = LinkJobs.is_busy(link.filepath)
            path = _ifc_path(link)
            lean = lean_links.wanted(path)
            waiting = lean_links.pending(path) is not None
            row.alert = bool(n and n > MANY_PIECES and not lean)
            row.label(text=name, icon="LINKED" if link.is_loaded else "UNLINKED")
            sub = row.row(align=True)
            sub.alignment = "RIGHT"
            if busy:
                status = "rebuilding..."
            elif waiting:
                status = "Lean at next load" if lean else "normal at next load"
            else:
                status = "not loaded" if n is None else f"{n:,} pieces"
            sub.label(text=status)
            op = row.operator(
                "bim.set_link_lean",
                text="Lean" if lean else "Normal",
                icon="MOD_DECIM" if lean else "MESH_DATA",
                depress=lean,
            )
            op.link_index = i
            op.lean = not lean
        _wrap(
            layout,
            f"Shown links: {total:,} pieces. Every move or edit in your model costs time for each piece of a "
            f"shown link. Links marked red have many pieces: make them Lean (a few pieces per storey). "
            f"Picking, hiding, clash detection and drawings still work per element. Lean belongs to the link "
            f"file: other projects that link it get the same.",
            width,
            icon="INFO",
        )

        layout.separator()
        col = layout.column(align=True)
        col.label(text="Work Area", icon="SELECT_SET")
        row = col.row(align=True)
        row.prop(props, "work_area_margin")
        row = col.row(align=True)
        row.operator("bim.set_work_area", icon="RESTRICT_SELECT_OFF", text="From Selection")
        row.operator("bim.clear_work_area", icon="X", text="Clear")
        area = link_visibility.get_area()
        if area is None:
            _wrap(
                layout,
                "Off. Set it to show linked models only around what you are working on, so the view draws less.",
                width,
            )
        else:
            w, d = area[2] - area[0], area[3] - area[1]
            _wrap(
                layout,
                f"On: {w:.0f} x {d:.0f} m. Linked pieces outside it are switched off, also in drawings you make "
                f"now. BCF viewpoints and clash detection are not affected.",
                width,
                icon="ERROR",
            )
        prefs = tool.Blender.get_addon_preferences()
        if hasattr(prefs, "snap_warmup"):
            layout.separator()
            layout.prop(prefs, "snap_warmup")  # snap_warmup.py: a Blender preference, not saved in the file


# --- viewport notice ----------------------------------------------------------------------------

_draw_handle = None


def _draw_notice() -> None:
    if link_visibility.get_area() is None:
        return
    import blf

    region = bpy.context.region
    if region is None:
        return
    scale = bpy.context.preferences.system.ui_scale
    font = 0
    blf.size(font, 12 * scale)
    text = "Work Area on: linked models are shown only around your work (Links > Link Speed)"
    blf.color(font, 1.0, 0.75, 0.2, 1.0)
    blf.position(font, 14 * scale, 40 * scale, 0)
    blf.draw(font, text)


classes = (BIM_OT_set_link_lean, BIM_OT_set_work_area, BIM_OT_clear_work_area, BIM_PT_link_speed)


def register() -> None:
    global _draw_handle
    if _draw_handle is None and not bpy.app.background:
        _draw_handle = bpy.types.SpaceView3D.draw_handler_add(_draw_notice, (), "WINDOW", "POST_PIXEL")


def unregister() -> None:
    global _draw_handle
    if _draw_handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_draw_handle, "WINDOW")
        _draw_handle = None
