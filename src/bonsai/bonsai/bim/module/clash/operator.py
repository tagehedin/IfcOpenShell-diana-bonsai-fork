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

import json
import logging
import os
import tempfile
import time
from math import radians
from pathlib import Path
from typing import TYPE_CHECKING, Union

import bpy
import bpy.utils.previews as _bpy_previews
import ifcopenshell
from bpy_extras.io_utils import ExportHelper, ImportHelper
from mathutils import Matrix, Vector

import bonsai.tool as tool
from bonsai.bim.ifc import IfcStore
from bonsai.bim.module.clash import history as clash_history  # fork
from bonsai.bim.module.clash import storage, volumes
from bonsai.bim.module.clash.decorator import ClashDecorator
from bonsai.bim.module.clash.prop import PAIR_MODE_ITEMS
from bonsai.bim.module.clash.volume_jobs import VolumeJob
from bonsai.bim.module.project import clipping_plane_fill

if TYPE_CHECKING:
    from bonsai.bim.module.clash.prop import BIMSavedView

_preview_collections: dict = {}


def _get_saved_view_pcoll():
    if "clash_saved_views" not in _preview_collections:
        _preview_collections["clash_saved_views"] = _bpy_previews.new()
    return _preview_collections["clash_saved_views"]


def get_saved_view_icon_id(image_path: str) -> int:
    """Return an icon_id for the image at image_path, loading/caching as needed."""
    if not image_path or not clash_history.is_there(image_path):
        return 0
    pcoll = _get_saved_view_pcoll()
    if image_path not in pcoll:
        pcoll.load(image_path, image_path, "IMAGE")
    return pcoll[image_path].icon_id


def _invalidate_preview(image_path: str) -> None:
    clash_history.look_again()
    pcoll = _get_saved_view_pcoll()
    if image_path in pcoll:
        del pcoll[image_path]


def free_preview_collections() -> None:
    for pcoll in _preview_collections.values():
        _bpy_previews.remove(pcoll)
    _preview_collections.clear()


class ExportClashSets(bpy.types.Operator, ExportHelper):
    bl_idname = "bim.export_clash_sets"
    bl_label = "Export Clash Sets"
    bl_description = "Export clash sets to a selected file"
    filename_ext = ".json"
    filter_glob: bpy.props.StringProperty(default="*.json", options={"HIDDEN"})

    def execute(self, context):
        self.filepath = bpy.path.ensure_ext(self.filepath, ".json")
        clash_sets = tool.Clash.export_clash_sets()
        with open(self.filepath, "w") as destination:
            destination.write(json.dumps(clash_sets, indent=4))
        return {"FINISHED"}


class ImportClashSets(bpy.types.Operator, ImportHelper):
    bl_idname = "bim.import_clash_sets"
    bl_label = "Import Clash Sets"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Import clash sets from a selected file"
    filename_ext = ".json"
    filter_glob: bpy.props.StringProperty(default="*.json", options={"HIDDEN"})

    def invoke(self, context, event):
        self.filepath = bpy.path.ensure_ext(bpy.data.filepath, ".json")
        return ImportHelper.invoke(self, context, event)

    def execute(self, context):
        tool.Clash.load_clash_sets(self.filepath)
        props = tool.Clash.get_clash_props()
        props.clash_sets.clear()
        for clash_set in tool.Clash.get_clash_sets():
            new = props.clash_sets.add()
            storage.prepare_clash_set(new)
            new.name = clash_set["name"]
            tool.Clash.apply_clash_set_config(new, clash_set)
        tool.Clash.import_active_clashes()
        clash_history.invalidate()  # fork: list filters (status, duplicates) recount
        if warning := tool.Clash.stale_link_placement_message(props.active_clash_set):
            self.report({"WARNING"}, warning)
        return {"FINISHED"}


class AddClashSet(bpy.types.Operator):
    bl_idname = "bim.add_clash_set"
    bl_label = "Add Clash Set"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Add a clash set"

    def execute(self, context):
        from bonsai.bim.module.clash.prop import ensure_group_colors

        props = tool.Clash.get_clash_props()
        # Unique: a set is found by its name, and its results file is named after it.
        names = {s.name for s in props.clash_sets}
        name, i = "New Clash Set", 0
        while name in names:
            i += 1
            name = f"New Clash Set.{i:03d}"
        new = props.clash_sets.add()
        storage.prepare_clash_set(new)
        new.name = name
        ensure_group_colors(props)
        return {"FINISHED"}


class RemoveClashSet(bpy.types.Operator):
    bl_idname = "bim.remove_clash_set"
    bl_label = "Remove Clash Set"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Remove the selected clash set"
    index: bpy.props.IntProperty()

    def execute(self, context):
        props = tool.Clash.get_clash_props()
        props.clash_sets.remove(self.index)
        return {"FINISHED"}


class AddClashSource(bpy.types.Operator):
    bl_idname = "bim.add_clash_source"
    bl_label = "Add Clash Source"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Add a clash source to this group"
    group: bpy.props.StringProperty()

    @classmethod
    def poll(cls, context):
        if not tool.Clash.get_clash_props().active_clash_set:
            cls.poll_message_set("No active clash set.")
            return False
        return True

    def execute(self, context):
        props = tool.Clash.get_clash_props()
        clash_set = props.active_clash_set
        assert clash_set
        clash_set.get_clash_sources_group(self.group).add()
        return {"FINISHED"}


def _link_abs_ifc_path(link) -> str:
    """Return absolute IFC filepath for a loaded link: where its cache was loaded from, else
    obj['ifc_filepath'] from its chunk objects (baked into the cache, stale after a folder move)."""
    from bonsai.bim.module.clash.blenderclash import link_ifc_path

    if link.is_loaded and (path := link_ifc_path(link)) and os.path.isfile(path):
        return path
    handle = tool.Project.get_link_empty_handle(link)
    if not handle:
        return ""
    col = handle.instance_collection
    if not col:
        return ""
    for obj in col.objects:
        fp = obj.get("ifc_filepath", "")
        if fp:
            return fp
    for child_col in col.children_recursive:
        for obj in child_col.objects:
            fp = obj.get("ifc_filepath", "")
            if fp:
                return fp
    return ""


class ToggleClashGroupPair(bpy.types.Operator):
    bl_idname = "bim.toggle_clash_group_pair"
    bl_label = "Toggle Clash Group Pair"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Tick to check these two groups against each other, untick to skip the pair"
    pair: bpy.props.StringProperty(options={"HIDDEN"})

    def execute(self, context):
        clash_set = tool.Clash.get_clash_props().active_clash_set
        if not clash_set:
            return {"CANCELLED"}
        skipped = clash_set.get_skipped_pairs()
        skipped ^= {self.pair}
        clash_set.skipped_pairs = ",".join(sorted(skipped))
        return {"FINISHED"}


class SetClashGroupPairMode(bpy.types.Operator):
    bl_idname = "bim.set_clash_group_pair_mode"
    bl_label = "Set Group Pair Check"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "How these two groups are checked against each other"
    pair: bpy.props.StringProperty(options={"HIDDEN"})
    mode: bpy.props.EnumProperty(items=PAIR_MODE_ITEMS)

    def execute(self, context):
        clash_set = tool.Clash.get_clash_props().active_clash_set
        if not clash_set:
            return {"CANCELLED"}
        if not (rule := clash_set.get_pair_rule(self.pair)):
            rule = clash_set.pair_rules.add()
            rule.name = self.pair
        rule.mode = self.mode
        return {"FINISHED"}


_link_items_cache: list = []


