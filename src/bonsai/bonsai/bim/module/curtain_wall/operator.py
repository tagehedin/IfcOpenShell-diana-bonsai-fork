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
"""Curtain wall / glasparti: the tools (fork, 2026-12-22). Draw a line, edit the settings, change panels."""

from __future__ import annotations

import math

import bpy
import ifcopenshell.util.element

import bonsai.tool as tool
from bonsai.bim.ifc import IfcStore
from bonsai.bim.module.curtain_wall import builder, logic, panels
from bonsai.bim.module.model import arc_drawing, fork_start_from
from bonsai.bim.module.model.decorator import PolylineDecorator
from bonsai.bim.module.model.polyline import PolylineOperator

KIND_ITEMS = [
    ("GLASS", "Glass", "A fixed pane of glass"),
    ("FROSTED", "Frosted Glass", "A fixed pane of glass that lets light through, but no view"),
    ("BLOCKS", "Glass Blocks", "The panel is laid with glass blocks (size under Edit Size and Grid)"),
    ("GRATING", "Grating", "A metal grating (mesh under Edit Size and Grid)"),
    ("SOLID", "Solid Panel", "An opaque panel"),
    ("WINDOW", "Window", "An opening window that fills the opening"),
    ("DOOR", "Door", "A glazed door in the bottom row; the sill rail is left out under it"),
    ("SOLID_DOOR", "Solid Door", "A door without glass in the bottom row"),
    ("DOUBLE_DOOR", "Double Door", "A pair of glazed doors in the bottom row"),
    ("OPEN", "Open", "Nothing: an open hole. 'Close Open Panels' puts the glass back"),
]
COLUMN_HELP = (
    "Bay sizes in mm along the line, e.g. 900, 3x1000, 900. The last bay takes what is left; end with * to repeat "
    "the last size. For a wall with corners, separate the sides with |"
)


SPLIT = (
    "One Wall per Storey",
    "A wall that reaches past the next storey's level is divided there: one curtain wall on each storey",
)


