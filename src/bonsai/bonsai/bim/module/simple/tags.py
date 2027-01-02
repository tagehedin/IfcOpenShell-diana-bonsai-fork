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
"""The window of the Tags button: what the open drawing has tags for.

The ticks say how the drawing is, so ticking one off takes those tags away. A permit drawing wants its rooms, a working
drawing its doors, windows and walls too.
"""

from __future__ import annotations

import json

import bpy
import ifcopenshell.util.element

import bonsai.tool as tool
from bonsai.bim.module.cad2 import drawing_standard
from bonsai.bim.module.drawing_tags import autotag, linked

KINDS = (  # property, what autotag calls it
    ("doors", autotag.LITTERA),
    ("rooms", autotag.ROOM),
    ("apartments", autotag.APARTMENT),
    ("walls", autotag.WALL),
    ("fire", autotag.FIRE),
)
CHOICES = "Choices"  # in EPset_AutoTag of the drawing: how its tags are written
KNOWN = "Known"  # there too: signs of all that has had its tag, so that one that somebody has deleted stays away
KEPT = ("own", "hinge", "large", "numbers", "decimals", "shared", "lines", "fire_walls")


def now_in(drawing) -> tuple[set[str], bool]:
    """The kinds of tags the drawing has, and whether doors have their own marks."""
    kinds, own = set(), False
    group = tool.Drawing.get_drawing_group(drawing)
    for annotation in tool.Drawing.get_group_elements(group) if group else ():
        if not annotation.is_a("IfcAnnotation") or ifcopenshell.util.element.get_predefined_type(annotation) not in (
            "TEXT",
            "TEXT_LEADER",
        ):
            continue
        if kind := autotag.tag_category(annotation):
            kinds.add(kind)
            if kind == autotag.LITTERA and not own:
                own = any(t.startswith("{{Tag}}") for t in autotag.current_literals(annotation))
    return kinds, own


def choices_of(drawing) -> dict:
    try:
        return json.loads(ifcopenshell.util.element.get_pset(drawing, autotag.PSET, CHOICES) or "{}")
    except ValueError:
        return {}


def choices_of_another(drawing) -> dict:
    """A new drawing is written as the last one of the same scale."""
    scale = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "Scale")
    for other in reversed(tool.Ifc.get().by_type("IfcAnnotation")):
        if other.ObjectType == "DRAWING" and other != drawing and (found := choices_of(other)):
            if ifcopenshell.util.element.get_pset(other, "EPset_Drawing", "Scale") == scale:
                return found
    return {}


def choices_now(drawing) -> dict | None:
    """What its tags are written with, to do the same in another drawing. None: it has no tags."""
    kinds, own = now_in(drawing)
    if not kinds:
        return None
    return {"own": own} | {name: kind in kinds for name, kind in KINDS} | choices_of(drawing)


def options_from(choices: dict) -> autotag.Options:
    usual = bpy.context.scene.BIMDrawingTagsProperties
    return autotag.Options(
        littera=bool(choices.get("doors")),
        rooms=bool(choices.get("rooms")),
        walls=bool(choices.get("walls")),
        fire=bool(choices.get("fire")),
        own_marks=bool(choices.get("own")),
        fill_type_marks=usual.fill_type_marks,
        calculate_room_areas=usual.calculate_room_areas,
        take_away=True,
        large=bool(choices.get("large")),
        hinge=bool(choices.get("hinge")),
        fire_walls=bool(choices.get("fire_walls", True)),
        numbers=choices.get("numbers", "ALL"),
        decimals=bool(choices.get("decimals")),
        shared=bool(choices.get("shared", True)),
        apartments=bool(choices.get("apartments")),
        lines=bool(choices.get("lines")),
        without=tuple(choices.get("without", ())),
        # a drawing that was tagged before linked models could be: not until Tags is pressed in it
        linked=bool(choices.get("linked")),
        without_linked=tuple(tuple(t) for t in choices.get("without_linked", ())),
    )


def write(drawing, choices: dict) -> str:
    """Tag the open drawing so, and remember it there. Returns what to tell the user."""
    from bonsai.bim.module.readable import operator as readable

    ifc_file, options = tool.Ifc.get(), options_from(choices)
    said = {name: getattr(options, {"own": "own_marks"}.get(name, name)) for name in KEPT}
    said |= {name: bool(choices.get(name)) for name, _kind in KINDS} | {"without": sorted(choices.get("without", ()))}
    said |= {"linked": options.linked, "without_linked": sorted(map(list, options.without_linked))}
    if said != choices_of(drawing):
        tool.Ifc.run(
            "pset.edit_pset",
            pset=autotag.pset_of(drawing),
            properties={CHOICES: ifc_file.create_entity("IfcText", json.dumps(said, ensure_ascii=False))},
        )
    report = autotag.tag_drawing(drawing, options)
    _remember(drawing, report)
    return f"{report.message()} {readable.arrange(drawing)}".strip()