class AddClashSourceFromLink(bpy.types.Operator):
    bl_idname = "bim.add_clash_source_from_link"
    bl_label = "Add Clash Source from Loaded Link"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Pick a currently loaded IFC link to add as a clash source"
    group: bpy.props.StringProperty(options={"HIDDEN"})

    def _link_items(self, context):
        # Blender only keeps C pointers to an items callback's strings, so the list must outlive the
        # call - otherwise reading self.link returns freed memory (UnicodeDecodeError on Windows).
        # See the EnumProperty docs' warning on dynamic items.
        global _link_items_cache
        proj_props = tool.Project.get_project_props()
        items = []
        for link in proj_props.links:
            abs_path = _link_abs_ifc_path(link)
            if not abs_path:
                continue
            display = link.name.replace("\\", "/").rsplit("/", 1)[-1]
            items.append((abs_path, display, abs_path))
        _link_items_cache = items or [("__none__", "(No IFC links loaded)", "", "ERROR", 0)]
        return _link_items_cache

    link: bpy.props.EnumProperty(name="IFC Link", items=_link_items)

    def draw(self, context):
        self.layout.prop(self, "link", text="")

    def execute(self, context):
        if self.link == "__none__":
            return {"CANCELLED"}
        props = tool.Clash.get_clash_props()
        clash_set = props.active_clash_set
        assert clash_set
        source = clash_set.get_clash_sources_group(self.group).add()
        source.name = bpy.path.relpath(self.link) if bpy.data.filepath else self.link
        return {"FINISHED"}

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=400)


class RemoveClashSource(bpy.types.Operator):
    bl_idname = "bim.remove_clash_source"
    bl_label = "Remove Clash Source"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Remove this clash source"
    index: bpy.props.IntProperty()
    group: bpy.props.StringProperty()

    def execute(self, context):
        props = tool.Clash.get_clash_props()
        clash_set = props.active_clash_set
        assert clash_set
        clash_set.get_clash_sources_group(self.group).remove(self.index)
        return {"FINISHED"}


_NOT_CLASHABLE = {"IfcProject", "IfcSite", "IfcBuilding", "IfcBuildingStorey", "IfcGroup", "IfcSystem", "IfcZone"}
_group_class_items: list[tuple[str, str, str]] = []


def _group_classes(clash_set, group: str) -> list[tuple[str, int]]:
    """(IFC class, element count) in a group's files, from each link's SQLite cache."""
    import sqlite3

    counts: dict[str, int] = {}
    for source in clash_set.get_clash_sources_group(group):
        db = bpy.path.abspath(source.name) + ".cache.sqlite"
        if not source.name or not Path(db).is_file():
            continue
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            for ifc_class, count in con.execute("SELECT ifc_class, COUNT(*) FROM elements GROUP BY ifc_class"):
                if ifc_class and not ifc_class.endswith(("Type", "Style")) and ifc_class not in _NOT_CLASHABLE:
                    counts[ifc_class] = counts.get(ifc_class, 0) + count
        finally:
            con.close()
    return sorted(counts.items())


def _group_class_enum(self, context):
    _group_class_items.clear()
    clash_set = tool.Clash.get_clash_props().active_clash_set
    if clash_set:
        taken = {c.name for c in clash_set.get_group_rule(self.group).classes}
        for ifc_class, count in _group_classes(clash_set, self.group):
            if ifc_class not in taken:
                _group_class_items.append((ifc_class, f"{ifc_class}  ({count})", ""))
    if not _group_class_items:
        _group_class_items.append(("NONE", "No classes found - add loaded link files to the group first", ""))
    return _group_class_items


class AddClashGroupClass(bpy.types.Operator):
    bl_idname = "bim.add_clash_group_class"
    bl_label = "Add IFC Class"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Add an IFC class to this group's filter, picked from the classes in the group's files"
    bl_property = "ifc_class"
    group: bpy.props.StringProperty()
    ifc_class: bpy.props.EnumProperty(items=_group_class_enum)

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {"FINISHED"}

    def execute(self, context):
        clash_set = tool.Clash.get_clash_props().active_clash_set
        if not clash_set or self.ifc_class == "NONE":
            return {"CANCELLED"}
        rule = clash_set.get_group_rule(self.group)
        if self.ifc_class not in {c.name for c in rule.classes}:
            rule.classes.add().name = self.ifc_class
        if rule.filter_mode == "ALL":
            rule.filter_mode = "INCLUDE"
        return {"FINISHED"}


class RemoveClashGroupClass(bpy.types.Operator):
    bl_idname = "bim.remove_clash_group_class"
    bl_label = "Remove IFC Class"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Remove this IFC class from the group's filter"
    group: bpy.props.StringProperty()
    index: bpy.props.IntProperty()

    def execute(self, context):
        clash_set = tool.Clash.get_clash_props().active_clash_set
        if not clash_set:
            return {"CANCELLED"}
        rule = clash_set.get_group_rule(self.group)
        if 0 <= self.index < len(rule.classes):
            rule.classes.remove(self.index)
        return {"FINISHED"}


class SelectClashSource(bpy.types.Operator, ImportHelper):
    bl_idname = "bim.select_clash_source"
    bl_label = "Select Clash Source"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Select an IFC file to add as a clash source"
    filter_glob: bpy.props.StringProperty(default="*.ifc", options={"HIDDEN"})
    index: bpy.props.IntProperty(options={"HIDDEN"})
    group: bpy.props.StringProperty(options={"HIDDEN"})
    filename_ext = ".ifc"

    def execute(self, context):
        props = tool.Clash.get_clash_props()
        clash_set = props.active_clash_set
        assert clash_set
        clash_source = clash_set.get_clash_sources_group(self.group)[self.index]
        clash_source.name = bpy.path.relpath(self.filepath) if bpy.data.filepath else self.filepath
        return {"FINISHED"}


def _get_view3d_region_data(context):
    for area in context.screen.areas:
        if area.type == "VIEW_3D":
            for region in area.regions:
                if region.type == "WINDOW":
                    return area, region, region.data
    return None, None, None


def _capture_viewport_snapshot(context, filepath: Path) -> bool:
    """Render the current viewport to a JPEG at filepath. Returns True on success."""
    scene = context.scene
    filepath.parent.mkdir(parents=True, exist_ok=True)

    old = {
        "filepath": scene.render.filepath,
        "file_format": scene.render.image_settings.file_format,
        "quality": scene.render.image_settings.quality,
        "res_x": scene.render.resolution_x,
        "res_y": scene.render.resolution_y,
        "pct": scene.render.resolution_percentage,
    }
    try:
        scene.render.filepath = str(filepath)
        scene.render.image_settings.file_format = "JPEG"
        scene.render.image_settings.quality = 85
        scene.render.resolution_x = 480
        scene.render.resolution_y = 270
        scene.render.resolution_percentage = 100
        area, _, _ = _get_view3d_region_data(context)
        if not area:
            return False
        with context.temp_override(area=area):
            bpy.ops.render.opengl(write_still=True)
        return filepath.exists()
    except Exception:
        return False
    finally:
        scene.render.filepath = old["filepath"]
        scene.render.image_settings.file_format = old["file_format"]
        scene.render.image_settings.quality = old["quality"]
        scene.render.resolution_x = old["res_x"]
        scene.render.resolution_y = old["res_y"]
        scene.render.resolution_percentage = old["pct"]


def _save_view_state(view: "BIMSavedView", context) -> None:
    """Write current camera + clip planes into a saved view entry."""
    _, _, rd = _get_view3d_region_data(context)
    if rd:
        view.view_location = rd.view_location
        view.view_rotation = rd.view_rotation
        view.view_distance = rd.view_distance
        view.view_perspective = rd.view_perspective

    view.planes.clear()
    proj_props = tool.Project.get_project_props()
    for cp in proj_props.clipping_planes:
        if not cp.obj:
            continue
        m = cp.obj.matrix_world
        plane = view.planes.add()
        plane.matrix = [m[r][c] for r in range(4) for c in range(4)]
    view.clipping_plane_fill = proj_props.clipping_plane_fill


