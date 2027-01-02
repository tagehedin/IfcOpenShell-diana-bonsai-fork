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
"""Spaces in Simple: the storey seen from above, cut as in a plan, and the rooms on it. Every room says its number,
name and size where it lies; a click on it gives its card. The bar has what makes rooms and checks them. All of it is the
Rooms module's own data, so its panel shows the same (fork)."""

import json
import time
from collections import Counter

import bpy
import ifcopenshell.util.element
import ifcopenshell.util.unit
import shapely
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.apartment import core as apartments
from bonsai.bim.module.pool.operator import DrawOutline
from bonsai.bim.module.rooms import operator as rooms
from bonsai.bim.module.rooms import rooms_core as rc
from bonsai.tool.fork_raycast import ForkRaycast

from . import card, menus, storeys
from .menus import Tile

MODE = "SPACES"
FROM_ABOVE = (MODE, "ANALYSIS")  # where a storey can be seen so
KEPT = "fork_simple_spaces"  # on the scene, so that a file that was saved here is put back as it was
SEEN = "fork_simple_spaces_seen"  # on the workspace: it has been turned to the plan once
CUT = 1.2  # m above the floor, as in a plan
UNDER = 0.5  # m below it: the floor itself is seen
BAR = (
    ("PLACE", "Place Rooms", [[(4, 4), (20, 4), (20, 20), (4, 20), (4, 4)], [(12, 8), (12, 16)], [(8, 12), (16, 12)]]),
    ("DRAW", "Draw a Room", [[(4, 20), (4, 6), (14, 6), (14, 11), (20, 11), (20, 20), (4, 20)], [(12, 3), (16, 3)], [(14, 1), (14, 5)]]),
    ("NUMBER", "Number", [[(5, 7), (8, 4), (8, 20)], [(13, 7), (15, 4), (19, 4), (20, 8), (13, 20), (20, 20)]]),
    ("CHECK", "Check", [[(4, 12), (10, 18), (20, 5)]]),
    ("UPDATE", "Update", [[(19, 8), (15, 5), (10, 5), (6, 8), (5, 12), (6, 16), (10, 19), (15, 19), (19, 16)], [(19, 3), (19, 8), (14, 8)]]),
    ("APARTMENTS", "Apartments", [[(3, 11), (12, 3), (21, 11)], [(6, 9), (6, 20), (18, 20), (18, 9)], [(10, 20), (10, 14), (14, 14), (14, 20)]]),
    ("AREAS", "Areas", [[(4, 4), (20, 4), (20, 20), (4, 20), (4, 4)], [(4, 12), (12, 4)], [(4, 20), (20, 4)], [(12, 20), (20, 12)]]),
    ("PANELS", "Panels", [[(3, 5), (21, 5), (21, 19), (3, 19), (3, 5)], [(9, 5), (9, 19)], [(5, 9), (7, 9)], [(5, 12), (7, 12)]]),
    ("DIVIDE", "Divide", [[(4, 4), (20, 4), (20, 20), (4, 20), (4, 4)], [(12, 2), (12, 6)], [(12, 9), (12, 11)], [(12, 14), (12, 16)], [(12, 19), (12, 22)]]),
)  # fmt: skip
SHAPE = ("MOVED", "OPEN", "MERGE", "SPLIT")  # another shape than that of the walls round it
WRONG = (*SHAPE, "NO_GEOMETRY", "ERROR", "NOTE")


class Label:
    """What a room says in the view."""

    def __init__(self, space, obj, area_scale: float):
        self.id, self.guid, self.obj = space.id(), space.GlobalId, obj
        self.name = " ".join(x for x in (space.Name, space.LongName) if x) or "Room"
        area = ifcopenshell.util.element.get_pset(space, rc.QTO, "NetFloorArea")
        self.area = float(area) * area_scale if area else 0.0
        self.note = f"{self.area:.1f} m²".replace(".", ",") if area else ""
        function = ifcopenshell.util.element.get_pset(space, rc.PSET_ROOM, "Rumsfunktion")
        self.lacks = not function and not rc.is_outdoor(space)