def _known_in(drawing) -> frozenset | None:
    """None: its tags were made before a drawing remembered them."""
    text = ifcopenshell.util.element.get_pset(drawing, autotag.PSET, KNOWN)
    return None if text is None else frozenset(text[i : i + 8] for i in range(0, len(text), 8))


def _remember(drawing, report: autotag.Report) -> None:
    signs = report.signs
    if report.unseen:  # what is known of a linked model that can't be seen now is kept until it can
        signs |= _known_in(drawing) or frozenset()
    if signs != _known_in(drawing):
        tool.Ifc.run(
            "pset.edit_pset",
            pset=autotag.pset_of(drawing),
            properties={KNOWN: tool.Ifc.get().create_entity("IfcText", "".join(sorted(signs)))},
        )


def _to_keep_up(drawing) -> autotag.Options | None:
    """How the tags of a drawing are kept up. None: it has none, or they have not been remembered."""
    choices, known = choices_of(drawing), _known_in(drawing)
    if known is None or not any(choices.get(name) for name, _kind in KINDS):
        return None
    options = options_from(choices)
    options.known = known
    return options


def before_printing(drawing) -> None:
    """When a drawing is made: what has come since its tags were written gets its own, what has gone loses them. The
    file is only touched when there is something to do."""
    options = _to_keep_up(drawing)
    if options is None or not autotag.is_behind(drawing, options):
        return
    bpy.ops.bim.fork_keep_tags()
    if not bpy.app.background:  # making a drawing is no step to undo, but this is
        bpy.ops.ed.undo_push(message=KeepTags.bl_label)


