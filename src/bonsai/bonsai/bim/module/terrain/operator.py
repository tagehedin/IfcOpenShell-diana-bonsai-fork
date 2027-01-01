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
"""Terrain: operators and settings (fork, 2026-12-24)."""

from __future__ import annotations

import bpy
import ifcopenshell.util.element
import numpy as np

import bonsai.tool as tool
from bonsai.bim.ifc import IfcStore
from bonsai.bim.module.model import fork_start_from
from bonsai.bim.module.model.decorator import PolylineDecorator
from bonsai.bim.module.model.polyline import PolylineOperator
from bonsai.bim.module.terrain import builder, logic

SETTINGS = ("cell", "ledges", "roughness", "steep", "contours", "ground", "cover", "patches", "rock", "bed")
NATURE = {  # kind: usual size, how many, spacing, steepest, from the building
    "FOREST_TREE": ((7000, 7000, 16000), 40, 4500, 35, 4000),
    "CONIFER": ((6000, 6000, 17000), 30, 3800, 45, 3500),
    "TREE": ((5000, 5000, 7000), 15, 4000, 35, 3500),
    "BUSH": ((2200, 2200, 1700), 60, 1600, 45, 1200),
    "FERN": ((1000, 1000, 650), 80, 900, 45, 500),
    "LOW_PLANT": ((900, 900, 450), 60, 900, 45, 500),
    "UNDERGROWTH": ((1400, 1400, 450), 200, 1000, 50, 300),
    "ROCK_LEDGE": ((3000, 2200, 1200), 20, 3000, 70, 300),
    "BOULDER": ((1800, 1500, 1000), 30, 1500, 60, 500),
}
_kinds: list = []


def _nature_items(self, context):
    from bonsai.bim.module.furniture import logic as pieces

    _kinds[:] = [(k, pieces.KINDS[k][0], "") for k in NATURE]
    return _kinds


def _usual_nature(self, context):
    size, self.count, self.spacing, self.steepest, self.clear_of = NATURE[self.kind]
    self.width, self.height = size[0], size[2]
    from bonsai.bim.module.furniture import logic as pieces

    self.material = pieces.KINDS[self.kind][5]["main"]


class ForkTerrainProperties(bpy.types.PropertyGroup):
    height: bpy.props.FloatProperty(
        name="Height (mm)", default=0, min=-1e6, max=1e6, precision=0, description="Above the project's zero level"
    )
    height_end: bpy.props.FloatProperty(
        name="Height at the End (mm)", default=0, min=-1e6, max=1e6, precision=0, description="The line slopes evenly"
    )
    sloping: bpy.props.BoolProperty(name="Sloping", default=False, description="Another height at the end of the line")
    width: bpy.props.FloatProperty(name="Width (mm)", default=3000, min=200, max=200000, precision=0)
    width_end: bpy.props.FloatProperty(
        name="Width at the End (mm)", default=0, min=0, max=200000, precision=0, description="0 = the same all the way"
    )
    depth: bpy.props.FloatProperty(name="Water Depth (mm)", default=300, min=50, max=20000, precision=0)
    material: bpy.props.StringProperty(name="Material", default="Grus", description="IFC material of the level ground")
    cell: bpy.props.FloatProperty(
        name="Cell Size (mm)", default=1000, min=100, max=20000, precision=0, description="Smaller is finer, and slower"
    )
    ledges: bpy.props.FloatProperty(
        name="Rock Ledges (mm)",
        default=0,
        min=0,
        max=10000,
        precision=0,
        description="Slopes in steps this high. 0 = smooth",
    )
    roughness: bpy.props.FloatProperty(name="Unevenness (mm)", default=0, min=0, max=5000, precision=0)
    steep: bpy.props.FloatProperty(
        name="Bare Rock from (°)",
        default=40,
        min=1,
        max=90,
        precision=0,
        description="Steeper ground than this is rock",
    )
    contours: bpy.props.FloatProperty(
        name="Height Curves (mm)", default=500, min=0, max=20000, precision=0, description="In plans. 0 = none"
    )
    ground: bpy.props.StringProperty(name="Ground", default="Mossa")
    cover: bpy.props.StringProperty(name="Patches Of", default="Lövtäcke", description="Such as fallen leaves")
    patches: bpy.props.FloatProperty(
        name="How Much", default=0.0, min=0, max=1, subtype="FACTOR", description="Of the ground that is not rock"
    )
    rock: bpy.props.StringProperty(name="Rock", default="Berg")
    bed: bpy.props.StringProperty(name="Stream Bed", default="Grus")
    settings_of: bpy.props.StringProperty(options={"HIDDEN"})  # GlobalId of the terrain these settings are from
    show_drawn: bpy.props.BoolProperty(name="What Is Drawn", default=False)

    def to_settings(self) -> dict:
        return {k: v.strip() or logic.DEFAULTS[k] if isinstance(v := getattr(self, k), str) else round(v, 2)
                for k in SETTINGS}  # fmt: skip