_labels: tuple = (None, 0.0, [])  # looked up at most once a second


def storey():
    found = storeys.active_id()
    return tool.Ifc.get().by_id(found) if found else None


def labels() -> list[Label]:
    global _labels
    ifc_file, at = tool.Ifc.get(), storey()
    what = (id(ifc_file), at.id() if at else 0)
    if _labels[0] != what or time.monotonic() - _labels[1] > 1:
        scale = ifcopenshell.util.unit.calculate_unit_scale(ifc_file, "AREAUNIT")
        found = [(s, tool.Ifc.get_object(s)) for s in (rc.storey_spaces(at, True) if at else ())]
        _labels = (what, time.monotonic(), [Label(s, o, scale) for s, o in found if o is not None])
    return _labels[2]


def look_again() -> None:
    global _labels
    _labels = (None, 0.0, [])


def middle_of(obj) -> Vector:
    """The middle of its upper side, where its text stands."""
    corners = [Vector(c) for c in obj.bound_box]
    middle = sum(corners, Vector()) / 8
    middle.z = max(c.z for c in corners)
    middle = obj.matrix_world @ middle
    if planes := ForkRaycast.view_planes:
        middle.z = min(middle.z, planes[0][3])  # not above where the room is cut
    return middle


# --- the storey is cut ------------------------------------------------------------------------------------


_here: tuple = (None, "")  # the same as on the scene, for this project: Ctrl+Z may take it from there


def _kept() -> dict:
    ours = _here[1] if _here[0] == id(tool.Ifc.get()) else ""
    return json.loads(bpy.context.scene.get(KEPT) or ours or "{}")


def _keep(what: dict) -> None:
    global _here
    text = json.dumps(what)
    _here = (id(tool.Ifc.get()), text)
    bpy.context.scene[KEPT] = text


def _forget_kept() -> None:
    global _here
    _here = (None, "")
    if KEPT in bpy.context.scene:
        del bpy.context.scene[KEPT]


def _put_back(guids) -> None:
    """What lay over the heads was hidden here until 2612271509, and a file that was saved then still has it so."""
    for guid in guids:
        element = storeys.by_guid(guid)
        obj = tool.Ifc.get_object(element) if element is not None else None
        if obj is not None and obj.name in bpy.context.view_layer.objects:
            obj.hide_set(False)


def cut() -> list[tuple[float, float, float, float]]:
    """The planes that the storey lies between: a, b, c, d of ax + by + cz + d >= 0. None for the whole building.

    The view cuts the model, own and linked, and nothing is hidden: hiding a storey makes Blender work out the whole
    scene, and send all of it to the graphics card again when it is shown. That took 5 to 15 s in a large project."""
    kept = _kept()
    at = storey() if kept and not kept.get("all") else None
    floor = tool.Ifc.get_object(at) if at else None
    if floor is None:
        return []
    z = floor.matrix_world.translation.z
    return [(0.0, 0.0, -1.0, z + CUT), (0.0, 0.0, 1.0, UNDER - z)]


def keep_cut(view) -> None:
    """Called with the RegionView3D for every picture: the cut follows the storey, and comes back after a file was
    opened. The clipping planes that somebody made cut here too."""
    if not _kept() or tool.ClipBox.get_active_planes():
        ForkRaycast.view_planes = []
        return
    planes = ForkRaycast.view_planes = cut()
    if not bpy.app.timers.is_registered(_watch):
        bpy.app.timers.register(_watch, first_interval=1.0)
    _clip(view, planes)


def _is_cut_by(view, planes) -> bool:
    return bool(planes) and view.use_clip_planes and all(abs(a - b) < 1e-3 for a, b in zip(planes[0], view.clip_planes[0]))  # fmt: skip


def _clip(view, planes) -> None:
    from bonsai.tool import fork_clipping

    planes = planes + [(*normal, -normal.dot(point)) for point, normal in tool.Project.get_clipping_planes_normals()]
    if not planes:
        fork_clipping.turn_off(view)
        return
    wanted = [planes[i % len(planes)] for i in range(6)]
    if view.use_clip_planes and all(
        abs(a - b) < 1e-3 for ours, its in zip(wanted, view.clip_planes) for a, b in zip(ours, its)
    ):
        return
    fork_clipping.turn_on(view, wanted, is_drawing=True)


