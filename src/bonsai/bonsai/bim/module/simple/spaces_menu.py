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
"""Spaces in Simple: the storey seen from above with the roof lifted off, and the rooms on it. Every room says its number,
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
from bonsai.bim.module.pool.operator import DrawOutline
from bonsai.bim.module.rooms import operator as rooms
from bonsai.bim.module.rooms import rooms_core as rc

from . import card, menus, storeys
from .menus import Tile

MODE = "SPACES"
KEPT = "fork_simple_spaces"  # on the scene, so that a file that was saved here still gets its roof back
SEEN = "fork_simple_spaces_seen"  # on the workspace: it has been turned to the plan once
HEAD = 1.8  # m above the floor: what lies higher is lifted off
BAR = (
    ("PLACE", "Place Rooms", [[(4, 4), (20, 4), (20, 20), (4, 20), (4, 4)], [(12, 8), (12, 16)], [(8, 12), (16, 12)]]),
    ("DRAW", "Draw a Room", [[(4, 20), (4, 6), (14, 6), (14, 11), (20, 11), (20, 20), (4, 20)], [(12, 3), (16, 3)], [(14, 1), (14, 5)]]),
    ("NUMBER", "Number", [[(5, 7), (8, 4), (8, 20)], [(13, 7), (15, 4), (19, 4), (20, 8), (13, 20), (20, 20)]]),
    ("CHECK", "Check", [[(4, 12), (10, 18), (20, 5)]]),
    ("UPDATE", "Update", [[(19, 8), (15, 5), (10, 5), (6, 8), (5, 12), (6, 16), (10, 19), (15, 19), (19, 16)], [(19, 3), (19, 8), (14, 8)]]),
    ("APARTMENTS", "Apartments", [[(3, 11), (12, 3), (21, 11)], [(6, 9), (6, 20), (18, 20), (18, 9)], [(10, 20), (10, 14), (14, 14), (14, 20)]]),
    ("AREAS", "Areas", [[(4, 4), (20, 4), (20, 20), (4, 20), (4, 4)], [(4, 12), (12, 4)], [(4, 20), (20, 4)], [(12, 20), (20, 12)]]),
    ("PANELS", "Panels", [[(3, 5), (21, 5), (21, 19), (3, 19), (3, 5)], [(9, 5), (9, 19)], [(5, 9), (7, 9)], [(5, 12), (7, 12)]]),
)  # fmt: skip
SHAPE = ("MOVED", "OPEN", "MERGE", "SPLIT")  # another shape than that of the walls round it
WRONG = (*SHAPE, "NO_GEOMETRY", "ERROR", "NOTE")


class Label:
    """What a room says in the view."""

    def __init__(self, space, obj, area_scale: float):
        self.id, self.obj = space.id(), obj
        self.name = " ".join(x for x in (space.Name, space.LongName) if x) or "Room"
        area = ifcopenshell.util.element.get_pset(space, rc.QTO, "NetFloorArea")
        self.area = float(area) * area_scale if area else 0.0
        self.note = f"{self.area:.1f} m²".replace(".", ",") if area else ""
        self.lacks = not ifcopenshell.util.element.get_pset(space, rc.PSET_ROOM, "Rumsfunktion")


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
        found = [(s, tool.Ifc.get_object(s)) for s in (rc.storey_spaces(at) if at else ())]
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
    return obj.matrix_world @ middle


# --- the roof is lifted off ------------------------------------------------------------------------------------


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


def is_lifted(element) -> bool:
    return element.GlobalId in _kept().get("lifted", ())


def _put_back(guids) -> None:
    for guid in guids:
        element = storeys.by_guid(guid)
        obj = tool.Ifc.get_object(element) if element is not None else None
        if obj is not None and obj.name in bpy.context.view_layer.objects:
            obj.hide_set(False)


def lift(on: bool = True) -> None:
    """Hide what lies over the heads of those on this storey. What was hidden already is left alone. Off: all of it is
    put back, for a look at the whole building."""
    kept, at = _kept(), storey()
    _put_back(kept.get("lifted", ()))
    kept["lifted"] = []
    floor = tool.Ifc.get_object(at) if at and on else None
    if floor is not None:
        over = floor.matrix_world.translation.z + HEAD
        for obj in bpy.context.view_layer.objects:
            if obj.type != "MESH" or not obj.visible_get():
                continue
            element = tool.Ifc.get_entity(obj)
            if element is None or not element.is_a("IfcElement"):
                continue
            if min((obj.matrix_world @ Vector(c)).z for c in obj.bound_box) > over:
                obj.hide_set(True)
                kept["lifted"].append(element.GlobalId)
    _keep(kept)
    look_again()


def enter(context) -> None:
    """Called with the 3D view as context."""
    if storeys.active_id() == 0 or storey() is None:
        rows = storeys.rows()
        if not rows:
            return
        tool.Spatial.set_default_container(tool.Ifc.get().by_id(rows[-1][0]))
    _keep({"rooms": tool.Spatial.get_spatial_props().is_visible, "storeys": storeys.hidden(), "lifted": []})
    storeys.go(storeys.active_id(), "ONLY")
    tool.Spatial.set_space_visibility(True)
    lift()
    if not bpy.app.timers.is_registered(_watch):
        bpy.app.timers.register(_watch, first_interval=1.0)
    if not context.workspace.get(SEEN):
        context.workspace[SEEN] = True
        context.view_layer.update()  # which walls are seen is known after this
        _from_above(context)


def _from_above(context) -> None:
    """The storey's walls fill the part of the view that the list of storeys, the bar and the tabs leave free."""
    corners = [
        obj.matrix_world @ Vector(c)
        for obj in context.view_layer.objects
        if obj.visible_get() and (e := tool.Ifc.get_entity(obj)) is not None and e.is_a("IfcWall")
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
    kept = _kept()
    if not kept:
        return
    _forget_kept()
    _put_back(kept.get("lifted", ()))
    storeys.hide(kept.get("storeys", []))
    tool.Spatial.set_space_visibility(bool(kept.get("rooms")))


def _watch():
    """The tabs at the top lead out of here too: then the roof is put back as well."""
    from . import modes

    if tool.Ifc.get() is None or not _kept():
        return None
    if modes._making is None and not any(
        modes.mode_of(w.workspace) == MODE for w in bpy.context.window_manager.windows
    ):
        leave()
        return None
    return 1.0


def stop() -> None:
    if bpy.app.timers.is_registered(_watch):
        bpy.app.timers.unregister(_watch)


# --- the bar ---------------------------------------------------------------------------------------------------


def _run(name: str, **settings):
    def do(context, operator):
        menus.show(MODE, "")
        look_again()
        getattr(bpy.ops.bim, name)("INVOKE_DEFAULT", True, **settings)
        look_again()

    return do


def ready(context, key: str) -> bool:
    return key in ("PLACE", "DRAW", "PANELS") or bool(labels())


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
    label.obj.select_set(True)
    context.view_layer.objects.active = label.obj


def _all(context, operator) -> None:
    for label in labels():
        label.obj.select_set(True)
        context.view_layer.objects.active = label.obj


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
            Tile("New from Selected Rooms", _run("apartment_new")),
            Tile("Number", _run("apartment_number")),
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
            "NUMBER": ("rooms_number", {}),
            "UPDATE": ("rooms_update", {"scope": "STOREY"}),
        }[key]
        menus.run(context, Tile(next(n for k, n, _i in BAR if k == key), _run(name, **settings)), operator)