class ForkNatureProperties(bpy.types.PropertyGroup):
    kind: bpy.props.EnumProperty(name="Kind", items=_nature_items, update=_usual_nature)
    width: bpy.props.FloatProperty(name="Width (mm)", default=7000, min=250, max=40000, precision=0)
    height: bpy.props.FloatProperty(name="Height (mm)", default=16000, min=250, max=50000, precision=0)
    spread: bpy.props.IntProperty(
        name="Size Varies (%)", default=20, min=0, max=60, description="Three sizes: smaller, usual and larger"
    )
    count: bpy.props.IntProperty(name="At Most", default=40, min=1, max=1000)
    spacing: bpy.props.FloatProperty(name="Spacing (mm)", default=4500, min=100, max=50000, precision=0)
    where: bpy.props.EnumProperty(
        name="Where",
        items=[
            ("ALL", "Everywhere", "On dry ground"),
            ("WATER", "By the Water", "Within 5 m of a stream"),
            ("AWAY", "Away from the Water", "More than 5 m from a stream"),
        ],
    )
    steepest: bpy.props.FloatProperty(name="Not Steeper Than (°)", default=35, min=0, max=90, precision=0)
    clear_of: bpy.props.FloatProperty(
        name="From the Building (mm)",
        default=4000,
        min=0,
        max=100000,
        precision=0,
        description="Counted from its outline",
    )
    open_views: bpy.props.BoolProperty(
        name="Keep Views Open",
        default=True,
        description="No tall plants between the building and the cameras, elevations and sections that look at it",
    )
    seed: bpy.props.IntProperty(name="Variation", default=1, min=1, description="Another number: other places")
    material: bpy.props.StringProperty(name="Material", default="Bladverk")


def active_terrain(context):
    """The selected terrain, or the only one there is."""
    if tool.Ifc.get() is None:
        return None
    obj = context.active_object
    if obj is not None:
        element = tool.Ifc.get_entity(obj)
        if element is not None and builder.data_of(element):
            return element
    found = builder.terrains()
    return found[0] if len(found) == 1 else None


def _needs_terrain(cls, context) -> bool:
    if active_terrain(context) is None:
        cls.poll_message_set("Make a terrain first, or select one")
        return False
    return True


def _select(context, element) -> None:
    for obj in context.selected_objects:
        obj.select_set(False)
    obj = tool.Ifc.get_object(element)
    if obj is not None and context.view_layer.objects.get(obj.name):
        obj.select_set(True)
        context.view_layer.objects.active = obj


def _inside(terrain, points) -> list[list[float]]:
    """Points in the model (metres) in the terrain's own millimetres."""
    inverse = np.array(tool.Ifc.get_object(terrain).matrix_world.inverted())
    points = np.array([(x, y, 0.0) for x, y in points])
    return np.round((points @ inverse[:3, :3].T + inverse[:3, 3])[:, :2] * 1000, 1).tolist()


def _with_heights(points: list, start: float, end: float) -> list:
    far = np.append(0.0, np.cumsum(np.linalg.norm(np.diff(np.array(points), axis=0), axis=1)))
    return [[x, y, round(float(start + (end - start) * f / (far[-1] or 1)), 1)] for (x, y), f in zip(points, far)]