def why_not_seen(target, context):
    """For Why Can't I See It?"""
    from bonsai.bim.module.project import visibility_why as why

    points = why.world_points(target) if ForkRaycast.view_planes else None
    if points is not None and len(points) and why._all_outside(points, ForkRaycast.view_planes):
        return why.Reason("Spaces shows one storey, cut above the floor. It is above or below that.")
    return None


def rows() -> list[tuple]:
    """The storeys as the list shows them: here only the one that is looked into is seen."""
    kept = _kept()
    if not kept or kept.get("all"):
        return storeys.rows()
    return [(*row[:4], row[3]) for row in storeys.rows()]


def go(context, storey_id: int, show: str) -> None:
    """Another storey, or the whole building. Not an operator: Blender works out the whole scene around those."""
    kept = _kept()
    kept["all"] = show == "ALL"
    if show != "ALL" and storey_id != storeys.active_id():
        tool.Spatial.set_default_container(tool.Ifc.get().by_id(storey_id))
    _keep(kept)
    _show_it()
    look_again()
    keep_cut(context.region_data)
    context.region.tag_redraw()


def _show_it() -> None:
    """The storey itself may have been hidden in Model."""
    at, kept = storey(), _kept()
    hidden = storeys.hidden()
    if kept.get("all"):
        need = hidden
    else:
        need = [at.GlobalId] if at is not None and at.GlobalId in hidden else []
    if need:
        if kept.get("storeys") is None:
            kept["storeys"] = hidden  # to be hidden again on the way out
            _keep(kept)
        storeys.hide([guid for guid in hidden if guid not in need])
    tool.Spatial.show_rooms(True)


def is_on() -> bool:
    """Is a storey seen from above now?"""
    return bool(_kept())


def enter(context, always: bool = False) -> None:
    """Called with the 3D view as context. always: turn the view to the plan, also when that was done once before."""
    if storeys.active_id() == 0 or storey() is None:
        rows = storeys.rows()
        if not rows:
            return
        tool.Spatial.set_default_container(tool.Ifc.get().by_id(rows[-1][0]))
    before = _kept()  # a file that was saved here, or one that comes from Analysis: the rooms are seen because of us
    rooms_seen = before.get("rooms") if before else tool.Spatial.get_spatial_props().is_visible
    _keep({"rooms": rooms_seen, "storeys": before.get("storeys")})
    _show_it()
    look_again()
    keep_cut(context.region_data)
    if always or not context.workspace.get(SEEN):
        context.workspace[SEEN] = True
        context.view_layer.update()  # which walls are seen is known after this
        _from_above(context)


def _from_above(context) -> None:
    """The storey's walls fill the part of the view that the list of storeys, the bar and the tabs leave free."""
    at, everything = storey(), _kept().get("all")
    corners = [
        obj.matrix_world @ Vector(c)
        for wall in tool.Ifc.get().by_type("IfcWall")
        if everything or ifcopenshell.util.element.get_container(wall, ifc_class="IfcBuildingStorey") == at
        if isinstance(obj := tool.Ifc.get_object(wall), bpy.types.Object) and obj.visible_get()
        for c in obj.bound_box
    ]
    region, view, u = context.region, context.region_data, context.preferences.system.ui_scale
    view.view_perspective, view.view_rotation = "ORTHO", (1, 0, 0, 0)
    if not corners:
        return
    low, high = (Vector(map(f, zip(*corners))) for f in (min, max))
    pixel = max(
        (high.x - low.x) / max(region.width - 480 * u, 200), (high.y - low.y) / max(region.height - 250 * u, 200), 0.001
    )
    view.view_location = (low + high) / 2
    view.view_location.y -= 20 * u * pixel  # the bar is higher than the tabs
    view.view_distance = max(region.width, region.height) * pixel * context.space_data.lens / 72


