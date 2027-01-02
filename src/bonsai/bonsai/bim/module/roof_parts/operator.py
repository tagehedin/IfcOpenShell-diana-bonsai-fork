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

"""Drawing what belongs to a roof, in plan: each thing finds the height and the slope of the roof itself (fork)."""

from __future__ import annotations

import math

import bpy

import bonsai.tool as tool
from bonsai.bim.module.pool.operator import DrawOutline
from bonsai.bim.module.roof_parts import builder
from bonsai.bim.module.roof_parts.logic import RoofError

# what: (name, how it is drawn, least number of points, most, icon)
THINGS = {
    "SLOPE": ("Roof Slope", "Click along the eave first, then round the other corners, and press Enter. The roof rises from its first side", 3, 0, "MOD_BUILD"),
    "WINDOW": ("Roof Window", "Click where the middle of each window is, then press Enter. The holes are cut", 1, 0, "MESH_PLANE"),
    "HATCH": ("Hatch", "Click where the middle of each hatch is, then press Enter. The holes are cut", 1, 0, "SNAP_FACE"),
    "GUTTER": ("Gutter", "Click along the edge of the eave, then press Enter. It hangs on the side where the roof ends", 2, 0, "MOD_SCREW"),
    "PIPE": ("Down Pipe", "Click the gutter, then the wall, and press Enter. It goes from the gutter's bottom to its foot", 2, 2, "MOD_SCREW"),
    "GUARD": ("Snow Guard", "Click along a line on the roof, then press Enter", 2, 0, "ALIGN_JUSTIFY"),
    "RAIL": ("Safety Rail", "Click along a line on the roof, then press Enter", 2, 0, "ALIGN_JUSTIFY"),
    "WALKWAY": ("Walkway", "Click along its middle line, then press Enter. It lies level across, and follows the roof along", 2, 0, "ALIGN_JUSTIFY"),
    "LADDER": ("Ladder", "Upright: click its middle at the wall, then out from the wall. On the roof: its foot, then its top. Press Enter", 2, 2, "ALIGN_JUSTIFY"),
    "VENT": ("Vent", "Click where each one stands, then press Enter", 1, 0, "MESH_CYLINDER"),
    "ANCHOR": ("Anchor Eye", "Click where each one stands, then press Enter", 1, 0, "MESH_TORUS"),
    "BEAM": ("Beam", "Click along its middle line, over the ridge if it goes there, then press Enter. It lies under the roof and follows it", 2, 0, "MOD_BUILD"),
    "RAFTERS": ("Rafters", "Click a slope to fill it, or go round the part of it that gets them. Then press Enter. With From a Point one of them lies where you clicked", 1, 0, "ALIGN_JUSTIFY"),
}  # fmt: skip
# the sizes each thing has, in the order they are shown
FIELDS = {
    "SLOPE": ("slope_type", "slope", "level"),
    "WINDOW": ("window_width", "window_height", "frame_side", "frame_end", "frame_above", "frame_below", "sash", "level_reveals", "frame_material", "glass_material"),
    "HATCH": ("hatch_width", "hatch_height", "curb", "curb_height", "frame_material", "metal_material"),
    "GUTTER": ("form", "width", "depth", "drop", "metal_material"),
    "PIPE": ("diameter", "neck", "neck_angle", "into_gutter", "pipe_top", "pipe_bottom", "metal_material"),
    "GUARD": ("bars", "bar", "first", "spacing", "posts", "stands", "metal_material"),
    "RAIL": ("bars", "bar", "first", "spacing", "posts", "stands", "metal_material"),
    "WALKWAY": ("walk_width", "walk_thickness", "walk_above", "posts", "metal_material"),
    "LADDER": ("ladder_form", "ladder_width", "ladder_height", "ladder_foot", "ladder_out", "metal_material"),
    "VENT": ("vent_form", "vent_length", "vent_width", "vent_height", "cap_height", "neck_inset", "vent_below", "turn", "metal_material"),
    "ANCHOR": ("anchor_height", "turn", "metal_material"),
    "BEAM": ("beam_width", "beam_height", "beam_below", "frame_material"),
    "RAFTERS": (),
}  # fmt: skip
# what differs from the first values when this thing is chosen
START = {"GUARD": {"bars": 3, "first": 60, "spacing": 60, "stands": "OUT", "posts": 1000},
         "RAIL": {"bars": 2, "first": 250, "spacing": 250, "stands": "UP", "posts": 1500},
         "WALKWAY": {"posts": 1500}, "BEAM": {"frame_material": "Timber"},
         "WINDOW": {"frame_material": "Metal RAL 9005"}, "HATCH": {"frame_material": "Metal RAL 9005"}}  # fmt: skip
OTHER_USES = ("frame_material", "glass_material", "metal_material", "frame_side", "frame_end", "frame_below", "turn")
_types: list = []  # Blender needs the texts of a list that is made on the spot to stay alive