class DrawTerrain(bpy.types.Operator, PolylineOperator, tool.Ifc.Operator):
    bl_idname = "bim.fork_terrain_draw"
    bl_label = "Draw Terrain"
    bl_options = {"REGISTER", "UNDO"}

    what: bpy.props.EnumProperty(
        items=[
            ("GROUND", "Ground", ""),
            ("LINE", "Height Line", ""),
            ("AREA", "Level Area", ""),
            ("STREAM", "Stream", ""),
        ]
    )

    HELP = {
        "GROUND": "Click two opposite corners of the ground",
        "LINE": "Click along a line where the ground has the height above, then press Enter. Ctrl turns snapping on and off",
        "AREA": "Click round a piece of level ground, such as a drive or a lawn, then press Enter",
        "STREAM": "Click along the middle of the water, downstream, then press Enter. A waterfall is a short stream "
        "with a much lower height at its end; the next one goes on from there",
    }
    LEAST = {"GROUND": 2, "LINE": 2, "AREA": 3, "STREAM": 2}

    @classmethod
    def description(cls, context, properties):
        return cls.HELP[properties.what]

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            cls.poll_message_set("Open an IFC project first.")
            return False
        return context.space_data is not None and context.space_data.type == "VIEW_3D"

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)

    def _points(self) -> list:
        if fork_start_from.waiting():
            return []
        data = tool.Model.get_polyline_props().insertion_polyline
        points = [(p.x, p.y) for p in data[0].polyline_points] if data else []
        return [
            p
            for i, p in enumerate(points)
            if i == 0 or np.hypot(p[0] - points[i - 1][0], p[1] - points[i - 1][1]) > 0.001
        ]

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
        points, least = self._points(), self.LEAST[self.what]
        two = self.what == "GROUND"
        steps = {"Click a Corner" if two else "Click a Point": {"icons": True, "keys": ["MOUSE_LMB"]}}
        if not two and len(points) >= least:
            steps["Done"] = {"icons": True, "keys": ["EVENT_SPACEKEY", "EVENT_RETURN"]}
        self.handle_instructions(context, steps, [])
        self.handle_mouse_move(context, event, should_round=True)
        self.choose_axis(event)
        self.handle_snap_selection(context, event)
        done = (
            not two
            and not self.tool_state.is_input_on
            and event.value == "RELEASE"
            and event.type in {"RET", "NUMPAD_ENTER", "RIGHTMOUSE"}
        )
        if done and len(points) < least:
            self.report({"INFO"}, f"Click at least {least} points")
            return {"RUNNING_MODAL"}
        if not done:
            self.handle_keyboard_input(context, event)
            self.handle_inserting_polyline(context, event)
            points = self._points()
        if done or (two and len(points) >= 2):
            self.tool_state.plane_method = None
            self.cleanup(context)
            return self.build(context, points)
        cancel = self.handle_cancelation(context, event)
        return cancel if cancel is not None else {"RUNNING_MODAL"}

    def build(self, context, points):
        props = context.window_manager.fork_terrain
        end = props.height_end if props.sloping else props.height
        try:
            if self.what == "GROUND":
                (x0, y0), (x1, y1) = points
                data = dict(props.to_settings(), level=round(props.height, 1))
                data["size"] = [round(abs(x1 - x0) * 1000, 1), round(abs(y1 - y0) * 1000, 1)]
                terrain = builder.create((min(x0, x1), min(y0, y1)), data)
                props.settings_of = terrain.GlobalId
            else:
                terrain = active_terrain(context)
                data, points = builder.data_of(terrain), _inside(terrain, points)
                if self.what == "LINE":
                    data["lines"] = [*data["lines"], {"points": _with_heights(points, props.height, end)}]
                elif self.what == "AREA":
                    material = props.material.strip() or data["ground"]
                    area = {"points": points, "level": round(props.height, 1), "material": material}
                    data["areas"] = [*data["areas"], area]
                else:
                    stream = {"points": _with_heights(points, props.height, end), "width": round(props.width, 1),
                              "width_end": round(props.width_end, 1) or None, "depth": round(props.depth, 1)}  # fmt: skip
                    data["streams"] = [*data["streams"], stream]
                builder.rebuild(terrain, data)
        except (logic.TerrainError, np.linalg.LinAlgError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _select(context, terrain)
        return {"FINISHED"}

    def invoke(self, context, event):
        return IfcStore.execute_ifc_operator(self, context, event, method="INVOKE")

    def _invoke(self, context, event):
        if self.what != "GROUND" and active_terrain(context) is None:
            self.report({"ERROR"}, "Make a terrain first, or select the one to draw on")
            return {"CANCELLED"}
        PolylineOperator.invoke(self, context, event)
        self.tool_state.use_default_container = True
        self.set_initial_plane_method(context, event, "XY")
        return {"RUNNING_MODAL"}


class ApplyTerrain(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_terrain_apply"
    bl_label = "Apply"
    bl_description = "Give the terrain the settings above"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _needs_terrain(cls, context)

    def _execute(self, context):
        terrain = active_terrain(context)
        if context.window_manager.fork_terrain.settings_of != terrain.GlobalId:
            # after opening a file, or another terrain: these are not its settings, and would overwrite them
            self.report({"ERROR"}, "These settings are not from this terrain: read its own first")
            return {"CANCELLED"}
        data = dict(builder.data_of(terrain), **context.window_manager.fork_terrain.to_settings())
        try:
            builder.rebuild(terrain, data)
        except logic.TerrainError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        return {"FINISHED"}


class ReadTerrain(bpy.types.Operator):
    bl_idname = "bim.fork_terrain_read"
    bl_label = "Read from the Terrain"
    bl_description = "Fill in the settings the terrain has now"

    @classmethod
    def poll(cls, context):
        return _needs_terrain(cls, context)

    def execute(self, context):
        terrain, props = active_terrain(context), context.window_manager.fork_terrain
        data = dict(logic.DEFAULTS, **builder.data_of(terrain))
        for key in SETTINGS:
            setattr(props, key, data[key])
        props.settings_of = terrain.GlobalId
        return {"FINISHED"}


class EditTerrainPart(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_terrain_part"
    bl_label = "Change"
    bl_description = "Change the height of this line, level ground or stream, or take it away"
    bl_options = {"REGISTER", "UNDO"}

    group: bpy.props.StringProperty(options={"HIDDEN"})
    index: bpy.props.IntProperty(options={"HIDDEN"})
    height: bpy.props.FloatProperty(name="Height (mm)", precision=0)
    height_end: bpy.props.FloatProperty(name="Height at the End (mm)", precision=0)
    width: bpy.props.FloatProperty(name="Width (mm)", min=0, precision=0)
    delete: bpy.props.BoolProperty(name="Take It Away", default=False)

    def _part(self, context):
        terrain = active_terrain(context)
        data = builder.data_of(terrain) if terrain else None
        parts = (data or {}).get(self.group) or []
        return terrain, data, parts[self.index] if self.index < len(parts) else None

    def invoke(self, context, event):
        _, _, part = self._part(context)
        if part is None:
            return {"CANCELLED"}
        self.delete = False
        if self.group == "areas":
            self.height = self.height_end = part["level"]
        else:
            self.height, self.height_end = part["points"][0][2], part["points"][-1][2]
            self.width = part.get("width", 0)
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        col = self.layout.column()
        col.enabled = not self.delete
        col.prop(self, "height")
        if self.group != "areas":
            col.prop(self, "height_end")
        if self.group == "streams":
            col.prop(self, "width")
        self.layout.prop(self, "delete", icon="TRASH")

    def _execute(self, context):
        terrain, data, part = self._part(context)
        if part is None:
            return {"CANCELLED"}
        if self.delete:
            data[self.group] = [p for i, p in enumerate(data[self.group]) if i != self.index]
        elif self.group == "areas":
            part["level"] = round(self.height, 1)
        else:
            # only the ends are asked for: what lies between keeps its share of the way
            points, old = part["points"], (part["points"][0][2], part["points"][-1][2])
            if old != (round(self.height, 1), round(self.height_end, 1)):
                part["points"] = _with_heights([p[:2] for p in points], self.height, self.height_end)
            if self.group == "streams" and self.width:
                part["width"] = round(self.width, 1)
        try:
            builder.rebuild(terrain, data)
        except logic.TerrainError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        return {"FINISHED"}


class FitTerrain(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_terrain_fit"
    bl_label = "Fit to the Building"
    bl_description = (
        "The ground goes in under the floors and walls instead of up through them, with an upright edge along the building. "
        "Press again when the building has changed"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _needs_terrain(cls, context)

    def _execute(self, context):
        terrain = active_terrain(context)
        data = builder.data_of(terrain)
        cuts = builder.cuts_for_building(terrain)
        if cuts == data["cuts"]:
            self.report(
                {"INFO"}, "Nothing to change: the ground does not reach the building" if not cuts else "Fits already"
            )
            return {"CANCELLED"}
        builder.rebuild(terrain, dict(data, cuts=cuts))
        self.report(
            {"INFO"}, "The ground goes in under the building" if cuts else "The building does not reach the ground now"
        )
        return {"FINISHED"}


class StrewNature(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_terrain_strew"
    bl_label = "Strew"
    bl_description = "Strew plants or boulders over the terrain, never in the water or closer to the building than set"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _needs_terrain(cls, context)

    def _execute(self, context):
        from bonsai.bim.module.furniture import logic as pieces

        props, terrain = context.window_manager.fork_nature, active_terrain(context)
        (w, d, _), *_ = NATURE[props.kind]
        size = (props.width, props.width * d / w, props.height)
        materials = dict(pieces.KINDS[props.kind][5])
        materials["main"] = props.material.strip() or materials["main"]
        try:
            made = builder.strew(terrain, props.kind, props.count, size, props.spread / 100, props.spacing, props.where,
                                 props.steepest, props.clear_of, props.seed, materials, props.open_views)  # fmt: skip
        except pieces.FurnitureError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        if not made:
            self.report({"WARNING"}, "No room for any: try a smaller spacing, steeper ground or closer to the building")
            return {"CANCELLED"}
        full = "" if len(made) == props.count else f" There was no room for the other {props.count - len(made)}."
        self.report({"INFO"}, f"{pieces.KINDS[props.kind][0]}: strewed {len(made)}.{full}")
        return {"FINISHED"}


class ClearNature(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_terrain_clear"
    bl_label = "Take Away"
    bl_description = "Take away the strewn plants of this kind. Those placed by hand stay"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _needs_terrain(cls, context)

    def _execute(self, context):
        found = builder.plants_on(active_terrain(context), context.window_manager.fork_nature.kind)
        if not found:
            self.report({"INFO"}, "None of this kind is strewn")
            return {"CANCELLED"}
        builder.remove(found)
        self.report({"INFO"}, f"Took away {len(found)}")
        return {"FINISHED"}


class SettleOnTerrain(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_terrain_settle"
    bl_label = "Set Down on the Ground"
    bl_description = "Move everything strewn, and the selected plants, up or down to the ground after it has changed"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _needs_terrain(cls, context)

    def _execute(self, context):
        from bonsai.bim.module.furniture import symbols

        terrain = active_terrain(context)
        chosen = [tool.Ifc.get_entity(o) for o in context.selected_objects]
        chosen = [e for e in chosen if e is not None and not e.is_a("IfcTypeObject")
                  and symbols.is_plant(ifcopenshell.util.element.get_type(e) or e)]  # fmt: skip
        everything = {e.id(): e for e in (*builder.plants_on(terrain), *chosen)}
        moved = builder.settle(terrain, list(everything.values()))
        self.report({"INFO"}, f"Moved {moved} of {len(everything)}")
        return {"FINISHED"} if moved else {"CANCELLED"}