def leave() -> None:
    """The model as it was before, also after the file was closed in between."""
    from . import modes

    kept = _kept()
    if not kept:
        return
    _forget_kept()
    ours, ForkRaycast.view_planes = ForkRaycast.view_planes, []
    for workspace in bpy.data.workspaces:
        for area in (a for s in workspace.screens for a in s.areas if a.type == "VIEW_3D"):
            view = area.spaces.active.region_3d
            if modes.mode_of(workspace) in FROM_ABOVE or _is_cut_by(view, ours):  # a new tab begins as a copy of ours
                _clip(view, [])
    _put_back(kept.get("lifted", ()))
    if kept.get("storeys") is not None:
        storeys.hide(kept["storeys"])
    shown = bool(kept.get("rooms"))
    if tool.Spatial.get_spatial_props().is_visible != shown:  # a tool has switched them on meanwhile
        tool.Spatial.set_space_visibility(shown)
    elif shown:
        tool.Spatial.hide_rooms_of_hidden_storeys()
    else:
        tool.Spatial.show_rooms(False)


def _watch():
    """The tabs at the top lead out of here too: then the roof is put back as well."""
    from . import modes

    if tool.Ifc.get() is None or not _kept():
        return None
    if modes._making is None and not any(
        modes.mode_of(w.workspace) in FROM_ABOVE for w in bpy.context.window_manager.windows
    ):
        leave()
        return None
    return 1.0


@bpy.app.handlers.persistent
def undone(*_args) -> None:
    """Ctrl+Z may go back to before Spaces was entered, when the rooms were hidden. The card
    that was read last is of objects that are gone."""
    card.forget_seen()
    card.block_card.forget()
    if _here[1] and not bpy.app.timers.is_registered(_show_again):
        bpy.app.timers.register(_show_again, first_interval=0.05)


def _show_again():
    from . import modes

    look_again()
    if tool.Ifc.get() is not None and _kept():
        if any(modes.mode_of(w.workspace) in FROM_ABOVE for w in bpy.context.window_manager.windows):
            _show_it()
    return None


def stop() -> None:
    ForkRaycast.view_planes = []
    if bpy.app.timers.is_registered(_show_again):
        bpy.app.timers.unregister(_show_again)
    if bpy.app.timers.is_registered(_watch):
        bpy.app.timers.unregister(_watch)


# --- the bar ---------------------------------------------------------------------------------------------------


def _run(name: str, **settings):
    def do(context, operator):
        menus.show(MODE, "")
        look_again()
        getattr(bpy.ops.bim, name)("INVOKE_DEFAULT", True, **settings)
        show_new()

    return do


def show_new() -> None:
    """The first room of a project comes with a collection for rooms, which Bonsai keeps hidden."""
    if _kept():
        tool.Spatial.show_rooms(True)
    look_again()


def ready(context, key: str) -> bool:
    return key in ("PLACE", "DRAW", "DIVIDE", "PANELS") or bool(labels())


def _select(space_id: int):
    def do(context, operator):
        choose(context, space_id)

    return do


def choose(context, space_id: int, more: bool = False) -> None:
    label = next((found for found in labels() if found.id == space_id), None)
    if label is None:
        return
    if not more:
        for obj in context.selected_objects:
            obj.select_set(False)
    label.obj.hide_select = False  # rooms are locked against clicks in the model, but here one works with them
    label.obj.select_set(True)
    context.view_layer.objects.active = label.obj


def _all(context, operator) -> None:
    for obj in context.selected_objects:
        obj.select_set(False)
    for label in labels():
        label.obj.hide_select = False
        label.obj.select_set(True)
        context.view_layer.objects.active = label.obj


class AllRooms(bpy.types.Operator):
    bl_idname = "bim.fork_simple_all_rooms"
    bl_label = "Select the Rooms"
    bl_description = "Select every room of the storey you are on"
    bl_options = {"UNDO", "INTERNAL"}

    @classmethod
    def poll(cls, context):
        from . import modes

        if tool.Ifc.get() is None or context.mode != "OBJECT" or context.area is None:
            return False
        return context.area.type == "VIEW_3D" and modes.mode_of(context.workspace) == "SPACES"

    def execute(self, context):
        look_again()
        _all(context, self)
        context.area.tag_redraw()
        return {"FINISHED"}


