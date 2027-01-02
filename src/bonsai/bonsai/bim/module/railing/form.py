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
"""New Railing Type, and the same window to change one: a picture that follows, ready-made looks to start from, and
everything a railing is made of (fork, 2026-12-31).

FIELDS says what can be set and how it is written; the values and what they mean are in logic.py."""

from __future__ import annotations

import json

import bpy
import bpy.utils.previews
import numpy as np

import bonsai.bim.handler
import bonsai.tool as tool
from bonsai.bim.module.curtain_wall.builder import MATERIALS
from bonsai.bim.module.railing import builder, logic, picture, rules

SHAPES = [(key, name, "") for key, name in logic.SHAPES.items()]
SIZE = 256  # pixels of a picture
ROWS = 13  # in a tab, at least
FAULT_LINES = 4  # room for the building rules under the picture
PAPER = (0.80, 0.81, 0.82)  # black steel and glass are both seen against it
MATERIAL = "Material in the project. A new name makes a new one, coloured after its name"

# (name, words, least, most) in mm; a list of choices; or a kind of its own
FIELDS = {
    "posts": {
        "on": ("Posts", bool),
        "shape": ("Shape", [s for s in SHAPES if s[0] in ("RECT", "ROUND", "OVAL", "L", "T")]),
        "width": ("Along the Line", 2, 1000),
        "depth": ("Across", 2, 1000),
        "twin": ("Pairs, Apart", 0, 500, "Two posts instead of one, with this between them. 0: single posts"),
        "spacing": ("At Most Apart", 100, 20000, "The posts of a side are equally far apart, and no farther than this"),
        "corner": (
            "At Corners",
            [
                ("ONE", "One in the Corner", ""),
                ("TWO", "One on Each Side", ""),
                ("NONE", "None", "The rails turn the corner by themselves"),
            ],
        ),
        "corner_gap": ("From the Corner", 0, 1000),
        "end_gap": ("From the Ends", 0, 1000, "From where the railing ends, at a wall for instance, to the first post"),
        "offset": ("Beside the Line", -1000, 1000),
        "above": ("Past the Height", -500, 1000, "For posts that no rail lies on top of"),
        "foot": (
            "Foot",
            [
                ("NONE", "Straight Down", ""),
                ("PLATE", "Plate on the Floor", ""),
                ("SIDE", "On the Floor's Edge", "Fixed to the side of the floor or the stair"),
                ("ARM", "Turned In, on the Edge", "The post turns in to a plate on the edge, or on the profile there"),
            ],
        ),
        "drop": ("Below the Floor", 0, 2000),
        "plate": ("Plate", 10, 1000),
        "plate_thickness": ("Plate Thickness", 1, 100),
        "material": ("Material", str),
    },
    "rails": {
        "top": ("Upper Side at", -2000, 5000, "Height above the floor"),
        "shape": ("Shape", SHAPES),
        "width": ("Width", 2, 1000),
        "height": ("Height", 1, 1000),
        "offset": ("Beside the Line", -1000, 1000),
        "run": (
            "Runs",
            [("OVER", "In One Length", "Over or past the posts"), ("BETWEEN", "Between Posts", "Cut at every post")],
        ),
        "bend": ("Bent, Radius", 0, 2000, "Rounded corners. 0: sharp ones"),
        "material": ("Material", str),
    },
    "infill": {
        "kind": ("Filling", [(key, name, "") for key, name in logic.FILLINGS.items()]),
        "shape": ("Shape", [s for s in SHAPES if s[0] in ("RECT", "ROUND", "OVAL")]),
        "width": ("Size", 1, 500, "Along the railing for upright bars, upwards for level ones"),
        "depth": ("Across", 1, 500),
        "gap": ("Opening at Most", 1, 2000, "Between two bars. They are equally far apart"),
        "group": ("Bars in a Group", int, 1, 10),
        "coil": ("Coils", 20, 500, "Height of the coil at both ends. Never wider than the bars are apart"),
        "turns": ("Turns", 0.5, 4),
        "lean": ("Leans", int, -3, 3, "How many openings its upper end stands to the side of its lower one"),
        "same": (
            "Same Bar on Stairs",
            bool,
            "Every bar is the same product, and stands closer to the next one on a stair, so that the coils touch. Off: the bars are bent to follow the slope",
        ),
        "group_gap": ("Between Them", 1, 500),
        "thickness": ("Thickness", 0.5, 200),
        "panel": ("At Most Wide", 100, 10000),
        "side_gap": ("Joint", 0, 500, "Between two panels, and between a panel and a post"),
        "frame": ("Frame", 0, 200, "Width of a frame round each panel. 0: none"),
        "mesh": ("Mesh", 5, 500, "From wire to wire"),
        "wire": ("Wire", 0.5, 50),
        "fixing": (
            "Held by",
            [
                ("NONE", "Not Shown", ""),
                ("CLAMPS", "Clamps", "At the sides of each panel"),
                ("DISCS", "Discs", "Through each panel, on the side of the floor"),
                ("CHANNEL", "Floor Channel", "In one length under the panels"),
            ],
        ),
        "fixing_size": ("Their Size", 5, 500),
        "fixing_material": ("Their Material", str),
        "up_to": (
            "Goes Up to",
            [("TOP", "Highest Rail", ""), ("SECOND", "Second Rail", ""), ("FREE", "A Height", "")],
        ),
        "height": ("Its Upper End", 20, 5000),
        "bottom": ("Its Lower End", -2000, 3000, "Above the floor. Below 0: past its edge. A lower rail goes first"),
        "offset": ("Beside the Line", -1000, 1000),
        "material": ("Material", str),
    },
    "edge": {
        "on": ("Steel Profile along the Edge", bool),
        "shape": (
            "Shape",
            [("CHANNEL", "Channel", ""), ("ANGLE", "Angle", ""), ("FLAT", "Flat", ""), ("BOX", "Tube", "")],
        ),
        "size": ("Size", [(k, k, "") for k in logic.UPE] + [("OWN", "Own Measures", "")]),
        "height": ("Height", 5, 2000),
        "width": ("Width", 2, 1000),
        "web": ("Web", 1, 100),
        "flange": ("Flange", 1, 100),
        "opens": (
            "Flanges Point",
            [("OUT", "Out", "Away from the floor, towards the railing"), ("IN", "In", "Towards the floor")],
        ),
        "gap": ("From the Edge", -500, 1000, "Between the edge of the floor and the profile"),
        "below": ("Under the Floor", -1000, 2000, "From the floor down to its upper side"),
        "longer": ("Longer at the Ends", -1000, 5000),
        "material": ("Material", str),
    },
    "handrails": {
        "top": ("Upper Side at", 100, 3000, "Height above the floor"),
        "shape": ("Shape", SHAPES),
        "width": ("Width", 2, 500),
        "height": ("Height", 2, 500),
        "offset": ("From the Line", 0, 1000, "To the middle of the handrail"),
        "both": ("On Both Sides", bool),
        "extend": ("Longer at the Ends", 0, 3000),
        "end": (
            "Ends",
            [("NONE", "Straight", ""), ("WALL", "Turned In", "To the wall or the posts"), ("DOWN", "Turned Down", "")],
        ),
        "bend": ("Bent, Radius", 0, 2000),
        "bracket": ("Brackets", 0, 100, "Diameter. 0: none"),
        "bracket_spacing": ("At Most Apart", 100, 10000, "Where there are no posts to fix them to"),
        "bracket_material": ("Their Material", str),
        "material": ("Material", str),
    },
}
STANDS = [
    ("LINE", "In Line", "In one plane with the filling, which is cut at every post"),
    ("OUTSIDE", "Outside", "The filling and the rails pass inside the posts, in one length"),
    ("INSIDE", "Inside", "The filling and the rails pass outside the posts, in one length"),
]
DEFAULTS = {
    "edge": logic.EDGE,
    "posts": logic.POSTS,
    "rails": logic.RAIL,
    "infill": logic.INFILL,
    "handrails": logic.HANDRAIL,
}
_pictures = None
_filling = False  # the window is being filled in: no picture for every value


