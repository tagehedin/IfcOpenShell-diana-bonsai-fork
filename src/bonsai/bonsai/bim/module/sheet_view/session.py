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
"""The open sheet: a paper and one object per view, 1 mm on paper = 1 mm in Blender, shown alone in local view.

The objects ARE the placement while a sheet is open, so G, Ctrl snapping, typed distances and Ctrl+Z work as on any
object. They are not IFC elements. Placements go into the IFC when the project is saved, the sheet is exported or
closed. Nothing is loaded before a sheet is opened, and a sheet left open is closed when the .blend is loaded.
"""

from __future__ import annotations

import os

import bpy
from mathutils import Matrix, Quaternion, Vector

import bonsai.tool as tool
from bonsai.bim.module.sheet_view import placement

COLLECTION = "Sheet View"
REF = "sheet_view_ref"  # on a view object: its reference id
PAPER = "sheet_view_paper"
MM = 0.001
SNAP = "sheet_view_snap"  # on the collection: the snap settings from before
VIEW = "sheet_view_before"  # on the collection: how the 3D view looked
_snap_before: list[str] = []
_before: dict = {}  # how each 3D view looked: {space pointer: (...)}


def collection() -> bpy.types.Collection | None:
    return bpy.data.collections.get(COLLECTION)


def sheet():
    """The open sheet's IfcDocumentInformation, or None."""
    col = collection()
    ifc_file = tool.Ifc.get()
    if col is None or ifc_file is None:
        return None
    try:
        found = ifc_file.by_id(int(col.get("sheet", 0)))
    except RuntimeError:
        return None
    return found if found.is_a("IfcDocumentInformation") else None


def paper_size() -> tuple[float, float]:
    col = collection()
    return (col["width"], col["height"]) if col else (0.0, 0.0)


def view_objects() -> dict[int, bpy.types.Object]:
    col = collection()
    out: dict[int, bpy.types.Object] = {}
    for obj in sorted(col.objects, key=lambda o: o.name) if col else ():
        if REF in obj:
            out.setdefault(obj[REF], obj)  # a Shift+D copy has the same id: the first one counts
    return out


def paper() -> bpy.types.Object | None:
    col = collection()
    return next((o for o in col.objects if PAPER in o), None) if col else None


def to_world(x: float, y: float) -> Vector:
    """Paper mm from the top left corner, y down -> Blender, the paper's lower left corner in the origin."""
    return Vector((x * MM, (paper_size()[1] - y) * MM, 0.0))


def to_paper(point) -> tuple[float, float]:
    return point[0] / MM, paper_size()[1] - point[1] / MM


def centres() -> dict[int, tuple[float, float]]:
    return {ref: to_paper(obj.matrix_world.translation) for ref, obj in view_objects().items()}


def _quad(name: str, x0, y0, x1, y1) -> bpy.types.Mesh:
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(x0, y0, 0), (x1, y0, 0), (x1, y1, 0), (x0, y1, 0)], [], [(0, 1, 2, 3)])
    return mesh


def _add(col, name: str, mesh, key: str, value) -> bpy.types.Object:
    obj = bpy.data.objects.new(name, mesh)
    obj[key] = value
    obj.lock_location = (False, False, True)
    obj.lock_rotation = (True, True, True)
    obj.lock_scale = (True, True, True)
    col.objects.link(obj)
    return obj


def view_name(ref: int) -> str:
    reference = tool.Ifc.get().by_id(ref)
    return os.path.splitext(os.path.basename((reference.Location or "").replace("\\", "/")))[0] or "View"


def build(the_sheet) -> tuple[int, int]:
    """Create the paper and view objects of a sheet. Returns (views, views the IFC places elsewhere than the layout
    file does)."""
    remove_objects()
    placement.reconcile(the_sheet)
    width, height, _titleblock, entries = placement.read_layout(placement.layout_path(the_sheet))
    col = bpy.data.collections.new(COLLECTION)
    bpy.context.scene.collection.children.link(col)
    col["sheet"], col["width"], col["height"] = the_sheet.id(), width, height
    _add(col, "Paper", _quad("Paper", 0, 0, width * MM, height * MM), PAPER, 1).hide_select = True
    snap_to_corners()
    known = placement.stored(the_sheet)
    differs = 0
    for entry in entries:
        try:
            name = view_name(entry.ref)
        except RuntimeError:
            continue  # the layout file has a view the IFC no longer knows
        centre = known.get(entry.ref, entry.centre)
        differs += max(abs(centre[0] - entry.centre[0]), abs(centre[1] - entry.centre[1])) > 0.05
        add_view(entry, name, centre)
    from bonsai.bim.module.sheet_view import marks, pictures

    pictures.build(the_sheet)
    marks.build(the_sheet)
    return len(view_objects()), differs


def add_missing_views() -> None:
    """Objects for the views that came onto the open sheet since it was opened."""
    _w, _h, _titleblock, entries = placement.read_layout(placement.layout_path(sheet()))
    there = view_objects()
    for entry in entries:
        if entry.ref not in there:
            obj = add_view(entry, view_name(entry.ref), entry.centre)
            for _window, _area, _region, space in shown_views(everywhere=True):
                obj.local_view_set(space, True)