def _slope_types(self, context):
    _types[:] = [(str(t.id()), t.Name or "Unnamed", "") for t in builder.slope_types()]
    return _types or [("0", "Make a type first", "Floor, +, Roof Slab")]


def _size(name: str, start: float, least: float, about: str = "", unit: str = " (mm)"):
    return bpy.props.FloatProperty(
        name=name + unit, default=start, min=least, max=1e6, precision=0, step=1000, description=about
    )


def _chosen(self, context) -> None:
    if self.what == self.was:  # the same tool again: what was typed stays
        return
    self.was = self.what
    for key, value in START.get(self.what, {}).items():
        setattr(self, key, value)
    self.name = THINGS[self.what][0]
    self.mark = ""


class ForkRoofPartProperties(bpy.types.PropertyGroup):
    what: bpy.props.EnumProperty(
        name="Draw", items=[(k, v[0], v[1], v[4], i) for i, (k, v) in enumerate(THINGS.items())], update=_chosen
    )
    was: bpy.props.StringProperty(default="SLOPE", options={"HIDDEN"})
    name: bpy.props.StringProperty(name="Name", description="Of its type, as schedules show it", default="Roof Slope")
    mark: bpy.props.StringProperty(name="Type Mark", description="The mark on drawings and in schedules")
    slope_type: bpy.props.EnumProperty(name="Type", items=_slope_types, description="A roof slab with layers")
    slope: bpy.props.FloatProperty(
        name="Slope (°)", description="0 for a flat one", default=27, min=0, max=80, precision=2, step=50
    )
    level: _size("Eave Level", 3000, -1e6, "Top of the roof at its first side, from zero of the project")
    window_width: _size("Width", 780, 200, "Of the frame and the hole, along the eave")
    window_height: _size("Height", 1180, 200, "Of the frame and the hole, up the slope")
    frame_side: _size("Frame, Sides", 60, 10)
    frame_end: _size("Frame, Top and Foot", 60, 10)
    frame_above: _size("Frame Above Roof", 60, 0, "How far the frame stands out")
    frame_below: _size("Frame Below Roof", 100, 0, "How deep the frame goes in")
    sash: _size("Sash", 50, 10, "Width of the frame that opens")
    level_reveals: bpy.props.BoolProperty(
        name="Level Top, Upright Foot",
        description="Inside, below the frame, the hole has a level top and an upright foot. Otherwise it is square to "
        "the roof. On slopes under 20° it is always square",
        default=True,
    )
    hatch_width: _size("Width", 1000, 200, "Free width")
    hatch_height: _size("Length", 1000, 200, "Free length, up the slope")
    curb: _size("Curb", 40, 5, "Its thickness, and that of the lid")
    curb_height: _size("Curb Height", 300, 20, "Above the roof")
    form: bpy.props.EnumProperty(name="Form", items=[("ROUND", "Half Round", ""), ("SQUARE", "Square", "")])
    width: _size("Width", 125, 30)
    depth: _size("Depth", 90, 20, "Of a square one")
    drop: _size("Below the Eave", 30, -200, "From the top of the roof's edge down to the gutter's rim")
    diameter: _size("Diameter", 90, 20)
    neck: bpy.props.EnumProperty(
        name="Bend",
        items=[
            ("TOP", "At the Top", "From the gutter in to the wall, then down"),
            ("BOTTOM", "At the Foot", "Down first, then out to a lower gutter"),
        ],
    )
    neck_angle: _size("Bend Angle", 45, 5, "Below the level", " (°)")
    into_gutter: bpy.props.BoolProperty(
        name="Down Into Lower Gutter",
        description="A pipe with its bend at the foot ends in the gutter below. Otherwise at the height of its foot",
        default=True,
    )
    pipe_top: _size("Top Without Gutter", 2700, -1e6, "Above the storey, where no gutter is found at the first point")
    pipe_bottom: _size("Foot", 200, -1e6, "Above the storey")
    bars: bpy.props.IntProperty(name="Bars", default=3, min=1, max=10)
    bar: _size("Bar", 25, 5, "Diameter")
    first: _size("First Bar", 60, 10, "From the roof to its middle")
    spacing: _size("Between Bars", 60, 10)
    posts: _size("Feet Every", 1000, 100)
    stands: bpy.props.EnumProperty(
        name="Stands", items=[("OUT", "Square to the Roof", ""), ("UP", "Upright", "")], default="OUT"
    )
    walk_width: _size("Width", 400, 100)
    walk_thickness: _size("Thickness", 40, 5)
    walk_above: _size("Above the Roof", 80, 0, "To its underside, in the middle")
    ladder_form: bpy.props.EnumProperty(name="Form", items=[("UPRIGHT", "Upright", ""), ("ROOF", "On the Roof", "")])
    ladder_width: _size("Width", 400, 200)
    ladder_height: _size("Height", 3000, 300, "Of an upright one")
    ladder_foot: _size("Foot Above Roof", 100, 0)
    ladder_out: _size("Out From Wall or Roof", 150, 0)
    vent_form: bpy.props.EnumProperty(
        name="Form",
        items=[("PIPE", "Pipe With Cap", ""), ("OVAL", "Oval Hood", ""), ("BOX", "Square Hood", "")],
    )
    vent_length: _size("Length", 800, 50, "Of a hood")
    vent_width: _size("Width", 150, 30, "Of a hood, or the pipe's diameter")
    vent_height: _size("Height", 600, 50, "Above the roof")
    cap_height: _size("Cap Height", 100, 5)
    neck_inset: _size("Neck Inset", 60, 0, "How much smaller the neck is than its hood, on every side")
    vent_below: _size("Goes Down", 200, 0, "Into the roof")
    turn: bpy.props.FloatProperty(name="Turned (°)", description="Anticlockwise from the X axis", min=-360, max=360)
    beam_width: _size("Width", 90, 10)
    beam_height: _size("Height", 270, 10, "Square to the beam")
    beam_below: _size("Below the Roof", 300, 0, "From the top of the roof down to the top of the beam, straight down")
    anchor_height: _size("Height", 250, 100)
    metal_material: bpy.props.StringProperty(name="Metal", default="Metal RAL 7016")
    frame_material: bpy.props.StringProperty(name="Frame", default="Metal RAL 9005")
    glass_material: bpy.props.StringProperty(name="Glass", default="Glass")

    def to_settings(self) -> dict:
        """The sizes of the chosen thing."""
        out = {}
        for key in (*FIELDS[self.what], *OTHER_USES):
            value = getattr(self, key)
            out[key] = round(value, 2) if isinstance(value, float) else value
        for key in ("metal_material", "frame_material", "glass_material"):
            out[key] = out[key].strip() or "Metal"
        if self.what in builder.ON_LINE:
            out = {k: v for k, v in out.items() if k in FIELDS[self.what] or k.endswith("_material")}
        return out

    def title(self) -> str:
        return self.name.strip() or THINGS[self.what][0]