def _material_names(self, context, text):
    names = {m.Name for m in tool.Ifc.get().by_type("IfcMaterial") if m.Name} if tool.Ifc.get() else set()
    usual = {m for m in MATERIALS if "stål" in m.lower() or m in ("Aluminium", "Glas", "Frostat glas", "Ek", "Björk")}
    return sorted(names | usual | {"Vitmålat trä", "Mässing"}, key=str.lower)


def _changed(self, context) -> None:
    if _filling:
        return
    p = form()
    if self == p.infill and p.infill.kind == "SCROLLS" and p.posts.on and p.stands == "LINE":
        p.stands = "OUTSIDE"  # in one plane with the posts it could be climbed
        return
    show_picture()


def _room_beside(p) -> float:
    """From the middle of the posts to the middle of the filling when they stand clear of each other."""
    f = p.infill
    deep = 0.0 if f.kind == "NONE" else f.thickness if f.kind in logic.PANELS else f.depth
    return (p.posts.depth + max([deep, *(row.width for row in p.rails)])) / 2


def _where_posts_stand(p) -> int:
    f, beside = p.infill, p.posts.offset - p.infill.offset
    deep = f.thickness if f.kind in logic.PANELS else f.depth
    if abs(beside) < (p.posts.depth + deep) / 2 - 0.5:
        return 0
    return 1 if beside < 0 else 2