class CurtainWallSettings:
    """Shared by the panel (new walls) and the Edit dialog."""

    height: bpy.props.FloatProperty(name="Height (mm)", default=2700, min=200, max=100000, precision=0)
    columns: bpy.props.EnumProperty(
        name="Columns",
        items=[
            ("MAX", "Equal Bays", "Equal bays, none wider than the size below"),
            ("LIST", "Bay Sizes", "Write every bay's size"),
        ],
    )
    column_max: bpy.props.FloatProperty(name="Widest Bay (mm)", default=1200, min=100, max=20000, precision=0)
    column_list: bpy.props.StringProperty(name="Bays (mm)", default="", description=COLUMN_HELP)
    rows: bpy.props.EnumProperty(
        name="Rows",
        items=[
            ("LIST", "Row Sizes", "Write every row's height, from the floor up"),
            ("MAX", "Equal Rows", "Equal rows, none higher than the size below"),
        ],
    )
    row_max: bpy.props.FloatProperty(name="Highest Row (mm)", default=1200, min=100, max=20000, precision=0)
    row_list: bpy.props.StringProperty(
        name="Rows (mm)",
        default="2100",
        description="Row heights in mm from the floor up, e.g. 900, 1200. The top row takes what is left",
    )
    frame_width: bpy.props.FloatProperty(name="Frame Width (mm)", default=50, min=10, max=1000, precision=0)
    frame_depth: bpy.props.FloatProperty(name="Frame Depth (mm)", default=100, min=10, max=2000, precision=0)
    glass_thickness: bpy.props.FloatProperty(name="Panel Thickness (mm)", default=30, min=1, max=500, precision=0)
    between: bpy.props.EnumProperty(
        name="Between the Panes",
        items=[
            ("POSTS", "Posts", "Posts as wide and deep as the frame, and a rail on every row"),
            (
                "BARS",
                "Bars",
                "Unbroken glass with slim square bars outside it, as round a balcony: rails only below and above. "
                "Outside is to the right of the line you draw",
            ),
            (
                "JOINTS",
                "Joints",
                "Glass against glass with a thin joint, as a shop front: rails only below and above",
            ),
        ],
    )
    joint_width: bpy.props.FloatProperty(name="Joint or Bar (mm)", default=10, min=1, max=200, precision=0)
    bottom_rail: bpy.props.FloatProperty(
        name="Bottom Rail (mm)", default=0, min=0, max=2000, precision=0, description="Its height. 0: as the frame"
    )
    top_rail: bpy.props.FloatProperty(
        name="Top Rail (mm)", default=0, min=0, max=2000, precision=0, description="Its height. 0: as the frame"
    )
    line: bpy.props.EnumProperty(
        name="Line Is",
        items=[
            ("CENTER", "Centre of Frame", "The drawn line is the middle of the frame"),
            ("LEFT", "Left Face", "The drawn line is the frame's left face, seen along the drawing direction"),
            ("RIGHT", "Right Face", "The drawn line is the frame's right face, seen along the drawing direction"),
        ],
    )
    is_external: bpy.props.BoolProperty(name="Exterior", default=True)
    frame_material: bpy.props.StringProperty(
        name="Frame Material",
        default="Aluminium",
        description="IFC material of posts, rails and door frames; made if the project doesn't have it",
    )
    solid_material: bpy.props.StringProperty(
        name="Solid Panels",
        default="Fyllning",
        description="IFC material of solid panels; made if the project doesn't have it, coloured by words in its name",
    )
    block_size: bpy.props.FloatProperty(
        name="Glass Block (mm)", default=200, min=50, max=1000, precision=0, description="Block and one joint"
    )
    block_joint: bpy.props.FloatProperty(name="Block Joint (mm)", default=10, min=1, max=100, precision=0)
    grating_mesh: bpy.props.FloatProperty(
        name="Grating Mesh (mm)", default=60, min=10, max=1000, precision=0, description="From bar to bar"
    )
    grating_bar: bpy.props.FloatProperty(name="Grating Bar (mm)", default=5, min=1, max=100, precision=0)

    def to_dict(self) -> dict:
        out = {}
        for key in logic.DEFAULTS:
            value = getattr(self, key)
            out[key] = round(value, 3) if isinstance(value, float) else value
        return out

    def from_dict(self, settings: dict) -> None:
        for key, default in logic.DEFAULTS.items():
            setattr(self, key, settings.get(key, default))

    def draw_settings(self, layout) -> None:
        col = layout.column(align=True)
        col.prop(self, "height")
        col = layout.column(align=True)
        col.row(align=True).prop(self, "columns", expand=True)
        if self.columns == "MAX":
            col.prop(self, "column_max")
        else:
            col.prop(self, "column_list", text="Bays")
        col = layout.column(align=True)
        col.row(align=True).prop(self, "rows", expand=True)
        if self.rows == "MAX":
            col.prop(self, "row_max")
        else:
            col.prop(self, "row_list", text="Rows")
        col = layout.column(align=True)
        col.row(align=True).prop(self, "between", expand=True)
        col.prop(self, "frame_width" if self.between == "POSTS" else "joint_width")
        col.prop(self, "frame_depth")
        col.prop(self, "glass_thickness")
        col.prop(self, "bottom_rail")
        col.prop(self, "top_rail")
        layout.prop(self, "frame_material")
        layout.prop(self, "solid_material")
        col = layout.column(align=True)
        col.prop(self, "block_size")
        col.prop(self, "block_joint")
        col = layout.column(align=True)
        col.prop(self, "grating_mesh")
        col.prop(self, "grating_bar")
        layout.prop(self, "line")
        layout.prop(self, "is_external")