def tiles(context, key: str) -> list[Tile]:
    if key == "CHECK":
        there, out = {label.id for label in labels()}, []
        for r in context.scene.BIMRoomsProperties.results:
            if r.status not in WRONG or r.space_id not in there:
                continue
            note = r.message.split(".")[0]
            space = tool.Ifc.get().by_id(r.space_id)
            if r.status in SHAPE and not rc.follows_walls(space):
                if ifcopenshell.util.element.get_pset(
                    space, rc.PSET_ROOM, "Rumsfunktion"
                ):  # drawn by hand: that it differs from the walls is meant
                    continue
                note = "It has no room function"
            out.append(Tile(r.label, _select(r.space_id), note))
        return out
    if key == "APARTMENTS":
        return [
            Tile("Find on This Storey", _run("apartment_find"), "rooms with doors between"),
            Tile("New from Selected Rooms", _run("apartment_new")),
            Tile("Number", _run("apartment_number")),
            Tile("Close Gaps", _run("apartment_close_gaps"), "when two have become one"),
            Tile("Check", _run("apartment_check")),
            Tile("Register", _run("apartment_register"), "for a spreadsheet"),
        ]
    if key == "AREAS":
        return [Tile("Work Out Areas", _run("fork_areor_compute")), Tile("Area Plans", _run("fork_areor_plans"))]
    return []


def strip(context) -> list[Tile]:
    at, found = storey(), labels()
    if at is None:
        return []
    size = f"{sum(label.area for label in found):.0f} m²"
    out = [Tile(at.Name or "Storey", lambda c, o: _from_above(c), "See the whole storey from above")]
    if not found:
        return [*out, Tile("No Rooms Yet", _run("rooms_place"), "Make one in every area that has walls all round")]
    out.append(Tile(f"{len(found)} room{'' if len(found) == 1 else 's'}   {size}", _all, "Select them all"))
    if lacks := [label for label in found if label.lacks]:
        about = "They have no function yet. Select them, then choose one on the card"
        out.append(Tile(f"{len(lacks)} without a Function", lambda c, o: _those(c, lacks), about, True))
    return out


def _those(context, found: list[Label]) -> None:
    for obj in context.selected_objects:
        obj.select_set(False)
    for label in found:
        choose(context, label.id, True)


def press(context, key: str, operator) -> None:
    from . import modes

    if key == "PANELS":
        modes.toggle_panels(context.window, MODE)
    elif not ready(context, key):
        operator.report({"INFO"}, "There are no rooms on this storey yet. Place or draw them first")
    elif key == "CHECK":
        bpy.ops.bim.rooms_check()
        if tiles(context, key):
            menus.show(MODE, key)
        else:
            operator.report({"INFO"}, "Every room on this storey matches its walls and has a number and a function")
    elif key in ("APARTMENTS", "AREAS"):
        menus.show(MODE, key)
    else:
        name, settings = {
            "PLACE": ("rooms_place", {}),
            "DRAW": ("fork_draw_room", {}),
            "DIVIDE": ("fork_draw_room_line", {}),
            "NUMBER": ("rooms_number", {}),
            "UPDATE": ("rooms_update", {"scope": "STOREY"}),
        }[key]
        menus.run(context, Tile(next(n for k, n, _i in BAR if k == key), _run(name, **settings)), operator)


# --- a room without walls all round ----------------------------------------------------------------------------