def _stand_posts(p, value: int) -> None:
    p.posts.offset = p.infill.offset + _room_beside(p) * (0, -1, 1)[value]  # shows the picture too


def _group(name: str) -> type:
    """A property group with the fields of a part."""
    out = {}
    for key, (words, *rest) in FIELDS[name].items():
        default, first = DEFAULTS[name][key], rest[0]
        about = rest[-1] if len(rest) > 2 and isinstance(rest[-1], str) else ""
        common = {"name": words, "description": about, "update": _changed, "default": default}
        if first is bool:
            out[key] = bpy.props.BoolProperty(**common)
        elif first is str:
            out[key] = bpy.props.StringProperty(
                **dict(common, description=MATERIAL), search=_material_names, search_options={"SORT", "SUGGESTION"}
            )
        elif first is int:
            about = rest[3] if len(rest) > 3 else ""
            out[key] = bpy.props.IntProperty(**dict(common, description=about), min=rest[1], max=rest[2])
        elif isinstance(first, list):
            out[key] = bpy.props.EnumProperty(**common, items=first)
        else:
            out[key] = bpy.props.FloatProperty(**common, min=first, max=rest[1], precision=1, step=100)
    return type(f"ForkRailing{name.capitalize()}", (bpy.types.PropertyGroup,), {"__annotations__": out})


Posts, Rail, Infill, Handrail, Edge = (_group(name) for name in ("posts", "rails", "infill", "handrails", "edge"))


def _preset_items(self, context):
    return _presets


def _take_preset(self, context) -> None:
    if not _filling:
        fill_in(logic.preset(self.preset), keep_base=False)
        usual = {name for _words, name, _design in logic.PRESETS.values()}
        if not self.name.strip() or self.name.partition(" (")[0] in usual:  # not one that somebody has written
            self.name = logic.PRESETS[self.preset][1]
        show_picture()


_presets: list = [(key, words, "", 0, i) for i, (key, (words, _name, _d)) in enumerate(logic.PRESETS.items())]


def _new_height(p, context) -> None:
    """Whatever ends at the top comes along."""
    global _filling
    if _filling:
        return
    more, _filling = p.height - p.height_was, True
    try:
        for part in (*p.rails, *([p.infill] if p.infill.up_to == "FREE" else [])):
            key = "height" if part == p.infill else "top"
            if getattr(part, key) > p.height_was * 0.75:
                setattr(part, key, getattr(part, key) + more)
    finally:
        _filling = False
    p.height_was = p.height
    show_picture()


