# This file was generated with the assistance of an AI coding tool.

"""Bent rails: operators and settings (fork, 2026-12-24)."""

from __future__ import annotations

import json
import math

import bpy
import ifcopenshell.api.style
import ifcopenshell.util.element
from mathutils import Matrix, Vector

import bonsai.tool as tool
from bonsai.bim.module.bent_rail import logic
from bonsai.bim.module.cabinets import builder as cabinet_builder
from bonsai.bim.module.cabinets.operator import TwoClicks, floor_under
from bonsai.bim.module.curtain_wall import builder as shared
from bonsai.bim.module.model.polyline import PolylineOperator

PSET = "AS_Räcke"
FIELDS = ("form", "height", "bend", "start_low", "end_low", "diameter", "material")


def data_of(element) -> dict | None:
    """The settings and length of a bent rail, or None."""
    if element is None or not element.is_a("IfcRailing"):
        return None
    text = ifcopenshell.util.element.get_pset(element, PSET, "Data")
    try:
        data = json.loads(text) if text else None
    except ValueError:
        return None
    return data if isinstance(data, dict) and data.get("form") in logic.FORMS and "length" in data else None


class Settings:
    """The same fields for new rails (kept) and for the dialog that changes one."""

    form: bpy.props.EnumProperty(name="Form", items=[(k, *v) for k, v in logic.FORMS.items()])
    height: bpy.props.FloatProperty(
        name="Height (mm)", description="Top of the rod above the floor", default=900, min=50, max=6000, precision=0
    )
    bend: bpy.props.FloatProperty(
        name="Bend Radius (mm)",
        description="To the middle of the rod. Larger than there is room for gives a half circle",
        default=2000,
        min=10,
        max=5000,
        precision=0,
    )
    start_low: bpy.props.FloatProperty(
        name="Start Leg (mm)",
        description="Where the first leg ends, above the floor. Below 0 it goes on down, past the floor's edge",
        default=0,
        min=-6000,
        max=6000,
        precision=0,
    )
    end_low: bpy.props.FloatProperty(
        name="End Leg (mm)", description="The same for the other leg", default=0, min=-6000, max=6000, precision=0
    )
    diameter: bpy.props.FloatProperty(name="Diameter (mm)", default=19, min=4, max=200, precision=0)
    material: bpy.props.StringProperty(name="Material", default="Vitt stål")

    def to_settings(self) -> dict:
        out = {k: getattr(self, k) for k in FIELDS}
        out = {k: round(v, 1) if isinstance(v, float) else v for k, v in out.items()}
        out["material"] = out["material"].strip() or "Vitt stål"
        return out


def draw_settings(layout, props) -> None:
    layout.row(align=True).prop(props, "form", expand=True)
    col = layout.column(align=True)
    col.prop(props, "height")
    col.prop(props, "start_low", text="Start Leg (mm)" if props.form == "ARCH" else "Lower Rod (mm)")
    if props.form == "ARCH":
        col.prop(props, "end_low")
    col = layout.column(align=True)
    col.prop(props, "diameter")
    col.prop(props, "bend")
    layout.prop(props, "material")


class ForkBentRailProperties(Settings, bpy.types.PropertyGroup):
    pass


def _shape(maker, data: dict):
    """The rod's IFC representation."""
    sizes = [data[k] for k in ("height", "bend", "start_low", "end_low", "diameter")]
    points, segments = logic.path(data["form"], data["length"], *sizes)
    file, mm = maker.file, maker.shapes.mm

    def co(p):
        return (float(p[0] * mm), 0.0, float(p[1] * mm))

    radius = data["diameter"] / 2 * mm
    if maker.ifc2x3:
        line = [file.createIfcCartesianPoint(co(p)) for p in logic.flat(points, segments)]
        curve = file.createIfcPolyline(line)
        solid = file.createIfcSweptDiskSolid(curve, radius, None, 0.0, float(len(line) - 1))
    else:
        pieces = [
            file.create_entity("IfcArcIndex" if len(s) == 3 else "IfcLineIndex", tuple(i + 1 for i in s))
            for s in segments
        ]
        curve = file.createIfcIndexedPolyCurve(
            file.createIfcCartesianPointList3D([co(p) for p in points]), pieces, False
        )
        solid = maker.shapes.builder.create_swept_disk_solid(curve, radius)
    ifcopenshell.api.style.assign_item_style(file, item=solid, style=maker.materials.get(data["material"])[1])
    return maker.shapes.builder.get_representation(maker.body, [solid], "AdvancedSweptSolid")