def _restore_clip_planes(context, view) -> None:
    """Delete existing clip planes and recreate them from saved view data."""
    from itertools import cycle

    import bmesh as _bmesh

    proj_props = tool.Project.get_project_props()

    # Remove all current clip plane objects and entries
    for i in range(len(proj_props.clipping_planes) - 1, -1, -1):
        cp = proj_props.clipping_planes[i]
        if cp.obj:
            try:
                bpy.data.objects.remove(cp.obj, do_unlink=True)
            except Exception:
                pass
        proj_props.clipping_planes.remove(i)

    # Recreate from saved matrices. diana-bonsai-fork audit 2026-12-15: through the shared helper, so the
    # planes go into the "Clipping Planes" collection (not the active, maybe IFC storey, collection), and
    # start the plane decorator + refresh modal like CreateClippingPlane/BCF2 do - without it, moving or
    # deleting a restored plane did not update the cut when no plane had been made earlier in the session.
    from bonsai.bim.module.project.operator import add_clipping_plane_object, start_clipping_plane_display

    for plane_data in view.planes:
        m = plane_data.matrix
        add_clipping_plane_object(context, Matrix([[m[r * 4 + c] for c in range(4)] for r in range(4)]))
    if proj_props.clipping_planes:
        context.view_layer.update()
        try:
            start_clipping_plane_display(context)
        except Exception:
            logging.getLogger(__name__).exception("Could not start the clipping plane refresh")

    # Update viewport clip state directly (mirrors RefreshClippingPlanes.refresh_clipping_planes)
    area, region, data = _get_view3d_region_data(context)
    if not area or not data:
        return
    if not proj_props.clipping_planes:
        data.use_clip_planes = False
    else:
        with context.temp_override(area=area, region=region):
            bpy.ops.view3d.clip_border(xmin=0, ymin=0, xmax=region.width, ymax=region.height)
            clip_planes = []
            for cp in proj_props.clipping_planes:
                if not cp.obj:
                    continue
                bm = _bmesh.new()
                bm.from_mesh(cp.obj.data)
                wm = cp.obj.matrix_world
                bm.faces.ensure_lookup_table()
                face = bm.faces[0]
                center = wm @ face.calc_center_median()
                normal = wm.to_3x3() @ face.normal * -1
                center += normal * -0.01
                normal.normalize()
                distance = -center.dot(normal)
                clip_planes.append((normal.x, normal.y, normal.z, distance))
                bm.free()
            clip_planes_cycled = cycle(clip_planes)
            data.clip_planes = [tuple(next(clip_planes_cycled)) for _ in range(6)]
    data.update()
    region.tag_redraw()

    proj_props.clipping_plane_fill = view.clipping_plane_fill
    if proj_props.clipping_plane_fill:
        clipping_plane_fill.regenerate(context)
    else:
        clipping_plane_fill.clear()


class SaveClashView(bpy.types.Operator):
    bl_idname = "bim.save_clash_view"
    bl_label = "Save View"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Save current camera position and clipping planes as a new view"

    def execute(self, context):
        if not bpy.data.filepath:
            self.report({"WARNING"}, "Save the blend file first so the snapshot folder can be created.")
            return {"CANCELLED"}
        props = tool.Clash.get_clash_props()
        view = props.saved_views.add()
        view.name = f"View {len(props.saved_views)}"
        _save_view_state(view, context)
        self._write_snapshot(context, view)
        return {"FINISHED"}

    def _write_snapshot(self, context, view):
        import datetime

        blend_dir = Path(bpy.path.abspath("//"))
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        img_path = blend_dir / "saved views" / f"view_{ts}.jpg"
        if _capture_viewport_snapshot(context, img_path):
            view.image_path = bpy.path.relpath(str(img_path))
            # Invalidate preview cache so the new image loads
            _invalidate_preview(str(img_path))


class ReloadClashView(bpy.types.Operator):
    bl_idname = "bim.reload_clash_view"
    bl_label = "Reload View"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Overwrite this saved view with the current camera position and clipping planes"
    index: bpy.props.IntProperty(options={"HIDDEN"})

    def execute(self, context):
        if not bpy.data.filepath:
            self.report({"WARNING"}, "Save the blend file first.")
            return {"CANCELLED"}
        props = tool.Clash.get_clash_props()
        if self.index >= len(props.saved_views):
            return {"CANCELLED"}
        view = props.saved_views[self.index]
        _save_view_state(view, context)
        # Overwrite snapshot file
        import datetime

        old_path = bpy.path.abspath(view.image_path) if view.image_path else ""
        if old_path and Path(old_path).exists():
            img_path = Path(old_path)
        else:
            blend_dir = Path(bpy.path.abspath("//"))
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            img_path = blend_dir / "saved views" / f"view_{ts}.jpg"
        if _capture_viewport_snapshot(context, img_path):
            view.image_path = bpy.path.relpath(str(img_path))
            _invalidate_preview(str(img_path))
        return {"FINISHED"}


class OpenClashView(bpy.types.Operator):
    bl_idname = "bim.open_clash_view"
    bl_label = "Open View"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Restore this saved camera position and clipping planes"
    index: bpy.props.IntProperty(options={"HIDDEN"})

    def execute(self, context):
        props = tool.Clash.get_clash_props()
        if self.index >= len(props.saved_views):
            return {"CANCELLED"}
        view = props.saved_views[self.index]

        # Restore camera
        _, _, rd = _get_view3d_region_data(context)
        if rd:
            rd.view_location = Vector(view.view_location)
            rd.view_rotation = Vector(view.view_rotation)  # quaternion stored as 4-vec
            rd.view_distance = view.view_distance
            if view.view_perspective in ("PERSP", "ORTHO"):
                rd.view_perspective = view.view_perspective

        # Restore clip planes
        _restore_clip_planes(context, view)
        tool.Blender.update_all_viewports(context)
        return {"FINISHED"}


class RemoveClashView(bpy.types.Operator):
    bl_idname = "bim.remove_clash_view"
    bl_label = "Remove Saved View"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Delete this saved view and its snapshot"
    index: bpy.props.IntProperty(options={"HIDDEN"})

    def execute(self, context):
        props = tool.Clash.get_clash_props()
        if self.index >= len(props.saved_views):
            return {"CANCELLED"}
        view = props.saved_views[self.index]
        if view.image_path:
            img_path = Path(bpy.path.abspath(view.image_path))
            if img_path.exists():
                img_path.unlink(missing_ok=True)
            _invalidate_preview(str(img_path))
        props.saved_views.remove(self.index)
        return {"FINISHED"}


class SelectClashResults(bpy.types.Operator, ImportHelper):
    bl_idname = "bim.select_clash_results"
    bl_label = "Select Clash Results"
    bl_description = "Select filepath for clash results."
    bl_options = {"REGISTER", "UNDO"}
    filter_glob: bpy.props.StringProperty(default="*.json", options={"HIDDEN"})

    def execute(self, context):
        props = tool.Clash.get_clash_props()
        props.clash_results_path = bpy.path.relpath(self.filepath) if bpy.data.filepath else self.filepath
        return {"FINISHED"}


class SelectSmartGroupedClashesPath(bpy.types.Operator, ImportHelper):
    bl_idname = "bim.select_smart_grouped_clashes_path"
    bl_label = "Select Smart-Grouped Clashes Path"
    bl_description = "Select filepath for smart-grouped clashes."
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = tool.Clash.get_clash_props()
        props.smart_grouped_clashes_path = bpy.path.relpath(self.filepath) if bpy.data.filepath else self.filepath
        return {"FINISHED"}