class DrawRoom(DrawOutline, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_draw_room"
    bl_label = "Draw a Room"
    bl_description = (
        "Click once between walls and press Space: the room fills the space between them. Or click round it, for a "
        "room that is open to the next one. Walls and other rooms are left out.\n"
        "Snapping is on from the start; Ctrl turns it off and on"
    )
    snaps_from_the_start = True
    least = 1
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        ready = tool.Ifc.get() is not None and context.space_data is not None and context.space_data.type == "VIEW_3D"
        return ready and storey() is not None

    def build(self, context, points):
        at, ifc_file = storey(), tool.Ifc.get()
        geometry = rooms.StoreyGeometry(at)
        base = rc.storey_z(ifc_file, at)
        taken = [o for o, _base in geometry.footprints.values() if o is not None]
        taken += [o for o, _base in rc.spaces_reaching(ifc_file, geometry.cut_z, exclude=geometry.spaces).values()]
        # the outline is in Blender's coordinates, the walls in the project's
        x0, y0, _z = rooms.ifc_to_blender(0.0, 0.0, 0.0)
        x1, y1, _z = rooms.ifc_to_blender(1.0, 0.0, 0.0)
        along = Vector((x1 - x0, y1 - y0))
        back = [((x - x0) * along.x + (y - y0) * along.y, (y - y0) * along.x - (x - x0) * along.y) for x, y in points]
        if len(back) == 2:
            self.report({"INFO"}, "Click once between walls, or click round the room")
            return {"CANCELLED"}
        if filled := len(back) == 1:
            inside = [p for p in geometry.regions.rooms() if p.contains(shapely.Point(back[0]))]
            if not inside:
                self.report({"WARNING"}, "There are not walls or lines all round here. Click round the room instead")
                return {"CANCELLED"}
            full = any(inside[0].intersection(t).area > 0.5 * inside[0].area for t in taken)
            region = None if full else inside[0]
        else:
            walls = map(_outline, geometry.regions.sections)
            left = shapely.Polygon(back).difference(shapely.union_all([*taken, *walls]))
            parts = [p for p in shapely.get_parts(left) if p.geom_type == "Polygon"]
            region = max(parts, key=lambda p: p.area, default=None)
        if region is None or region.area < rc.MIN_ROOM_AREA:
            self.report({"WARNING"}, "There is a room here already")
            return {"CANCELLED"}
        region = rc.clean_outline(region)
        space = rooms.PlaceRooms.create_room(self, geometry, region, base)
        if not filled:
            rc.set_follows_walls(ifc_file, space, False)  # Update must not look for walls it never had
        geometry.spaces.append(space)
        geometry.footprints[space] = (region, base)
        code = rc.storey_code(ifc_file, at, ifc_file.by_type("IfcBuildingStorey"))
        changes = rc.assign_numbers(ifc_file, at, geometry.spaces, code, geometry.reading_points(), only=[space])
        rooms.rename_space_objects(changes)
        rc.write_room_data(ifc_file, space, geometry.room_data(space, region, base))
        rooms.refresh_space_objects([space])
        tool.Spatial.import_spatial_decomposition()
        tool.Spatial.set_space_visibility(True)
        look_again()
        choose(context, space.id())  # its card asks for the function
        return {"FINISHED"}


class DivideRoom(DrawOutline, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_draw_room_line"
    bl_label = "Divide a Room"
    bl_description = (
        "Draw a line where one room ends and the next begins without a wall. A room that is there becomes two.\n"
        "Snapping is on from the start; Ctrl turns it off and on"
    )
    asks = "Click a Point of the Line"
    least = 2
    mends = True  # a line, not an outline: it may go this way and that
    snaps_from_the_start = True
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return DrawRoom.poll.__func__(cls, context)

    def build(self, context, points):
        from bonsai.bim.module.rooms import divide

        lines = divide.put(points, storey())
        new = divide.split(storey(), lines)
        bpy.ops.object.select_all(action="DESELECT")
        if new:
            tool.Spatial.import_spatial_decomposition()
            tool.Spatial.set_space_visibility(True)
            look_again()
            choose(context, new[0].id())  # its card asks for the function
            self.report(
                {"INFO"},
                f"Divided: {', '.join(rooms.room_label(s) for s in new)} {'is' if len(new) == 1 else 'are'} new",
            )
        elif labels():
            self.report(
                {"INFO"},
                "The line is there, but it doesn't divide a room yet: it has to reach a wall or another line at both ends",
            )
        return {"FINISHED"}


def _outline(section):
    """The area of a wall where it is cut: (lowest corner, highest corner, its lines)."""
    return shapely.union_all(shapely.get_parts(shapely.polygonize([shapely.LineString(line) for line in section[2]])))


# --- the card of a room ----------------------------------------------------------------------------------------


def _pset(name: str, prop: str):
    return lambda obj, element: ifcopenshell.util.element.get_pset(element, name, prop)


def _function(obj, element) -> str:
    return rc.function_label(_pset(rc.PSET_ROOM, "Rumsfunktion")(obj, element)) or "Choose"


def _area(obj, element) -> str | None:
    area = _pset(rc.QTO, "NetFloorArea")(obj, element)
    scale = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get(), "AREAUNIT")
    return f"{float(area) * scale:.1f} m²".replace(".", ",") if area else None


def _height(obj, element) -> str | None:
    height = _pset(rc.PSET_DATA, "Fri rumshöjd")(obj, element)
    return f"{height * rc.unit_scale(tool.Ifc.get()) * 1000:.0f}" if height else None


def _apartment(obj, element) -> str | None:
    zone = apartments.apartment_of(element)
    return None if zone is None else apartments.number_of(zone) or zone.Name or "No number"


def _selected() -> list:
    return rooms.selected_spaces(bpy.context)


def _write(what: str):
    return lambda: bpy.ops.bim.fork_simple_room_text("INVOKE_DEFAULT", True, what=what)


def _follow() -> None:
    bpy.ops.bim.rooms_set_follows_walls(follows=not all(rc.follows_walls(s) for s in _selected()))


def _lock() -> None:
    bpy.ops.bim.rooms_set_number_locked(locked=not all(rc.is_number_locked(s) for s in _selected()))


ITEMS = {
    "ROOM_FUNCTION": card.Item("Function", card.CHOICE, _function, lambda: bpy.ops.wm.call_menu(name=FunctionMenu.bl_idname), "What it is used for. It gives the room its name and the height it needs"),
    "ROOM_NAME": card.Item("Name", card.CHOICE, lambda o, e: e.LongName or "None", _write("NAME"), "Another name than that of the function"),
    "ROOM_NUMBER": card.Item("Number", card.CHOICE, lambda o, e: e.Name or "None", _write("NUMBER"), "Type a number of your own. It is locked after that"),
    "ROOM_AREA": card.Item("Area", card.FACT, _area),
    "ROOM_HEIGHT": card.Item("Free Height", card.FACT, _height),
    "ROOM_FINISH": card.Item("Finishes", card.BUTTON, None, lambda: bpy.ops.bim.fork_room_finish("INVOKE_DEFAULT", True), "Paint, tiles, flooring or a ceiling in the selected rooms"),
    "ROOM_LGH": card.Item("Apartment", card.CHOICE, _apartment, lambda: bpy.ops.bim.apartment_write_number("INVOKE_DEFAULT", True), "The apartment it belongs to. Type its number, or let Apartments, Number give all of them one"),
    "ROOM_APARTMENT": card.Item("New Apartment", card.BUTTON, lambda o, e: None if _apartment(o, e) else True, lambda: bpy.ops.bim.apartment_new("INVOKE_DEFAULT", True), "The selected rooms are an apartment"),
    "ROOM_BLOCK": card.Item("Apartment as Block", card.BUTTON, lambda o, e: True if _apartment(o, e) else None, lambda: bpy.ops.bim.fork_apartment_as_block("INVOKE_DEFAULT", True), "One block of the whole apartment. Then the same flats on other storeys can be linked: change one, and all change"),
    "ROOM_FOLLOWS": card.Item("Follow Walls", card.BUTTON, lambda o, e: None if rc.follows_walls(e) else True, _follow, "Update gives it the shape of the walls round it again"),
    "ROOM_KEEPS": card.Item("Keep Shape", card.BUTTON, lambda o, e: True if rc.follows_walls(e) else None, _follow, "Update leaves it as it is, also when the walls move"),
    "ROOM_LOCK": card.Item("Lock Number", card.BUTTON, lambda o, e: None if rc.is_number_locked(e) else True, _lock, "Number leaves it as it is"),
    "ROOM_UNLOCK": card.Item("Unlock Number", card.BUTTON, lambda o, e: True if rc.is_number_locked(e) else None, _lock, "Number may change it"),
}  # fmt: skip
card.ITEMS.update(ITEMS)


def shown(context) -> card.Card | None:
    selected, active = context.selected_objects, context.active_object
    if context.mode != "OBJECT" or active not in selected or len(selected) > 500:
        return None
    found = [(o, e) for o in (active, *(o for o in selected if o != active)) if (e := tool.Ifc.get_entity(o))]
    if len(found) != len(selected) or not all(e.is_a("IfcSpace") for _o, e in found):
        return None
    lines = []
    for key, item in ITEMS.items():
        values = [item.read(o, e) if item.read else True for o, e in found]
        if len(found) > 1 and key in ("ROOM_NUMBER", "ROOM_HEIGHT"):
            continue
        if key == "ROOM_AREA" and len(found) > 1:
            scale = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get(), "AREAUNIT")
            total = sum(float(_pset(rc.QTO, "NetFloorArea")(o, e) or 0) for o, e in found) * scale
            values = [f"{total:.1f} m²".replace(".", ",")]
        if None in values:
            continue
        lines.append((key, item, values[0] if len(set(values)) == 1 else "differs"))
    title = rooms.room_label(found[0][1]) if len(found) == 1 else f"{len(found)} Rooms"
    return card.Card([o for o, _e in found], tuple(sorted(e.id() for _o, e in found)), title, lines)