class ForkCurtainWallProperties(CurtainWallSettings, bpy.types.PropertyGroup):
    """The settings new walls get. On the WindowManager: tool settings, not project data."""

    wall_name: bpy.props.StringProperty(name="Name", default="Glasparti", description="Name or littera, e.g. GP17-1")
    base_offset: bpy.props.FloatProperty(name="Base Offset (mm)", default=0, precision=0)
    split: bpy.props.BoolProperty(name=SPLIT[0], description=SPLIT[1], default=True)
    # the panels picked with Edit Panels (panels.py): the wall's id and the panels' keys
    picked_wall: bpy.props.IntProperty(options={"HIDDEN", "SKIP_SAVE"})
    picked: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})


def settings_of(context) -> ForkCurtainWallProperties:
    return context.window_manager.fork_curtain_wall


def _report_dropped(operator, dropped) -> None:
    if dropped:
        operator.report({"WARNING"}, "Panels that no longer fit became glass: " + "; ".join(dropped))


def _report_storeys(operator, walls) -> None:
    if len(walls) > 1:
        storeys = [c.Name or "?" for w in walls if (c := ifcopenshell.util.element.get_container(w))]
        operator.report({"INFO"}, f"{len(walls)} curtain walls, one per storey: " + ", ".join(storeys))


def any_wall(context):
    """The curtain wall made by this tool that is active, or that the active door or window stands in."""
    obj = context.active_object
    if obj is None or tool.Ifc.get() is None:
        return None
    try:
        return builder.wall_of(tool.Ifc.get_entity(obj))
    except RuntimeError:  # an id that is gone (undo, another file)
        return None


def active_wall(context):
    """As any_wall, but not a wall of loose parts from before 2026-12-23: that is converted first."""
    wall = any_wall(context)
    return None if wall is None or builder.is_old(wall) else wall


def selected_panels(context) -> dict:
    """wall id -> (wall, keys): the panels picked with Edit Panels, and the doors and windows that are selected."""
    out: dict = {}
    wall = active_wall(context)
    wall_obj = tool.Ifc.get_object(wall) if wall is not None else None
    if wall_obj is not None and wall_obj.select_get() and (keys := panels.picked(wall)):
        out[wall.id()] = (wall, list(keys))
    for obj in context.selected_objects:
        element = tool.Ifc.get_entity(obj)
        host = builder.host_of(element) if element is not None else None
        if host is None or (key := builder.key_of(element)) is None or panels.layout_of(host) is None:
            continue
        keys = out.setdefault(host.id(), (host, []))[1]
        if key not in keys:
            keys.append(key)
    return out


def _select(context, wall, keys=None, as_objects: bool = False) -> None:
    """Select the wall and pick these panels, or select the doors and windows standing there (as_objects)."""
    for obj in context.selected_objects:
        obj.select_set(False)
    objs = [tool.Ifc.get_object(wall)]
    if keys and as_objects:
        parts = builder.parts_of(wall)
        found = [o for k in keys if k in parts and (o := tool.Ifc.get_object(parts[k]))]
        if len(found) == len(keys):
            objs, keys = found, []
    panels.pick(wall, keys or [])
    for obj in objs:
        if obj is not None and context.view_layer.objects.get(obj.name):
            obj.select_set(True)
            context.view_layer.objects.active = obj


def create_wall(operator, context, points, z) -> bool:
    props = settings_of(context)
    try:
        walls, dropped = builder.create(points, z, props.wall_name.strip(), props.to_dict(), split=props.split)
    except logic.LayoutError as error:
        operator.report({"ERROR"}, str(error))
        return False
    _report_dropped(operator, dropped)
    _report_storeys(operator, walls)
    _select(context, walls[0])
    return True