class ExecuteIfcClash(bpy.types.Operator, ExportHelper):
    bl_idname = "bim.execute_ifc_clash"
    bl_label = "Execute IFC Clash"
    bl_description = (
        "Execute clash detection and save the information to a .bcf or .json file.\n\n"
        "ALT+click to run a quick clash without selecting a file to save."
    )

    filter_glob: bpy.props.StringProperty(default="*.bcf;*.json", options={"HIDDEN"})
    format: bpy.props.EnumProperty(name="Format", items=[(i, i, "") for i in ("bcf", "json")])
    filepath: bpy.props.StringProperty(subtype="FILE_PATH", options={"SKIP_SAVE"})
    quick_clash: bpy.props.BoolProperty(
        options={"SKIP_SAVE"},
    )

    if TYPE_CHECKING:
        filter_glob: str
        format: str
        filepath: str
        quick_clash: bool

    @property
    def filename_ext(self) -> str:
        return f".{self.format.lower()}"

    def invoke(self, context, event):
        if event.alt:
            self.quick_clash = True
            return self.execute(context)

        if self.filepath:
            return self.execute(context)
        return ExportHelper.invoke(self, context, event)

    def execute(self, context):
        from ifcclash import ifcclash

        self.props = tool.Clash.get_clash_props()

        for clash_set in self.props.clash_sets:
            for clash_sources in clash_set.get_clash_sources().values():
                for clash_source in clash_sources:
                    if not Path(bpy.path.abspath(clash_source.name)).is_file():
                        self.report(
                            {"ERROR"},
                            f"One of the provided clash source filepaths do not exist: '{clash_source.name}'.",
                        )
                        return {"CANCELLED"}

        temp_file = None
        if self.quick_clash:
            temp_file = tempfile.NamedTemporaryFile(suffix=".json", delete=False, mode="w")
            temp_file.close()
            extension = ".json"
            self.filepath = temp_file.name
        else:
            extension = Path(self.filepath).suffix.lower()
            if extension not in (".bcf", ".json"):
                self.filepath = bpy.path.ensure_ext(self.filepath, ".json")
                extension = ".json"
            self.props.export_path = self.filepath

        settings = ifcclash.ClashSettings()
        settings.output = self.filepath
        settings.logger = logging.getLogger("Clash")
        settings.logger.setLevel(logging.DEBUG)
        clasher = ifcclash.Clasher(settings)

        if self.props.should_create_clash_snapshots:

            def get_viewpoint_snapshot(viewpoint) -> tuple[str, bytes]:
                assert context.scene

                camera = bpy.data.objects.get("IFC Clash Camera")
                if not camera:
                    camera = bpy.data.objects.new("IFC Clash Camera", bpy.data.cameras.new("IFC Clash Camera"))
                    context.scene.collection.objects.link(camera)
                assert isinstance(camera.data, bpy.types.Camera)

                bcf_camera = viewpoint.visualization_info.perspective_camera
                p = bcf_camera.camera_view_point
                z = bcf_camera.camera_direction
                z = Vector([z.x, z.y, z.z]) * -1
                y = bcf_camera.camera_up_vector
                y = Vector([y.x, y.y, y.z])
                x = y.cross(z)
                assert isinstance(x, Vector)

                mat = Matrix(
                    [
                        [x[0], y[0], z[0], p.x],
                        [x[1], y[1], z[1], p.y],
                        [x[2], y[2], z[2], p.z],
                        [0, 0, 0, 0],
                    ]
                )

                camera.matrix_world = mat
                context.scene.camera = camera
                camera.data.angle = radians(60)
                assert (space := tool.Blender.get_view3d_space()) and space.region_3d
                space.region_3d.view_perspective = "CAMERA"
                space.shading.show_xray = True
                context.scene.render.resolution_x = 480
                context.scene.render.resolution_y = 270
                context.scene.render.image_settings.file_format = "PNG"
                context.scene.render.filepath = tool.Blender.get_data_dir_path("shapshot.png").__str__()
                bpy.ops.render.opengl(write_still=True)
                with open(context.scene.render.filepath, "rb") as f:
                    return ("snapshot.png", f.read())

            clasher.get_viewpoint_snapshot = get_viewpoint_snapshot

        clasher.clash_sets = tool.Clash.export_clash_sets()
        clasher.clash()
        clasher.export()

        # Load clash results to UI.
        if extension == ".bcf":
            with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as tmp:
                try:
                    tmp.close()
                    settings.output = tmp.name
                    clasher.export()
                    tool.Clash.load_clash_sets(tmp.name)
                finally:
                    Path(tmp.name).unlink()
        else:
            tool.Clash.load_clash_sets(self.filepath)
        tool.Clash.import_active_clashes(reuse_cache=False)

        if self.quick_clash:
            assert temp_file is not None
            Path(temp_file.name).unlink()
            self.report({"INFO"}, "IFC Clash completed and results are loaded.")
        else:
            self.report({"INFO"}, f"IFC Clash results are saved to '{Path(self.filepath).name}'.")
        return {"FINISHED"}


class ExecuteBlenderClash(bpy.types.Operator, ExportHelper):
    bl_idname = "bim.execute_blender_clash"
    bl_label = "Execute Blender Clash"
    bl_description = (
        "Run BVH-based clash detection for the active clash set, using already-loaded linked model meshes.\n"
        "Faster than IFC Clash — no re-tessellation needed.\n\n"
        "ALT+click to run without selecting an output file."
    )

    filter_glob: bpy.props.StringProperty(default="*.json", options={"HIDDEN"})
    filename_ext = ".json"
    filepath: bpy.props.StringProperty(subtype="FILE_PATH", options={"SKIP_SAVE"})
    quick_clash: bpy.props.BoolProperty(options={"SKIP_SAVE"})

    if TYPE_CHECKING:
        filter_glob: str
        filepath: str
        quick_clash: bool

    @classmethod
    def poll(cls, context):
        if not tool.Clash.get_clash_props().active_clash_set:
            cls.poll_message_set("No active clash set.")
            return False
        return True

    def invoke(self, context, event):
        if event.alt:
            self.quick_clash = True
            return self.execute(context)
        props = tool.Clash.get_clash_props()
        clash_set = props.active_clash_set
        if clash_set:
            if not tool.Clash.get_results_folder():
                self.report({"ERROR"}, "Save the .blend file first: clash results are saved next to it")
                return {"CANCELLED"}
            abs_path = tool.Clash.get_clash_json_path(clash_set.name)
            abs_path.parent.mkdir(parents=True, exist_ok=True)
            self.filepath = str(abs_path)
            return self.execute(context)
        return ExportHelper.invoke(self, context, event)

    def execute(self, context):
        from bonsai.bim.module.clash.blenderclash import BlenderClasher

        props = tool.Clash.get_clash_props()
        if (active := props.active_clash_set) and any(
            s.name == active.name for i, s in enumerate(props.clash_sets) if i != props.active_clash_set_index
        ):
            self.report(
                {"ERROR"}, f"Two clash sets are named '{active.name}': rename one (they would share one results file)"
            )
            return {"CANCELLED"}

        if not self.quick_clash and not self.filepath and active:
            # Called without a path (e.g. from a script): the set's own results file, never the
            # folder Blender was started from.
            if not tool.Clash.get_results_folder():
                self.report({"ERROR"}, "Save the .blend file first: clash results are saved next to it")
                return {"CANCELLED"}
            path = tool.Clash.get_clash_json_path(active.name)
            path.parent.mkdir(parents=True, exist_ok=True)
            self.filepath = str(path)

        temp_file = None
        if self.quick_clash:
            temp_file = tempfile.NamedTemporaryFile(suffix=".json", delete=False, mode="w")
            temp_file.close()
            self.filepath = temp_file.name
        else:
            self.filepath = bpy.path.ensure_ext(self.filepath, ".json")
            props.export_path = self.filepath

        class _Settings:
            pass

        settings = _Settings()
        settings.output = self.filepath
        settings.logger = logging.getLogger("BlenderClash")
        settings.logger.setLevel(logging.DEBUG)
        if not settings.logger.handlers:
            settings.logger.addHandler(logging.StreamHandler())

        clasher = BlenderClasher()
        clasher.settings = settings
        # Only the active clash set: it's the one whose results get loaded, and they're written to its
        # own <set>.json - running every set wasted time and put the other sets' fresh results into
        # this set's file, where Load Executed Clash for those sets never looks.
        clash_sets = tool.Clash.export_clash_sets()
        if active and 0 <= props.active_clash_set_index < len(clash_sets):
            clash_sets = [clash_sets[props.active_clash_set_index]]
        clasher.clash_sets = clash_sets
        clasher.clash()
        if clasher.problems:
            # E.g. group B's file isn't loaded: results for A alone would look like a clean A vs B.
            if temp_file is not None:
                Path(temp_file.name).unlink(missing_ok=True)
            for problem in clasher.problems:
                print(f"[Bonsai Clash] {problem}")
            self.report({"ERROR"}, "Clash not run. " + "; ".join(clasher.problems))
            return {"CANCELLED"}
        for warning in clasher.warnings:
            self.report({"WARNING"}, warning)
        clasher.export()

        tool.Clash.load_clash_sets(self.filepath)
        tool.Clash.import_active_clashes(reuse_cache=False)

        # fork: compare with the earlier runs (New / Still open / Resolved / Approved). A quick ALT run
        # isn't saved, so it doesn't count as a run in the history either.
        history_text = ""
        if not self.quick_clash and active:
            try:
                # fork: ruled_out - clashes a clash rule left out are not "resolved"
                ruled_out = clasher.ruled_out.get(active.name)
                if summary := clash_history.record_run(active.name, self.filepath, ruled_out=ruled_out):
                    history_text = " " + clash_history.summary_text(summary) + "."
            except Exception as e:
                print(f"[Clash history] Couldn't update the clash history: {e!r}")
                self.report({"WARNING"}, f"Clash history not updated: {e}")
        clash_history.invalidate()

        if self.quick_clash:
            assert temp_file is not None
            Path(temp_file.name).unlink()
            self.report({"INFO"}, "Blender Clash completed and results are loaded (quick run: not saved, no history).")
        else:
            self.report({"INFO"}, f"Blender Clash results saved to '{Path(self.filepath).name}'.{history_text}")
        return {"FINISHED"}