class ForkRailingForm(bpy.types.PropertyGroup):
    type_id: bpy.props.IntProperty()  # 0: a new one
    unfinished: bpy.props.BoolProperty()  # something was wrong when it was confirmed: it is still here
    base: bpy.props.StringProperty()  # the design as it was, with values only a newer version knows
    preset: bpy.props.EnumProperty(name="Start from", items=_preset_items, update=_take_preset)
    name: bpy.props.StringProperty(name="Name")
    mark: bpy.props.StringProperty(name="Type Mark", description="The short name of the type on drawings and in lists")
    tab: bpy.props.EnumProperty(
        items=[
            ("POSTS", "Posts", ""),
            ("RAILS", "Rails", "Along the top, along the bottom, or anywhere between"),
            ("INFILL", "Filling", "What is between the posts and the rails"),
            ("HANDRAILS", "Handrails", "To hold on to, beside the railing or on a wall"),
            ("EDGE", "Edge", "A steel profile on the edge of the floor or the balcony"),
        ]
    )
    height: bpy.props.FloatProperty(
        name="Height (mm)", default=1100, min=50, max=5000, precision=0, step=1000, update=_new_height
    )
    height_was: bpy.props.FloatProperty()
    offset: bpy.props.FloatProperty(
        name="Beside the Line (mm)",
        min=-2000,
        max=2000,
        precision=0,
        step=100,
        description="The whole railing. Below 0: outside the edge of the floor",
        update=_changed,
    )
    children: bpy.props.BoolProperty(
        name="Where Children May Be",
        default=True,
        description="Homes, stairwells, schools, hotels, shops: the building rules ask for more there",
        update=_changed,
    )
    stands: bpy.props.EnumProperty(
        name="Posts Stand",
        items=STANDS,
        description="Where the posts are, seen from the floor: moves them beside the filling",
        get=_where_posts_stand,
        set=_stand_posts,
    )
    faults: bpy.props.StringProperty()
    as_new: bpy.props.BoolProperty(name="Save as a New Type", description="The type that was opened stays as it is")
    posts: bpy.props.PointerProperty(type=Posts)
    rails: bpy.props.CollectionProperty(type=Rail)
    infill: bpy.props.PointerProperty(type=Infill)
    edge: bpy.props.PointerProperty(type=Edge)
    handrails: bpy.props.CollectionProperty(type=Handrail)
    wrong: bpy.props.StringProperty()


def form() -> ForkRailingForm:
    return bpy.context.window_manager.fork_railing_form


def fill_in(design: dict, keep_base: bool = True) -> None:
    """Put a design in the window."""
    global _filling
    p, _filling = form(), True
    try:
        design = logic.complete(design)
        p.base = json.dumps(design) if keep_base else ""
        p.height = p.height_was = design["height"]
        p.offset, p.children = design["offset"], design["children"]
        for name in ("posts", "infill", "edge"):
            _set(getattr(p, name), design[name], name)
        for name in ("rails", "handrails"):
            rows = getattr(p, name)
            rows.clear()
            for values in design[name]:
                _set(rows.add(), values, name)
    finally:
        _filling = False


def _set(group, values: dict, name: str) -> None:
    for key in FIELDS[name]:
        try:
            setattr(group, key, values[key])
        except TypeError:  # a choice from a newer version
            pass


def _get(group, name: str) -> dict:
    out = {key: getattr(group, key) for key in FIELDS[name]}
    return {key: round(v, 2) if isinstance(v, float) else v for key, v in out.items()}


def design_now() -> dict:
    p = form()
    base = json.loads(p.base) if p.base else {}
    out = dict(base, version=logic.VERSION, height=round(p.height, 2), offset=round(p.offset, 2))
    out["children"] = p.children
    for name in ("posts", "infill", "edge"):
        out[name] = {**base.get(name, {}), **_get(getattr(p, name), name)}
    for name in ("rails", "handrails"):
        out[name] = [_get(row, name) for row in getattr(p, name)]
    return logic.complete(out)


def _paint(key: str, design: dict, size: int) -> None:
    pixels = picture.draw(design, builder.colour_of, size, size, SAMPLE, finer=2 if size == SIZE else 1)
    pixels[..., :3] = pixels[..., :3] * pixels[..., 3:] + np.array(PAPER) * (1 - pixels[..., 3:])
    pixels[..., 3] = 1.0
    found = _pictures.get(key) or _pictures.new(key)
    found.image_size = (size, size)
    found.image_pixels_float.foreach_set(pixels.astype("float32").ravel())


