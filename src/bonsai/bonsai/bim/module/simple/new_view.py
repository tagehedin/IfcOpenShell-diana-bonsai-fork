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

"""New View in Simple: every view a building usually needs in one press, or one at a time. A section is cut where one
clicks in the model, and looks the way one points (fork). The names are Swedish, as the drawings are."""

import bpy
import ifcopenshell.util.element
from mathutils import Vector

import bonsai.core.drawing
import bonsai.tool as tool
from bonsai.bim.module.cabinets import operator as cabinets
from bonsai.bim.module.cad2 import drawing_standard
from bonsai.bim.module.drawing import facades, view_framing

from . import menus, section_line
from .menus import Tile

SIDES = {"NORTH": ("North", "norr"), "EAST": ("East", "öster"), "SOUTH": ("South", "söder"), "WEST": ("West", "väster")}
SCALES = ("1:50", "1:100", "1:200", "1:400", "1:500", "1:1000", "1:2000")
FACADE = "FACADE"  # an elevation of the facade with that name
LOOKS = {"NORTH": (0, 1), "EAST": (1, 0), "SOUTH": (0, -1), "WEST": (-1, 0)}


def _views() -> set[tuple[str, str]]:
    """(kind, name) of those there are."""
    found = set()
    for a in tool.Ifc.get().by_type("IfcAnnotation"):
        if a.ObjectType == "DRAWING":
            found.add((ifcopenshell.util.element.get_pset(a, "EPset_Drawing", "TargetView") or "", a.Name or ""))
    return found


def _storeys() -> list:
    from . import storeys

    return [tool.Ifc.get().by_id(row[0]) for row in reversed(storeys.rows())]


def _elevations() -> list[tuple[str, str, str, bool]]:
    """(side, drawing's name, name in the program, is there one) for each facade of the building, or for the four
    sides when it has no walls yet."""
    found, seen = facades.facades(), set()
    if not found:
        there = _views()
        names = [(side, f"Fasad mot {swedish}", english) for side, (english, swedish) in SIDES.items()]
        return [(*n, ("ELEVATION_VIEW", n[1]) in there) for n in names]
    for drawing in tool.Ifc.get().by_type("IfcAnnotation"):
        if drawing.ObjectType != "DRAWING":
            continue
        pset = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing") or {}
        if pset.get("TargetView") != "ELEVATION_VIEW" or not pset.get("GlobalReferencing"):
            continue
        place = view_framing.place_of(drawing)
        if (facade := facades.of(drawing, place) or facades.seen_by(place)) is not None:
            seen.add(facade.name)
    return [(FACADE, f.name, f.title, f.name in seen) for f in found]


def usual() -> list[tuple[str, object, str]]:
    """(kind, storey or side, name) of what a building needs and does not have."""
    wanted = [("PLAN_VIEW", s.id(), s.Name or "Plan") for s in _storeys()]
    there = _views()
    wanted = [w for w in wanted if (w[0], w[2]) not in there]
    return wanted + [("ELEVATION_VIEW", side, name) for side, name, _title, made in _elevations() if not made]


def is_saved(operator) -> bool:
    """Drawings are written beside the project's file, so there has to be one."""
    if tool.Ifc.get() is None or not tool.Ifc.get_path():
        operator.poll_message_set("Save the project first (Ctrl S): drawings are written beside its file")
        return False
    return True


def add(kind: str, where, name: str = ""):
    """Makes a view, framed on its storey or the building, and returns it."""
    ifc_file, props = tool.Ifc.get(), tool.Drawing.get_document_props()
    facade = next((f for f in facades.facades() if f.name == name), None) if where == FACADE else None
    if where == FACADE:
        where = _looks(Vector(facade.normal)) if facade else "SOUTH"
    before = {a.id() for a in ifc_file.by_type("IfcAnnotation")}
    props.target_view = kind  # its places are listed after this
    if kind != "MODEL_VIEW":
        props.location_hint = str(where)
    bpy.ops.bim.add_drawing("EXEC_DEFAULT")
    made = next(a for a in ifc_file.by_type("IfcAnnotation") if a.id() not in before and a.ObjectType == "DRAWING")
    if name and made.Name != name:
        name = tool.Drawing.ensure_unique_drawing_name(name)
        bonsai.core.drawing.update_drawing_name(tool.Ifc, tool.Drawing, drawing=made, name=name)
    if facade is not None:
        view_framing.face(made, facade)
    return made


def section_name() -> str:
    taken = {name for kind, name in _views() if kind == "SECTION_VIEW"}
    word = "SEKTION" if drawing_standard.is_on(tool.Ifc.get()) else "Sektion"
    letters = (f"{word} {chr(65 + i // 26 - 1) if i > 25 else ''}{chr(65 + i % 26)}" for i in range(600))
    return next(n for n in letters if n not in taken)


def finish(made) -> None:
    from . import drawing_menu, view_card

    drawing_menu.look_again()
    tool.Drawing.import_drawings()
    bpy.ops.bim.activate_drawing("INVOKE_DEFAULT", True, drawing=made.id())
    if tool.Drawing.get_drawing_target_view(made) != "MODEL_VIEW":  # that one is as one stood when it was made
        view_card.see_all_of_it(bpy.context)