def snap_to_corners() -> None:
    """On a sheet Ctrl snaps to corners and edges. Bonsai's own setting also snaps to faces, and the paper is one big
    face: a view jumped to the mouse as soon as it was moved."""
    global _snap_before
    settings = bpy.context.scene.tool_settings
    if not _snap_before:
        _snap_before = [str(int(settings.use_snap)), *sorted(settings.snap_elements_base), "|",
                        *sorted(settings.snap_elements_individual)]  # fmt: skip
    collection()[SNAP] = _snap_before  # also in the .blend, for a file saved with a sheet open
    settings.snap_elements_individual = set()
    settings.snap_elements_base = {"VERTEX", "EDGE", "EDGE_MIDPOINT"}
    settings.use_snap = False


def restore_snap() -> None:
    """Blender's undo does not touch these settings, so they are put back by hand, also when Ctrl+Z took the sheet."""
    global _snap_before
    col = collection()
    saved = _snap_before or list(col.get(SNAP, ()) if col else ())
    _snap_before = []
    if col and SNAP in col:
        del col[SNAP]  # put back once: what the user sets after that is theirs
    if "|" not in saved:
        return
    settings, at = bpy.context.scene.tool_settings, saved.index("|")
    try:
        settings.snap_elements_base = set(saved[1:at])
        settings.snap_elements_individual = set(saved[at + 1 :])
        settings.use_snap = saved[0] == "1"
    except TypeError:
        pass  # saved by another Blender version


def add_view(entry: placement.Entry, name: str, centre) -> bpy.types.Object:
    w, h = entry.width * MM / 2, entry.height * MM / 2
    obj = _add(collection(), name, _quad(name, -w, -h, w, h), REF, entry.ref)
    obj.location = to_world(*centre)
    obj.matrix_world = Matrix.Translation(obj.location)
    return obj