class LoadExecutedClash(bpy.types.Operator):
    bl_idname = "bim.load_executed_clash"
    bl_label = "Load Executed Clash"
    bl_description = "Load a previously executed Blender Clash's results from disk"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        props = tool.Clash.get_clash_props()
        clash_set = props.active_clash_set
        if not clash_set:
            cls.poll_message_set("No active clash set.")
            return False
        if sum(s.name == clash_set.name for s in props.clash_sets) > 1:
            cls.poll_message_set(f"Two clash sets are named '{clash_set.name}': rename one.")
            return False
        path = tool.Clash.get_clash_json_path(clash_set.name)
        if not clash_history.is_there(path):
            cls.poll_message_set(f"No clash results file found at '{path}'.")
            return False
        return True

    def execute(self, context):
        clash_set = tool.Clash.get_clash_props().active_clash_set
        path = tool.Clash.get_clash_json_path(clash_set.name)
        if not path.exists():
            # Guards the race window between poll() (which already checked this)
            # and the click actually landing — e.g. the file gets deleted in
            # between — rather than letting open() inside load_clash_sets raise.
            self.report({"ERROR"}, "File not found")
            return {"CANCELLED"}
        tool.Clash.load_clash_sets(str(path))
        tool.Clash.import_active_clashes()
        # fork: results without a history run (older Bonsai, another computer) are recorded now.
        try:
            clash_history.ensure_recorded(clash_set.name, path)
        except Exception as e:
            print(f"[Clash history] Couldn't read or update the clash history: {e!r}")
        clash_history.invalidate()
        if warning := tool.Clash.stale_link_placement_message(tool.Clash.get_clash_props().active_clash_set):
            self.report({"WARNING"}, warning)
        elif warning := clash_history.stale_message(clash_set):
            self.report({"WARNING"}, warning)
        else:
            self.report({"INFO"}, f"Loaded clash results from '{path.name}'.")
        return {"FINISHED"}


class SelectIfcClashResults(bpy.types.Operator, ImportHelper):
    bl_idname = "bim.select_ifc_clash_results"
    bl_label = "Select IFC Clash Results"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Select the clashing IFC geometry stored in a file"
    filter_glob: bpy.props.StringProperty(default="*.json", options={"HIDDEN"})
    filename_ext = ".json"

    def invoke(self, context, event):
        self.filepath = bpy.path.ensure_ext(bpy.data.filepath, ".json")
        return ImportHelper.invoke(self, context, event)

    def execute(self, context):
        # TODO refactor into new clash results system
        self.file = tool.Ifc.get()
        self.filepath = bpy.path.ensure_ext(self.filepath, ".json")
        with open(self.filepath) as f:
            clash_sets = json.load(f)
        clash_props = tool.Clash.get_clash_props()
        assert clash_props.active_clash_set
        clash_set_name = clash_props.active_clash_set.name
        global_ids = []
        for clash_set in clash_sets:
            if clash_set["name"] != clash_set_name:
                continue
            if not "clashes" in clash_set.keys():
                self.report({"WARNING"}, "No clashes found for the selected Clash Set.")
                return {"CANCELLED"}
            for clash in clash_set["clashes"].values():
                global_ids.extend([clash["a_global_id"], clash["b_global_id"]])

        for obj in context.visible_objects:
            props = tool.Blender.get_object_bim_props(obj)
            if not props.ifc_definition_id:
                continue

            ifc_file = ""
            for scene in obj.users_scene:
                bim_props = tool.Blender.get_bim_props(scene)
                if bim_props.ifc_file:
                    ifc_file = bim_props.ifc_file
                    if scene.library:
                        break

            if ifc_file:
                if ifc_file not in IfcStore.session_files:
                    IfcStore.session_files[ifc_file] = ifcopenshell.open(ifc_file)
                element_file = IfcStore.session_files[ifc_file]
            else:
                element_file = self.file

            try:
                element = element_file.by_id(props.ifc_definition_id)
            except:
                continue

            global_id = getattr(element, "GlobalId", None)
            if not global_id:
                continue
            if global_id in global_ids:
                obj.select_set(True)
        return {"FINISHED"}