def write(maker, element, data: dict) -> None:
    """Give a rail the shape and material of these settings."""
    representation = _shape(maker, data)
    text = maker.file.createIfcText(json.dumps(data, ensure_ascii=False))
    shared._set_pset(maker.file, element, PSET, {"Data": text})  # first: tool.Loader looks at it (is_bent_rail)
    maker._set_materials(element, ["rod"])
    tool.Model.replace_object_ifc_representation(maker.body, tool.Ifc.get_object(element), representation)


def make(start: Vector, finish: Vector, values: dict, container):
    """A rail from start to finish (metres, on the floor)."""
    along = finish - start
    data = {**values, "length": round(along.xy.length * 1000, 1)}
    sizes = [data[k] for k in ("height", "bend", "start_low", "end_low", "diameter")]
    logic.path(data["form"], data["length"], *sizes)  # raises before anything is made
    maker = cabinet_builder.Maker({"rod": data["material"]})
    matrix = Matrix.Translation(start) @ Matrix.Rotation(math.atan2(along.y, along.x), 4, "Z")
    element, _ = maker._element("Räcke", matrix, container, "IfcRailing")
    element.PredefinedType = "HANDRAIL"
    write(maker, element, data)
    return element


class DrawBentRail(bpy.types.Operator, TwoClicks, tool.Ifc.Operator):
    prompts = ("Click the Start of the Rail", "Click the End of the Rail")
    bl_idname = "bim.fork_bent_rail_draw"
    bl_label = "Draw Bent Rail"
    bl_description = "Click where the rail starts and ends. Ctrl turns snapping on and off, type the length with D"
    bl_options = {"REGISTER", "UNDO"}

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)

    def build(self, context, start, finish):
        start.z = finish.z = tool.Root.get_default_container_elevation()
        floor = floor_under(context, start)
        if floor is not None:
            start.z = finish.z = floor
        values = context.window_manager.fork_bent_rail.to_settings()
        try:
            element = make(start, finish, values, tool.Root.get_default_container())
        except (logic.RailError, cabinet_builder.logic.CabinetError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        for obj in context.selected_objects:
            obj.select_set(False)
        obj = tool.Ifc.get_object(element)
        if context.view_layer.objects.get(obj.name):
            obj.select_set(True)
            context.view_layer.objects.active = obj
        return {"FINISHED"}


class EditBentRail(bpy.types.Operator, Settings, tool.Ifc.Operator):
    bl_idname = "bim.fork_bent_rail_edit"
    bl_label = "Edit Bent Rail"
    bl_description = "Change the form and sizes of the selected bent rail"
    bl_options = {"REGISTER", "UNDO"}

    length: bpy.props.FloatProperty(name="Length (mm)", default=1000, min=10, max=50000, precision=0)

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or data_of(tool.Ifc.get_entity(context.active_object)) is None:
            cls.poll_message_set("Select a bent rail first")
            return False
        return True

    def invoke(self, context, event):
        data = data_of(tool.Ifc.get_entity(context.active_object))
        for key in (*FIELDS, "length"):
            if key in data:
                setattr(self, key, data[key])
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        self.layout.prop(self, "length")
        draw_settings(self.layout, self)

    def _execute(self, context):
        element = tool.Ifc.get_entity(context.active_object)
        data = {**self.to_settings(), "length": round(self.length, 1)}
        maker = cabinet_builder.Maker({"rod": data["material"]})
        try:
            sizes = [data[k] for k in ("height", "bend", "start_low", "end_low", "diameter")]
            logic.path(data["form"], data["length"], *sizes)
        except logic.RailError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        write(maker, element, data)
        return {"FINISHED"}