def remove_objects() -> None:
    col = collection()
    if col is None:
        return
    restore_snap()
    meshes = {o.data for o in col.objects if o.type == "MESH"}
    for obj in list(col.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for mesh in meshes:
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    bpy.data.collections.remove(col)


# --- into the IFC ----------------------------------------------------------------------------------------------


def store() -> bool:
    from bonsai.bim.module.sheet_view import marks, pictures

    if (the_sheet := sheet()) is None:
        return False
    moved = placement.store(the_sheet, centres())
    moved = pictures.store(the_sheet, pictures.placed()) or moved
    return marks.store(the_sheet, marks.placed()) or moved


def store_if_open(the_sheet) -> None:
    if (opened := sheet()) is not None and opened.id() == the_sheet.id():
        store()


def on_project_save() -> None:
    """Called when the user saves the project: the open sheet's placements go along, and the layout files of sheets
    that were arranged here follow. A layout file arranged in another program is left alone."""
    store()
    for the_sheet in placement.placed_sheets(tool.Ifc.get()):
        if the_sheet.id() not in placement.moved_since_save:
            continue
        try:
            placement.bring_layout_in_line(the_sheet)
            placement.moved_since_save.discard(the_sheet.id())
        except Exception as e:  # a damaged or locked layout file must never stop the project from being saved
            print(f"Sheet View: could not update {placement.layout_path(the_sheet)}: {e}")


# --- the 3D view -----------------------------------------------------------------------------------------------


def _views(everywhere: bool = False):
    """The 3D views on screen now; everywhere: also those in the workspace tabs that are not in front."""
    in_front = {window.screen: window for window in bpy.context.window_manager.windows}
    screens = dict(in_front)
    if everywhere:
        first = next(iter(in_front.values()), None)
        screens.update({s: first for s in bpy.data.screens if s not in in_front and first and not s.is_temporary})
    for screen, window in screens.items():
        for area in screen.areas:
            if area.type == "VIEW_3D":
                region = next((r for r in area.regions if r.type == "WINDOW"), None)
                if region:
                    yield window, area, region, area.spaces.active


def is_shown(space) -> bool:
    obj = paper()
    return obj is not None and space.local_view is not None and obj.local_view_get(space)


def shown_views(everywhere: bool = False) -> list:
    return [v for v in _views(everywhere) if is_shown(v[3])]


def follow_tab() -> bool:
    """The sheet stays open in its workspace tab while the user models in another one. There the paper must not lie
    in the model, and snapping must be as it was. True when something changed."""
    col = collection()
    away = not shown_views()
    if col is None or col.hide_viewport == away:
        return False
    col.hide_viewport = away
    if away:
        restore_snap()
    else:
        snap_to_corners()
    return True


def _toggle_local_view(window, area, region) -> None:
    with bpy.context.temp_override(window=window, screen=area.id_data, area=area, region=region):
        bpy.ops.view3d.localview(frame_selected=False)


def show(context) -> bool:
    """Look straight at the sheet, alone, in the 3D view the user works in (else the largest one)."""
    views = list(_views())
    if not views:
        return False
    window, area, region, space = next(
        (v for v in views if v[1] == context.area), max(views, key=lambda v: v[2].width * v[2].height)
    )
    if space.local_view is not None:
        _toggle_local_view(window, area, region)
    r3d = space.region_3d
    _before[space.as_pointer()] = (
        r3d.view_perspective, r3d.view_rotation.copy(), r3d.view_location.copy(), r3d.view_distance, r3d.lock_rotation,
    )  # fmt: skip
    # Also in the .blend: a file saved with a sheet open is loaded without it, looking at the model as before.
    collection()[VIEW] = [
        float(r3d.view_perspective == "PERSP"), *r3d.view_rotation, *r3d.view_location, r3d.view_distance,
    ]  # fmt: skip
    for obj in list(context.view_layer.objects.selected):
        if obj is not None:  # a view of the sheet that was open before is gone, but still counted
            obj.select_set(False)
    objects = list(collection().objects)
    for obj in objects:
        obj.hide_select = False
        obj.select_set(True)
    context.view_layer.objects.active = paper()
    _toggle_local_view(window, area, region)
    for obj in objects:
        obj.select_set(False)
    paper().hide_select = True
    context.view_layer.objects.active = None
    if r3d.view_perspective == "CAMERA":
        r3d.view_perspective = "ORTHO"
    r3d.view_perspective = "ORTHO"
    r3d.view_rotation = Quaternion()
    r3d.lock_rotation = True
    _show_buttons(area)
    # Blender only knows the tab once the sidebar has been drawn with a sheet open, so ask again a moment later.
    bpy.app.timers.register(_show_buttons_later, first_interval=0.2)
    frame(space, region)
    return True


def _show_buttons(area) -> None:
    """The sidebar on the Sheet tab: the sheet's buttons instead of the model's."""
    side = next((r for r in area.regions if r.type == "UI"), None)
    if side is not None and side.width > 1:
        try:
            side.active_panel_category = "Sheet"
        except (AttributeError, TypeError):
            pass


def _show_buttons_later() -> None:
    if sheet() is None:
        return
    for _window, area, _region, _space in _views():
        _show_buttons(area)
        area.tag_redraw()


def frame(space, region) -> None:
    """The whole sheet, in the part of the 3D view that the toolbar and the sidebar leave free."""
    width, height = paper_size()
    left = right = 0
    area = next((a for _w, a, r, _s in _views() if r == region), None)
    for other in area.regions if area else ():
        if other.type in ("TOOLS", "UI") and 1 < other.width and other.x < region.x + region.width:
            if other.type == "TOOLS":
                left = max(left, other.x + other.width - region.x)
            else:
                right = max(right, region.x + region.width - other.x)
    free = region.width - left - right
    if free < region.width / 3:  # a very narrow 3D view: then under the panels after all
        left, right, free = 0, 0, region.width
    low = high = 0
    from bonsai.bim.module.simple import modes

    if area and any(w.screen == area.id_data and modes.mode_of(w.workspace) == "SHEETS" for w, *_ in _views()):
        scale = bpy.context.preferences.system.ui_scale  # clear of the bar at the bottom and the modes at the top
        low, high = 125 * scale, 95 * scale
    metres = max(width / free, height / max(region.height - low - high, 100)) * MM * 1.06  # per pixel
    r3d = space.region_3d
    r3d.view_location = (
        width * MM / 2 + (right - left) / 2 * metres, height * MM / 2 + (high - low) / 2 * metres, 0.0
    )  # fmt: skip
    # In an orthographic view the longer side of the region shows distance * sensor / lens metres (sensor 72 there).
    r3d.view_distance = max(region.width, region.height) * metres * space.lens / 72


def leave() -> None:
    """Back to the model in every 3D view that shows the sheet."""
    for window, area, region, space in list(_views(everywhere=True)):
        saved = _before.pop(space.as_pointer(), None)
        if space.local_view is not None and (saved is not None or is_shown(space)):
            _toggle_local_view(window, area, region)
        if saved is not None:
            r3d = space.region_3d
            r3d.view_perspective, r3d.view_rotation, r3d.view_location, r3d.view_distance, r3d.lock_rotation = saved


def close() -> None:
    """Without storing: the operator does that first."""
    leave()
    remove_objects()
    from bonsai.bim.module.sheet_view import display

    display.forget()


@bpy.app.handlers.persistent
def load_post(*_args) -> None:
    global _snap_before
    _before.clear()
    _snap_before = []
    if collection() is None:
        return
    for window, area, region, space in shown_views(everywhere=True):
        r3d = space.region_3d
        saved = list(collection().get(VIEW, ()))
        _toggle_local_view(window, area, region)
        if len(saved) == 9:
            r3d.view_perspective = "PERSP" if saved[0] else "ORTHO"
            r3d.view_rotation, r3d.view_location, r3d.view_distance = saved[1:5], saved[5:8], saved[8]
        r3d.lock_rotation = False
    close()