class SelectClash(bpy.types.Operator):
    bl_idname = "bim.select_clash"
    bl_label = "Move to Clash"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Highlight clashing elements and move the camera to the clash point"
    index: bpy.props.IntProperty()
    move_camera: bpy.props.BoolProperty(default=True, options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        props = tool.Clash.get_clash_props()
        if not (clash_set := props.active_clash_set):
            cls.poll_message_set("No active clash set.")
            return False
        if not len(clash_set.clashes):
            cls.poll_message_set("No clash to show.")
            return False
        if not props.active_clash and not any(c.selected for c in clash_set.clashes):
            cls.poll_message_set("No clash selected.")
            return False
        return True

    @staticmethod
    def find_linked_obj_by_guid(collection: bpy.types.Collection, guid: str) -> Union[bpy.types.Object, None]:
        for obj in collection.objects:
            if guid in obj.get("guids", []):
                return obj
        for child in collection.children:
            if obj := SelectClash.find_linked_obj_by_guid(child, guid):
                return obj
        return None

    @staticmethod
    def build_link_guid_index() -> dict[str, bpy.types.Object]:
        """GlobalId -> linked object for every loaded link, built once per multi-clash activation.
        find_linked_obj_by_guid walks every linked object per lookup (~13 ms a clash - minutes for
        tens of thousands); this visits them once, in the same order, so the first match wins as there."""
        index: dict[str, bpy.types.Object] = {}

        def visit(collection: bpy.types.Collection) -> None:
            for obj in collection.objects:
                for guid in obj.get("guids", []):
                    index.setdefault(guid, obj)
            for child in collection.children:
                visit(child)

        for link in tool.Project.get_project_props().links:
            if not link.is_loaded:
                continue
            handle = tool.Project.get_link_empty_handle(link)
            if handle and (col := handle.instance_collection):
                visit(col)
        return index

    @staticmethod
    def resolve_global_id_highlight(
        ifc_file: ifcopenshell.file, global_id: str, link_index: Union[dict[str, bpy.types.Object], None] = None
    ):
        """Resolve a GlobalId to a highlight (and the IFC product, if any) for
        drawing and selection.

        Returns ``(highlight, product)``, where ``highlight`` is either a
        ``bpy.types.Object`` (active file element), a ``(bpy.types.Object, guid)``
        tuple (linked model element), or ``None`` if the element can't be found;
        ``product`` is the ``ifcopenshell.entity_instance`` for active file
        elements, else ``None``.
        """
        if ifc_file is not None:  # None in a coordination file (links only)
            try:
                product = ifc_file.by_guid(global_id)
                return tool.Ifc.get_object(product), product
            except RuntimeError:
                pass

        # Not part of the active IFC file - check loaded link models.
        if link_index is not None:
            link_obj = link_index.get(global_id)
            return ((link_obj, global_id), None) if link_obj else (None, None)
        for link in tool.Project.get_project_props().links:
            if not link.is_loaded:
                continue
            handle = tool.Project.get_link_empty_handle(link)
            if not handle or not (col := handle.instance_collection):
                continue
            if link_obj := SelectClash.find_linked_obj_by_guid(col, global_id):
                return (link_obj, global_id), None
        return None, None

    @staticmethod
    def clearance_spec(clash_set, clash_prop) -> Union[tuple[float, bool], None]:
        """``(clearance, grow_a)`` for a clearance clash's blue volume, None for a hard clash.

        The element whose group asked for the larger clearance is grown (B when the clash set's own
        clearance applies) - stored with the clash by the run. Results saved before that fall back
        to the current settings, the same "larger wins" as the engine; if those no longer reach the
        measured distance (changed since the run) it is 0, which gives a marker instead of a volume."""
        if clash_prop is None or clash_prop.clash_type != "clearance":
            return None
        if clash_prop.clearance > 0:
            return clash_prop.clearance, clash_prop.clearance_grow_a
        rules = [getattr(clash_set, f"rule_{g}", None) for g in (clash_prop.clash_pair or "ab")[:2]]
        c1, c2 = (rule.clearance if rule and rule.use_clearance else 0.0 for rule in rules)
        base = clash_set.clearance if clash_set.mode == "clearance" else 0.0
        clearance = max(c1, c2, base)
        return (clearance if clearance > clash_prop.distance else 0.0), c1 > c2 and c1 >= base

    @staticmethod
    def compute_clash_volume(geometry_a, geometry_b, clash_set, clash_prop):
        """compute_intersection_geometry for a hard clash, the blue clearance volume (or its
        marker) for a clearance one - see volumes.VolumeBuilder.build_clearance."""
        if (spec := SelectClash.clearance_spec(clash_set, clash_prop)) is None:
            return SelectClash.compute_intersection_geometry(geometry_a, geometry_b)
        args = volumes.clearance_args(geometry_a, geometry_b, *spec, tuple(clash_prop.p1), tuple(clash_prop.p2))
        with volumes.VolumeBuilder() as builder:
            return builder.build_clearance(*args)

    @staticmethod
    def volume_todo(pair: str, idx: int, a_highlight, b_highlight, clash_set, clash_prop) -> dict:
        """One VolumeJob item (see VolumeJob.start)."""
        item = {
            "pair": pair,
            "idx": idx,
            "a": ClashDecorator._normalize_highlight(a_highlight),
            "b": ClashDecorator._normalize_highlight(b_highlight),
            "key": (clash_prop.a_global_id, clash_prop.b_global_id),
            "p1": tuple(clash_prop.p1),
        }
        if (spec := SelectClash.clearance_spec(clash_set, clash_prop)) is not None:
            item.update(clearance=spec[0], grow_a=spec[1], p2=tuple(clash_prop.p2))
        return item

    @staticmethod
    def compute_intersection_geometry(geometry_a, geometry_b):
        """Compute the boolean intersection volume of two world-space meshes,
        each given as ``(positions, triangle_indices)``. Returns the
        intersection in the same form, or ``None`` if there's no overlap or
        the boolean fails. See volumes.py - private scene, Manifold with an
        Exact fallback (~15 ms instead of ~550 ms in a link-heavy file)."""
        with volumes.VolumeBuilder() as builder:
            return builder.build(geometry_a, geometry_b)

    def execute(self, context):
        self.props = tool.Clash.get_clash_props()
        assert (active_clash_set := self.props.active_clash_set)

        clash_props = [c for c in active_clash_set.clashes if c.selected]
        if not clash_props:
            assert (active_clash := self.props.active_clash)
            clash_props = [active_clash]

        from collections import defaultdict

        products: list[ifcopenshell.entity_instance] = []
        pair_highlights: dict = defaultdict(list)

        total = len(clash_props)
        # A single clash always gets its intersection volume; for several, only when the user asked
        # (a boolean each - hours for tens of thousands). Cached volumes are reused either way.
        build_volumes = total == 1 or self.props.build_clash_volumes
        print(
            f"\n[Bonsai Clash] Activating {total} clash(es) in set '{active_clash_set.name}'"
            + ("" if build_volumes else " (no new clash volumes - 'Build Clash Volumes' is off)")
            + "..."
        )
        _t0 = time.time()
        # Per-clash detail only for a single clash; otherwise a progress line every 10%.
        log = print if total == 1 else (lambda *args, **kwargs: None)
        report_every = max(1, total // 10)
        link_index = self.build_link_guid_index() if total > 1 else None
        todo: list[dict] = []

        for ci, clash_prop in enumerate(clash_props):
            if total > 1 and ((ci + 1) % report_every == 0 or ci + 1 == total):
                print(
                    f"[Bonsai Clash]   {ci + 1}/{total} ({100 * (ci + 1) // total}%), {time.time() - _t0:.0f}s",
                    flush=True,
                )
            log(f"[Bonsai Clash]   [{ci + 1}/{total}] {clash_prop.a_global_id} vs {clash_prop.b_global_id}")

            highlights: list = [None, None]
            for i, global_id in enumerate((clash_prop.a_global_id, clash_prop.b_global_id)):
                side = "A" if i == 0 else "B"
                try:
                    product = tool.Ifc.get().by_guid(global_id)
                    products.append(product)
                    highlights[i] = tool.Ifc.get_object(product)
                    log(f"[Bonsai Clash]     {side}: found in active IFC ({global_id})")
                    continue
                except:
                    pass
                if link_index is not None:
                    if link_obj := link_index.get(global_id):
                        highlights[i] = (link_obj, global_id)
                        log(f"[Bonsai Clash]     {side}: found in a link ({global_id})")
                    else:
                        log(f"[Bonsai Clash]     {side}: not found ({global_id})")
                    continue
                for link in tool.Project.get_project_props().links:
                    if not link.is_loaded:
                        continue
                    handle = tool.Project.get_link_empty_handle(link)
                    if not handle or not (col := handle.instance_collection):
                        continue
                    if link_obj := self.find_linked_obj_by_guid(col, global_id):
                        highlights[i] = (link_obj, global_id)
                        log(f"[Bonsai Clash]     {side}: found in link '{link.filepath}' ({global_id})")
                        break
                else:
                    log(f"[Bonsai Clash]     {side}: not found ({global_id})")

            pair = clash_prop.clash_pair or "ab"
            g1 = pair[0] if len(pair) >= 1 else "a"
            g2 = pair[1] if len(pair) >= 2 else "b"

            intersection = None
            if clash_prop.has_cached_intersection:
                intersection = tool.Clash.read_cached_intersection(clash_prop)
                log(f"[Bonsai Clash]     Using cached intersection volume")
            elif total > 1:
                # Several clashes: shown right away; missing volumes are built afterwards by a
                # background job (volume_jobs.py), only if asked for.
                if build_volumes and highlights[0] and highlights[1]:
                    todo.append(
                        self.volume_todo(
                            g1 + g2,
                            len(pair_highlights[g1 + g2]),
                            highlights[0],
                            highlights[1],
                            active_clash_set,
                            clash_prop,
                        )
                    )
            else:
                log(f"[Bonsai Clash]     Resolving geometry...")
                _tg = time.time()
                geometries = [
                    ClashDecorator.resolve_highlight_geometry(ClashDecorator._normalize_highlight(h))
                    for h in highlights
                ]
                log(f"[Bonsai Clash]     Geometry resolved in {time.time() - _tg:.2f}s")
                if geometries[0] and geometries[1]:
                    log(f"[Bonsai Clash]     Computing intersection volume...")
                    _ti = time.time()
                    intersection = self.compute_clash_volume(geometries[0], geometries[1], active_clash_set, clash_prop)
                    log(f"[Bonsai Clash]     Intersection done in {time.time() - _ti:.2f}s")
                    if intersection is not None:
                        tool.Clash.write_cached_intersection(clash_prop, intersection)
                else:
                    log(f"[Bonsai Clash]     Skipping intersection (geometry missing for one or both sides)")

            pair_highlights[g1 + g2].append(
                {
                    "a": highlights[0],
                    "b": highlights[1],
                    "intersection": intersection,
                    "soft": clash_prop.clash_type == "clearance",
                    "duplicate": clash_prop.clash_type == "duplicate",  # fork: drawn in its own colour
                }
            )

        first_clash = clash_props[0]
        print(f"[Bonsai Clash]   Installing decorator...")
        tool.Spatial.select_products(products, unhide=True)
        ClashDecorator.install(bpy.context)
        ClashDecorator.set_clash_objects(dict(pair_highlights))
        VolumeJob.start(active_clash_set.name, todo)
        target = Vector(first_clash.p1)
        if self.move_camera:
            tool.Clash.look_at(target, target + Vector((5, 5, 5)))
        self.props.p1 = first_clash.p1
        self.props.p2 = first_clash.p2
        self.props.active_clash_text = (
            "Duplicate: the same element in both models"  # fork
            if first_clash.clash_type == "duplicate"
            else first_clash.clash_type.title() + " " + str(round(first_clash.distance * 1000)) + "mm"
        )
        print(f"[Bonsai Clash] Done in {time.time() - _t0:.2f}s\n")
        return {"FINISHED"}


class HideClash(bpy.types.Operator):
    bl_idname = "bim.hide_clash"
    bl_label = "Hide Clash"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Hide the clash decorator"

    @classmethod
    def poll(cls, context):
        if not ClashDecorator.is_installed:
            cls.poll_message_set("No clash selected.")
            return False
        return True

    def execute(self, context):
        ClashDecorator.uninstall()
        tool.Blender.update_all_viewports(context)
        return {"FINISHED"}


class SelectClashListItem(bpy.types.Operator):
    bl_idname = "bim.select_clash_list_item"
    bl_label = ""
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Select clash (Shift: range, Ctrl: toggle)"
    index: bpy.props.IntProperty(options={"HIDDEN"})

    def invoke(self, context, event):
        props = tool.Clash.get_clash_props()
        clash_set = props.active_clash_set
        if not clash_set:
            return {"CANCELLED"}
        clashes = clash_set.clashes
        if self.index >= len(clashes):
            return {"CANCELLED"}

        if event.shift and props.last_selected_clash_index >= 0:
            start = min(props.last_selected_clash_index, self.index)
            end = max(props.last_selected_clash_index, self.index)
            target = not clashes[self.index].selected
            shown = clash_history.visible_rows(clash_set)  # fork: rows hidden by the status filter stay as they are
            for i in range(start, end + 1):
                if shown is None or i in shown:
                    clashes[i].selected = target
        elif event.ctrl:
            clashes[self.index].selected = not clashes[self.index].selected
        else:
            for clash in clashes:
                clash.selected = False
            clashes[self.index].selected = True

        props.last_selected_clash_index = self.index
        props.active_clash_index = self.index
        return {"FINISHED"}

    def execute(self, context):
        return {"FINISHED"}


class SelectAllClashes(bpy.types.Operator):
    bl_idname = "bim.select_all_clashes"
    bl_label = "Select All Clashes"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = tool.Clash.get_clash_props()
        clash_set = props.active_clash_set
        if not clash_set:
            return {"CANCELLED"}
        # fork: with a status filter, only the clashes the list shows.
        shown = clash_history.visible_rows(clash_set)
        rows = [c for i, c in enumerate(clash_set.clashes) if shown is None or i in shown]
        target = not all(c.selected for c in rows)
        for clash in rows:
            clash.selected = target
        return {"FINISHED"}


class SmartClashGroup(bpy.types.Operator):
    bl_idname = "bim.smart_clash_group"
    bl_label = "Smart Group Clashes"
    bl_options = {"REGISTER", "UNDO"}
    filepath: bpy.props.StringProperty(subtype="FILE_PATH")

    @classmethod
    def poll(cls, context):
        props = tool.Clash.get_clash_props()
        if not props.active_clash_set:
            return False
        return clash_history.is_there(tool.Clash.get_clash_json_path(props.active_clash_set.name))

    def execute(self, context):
        from ifcclash import ifcclash

        settings = ifcclash.ClashSettings()
        props = tool.Clash.get_clash_props()
        assert props.active_clash_set
        clash_set_name = props.active_clash_set.name

        clash_json = tool.Clash.get_clash_json_path(clash_set_name)
        smart_json = tool.Clash.get_smart_groups_json_path(clash_set_name)

        self.filepath = str(clash_json)
        settings.output = self.filepath
        settings.logger = logging.getLogger("Clash")
        settings.logger.setLevel(logging.DEBUG)
        ifc_clasher = ifcclash.Clasher(settings)

        with open(clash_json) as f:
            clash_sets = json.load(f)

        smart_grouped_clashes = ifc_clasher.smart_group_clashes(clash_sets, props.smart_clash_grouping_max_distance)

        with open(smart_json, "w") as f:
            f.write(json.dumps(smart_grouped_clashes))
        clash_history.look_again()  # the button that loads them asks for this file

        active_clash_set = props.active_clash_set
        assert active_clash_set
        active_clash_set.smart_clash_groups.clear()
        active_clash_set.active_smart_group_index = 0

        for clash_set, smart_groups in smart_grouped_clashes.items():
            if clash_set != clash_set_name:
                continue
            for smart_group, global_id_pairs in smart_groups[0].items():
                new_group = active_clash_set.smart_clash_groups.add()
                new_group.number = f"{smart_group}"
                for pair in global_id_pairs:
                    for id in pair:
                        new_global_id = new_group.global_ids.add()
                        new_global_id.name = id

        return {"FINISHED"}


class LoadSmartGroupsForActiveClashSet(bpy.types.Operator):
    bl_idname = "bim.load_smart_groups_for_active_clash_set"
    bl_label = "Load Smart Groups for Active Clash Set"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        props = tool.Clash.get_clash_props()
        if not props.active_clash_set:
            return False
        return clash_history.is_there(tool.Clash.get_smart_groups_json_path(props.active_clash_set.name))

    def execute(self, context):
        props = tool.Clash.get_clash_props()
        assert props.active_clash_set
        clash_set_name = props.active_clash_set.name

        smart_json = tool.Clash.get_smart_groups_json_path(clash_set_name)

        with open(smart_json) as f:
            smart_grouped_clashes = json.load(f)

        active_clash_set = props.active_clash_set
        assert active_clash_set
        active_clash_set.smart_clash_groups.clear()
        active_clash_set.active_smart_group_index = 0

        for clash_set, smart_groups in smart_grouped_clashes.items():
            if clash_set != clash_set_name:
                continue
            for smart_group, global_id_pairs in smart_groups[0].items():
                new_group = active_clash_set.smart_clash_groups.add()
                new_group.number = f"{smart_group}"
                for pair in global_id_pairs:
                    for guid in pair:
                        new_global_id = new_group.global_ids.add()
                        new_global_id.name = guid

        return {"FINISHED"}


class SelectSmartGroup(bpy.types.Operator):
    bl_idname = "bim.select_smart_group"
    bl_label = "Move to Smart Group"
    bl_options = {"REGISTER", "UNDO"}
    move_camera: bpy.props.BoolProperty(default=True, options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        # No IFC needed: a coordination file with only links can show its smart groups too.
        if not tool.Clash.get_clash_props().active_smart_group:
            cls.poll_message_set("No smart group selected.")
            return False
        return True

    def execute(self, context):
        ifc_file = tool.Ifc.get()
        props = tool.Clash.get_clash_props()
        selected_smart_group = props.active_smart_group
        assert selected_smart_group

        from collections import defaultdict

        products: list[ifcopenshell.entity_instance] = []
        pair_highlights: dict = defaultdict(list)

        # Build a guid→pair lookup from active clash set results, plus a
        # guid→Clash-entry lookup (both GUID orders - a smart group's pair
        # order doesn't necessarily match the original clash's a/b order) so
        # the intersection cache below can be checked/populated the same way
        # SelectClash does.
        pair_lookup: dict[str, str] = {}
        clash_prop_lookup: dict = {}
        if props.active_clash_set and props.active_clash_set.clashes_loaded:
            for clash in props.active_clash_set.clashes:
                key = f"{clash.a_global_id}-{clash.b_global_id}"
                pair_lookup[key] = clash.clash_pair
                clash_prop_lookup[key] = clash
                clash_prop_lookup[f"{clash.b_global_id}-{clash.a_global_id}"] = clash

        # `global_ids` is a_global_id, b_global_id, a_global_id, b_global_id, ...
        global_ids = list(selected_smart_group.global_ids)
        total = len(global_ids) // 2
        build_volumes = total == 1 or props.build_clash_volumes
        print(
            f"\n[Bonsai Clash] Activating smart group '{selected_smart_group.name}' ({total} pair(s))"
            + ("" if build_volumes else " (no new clash volumes - 'Build Clash Volumes' is off)")
            + "..."
        )
        _t0 = time.time()
        log = print if total == 1 else (lambda *args, **kwargs: None)
        report_every = max(1, total // 10)
        link_index = SelectClash.build_link_guid_index() if total > 1 else None
        todo: list[dict] = []

        positions = []
        resolved_any = False
        for pi, i in enumerate(range(0, len(global_ids) - 1, 2)):
            if total > 1 and ((pi + 1) % report_every == 0 or pi + 1 == total):
                print(
                    f"[Bonsai Clash]   {pi + 1}/{total} ({100 * (pi + 1) // total}%), {time.time() - _t0:.0f}s",
                    flush=True,
                )
            log(f"[Bonsai Clash]   [{pi + 1}/{total}] {global_ids[i].name} vs {global_ids[i + 1].name}")

            a_highlight, a_product = SelectClash.resolve_global_id_highlight(ifc_file, global_ids[i].name, link_index)
            b_highlight, b_product = SelectClash.resolve_global_id_highlight(
                ifc_file, global_ids[i + 1].name, link_index
            )
            log(f"[Bonsai Clash]     A: {'found' if a_highlight else 'not found'} ({global_ids[i].name})")
            log(f"[Bonsai Clash]     B: {'found' if b_highlight else 'not found'} ({global_ids[i + 1].name})")

            if a_product:
                products.append(a_product)
            if b_product:
                products.append(b_product)

            pair = pair_lookup.get(f"{global_ids[i].name}-{global_ids[i + 1].name}", "ab")
            g1 = pair[0] if len(pair) >= 1 else "a"
            g2 = pair[1] if len(pair) >= 2 else "b"

            cached_clash_prop = clash_prop_lookup.get(f"{global_ids[i].name}-{global_ids[i + 1].name}")
            intersection = None
            if a_highlight or b_highlight:
                resolved_any = True
            if total > 1:
                # Several clashes: no geometry read here (it's what made big groups slow) - the
                # camera aims at the clash points, and missing volumes are built afterwards.
                if cached_clash_prop is not None:
                    positions.append(Vector(cached_clash_prop.p1))
                    if cached_clash_prop.has_cached_intersection:
                        intersection = tool.Clash.read_cached_intersection(cached_clash_prop)
                    elif build_volumes and a_highlight and b_highlight:
                        todo.append(
                            SelectClash.volume_todo(
                                g1 + g2,
                                len(pair_highlights[g1 + g2]),
                                a_highlight,
                                b_highlight,
                                props.active_clash_set,
                                cached_clash_prop,
                            )
                        )
            else:
                log(f"[Bonsai Clash]     Resolving geometry...")
                _tg = time.time()
                geometry_a = ClashDecorator.resolve_highlight_geometry(ClashDecorator._normalize_highlight(a_highlight))
                geometry_b = ClashDecorator.resolve_highlight_geometry(ClashDecorator._normalize_highlight(b_highlight))
                log(f"[Bonsai Clash]     Geometry resolved in {time.time() - _tg:.2f}s")
                if geometry_a:
                    positions.extend(geometry_a[0])
                if geometry_b:
                    positions.extend(geometry_b[0])
                if geometry_a and geometry_b:
                    if cached_clash_prop is not None and cached_clash_prop.has_cached_intersection:
                        intersection = tool.Clash.read_cached_intersection(cached_clash_prop)
                        log(f"[Bonsai Clash]     Using cached intersection volume")
                    else:
                        log(f"[Bonsai Clash]     Computing intersection volume...")
                        _ti = time.time()
                        intersection = SelectClash.compute_clash_volume(
                            geometry_a, geometry_b, props.active_clash_set, cached_clash_prop
                        )
                        log(f"[Bonsai Clash]     Intersection done in {time.time() - _ti:.2f}s")
                        if intersection is not None and cached_clash_prop is not None:
                            tool.Clash.write_cached_intersection(cached_clash_prop, intersection)
                else:
                    log(f"[Bonsai Clash]     Skipping intersection (geometry missing for one or both sides)")

            pair_highlights[g1 + g2].append(
                {
                    "a": a_highlight,
                    "b": b_highlight,
                    "intersection": intersection,
                    "soft": cached_clash_prop is not None and cached_clash_prop.clash_type == "clearance",
                    # fork: drawn in its own colour
                    "duplicate": cached_clash_prop is not None and cached_clash_prop.clash_type == "duplicate",
                }
            )

        if not resolved_any:
            print(f"[Bonsai Clash] No clashes resolved — nothing to display.")
            return {"FINISHED"}

        print(f"[Bonsai Clash]   Installing decorator...")
        tool.Spatial.select_products(products, unhide=True)
        ClashDecorator.install(bpy.context)
        ClashDecorator.set_clash_objects(dict(pair_highlights))
        VolumeJob.start(props.active_clash_set.name, todo)
        print(f"[Bonsai Clash] Done in {time.time() - _t0:.2f}s\n")

        if self.move_camera and positions:
            target = sum(positions, Vector()) / len(positions)
            tool.Clash.look_at(target, target + Vector((5, 5, 5)))
            context_override = tool.Blender.get_viewport_context()
            with bpy.context.temp_override(**context_override):
                bpy.ops.view3d.view_selected()
        return {"FINISHED"}