class DrawCurtainWall(bpy.types.Operator, PolylineOperator, tool.Ifc.Operator):
    bl_idname = "bim.fork_curtain_wall_draw"
    bl_label = "Draw Curtain Wall"
    bl_description = (
        "Draw the line the curtain wall stands on, as you draw a wall: click the points (corners allowed), type "
        "lengths with D, R for an arc (flat panes, one bay each), close with C, finish with Enter or right-click"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            cls.poll_message_set("Open an IFC project first.")
            return False
        return context.space_data is not None and context.space_data.type == "VIEW_3D"

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)

    def _points(self):
        if fork_start_from.waiting():
            return []
        data = tool.Model.get_polyline_props().insertion_polyline
        points = list(data[0].polyline_points) if data else []
        return arc_drawing.chords(points, logic.first_bay(settings_of(bpy.context).to_dict()) / 1000)

    def cleanup(self, context):
        arc_drawing.stop(self)
        PolylineOperator.cleanup(self, context)

    def modal(self, context, event):
        return IfcStore.execute_ifc_operator(self, context, event, method="MODAL")

    def _modal(self, context, event):
        if self._handle_snap_timer(context, event):
            return {"RUNNING_MODAL"}
        PolylineDecorator.update(event, self.tool_state, self.input_ui, self.snapping_points[0])
        tool.Blender.update_viewport()
        self.handle_lock_axis(context, event)  # before any PASS_THROUGH
        if event.type == "MIDDLEMOUSE":
            self._is_navigating = event.value == "PRESS"
            self.handle_mouse_move(context, event)
            return {"PASS_THROUGH"}
        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            self.handle_mouse_move(context, event)
            return {"PASS_THROUGH"}
        instructions = {
            "Choose Axis": {"icons": True, "keys": ["EVENT_X", "EVENT_Y"]},
            "Arc": {"icons": True, "keys": ["EVENT_R"]},
        }
        self.handle_instructions(context, instructions, arc_drawing.info(self))
        if arc_drawing.handle(self, context, event):
            return {"RUNNING_MODAL"}
        points_before = arc_drawing.point_count()
        self.handle_mouse_move(context, event, should_round=True)
        self.choose_axis(event)
        self.handle_snap_selection(context, event)
        if (
            not self.tool_state.is_input_on
            and event.value == "RELEASE"
            and event.type in {"RET", "NUMPAD_ENTER", "RIGHTMOUSE"}
        ):
            points = self._points()
            self.tool_state.plane_method = None
            self.cleanup(context)
            if len(points) < 2:
                self.report({"WARNING"}, "No curtain wall was drawn: it needs at least two points.")
                return {"CANCELLED"}
            z = tool.Root.get_default_container_elevation() + settings_of(context).base_offset / 1000
            return {"FINISHED"} if create_wall(self, context, points, z) else {"CANCELLED"}
        self.handle_keyboard_input(context, event)
        self.handle_inserting_polyline(context, event)
        arc_drawing.after_insert(self, points_before)
        cancel = self.handle_cancelation(context, event)
        if cancel is not None:
            return cancel
        return {"RUNNING_MODAL"}

    def invoke(self, context, event):
        return IfcStore.execute_ifc_operator(self, context, event, method="INVOKE")

    def _invoke(self, context, event):
        try:  # wrong settings are told now, not after the line is drawn
            props = settings_of(context).to_dict()
            logic.grid_lines(props["rows"], props["row_max"], props["row_list"], props["height"], "Rows")
            if props["columns"] == "LIST":
                for text in props["column_list"].split("|"):
                    logic.parse_list(text, 1e6, "Columns")
        except logic.LayoutError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        half = props["frame_depth"] / 2000
        self.arc_faces = (-half, half)
        arc_drawing.start(self)
        PolylineOperator.invoke(self, context, event)
        self.tool_state.use_default_container = True
        self.set_initial_plane_method(context, event, "XY")
        return {"RUNNING_MODAL"}


def _free_sides(data):
    """Lengths that can be typed: the only side, or the first and the last of an open wall with corners."""
    if data.get("closed"):
        return []
    n = len(data["path"]) - 1
    return [0] if n == 1 else [0, n - 1]


def _side_length(path, side):
    return math.dist(path[side], path[side + 1])