# --- a room without walls all round ----------------------------------------------------------------------------


class _Catching:
    """The mouse as the drawing tools see it, with Ctrl the other way round: corners of walls are caught without it."""

    def __init__(self, event):
        self._event = event
        self.ctrl = not event.ctrl

    def __getattr__(self, name):
        return getattr(self._event, name)


class DrawRoom(DrawOutline, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_draw_room"
    bl_label = "Draw a Room"
    bl_description = (
        "Click round it, for a room that is open to the next one. Walls and other rooms are left out.\n"
        "It catches corners by itself; hold Ctrl for a free point"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        ready = tool.Ifc.get() is not None and context.space_data is not None and context.space_data.type == "VIEW_3D"
        return ready and storey() is not None

    def _modal(self, context, event):
        return super()._modal(context, _Catching(event))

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
        left = shapely.Polygon(back).difference(shapely.union_all([*taken, *map(_outline, geometry.regions.sections)]))
        parts = [p for p in shapely.get_parts(left) if p.geom_type == "Polygon"]
        region = max(parts, key=lambda p: p.area, default=None)
        if region is None or region.area < rc.MIN_ROOM_AREA:
            self.report({"WARNING"}, "There is a room here already")
            return {"CANCELLED"}
        region = rc.clean_outline(region)
        space = rooms.PlaceRooms.create_room(self, geometry, region, base)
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
    "ROOM_APARTMENT": card.Item("New Apartment", card.BUTTON, None, lambda: bpy.ops.bim.apartment_new("INVOKE_DEFAULT", True), "The selected rooms are an apartment"),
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


CLASSES = (DrawRoom, FunctionMenu, RoomText)