class MakeViews(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_make_views"
    bl_label = "Make Views"
    bl_description = "Make the view, framed on the building"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    kind: bpy.props.StringProperty(options={"HIDDEN"})  # empty: the usual ones
    where: bpy.props.StringProperty(options={"HIDDEN"})
    name: bpy.props.StringProperty(options={"HIDDEN"})

    @classmethod
    def poll(cls, context):
        return is_saved(cls)

    def _execute(self, context):
        wanted = [(self.kind, self.where, self.name)] if self.kind else usual()
        if not wanted:
            self.report({"INFO"}, "Every storey has its plan, and every facade its elevation")
            return {"CANCELLED"}
        if self.kind == "MODEL_VIEW":
            from . import modes

            modes.look_freely(context)
        made = [add(*w) for w in wanted]
        finish(made[0])
        self.report({"INFO"}, f"{len(made)} view{'' if len(made) == 1 else 's'} made")
        return {"FINISHED"}


def _looks(way: Vector) -> str:
    """Square to the building."""
    return max(LOOKS, key=lambda k: way.dot(Vector(LOOKS[k])))


class DrawSection(bpy.types.Operator, cabinets.TwoClicks, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_draw_section"
    bl_label = "New Section"
    bl_description = "Click where it cuts through the building, then the way it looks"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    prompts = ("Click Where It Cuts", "Click the Way It Looks")

    @classmethod
    def poll(cls, context):
        return is_saved(cls) and super().poll(context)

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        cabinets.PolylineOperator.__init__(self)

    def while_drawing(self, context, event) -> None:
        points, mouse = self._points(), tool.Model.get_polyline_props().snap_mouse_point
        if len(points) != 1 or not mouse:
            section_line.hide()
            return
        way = Vector((mouse[0].x - points[0].x, mouse[0].y - points[0].y))
        if way.length > 0.01:
            section_line.show(context, points[0], Vector((*LOOKS[_looks(way)], 0.0)))

    def stop_drawing(self) -> None:
        section_line.hide()

    def build(self, context, cut, towards):
        way = Vector((towards.x - cut.x, towards.y - cut.y))
        if way.length < 0.01:
            self.report({"ERROR"}, "Click two different places: where it cuts, then the way it looks")
            return {"CANCELLED"}
        looks = _looks(way)
        cursor, before = context.scene.cursor, context.scene.cursor.location.copy()
        cursor.location = cut
        try:
            made = add("SECTION_VIEW", looks, section_name())
        finally:
            cursor.location = before
        finish(made)
        return {"FINISHED"}


def _make(kind: str, where="", name: str = ""):
    def do(context, operator):
        menus.show("DRAWINGS", "")
        bpy.ops.bim.fork_simple_make_views("INVOKE_DEFAULT", True, kind=kind, where=str(where), name=name)

    return do


def _section(context, operator):
    from . import drawing_menu

    menus.show("DRAWINGS", "")
    if drawing_menu.active() is not None and drawing_menu.active()[1] != "PLAN_VIEW":
        operator.report({"INFO"}, "A section is easiest to place in a plan, or in the 3D view")
    bpy.ops.bim.fork_simple_draw_section("INVOKE_DEFAULT")


def _scale(context, operator) -> None:
    props = tool.Drawing.get_document_props()
    now = props.new_drawing_scale.split("|")[0]
    following = SCALES[(SCALES.index(now) + 1) % len(SCALES)] if now in SCALES else "1:100"
    props.new_drawing_scale = f"{following}|{following.replace(':', '/')}"


def tiles() -> list[Tile]:
    from . import picture_menu, site_view

    scale = tool.Drawing.get_document_props().new_drawing_scale.split("|")[0]
    left, there = usual(), _views()
    plans = sum(w[0] == "PLAN_VIEW" for w in left)
    what = [f"{plans} plan{'' if plans == 1 else 's'}"] if plans else []
    what += [f"{len(left) - plans} elevations"] if len(left) > plans else []
    out = [Tile("All Usual Views", _make(""), " + ".join(what))] if left else []
    out += [Tile("Section", _section, "Click where it cuts")]
    out += [
        Tile("Site Plan", site_view.site, "All from above"),
        Tile("Part of the Site", site_view.part, "Click it out"),
        # before the storeys, so that their keys are the same in every project
        Tile("View from Here", _make("MODEL_VIEW", "", "Perspektiv"), "As you see it now"),
        Tile("Picture from Here", picture_menu.start, "In a frame, for a sheet"),
        Tile("Exploded View", picture_menu.explode, "Storeys or parts lifted apart"),
    ]
    for storey in _storeys():
        name = storey.Name or "Plan"
        out.append(Tile(name, _make("PLAN_VIEW", storey.id(), name), "Plan", ("PLAN_VIEW", name) in there))
    for side, name, title, made in _elevations():
        out.append(Tile(title, _make("ELEVATION_VIEW", side, name), "Elevation", made))
    out.append(Tile(f"Scale {scale}", _scale, "Press to change"))
    out.append(Tile("Other", lambda c, o: bpy.ops.bim.fork_simple_new_view("INVOKE_DEFAULT"), "Ceiling plan, scale"))
    return out