class FunctionMenu(bpy.types.Menu):
    bl_idname = "BIM_MT_fork_simple_room_function"
    bl_label = "Function"

    def draw(self, context):
        used = Counter(
            f
            for s in tool.Ifc.get().by_type("IfcSpace")
            if (f := ifcopenshell.util.element.get_pset(s, rc.PSET_ROOM, "Rumsfunktion"))
        )
        first = [name for name, _n in used.most_common(5)]
        for name in first:  # those this building has already
            self._line(self.layout, name)
        if first:
            self.layout.separator()
        columns = self.layout.column_flow(columns=2)
        for name, _height in rc.ROOM_FUNCTIONS:
            if name not in first:
                self._line(columns, name)

    def _line(self, layout, name: str) -> None:
        layout.operator("bim.rooms_set_function", text=rc.function_label(name)).function = name


class RoomText(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_room_text"
    bl_label = "Room"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    what: bpy.props.EnumProperty(items=(("NAME", "Name", ""), ("NUMBER", "Number", "")), options={"HIDDEN"})
    text: bpy.props.StringProperty()

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and bool(_selected())

    def invoke(self, context, event):
        self.text = (_selected()[0].LongName if self.what == "NAME" else _selected()[0].Name) or ""
        return context.window_manager.invoke_props_dialog(self, title=f"Room {self.what.title()}", confirm_text="Done")

    def draw(self, context):
        self.layout.activate_init = True  # the text can be typed at once
        self.layout.prop(self, "text", text=self.what.title())

    def _execute(self, context):
        found, text = _selected(), self.text.strip()
        if self.what == "NUMBER":
            if not text:
                self.report({"ERROR"}, "A room needs a number")
                return {"CANCELLED"}
            taken = [s for s in tool.Ifc.get().by_type("IfcSpace") if s.Name == text and s != found[0]]
            if taken:
                self.report({"ERROR"}, f"{rooms.room_label(taken[0])} has that number already")
                return {"CANCELLED"}
            found[0].Name = text
            rc.set_number_locked(tool.Ifc.get(), found[0], True)
            found = found[:1]
        else:
            for space in found:
                space.LongName = text or None
        rooms.rename_space_objects(found)
        look_again()
        return {"FINISHED"}


CLASSES = (DrawRoom, DivideRoom, FunctionMenu, RoomText, AllRooms)