class KeepTags(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_keep_tags"
    bl_label = "Keep Tags Up to Date"
    bl_description = (
        "Tag the doors, windows, rooms and walls that have come since the open drawing was tagged. Tags that you have "
        "moved or deleted stay as you left them"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get() or not tool.Drawing.is_drawing_active():
            cls.poll_message_set("Open a drawing first")
            return False
        return True

    def _execute(self, context):
        drawing = tool.Ifc.get_entity(context.scene.camera)
        options = _to_keep_up(drawing)
        if options is None:
            self.report({"INFO"}, "This drawing has no tags to keep up. Press Tags first")
            return {"CANCELLED"}
        report = autotag.tag_drawing(drawing, options)
        _remember(drawing, report)
        self.report({"INFO"}, report.message())
        return {"FINISHED"}


def standard_choices() -> dict:
    """What our standard look says, in a project that follows it."""
    return dict(drawing_standard.TAGS) if drawing_standard.is_on(tool.Ifc.get()) else {}


def outer_marks(drawing) -> list[str]:
    """Wall types that are only used in outer walls: a working drawing marks the inner ones."""
    inner, outer = set(), set()
    for wall in (e for e in tool.Drawing.get_drawing_elements(drawing) if e.is_a("IfcWall")):
        external = ifcopenshell.util.element.get_pset(wall, "Pset_WallCommon", "IsExternal")
        (outer if external else inner).add(autotag.wall_mark(wall))
    return sorted(outer - inner - {""})


def wall_marks(drawing) -> list[str]:
    """Of the walls a plan cuts."""
    storey = tool.Drawing.get_drawing_target_view(drawing) == "PLAN_VIEW"
    walls = [e for e in tool.Drawing.get_drawing_elements(drawing) if e.is_a("IfcWall")] if storey else []
    return sorted({autotag.wall_mark(w) for w in walls} - {""})


def linked_types(drawing) -> list:
    """One element of every type of linked model that the drawing can mark: walls first, by file and name."""
    camera = tool.Ifc.get_object(drawing)
    if camera is None:
        return []
    frame, found = autotag.Frame(camera, drawing), {}
    plan = frame.target_view == "PLAN_VIEW"
    if not plan and frame.target_view not in ("SECTION_VIEW", "ELEVATION_VIEW"):
        return []
    for element in linked.Scene(frame).elements.values():
        is_wall = element.is_a("IfcWall")
        if (is_wall and not plan) or (element.type_key, is_wall) in found or not element.type_name:
            continue
        shape = element.shape
        if (
            frame.target_view == "ELEVATION_VIEW"
            or frame.crosses_cut(shape)
            or is_wall
            and frame.seen_from_above(shape)
        ):
            found[element.type_key, is_wall] = element
    return sorted(found.values(), key=lambda e: (not e.is_a("IfcWall"), e.type_key))


class WallMark(bpy.types.PropertyGroup):
    """name: the mark"""

    wanted: bpy.props.BoolProperty(description="Write this wall type's mark in the drawing", default=True)


class LinkedMark(bpy.types.PropertyGroup):
    """name: of a type in a linked model"""

    wanted: bpy.props.BoolProperty(description="Write this type's mark in the drawing", default=True)
    file: bpy.props.StringProperty()
    is_wall: bpy.props.BoolProperty()
    proposed: bpy.props.StringProperty()
    mark: bpy.props.StringProperty(
        name="Mark",
        description="What this type of the linked model is called on our drawings, all of them. Empty: as proposed. The "
        "linked file is not changed",
    )


class Tags(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_tags"
    bl_label = "Tags in This Drawing"
    bl_description = "Mark doors, windows, rooms, apartments and walls with what the model says"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    large: bpy.props.EnumProperty(
        name="Text",
        items=[
            ("SMALL", "1.8 mm", "For plans at 1:100. Room names are 2.5 mm"),
            ("LARGE", "2.5 mm", "For working drawings at 1:50. Rooms and apartments are written where there is room"),
        ],
        options={"SKIP_SAVE"},
    )
    doors: bpy.props.BoolProperty(
        name="Doors and Windows", description="What is written at every door and window", options={"SKIP_SAVE"}
    )
    own: bpy.props.BoolProperty(
        name="Each One's Own Mark", description="D9-1-2 instead of the type's D9-1", options={"SKIP_SAVE"}
    )
    hinge: bpy.props.BoolProperty(
        name="Hinge Side",
        description="D9-1:H or D9-1:V after the mark of a door, and of a window where one light opens",
        options={"SKIP_SAVE"},
    )
    rooms: bpy.props.BoolProperty(name="Rooms", description="Name, number and floor area", options={"SKIP_SAVE"})
    numbers: bpy.props.EnumProperty(
        name="Number",
        items=[
            ("ALL", "Every Room", ""),
            ("STORAGE", "Storage Only", "The storage of an apartment gets the apartment's number: 1101F"),
            ("NONE", "None", ""),
        ],
        options={"SKIP_SAVE"},
    )
    decimals: bpy.props.BoolProperty(
        name="Area with a Decimal", description="7,4 m² instead of 7 m²", options={"SKIP_SAVE"}
    )
    shared: bpy.props.BoolProperty(
        name="Outside the Apartments Too",
        description="Stairwells, walkways and other rooms that belong to no apartment",
        default=True,
        options={"SKIP_SAVE"},
    )
    has_apartments: bpy.props.BoolProperty(options={"SKIP_SAVE", "HIDDEN"})
    apartments: bpy.props.BoolProperty(
        name="Apartments", description="Number, type and living area, inside the entrance door", options={"SKIP_SAVE"}
    )
    storage: bpy.props.BoolProperty(
        name="Storage Is Living Area",
        description="Count the storage room inside an apartment in its living area. Holds for the whole project",
        options={"SKIP_SAVE"},
    )
    walls: bpy.props.BoolProperty(name="Wall Types", description="Only in plans", options={"SKIP_SAVE"})
    lines: bpy.props.EnumProperty(
        name="Look",
        items=[
            ("BOX", "In a Box", "Beside the wall"),
            ("LINE", "With a Line", "Where there is room, with a thin line to a dot in the wall"),
        ],
        options={"SKIP_SAVE"},
    )
    marks: bpy.props.CollectionProperty(type=WallMark, options={"SKIP_SAVE"})
    linked: bpy.props.BoolProperty(
        name="Linked Models Too",
        description="Mark the walls, doors and windows of linked models as our own. Not their rooms",
        default=True,
        options={"SKIP_SAVE"},
    )
    linked_marks: bpy.props.CollectionProperty(type=LinkedMark, options={"SKIP_SAVE"})
    has_linked: bpy.props.BoolProperty(options={"SKIP_SAVE", "HIDDEN"})
    fire: bpy.props.BoolProperty(
        name="Fire Class",
        description="At doors and windows that have one, e.g. EI60, with DA in front at a door that opens by a motor",
        options={"SKIP_SAVE"},
    )
    fire_walls: bpy.props.BoolProperty(name="At Walls Too", default=True, options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get() or not tool.Drawing.is_drawing_active():
            cls.poll_message_set("Open a drawing first")
            return False
        return True

    def invoke(self, context, event):
        from bonsai.bim.module.apartment import core

        drawing = tool.Ifc.get_entity(context.scene.camera)
        kinds, own = now_in(drawing)
        usual = context.scene.BIMDrawingTagsProperties
        choices = choices_of(drawing) or ({} if kinds else choices_of_another(drawing))
        if not choices and not kinds and (choices := standard_choices()):
            choices["without"] = outer_marks(drawing)
        for name, kind in KINDS:
            setattr(self, name, kind in kinds if kinds else choices.get(name, getattr(usual, "littera" if name == "doors" else name, False)))  # fmt: skip
        self.own = own if kinds else choices.get("own", usual.own_marks)
        self.hinge, self.decimals = bool(choices.get("hinge")), bool(choices.get("decimals"))
        self.large = "LARGE" if choices.get("large") else "SMALL"
        self.numbers = choices.get("numbers", "ALL")
        self.shared = choices.get("shared", True)
        self.has_apartments = any(core.apartment_of(s) for s in tool.Drawing.get_drawing_spaces(drawing))
        self.lines = "LINE" if choices.get("lines") else "BOX"
        self.fire_walls = choices.get("fire_walls", True)
        self.storage = core.storage_counts(tool.Ifc.get())
        without = choices.get("without", [])
        self.marks.clear()
        for mark in wall_marks(drawing):
            one = self.marks.add()
            one.name, one.wanted = mark, mark not in without
        self.linked, self.has_linked = choices.get("linked", True), linked.any_in_drawings()
        self.linked_marks.clear()
        left_out, ours = {tuple(t) for t in choices.get("without_linked", ())}, linked.all_marks()
        for element in linked_types(drawing) if self.has_linked else ():
            one = self.linked_marks.add()
            one.name, one.file, one.is_wall = element.type_name, element.source.location, element.is_a("IfcWall")
            one.wanted, one.proposed = element.type_key not in left_out, element.proposed
            one.mark = linked.marks_of(one.file, ours).get(one.name, "")
        return context.window_manager.invoke_props_dialog(self, width=340, confirm_text="Tag")

    def draw(self, context):
        column = self.layout.column()
        column.row().prop(self, "large", expand=True)
        column.separator()

        def under(on: bool, *names: str):
            for name in names:
                row = column.row()
                row.separator(factor=2)
                row.active = on
                row.prop(self, name)

        def types_of_links(on: bool, is_wall: bool):
            """Each with a field for what it is called on our drawings."""
            rows = [m for m in self.linked_marks if m.is_wall == is_wall] if self.linked else []
            several = len({m.file for m in rows}) > 1
            for one in rows:
                row = column.row()
                row.separator(factor=2)
                row.active = on
                split = row.split(factor=0.68, align=True)
                name = f"{one.name}  ({linked.name_of_file(one.file)})" if several else one.name
                split.prop(one, "wanted", text=name, toggle=True)
                split.prop(one, "mark", text="", placeholder=one.proposed)

        if self.has_linked:
            column.prop(self, "linked")
        column.prop(self, "doors")
        under(self.doors, "own", "hinge")
        types_of_links(self.doors, False)
        column.prop(self, "fire")
        under(self.fire, "fire_walls")
        column.prop(self, "rooms")
        under(self.rooms, "numbers", "decimals", *(["shared"] if self.has_apartments else []))
        column.prop(self, "apartments")
        under(self.apartments, "storage")
        column.prop(self, "walls")
        if self.marks or self.linked and any(m.is_wall for m in self.linked_marks):
            under(self.walls, "lines")
        if self.marks:
            row = column.row()
            row.separator(factor=2)
            row.active = self.walls
            grid = row.grid_flow(row_major=True, columns=4, even_columns=True, align=True)
            for one in self.marks:
                grid.prop(one, "wanted", text=one.name, toggle=True)
        types_of_links(self.walls, True)
        self.layout.label(text="Tags of a kind that is not ticked are taken away", icon="INFO")

    def _execute(self, context):
        from bonsai.bim.module.apartment import core

        ifc_file, drawing = tool.Ifc.get(), tool.Ifc.get_entity(context.scene.camera)
        if self.properties.is_property_set("storage") and self.storage != core.storage_counts(ifc_file):
            core.set_storage_counts(ifc_file, self.storage)
        choices = {name: getattr(self, name) for name in KEPT} | {name: getattr(self, name) for name, _kind in KINDS}
        choices |= {"large": self.large == "LARGE", "lines": self.lines == "LINE"}
        choices["without"] = sorted(m.name for m in self.marks if not m.wanted)
        rows = {(m.file, m.name): m for m in self.linked_marks}
        kept = choices_of(drawing).get("without_linked", ())  # also types that it does not show just now
        left_out = {tuple(t) for t in kept} - set(rows) | {k for k, m in rows.items() if not m.wanted}
        choices |= {"linked": self.linked, "without_linked": sorted(map(list, left_out))}
        if rows and linked.set_marks({k: m.mark for k, m in rows.items()}):
            autotag.show_new_marks()
        self.report({"INFO"}, write(drawing, choices))
        return {"FINISHED"}