def set_side_length(data, side, length) -> dict:
    """Move the free end of a side. Panels on the first side keep their distance to the corner (the start moves)."""
    path = [list(p) for p in data["path"]]
    old = _side_length(path, side)
    if abs(old - length) < 0.05:
        return data
    cells = [dict(c) for c in data.get("cells") or []]
    a, b = path[side], path[side + 1]
    ux, uy = (b[0] - a[0]) / old, (b[1] - a[1]) / old
    if side == 0 and len(path) > 2:
        path[0] = [b[0] - ux * length, b[1] - uy * length]
        for cell in cells:
            if cell["seg"] == 0:
                cell["s"] = [v + length - old for v in cell["s"]]
    else:
        path[side + 1] = [a[0] + ux * length, a[1] + uy * length]
    return dict(data, path=path, cells=cells)


class EditCurtainWall(CurtainWallSettings, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_curtain_wall_edit"
    bl_label = "Edit Curtain Wall"
    bl_description = "Change the size, grid and frame. Doors and special panels stay where they are"
    bl_options = {"REGISTER", "UNDO"}

    wall: bpy.props.IntProperty(options={"HIDDEN"})
    length_first: bpy.props.FloatProperty(name="First Side (mm)", min=0, precision=0)
    length_last: bpy.props.FloatProperty(name="Last Side (mm)", min=0, precision=0)
    split: bpy.props.BoolProperty(name=SPLIT[0], description=SPLIT[1], default=True)

    @classmethod
    def poll(cls, context):
        if active_wall(context) is None:
            cls.poll_message_set("Select a curtain wall made with this tool.")
            return False
        return True

    def invoke(self, context, event):
        wall = active_wall(context)
        data = builder.data_of(wall) if wall else None
        if data is None:
            self.report({"ERROR"}, "This curtain wall's settings can't be read.")
            return {"CANCELLED"}
        self.wall = wall.id()
        self.from_dict(data["settings"])
        self.split = bool(data.get("split", True))
        sides = _free_sides(data)
        self.length_first = _side_length(data["path"], sides[0]) if sides else 0
        self.length_last = _side_length(data["path"], sides[1]) if len(sides) > 1 else 0
        return context.window_manager.invoke_props_dialog(self, width=340)

    def draw(self, context):
        if self.length_first:
            self.layout.prop(self, "length_first", text="First Side (mm)" if self.length_last else "Length (mm)")
        if self.length_last:
            self.layout.prop(self, "length_last")
        self.draw_settings(self.layout)
        self.layout.prop(self, "split")

    def _execute(self, context):
        wall = active_wall(context)
        data = builder.data_of(wall) if wall else None
        if data is None or (self.wall and wall.id() != self.wall):
            self.report({"ERROR"}, "Select the curtain wall again.")
            return {"CANCELLED"}
        data = dict(data, settings=self.to_dict(), split=self.split)
        for side, length in zip(_free_sides(data), (self.length_first, self.length_last)):
            if length:
                data = set_side_length(data, side, length)
        try:
            new, dropped, notes = builder.resize(wall, data)
            _report_dropped(self, dropped)
            _report_storeys(self, [wall, *new] if new else [])
            for note in notes:
                self.report({"WARNING"}, note)
        except logic.LayoutError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _select(context, wall)
        return {"FINISHED"}


class _PanelOperator(tool.Ifc.Operator):
    """Runs `change(layout, keys)` -> stored cells on every wall with selected panels."""

    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not selected_panels(context):
            cls.poll_message_set("Pick one or more panels first: Edit Panels, then click them.")
            return False
        return True

    def _execute(self, context):
        picking = panels.is_running
        for wall, keys in selected_panels(context).values():
            data = builder.data_of(wall)
            if data is None:
                self.report({"ERROR"}, "This curtain wall's settings can't be read.")
                continue
            try:
                layout = builder.layout_of(data)
                cells = self.change(layout, keys)
                after = logic.Layout(data["settings"], data["path"], bool(data.get("closed")), cells)
                if after.dropped:  # an edit that doesn't fit is refused, not half done
                    raise logic.LayoutError("Can't do that. " + "; ".join(after.dropped).capitalize() + ".")
                builder.rebuild(wall, dict(data, cells=cells))
            except logic.LayoutError as error:
                self.report({"ERROR"}, str(error))
                continue
            _select(context, wall, self.keys_after(after, layout, keys), as_objects=not picking)

    def keys_after(self, after, layout, keys):
        """The cells now standing where the chosen ones stood."""
        out = []
        for key in keys:
            part = layout.cell_part(key)
            for p in after.parts:
                if (
                    p.key.startswith("cell:")
                    and part is not None
                    and p.seg == part.seg
                    and p.span[0] <= part.span[0] < p.span[1]
                    and p.span[2] <= part.span[2] < p.span[3]
                    and p.key not in out
                ):
                    out.append(p.key)
        return out


class SetPanelKind(_PanelOperator, bpy.types.Operator):
    bl_idname = "bim.fork_curtain_wall_panel"
    bl_label = "Change Panel"
    bl_description = "Make the selected panels glass, solid, a window, a door, a double door or open"
    kind: bpy.props.EnumProperty(name="Panel", items=KIND_ITEMS)

    @classmethod
    def description(cls, context, properties):
        return next(i[2] for i in KIND_ITEMS if i[0] == properties.kind)

    def change(self, layout, keys):
        return layout.with_kind(keys, self.kind)


class MergePanels(_PanelOperator, bpy.types.Operator):
    bl_idname = "bim.fork_curtain_wall_merge"
    bl_label = "Merge"
    bl_description = "Make the selected panels one: the posts and rails between them go away"

    def change(self, layout, keys):
        return layout.merged(keys)


class SplitPanels(_PanelOperator, bpy.types.Operator):
    bl_idname = "bim.fork_curtain_wall_split"
    bl_label = "Split"
    bl_description = "Give merged panels their posts and rails back"

    def change(self, layout, keys):
        return layout.split(keys)


def flipped(layout, keys, what: str) -> list[dict]:
    parts = [p for k in keys if (p := layout.cell_part(k)) and p.kind in builder.OPENINGS]
    if not parts:
        raise logic.LayoutError("Select a door or window in the curtain wall.")
    chosen = [p.cell for p in parts]
    out = []
    for cell in layout.placed:
        new = {k: v for k, v in cell.items() if k != "span"}
        if any(cell is c for c in chosen):
            # Turned to the other side, a door keeps its hinges on the same post, so its hand changes too
            new["hand"] = "V" if cell.get("hand", "H") == "H" else "H"
            if what == "SIDE":
                new["side"] = "LEFT" if cell.get("side", "RIGHT") == "RIGHT" else "RIGHT"
        out.append(new)
    return out


class FlipPanel(_PanelOperator, bpy.types.Operator):
    bl_idname = "bim.fork_curtain_wall_flip"
    bl_label = "Flip Door"
    bl_description = "Flip the selected doors: the hinge side (H/V), or the side they open to"
    what: bpy.props.EnumProperty(items=[("HAND", "Hinge Side", ""), ("SIDE", "Opening Side", "")])

    def change(self, layout, keys):
        return flipped(layout, keys, self.what)


def flip_in_grid(operator, context, what: str = "SIDE") -> list:
    """Flip (or Hinge Side) on doors and windows of curtain walls: changed in their settings. Returns the other objects."""
    objs = [o for o in context.selected_objects if not builder.is_own_filling(tool.Ifc.get_entity(o))]
    if len(objs) == len(context.selected_objects):
        return objs
    walls: dict = {}
    for obj in context.selected_objects:
        element = tool.Ifc.get_entity(obj)
        if builder.is_own_filling(element):
            host = builder.host_of(element)
            walls.setdefault(host.id(), (host, []))[1].append(builder.key_of(element))
    for wall, keys in walls.values():
        try:
            data = builder.data_of(wall)
            builder.rebuild(wall, dict(data, cells=flipped(builder.layout_of(data), keys, what)))
        except logic.LayoutError as error:
            operator.report({"ERROR"}, str(error))
    return objs


class _WallOperator(tool.Ifc.Operator):
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if active_wall(context) is None:
            cls.poll_message_set("Select a curtain wall made with this tool.")
            return False
        return True


class CloseOpenPanels(_WallOperator, bpy.types.Operator):
    bl_idname = "bim.fork_curtain_wall_close"
    bl_label = "Close Open Panels"
    bl_description = "Put glass back in every open panel of this curtain wall"

    def _execute(self, context):
        wall = active_wall(context)
        data = builder.data_of(wall)
        if data is None:
            self.report({"ERROR"}, "This curtain wall's settings can't be read.")
            return
        cells = [dict(c, kind="GLASS") if c["kind"] == "OPEN" else c for c in data["cells"]]
        builder.rebuild(wall, dict(data, cells=cells))
        _select(context, wall)


class RebuildCurtainWall(_WallOperator, bpy.types.Operator):
    bl_idname = "bim.fork_curtain_wall_rebuild"
    bl_label = "Rebuild"
    bl_description = "Build the wall again from its settings: undoes changes made to its shape by hand"

    def _execute(self, context):
        wall = active_wall(context)
        data = builder.data_of(wall)
        if data is None:
            self.report({"ERROR"}, "This curtain wall's settings can't be read.")
            return
        try:
            _report_dropped(self, builder.rebuild(wall, data, force=True))
        except logic.LayoutError as error:
            self.report({"ERROR"}, str(error))
            return
        _select(context, wall)


class SelectCurtainWall(bpy.types.Operator):
    bl_idname = "bim.fork_curtain_wall_select"
    bl_label = "Select Whole Wall"
    bl_description = "Select the curtain wall this door or window stands in"
    bl_options = {"REGISTER", "UNDO"}
    poll = _WallOperator.poll

    def execute(self, context):
        _select(context, active_wall(context))
        return {"FINISHED"}


class RemoveCurtainWall(_WallOperator, bpy.types.Operator):
    bl_idname = "bim.fork_curtain_wall_remove"
    bl_label = "Delete Curtain Wall"
    bl_description = "Delete the curtain wall with all its parts"

    def _execute(self, context):
        if not builder.remove(active_wall(context)):
            self.report({"WARNING"}, "The curtain wall has parts added by hand; those were kept.")


class ConvertCurtainWall(tool.Ifc.Operator, bpy.types.Operator):
    bl_idname = "bim.fork_curtain_wall_convert"
    bl_label = "Make One Object"
    bl_description = (
        "This curtain wall was made of loose posts, rails and panes. Make it one object per storey, with the same grid; "
        "doors and windows stay the same elements"
    )
    bl_options = {"REGISTER", "UNDO"}

    every: bpy.props.BoolProperty(name="All in the Project", default=False, options={"SKIP_SAVE"})

    @classmethod
    def description(cls, context, properties):
        return "Convert every curtain wall of loose parts in the project" if properties.every else cls.bl_description

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def _execute(self, context):
        if self.every:
            walls = [w for w in tool.Ifc.get().by_type("IfcCurtainWall") if builder.data_of(w)]
        else:
            walls = [w] if (w := any_wall(context)) else []
        walls = [w for w in walls if builder.is_old(w)]
        if not walls:
            self.report({"INFO"}, "No curtain wall of loose parts here.")
            return
        chosen, done, dropped = any_wall(context), [], []
        for wall in walls:
            name = wall.Name or "Curtain wall"
            try:
                new, lost = builder.convert(wall)
            except logic.LayoutError as error:
                self.report({"WARNING"}, f"{name}: {error}")
                continue
            done += new
            dropped += lost
        _report_dropped(self, dropped)
        if done:
            self.report({"INFO"}, f"{len(done)} curtain wall{'s' if len(done) > 1 else ''}, each one object")
            _select(context, chosen if chosen in done else done[0])