SAMPLE = {"path": [[0.0, 0.0], [1700.0, 0.0], [1700.0, 1300.0]]}


def show_picture() -> None:
    p = form()
    try:
        design = design_now()
        _paint("now", design, SIZE)
        p.wrong = ""
        p.faults = json.dumps([list(f) for f in rules.check(design)])
    except logic.RailingError as error:
        p.wrong = str(error)


def paint_presets() -> None:
    """Pictures for the ready-made looks, the first time the window opens."""
    global _presets
    if _presets[0][3]:
        return
    out = []
    for i, (key, (words, _name, _design)) in enumerate(logic.PRESETS.items()):
        _paint(key, logic.preset(key), 128)
        out.append((key, words, "", _pictures[key].icon_id, i))
    _presets = out


class RailRow(bpy.types.Operator):
    bl_idname = "bim.fork_railing_row"
    bl_label = "Rail"
    bl_options = {"INTERNAL"}

    rows: bpy.props.StringProperty()
    what: bpy.props.StringProperty()
    index: bpy.props.IntProperty()

    @classmethod
    def description(cls, context, properties):
        return {"ADD": "Add one more", "DUPLICATE": "Make another like this", "REMOVE": "Take it away"}[properties.what]

    def execute(self, context):
        global _filling
        p, _filling = form(), True
        try:
            rows = getattr(p, self.rows)
            if self.what == "REMOVE":
                rows.remove(self.index)
            else:
                like = _get(rows[self.index], self.rows) if self.what == "DUPLICATE" else {}
                row = rows.add()
                _set(row, {**DEFAULTS[self.rows], **like}, self.rows)
                if self.rows == "rails":  # where there is room for it
                    row.top = max(row.top - 200, 0) if like else (p.height if len(rows) == 1 else 90)
        finally:
            _filling = False
        show_picture()
        return {"FINISHED"}