def draw_settings(layout, props) -> None:
    if props.what == "RAFTERS":
        from bonsai.bim.module.rafters import operator as rafters

        rafters.draw_settings(layout, bpy.context.window_manager.fork_rafters)
        return
    col = layout.column(align=True)
    if props.what != "SLOPE":
        col.prop(props, "name")
        col.prop(props, "mark")
    hidden = set()
    if props.what == "GUTTER" and props.form == "ROUND":
        hidden.add("depth")
    if props.what == "LADDER" and props.ladder_form == "ROOF":
        hidden.update(("ladder_height", "ladder_foot"))
    if props.what == "PIPE" and props.neck == "TOP":
        hidden.add("into_gutter")
    if props.what == "VENT" and props.vent_form == "PIPE":
        hidden.update(("vent_length", "neck_inset", "turn"))
    for key in FIELDS[props.what]:
        if key not in hidden:
            col.prop(props, key)


def _select(context, elements) -> None:
    for obj in context.selected_objects:
        obj.select_set(False)
    for element in elements:
        obj = tool.Ifc.get_object(element)
        if context.view_layer.objects.get(obj.name):
            obj.select_set(True)
            context.view_layer.objects.active = obj


class DrawRoofPart(DrawOutline, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_roof_part_draw"
    bl_label = "Draw on the Roof"
    bl_options = {"REGISTER", "UNDO"}

    rounds = False

    @classmethod
    def description(cls, context, properties):
        about = THINGS[context.window_manager.fork_roof_parts.what][1]
        return f"{about}. Ctrl turns snapping on and off. Type lengths with D, or a place with Tab to X and Y"

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            cls.poll_message_set("Open an IFC project first.")
            return False
        return context.space_data is not None and context.space_data.type == "VIEW_3D"

    def _invoke(self, context, event):
        self.what = context.window_manager.fork_roof_parts.what
        self.least, self.most = THINGS[self.what][2:4]
        self.mends = self.least < 3  # a line may go this way and that
        if self.what == "SLOPE" and not builder.slope_types():
            self.report({"WARNING"}, "Make a roof type first: Floor, +, Roof Slab")
            return {"CANCELLED"}
        return super()._invoke(context, event)

    def _finish(self, context):
        points = self._points()
        if len(points) < self.least:
            self.report({"INFO"}, THINGS[self.what][1])
            return {"RUNNING_MODAL"}
        if self.what == "RAFTERS":
            from bonsai.bim.module.rafters import operator as rafters

            points = rafters.under_pointer(context, points)
        self.tool_state.plane_method = None
        self.cleanup(context)
        return self.build(context, points)

    def build(self, context, points):
        if self.what == "RAFTERS":
            from bonsai.bim.module.rafters import operator as rafters

            try:
                return rafters.lay_at(self, context, points)
            except RoofError as error:
                self.report({"WARNING"}, str(error))
                return {"CANCELLED"}
        # one at a time at points: a window that would reach outside the roof does not take the others with it
        each = [[p] for p in points] if self.most == 0 and self.least == 1 else [points]
        made, wrong = [], ""
        for some in each:
            try:
                made += make(context, some)
            except RoofError as error:
                wrong = str(error)
        if wrong:
            left = f"{len(made)} made, {len(each) - len(made)} not. " if made else ""
            self.report({"WARNING"}, left + wrong)
        if not made:
            return {"CANCELLED"}
        _select(context, made)
        return {"FINISHED"}


def make(context, points) -> list:
    """What is chosen in the panel, at these points (metres, in plan)."""
    props, container = context.window_manager.fork_roof_parts, tool.Root.get_default_container()
    what, most = props.what, THINGS[props.what][3]
    if most and len(points) > most:
        raise RoofError(f"{THINGS[what][0]}: only {most} points")
    if what == "SLOPE":
        if not props.slope_type.isdigit() or props.slope_type == "0":
            raise RoofError("Make a roof type first: Floor, +, Roof Slab")
        slab_type = tool.Ifc.get().by_id(int(props.slope_type))
        return [builder.add_slope(slab_type, points, props.level / 1000, math.radians(props.slope))]
    settings = props.to_settings()
    if what in builder.ON_LINE:
        level = tool.Root.get_default_container_elevation()
        return [
            builder.add_on_line(context, what, points, settings, props.title(), props.mark.strip(), container, level)
        ]
    return [
        builder.add_at_point(context, what, p, settings, props.title(), props.mark.strip(), container) for p in points
    ]


class MeetInHip(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_roof_meet"
    bl_label = "Meet in a Hip"
    bl_description = (
        "Select two slopes. The side of each that is nearest is moved to the line where both have the same height: a "
        "hip, a valley or a ridge"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        found = [tool.Ifc.get_entity(o) for o in context.selected_objects] if tool.Ifc.get() else []
        if len(found) != 2 or not all(e is not None and e.is_a("IfcSlab") for e in found):
            cls.poll_message_set("Select two roof slopes first")
            return False
        return True

    def _execute(self, context):
        try:
            builder.meet(*(tool.Ifc.get_entity(o) for o in context.selected_objects))
        except RoofError as error:
            self.report({"WARNING"}, str(error))
            return {"CANCELLED"}
        return {"FINISHED"}


class ApplyToSelected(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_roof_part_apply"
    bl_label = "Give Selected These Sizes"
    bl_description = (
        "Make the selected gutters, pipes, guards, walkways or ladders anew with the sizes above. Their lines stay"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not (found := cls.found(context)):
            cls.poll_message_set("Select what was drawn with the chosen tool, along a line")
            return False
        return bool(found)

    @staticmethod
    def found(context) -> list:
        what = context.window_manager.fork_roof_parts.what
        elements = [tool.Ifc.get_entity(o) for o in context.selected_objects]
        elements = [e for e in elements if e is not None and not e.is_a("IfcTypeObject")]
        return [e for e in elements if (d := builder.data_of(e)) and d["what"] == what and "line" in d]

    def _execute(self, context):
        props, changed, wrong = context.window_manager.fork_roof_parts, 0, ""
        for element in self.found(context):
            try:
                builder.change_on_line(element, props.to_settings(), props.title(), props.mark.strip())
                changed += 1
            except RoofError as error:
                wrong = str(error)
        if wrong:
            self.report({"WARNING"}, f"{changed} changed. {wrong}" if changed else wrong)
        return {"FINISHED"} if changed else {"CANCELLED"}


class TakeFromSelected(bpy.types.Operator):
    bl_idname = "bim.fork_roof_part_take"
    bl_label = "Take Sizes of Selected"
    bl_description = "Choose the tool and the sizes that the selected roof part was made with"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or cls.data(context) is None:
            cls.poll_message_set("Select a roof part first")
            return False
        return True

    @staticmethod
    def data(context) -> dict | None:
        import ifcopenshell.util.element

        element = tool.Ifc.get_entity(context.active_object) if context.active_object else None
        if element is None or element.is_a("IfcTypeObject") or not element.is_a("IfcElement"):
            return None
        return builder.data_of(element) or builder.data_of(ifcopenshell.util.element.get_type(element))

    def execute(self, context):
        data, props = self.data(context), context.window_manager.fork_roof_parts
        props.what = data["what"]
        props.name = data["name"]
        for key, value in data["settings"].items():
            if hasattr(props, key):
                setattr(props, key, value)
        return {"FINISHED"}