class RailingType(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_railing_type"
    bl_label = "Railing Type"
    bl_options = {"UNDO", "INTERNAL"}

    type_id: bpy.props.IntProperty(options={"SKIP_SAVE"})  # 0: a new one

    @classmethod
    def description(cls, context, properties):
        if properties.type_id:
            return "Change how it looks: this type and every railing that has it"
        return "Make a new railing type: choose a look to start from and change anything"

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def invoke(self, context, event):
        global _filling
        p = form()
        if not (p.unfinished and p.type_id == self.type_id):
            element_type = tool.Ifc.get().by_id(self.type_id) if self.type_id else None
            design = builder.design_of(element_type)
            if element_type is not None and design is None:
                self.report({"WARNING"}, "This type was made with another tool and cannot be changed here")
                return {"CANCELLED"}
            _filling = True
            p.type_id, p.as_new, p.tab, p.preset = self.type_id, False, "POSTS", "FLAT_STEEL"
            _filling = False
            p.name = element_type.Name or "" if element_type else logic.PRESETS[p.preset][1]
            p.mark = element_type.Tag or "" if element_type else ""
            fill_in(design or logic.preset(p.preset), keep_base=bool(design))
        paint_presets()
        show_picture()
        title, confirm = ("Edit Railing Type", "Save Type") if self.type_id else ("New Railing Type", "Create Type")
        return context.window_manager.invoke_props_dialog(self, width=720, title=title, confirm_text=confirm)

    def cancel(self, context):
        form().unfinished = False

    def draw(self, context):
        p, layout = form(), self.layout
        split = layout.split(factor=0.38)
        left, right = split.column(), split.column()
        if "now" in _pictures:
            left.template_icon(icon_value=_pictures["now"].icon_id, scale=12)
        left.label(text="Click for a ready-made look:" if not p.type_id else "Start again from a ready-made look:")
        left.template_icon_view(p, "preset", show_labels=True, scale=4.5, scale_popup=5.5)
        lines = 0
        if p.faults and not p.wrong:
            from bonsai.bim.module.railing.operator import draw_faults

            faults = [rules.Fault(*f) for f in json.loads(p.faults)]
            lines = draw_faults(left, faults[:3], width=40, sources=False)
            if not faults:
                left.label(text="Building rules: nothing wrong", icon="CHECKMARK")
                lines = 1
        for _ in range(FAULT_LINES - lines):  # a warning that comes or goes may not move what the pointer is over
            left.label(text="")
        self.draw_type(right, p)
        right.row(align=True).prop(p, "tab", expand=True)
        box = right.box().column()
        getattr(self, f"draw_{p.tab.lower()}")(box, p)
        for _ in range(ROWS - self._used(p)):  # the window keeps its size, so the tabs stay where they are
            box.label(text="")
        if p.wrong:
            right.label(text=p.wrong, icon="ERROR")
        else:
            right.label(text="")

    @staticmethod
    def _used(p) -> int:
        """About how many rows the open tab has."""
        if p.tab == "POSTS":
            return 9 if p.posts.on else 1
        if p.tab == "RAILS":
            return 1 + 4 * len(p.rails)
        if p.tab == "HANDRAILS":
            return 1 + 7 * len(p.handrails)
        if p.tab == "EDGE":
            return 7 if p.edge.on else 1
        return {"NONE": 1, "BALUSTERS": 9, "BARS": 8, "SCROLLS": 11}.get(p.infill.kind, 10)

    @staticmethod
    def draw_type(layout, p) -> None:
        layout.prop(p, "name")
        layout.prop(p, "mark")
        row = layout.row(align=True)
        row.prop(p, "height")
        row.prop(p, "offset")
        layout.prop(p, "children")
        if p.type_id:
            count = len(builder.railings_of(tool.Ifc.get().by_id(p.type_id)))
            row = layout.row()
            row.prop(p, "as_new")
            if not p.as_new:
                row.label(text=f"{count} in this file will change" if count else "Not used yet", icon="INFO")

    @staticmethod
    def _rows(layout, group, *rows) -> None:
        """Fields in pairs. A list stands over the whole width."""
        for names in rows:
            row = layout.row(align=True)
            for name in names:
                row.prop(group, name)

    @staticmethod
    def _stands(layout, p) -> None:
        row = layout.row(align=True)
        row.label(text="Posts Stand:")
        for value, words, _about in STANDS:
            part = row.row(align=True)
            part.enabled = value != "LINE" or p.infill.kind != "SCROLLS"  # it could be climbed
            part.prop_enum(p, "stands", value, text=words)

    def draw_posts(self, layout, p) -> None:
        g = p.posts
        layout.prop(g, "on")
        if not g.on:
            return
        if p.infill.kind != "NONE":
            self._stands(layout, p)
        size = ("width",) if g.shape == "ROUND" else ("width", "depth")
        self._rows(layout, g, ("shape", "material"), size, ("spacing", "twin"))
        self._rows(layout, g, ("corner", *(("corner_gap",) if g.corner == "TWO" else ()), "end_gap"))
        self._rows(layout, g, ("foot",), ("drop", *(("plate", "plate_thickness") if g.foot != "NONE" else ())))
        self._rows(layout, g, ("offset", "above"))

    def draw_rails(self, layout, p) -> None:
        self._list(layout, p, "rails", "Rail", ("run", "bend", "offset"))

    def draw_handrails(self, layout, p) -> None:
        self._list(layout, p, "handrails", "Handrail", ("offset", "both"))

    def _list(self, layout, p, name, word, last) -> None:
        rows = getattr(p, name)
        for i, g in enumerate(rows):
            box = layout.box().column()
            head = box.row(align=True)
            head.prop(g, "top")
            for what, icon in (("DUPLICATE", "DUPLICATE"), ("REMOVE", "X")):
                op = head.operator(RailRow.bl_idname, text="", icon=icon)
                op.rows, op.what, op.index = name, what, i
            size = ("width",) if g.shape == "ROUND" else ("width", "height")
            self._rows(box, g, ("shape", "material"), size)
            self._rows(box, g, last)
            if name == "handrails":
                self._rows(box, g, ("end", "extend", "bend"))
                self._rows(box, g, ("bracket", *(("bracket_spacing",) if not p.posts.on and g.bracket else ())))
                if g.bracket:
                    box.prop(g, "bracket_material")
        op = layout.operator(RailRow.bl_idname, text=f"Add {word}", icon="ADD")
        op.rows, op.what = name, "ADD"

    def draw_infill(self, layout, p) -> None:
        g = p.infill
        layout.prop(g, "kind")
        if g.kind == "NONE":
            return
        if p.posts.on:
            self._stands(layout, p)
        layout.prop(g, "material")
        if g.kind in ("BALUSTERS", "BARS", "SCROLLS"):
            size = ("width",) if g.shape == "ROUND" else ("width", "depth")
            self._rows(layout, g, ("shape",), size, ("gap",))
            if g.kind == "SCROLLS":
                self._rows(layout, g, ("coil", "turns"), ("lean", "same"))
            if g.kind == "BALUSTERS":
                self._rows(layout, g, ("group", *(("group_gap",) if g.group > 1 else ())))
        else:
            self._rows(layout, g, ("mesh", "wire") if g.kind == "MESH" else ("thickness",), ("panel", "side_gap"))
            if g.kind != "GLASS" or g.frame:
                layout.prop(g, "frame")
            self._rows(layout, g, ("fixing",))
            if g.fixing != "NONE":
                self._rows(layout, g, ("fixing_size", "fixing_material"))
        self._rows(layout, g, ("up_to", *(("height",) if g.up_to == "FREE" else ())), ("bottom", "offset"))

    def draw_edge(self, layout, p) -> None:
        g = p.edge
        layout.prop(g, "on")
        if not g.on:
            return
        self._rows(layout, g, ("shape",))
        own = g.shape != "CHANNEL" or g.size == "OWN"
        if g.shape == "CHANNEL":
            self._rows(layout, g, ("size",))
        if own:
            self._rows(layout, g, ("height", "width"))
        if g.shape in ("CHANNEL", "ANGLE"):
            if own:
                self._rows(layout, g, ("web", "flange"))
            self._rows(layout, g, ("opens",))
        self._rows(layout, g, ("gap", "below"), ("longer",), ("material",))

    def _execute(self, context):
        p, ifc_file = form(), tool.Ifc.get()
        element_type = ifc_file.by_id(p.type_id) if p.type_id and not p.as_new else None
        try:
            if element_type is None:
                element_type = builder.create_type(p.name, design_now(), p.mark)
                text = f"{element_type.Name} is made"
            else:
                count = builder.save_type(element_type, design_now())
                builder.rename(element_type, p.name.strip(), p.mark.strip())
                text = f"{element_type.Name} is saved" + (f", {count} built again" if count else "")
        except logic.RailingError as error:
            p.unfinished = True
            self.report({"ERROR"}, f"{error} Open the window again to correct it")
            return {"CANCELLED"}
        p.unfinished = False
        choose(element_type)
        self.report({"INFO"}, text)
        return {"FINISHED"}


def choose(element_type) -> None:
    """The next railing gets it, whichever way it is drawn."""
    from bonsai.bim.module.model.data import AuthoringData

    bonsai.bim.handler.refresh_ui_data()
    bpy.context.window_manager.fork_railing.railing_type = str(element_type.id())
    try:
        AuthoringData.load("IfcRailingType")
        tool.Model.get_model_props().relating_type_id = str(element_type.id())
    except TypeError:
        pass  # another tool is in hand
    tool.Blender.update_viewport()


classes = (Posts, Rail, Infill, Handrail, Edge, ForkRailingForm, RailRow, RailingType)


def register() -> None:
    global _pictures
    _pictures = bpy.utils.previews.new()
    bpy.types.WindowManager.fork_railing_form = bpy.props.PointerProperty(type=ForkRailingForm)


def unregister() -> None:
    global _presets
    del bpy.types.WindowManager.fork_railing_form
    bpy.utils.previews.remove(_pictures)
    _presets = [(key, words, "", 0, i) for key, words, _about, _icon, i in _presets]
