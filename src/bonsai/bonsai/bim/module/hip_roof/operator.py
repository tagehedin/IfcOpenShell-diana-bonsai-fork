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

# This file was generated with the assistance of an AI coding tool.
from __future__ import annotations

import math

import bpy
import ifcopenshell.api.aggregate
import ifcopenshell.api.material
import ifcopenshell.util.element
import ifcopenshell.util.representation
import ifcopenshell.util.unit
from mathutils import Matrix, Vector

import bonsai.bim.handler
import bonsai.core.geometry
import bonsai.core.root
import bonsai.tool as tool
from bonsai.bim.module.hip_roof import logic


def flat_slab(obj: bpy.types.Object | None):
    """(element, type, extrusion) of a flat layered slab, else None"""
    element = tool.Ifc.get_entity(obj) if obj else None
    if element is None or not element.is_a("IfcSlab") or tool.Model.get_usage_type(element) != "LAYER3":
        return None
    slab_type = ifcopenshell.util.element.get_type(element)
    body = ifcopenshell.util.representation.get_representation(element, "Model", "Body", "MODEL_VIEW")
    extrusion = tool.Model.get_extrusion(body) if body else None
    if slab_type is None or extrusion is None or not hasattr(extrusion.SweptArea, "OuterCurve"):
        return None
    if abs(math.sin(tool.Model.get_existing_x_angle(extrusion))) > 0.001:
        return None
    return element, slab_type, extrusion


def outline_of(obj: bpy.types.Object) -> tuple[list[tuple[float, float]], list]:
    """The slab's outline and holes in the model's plan, from its top face."""
    mesh, matrix = obj.data, obj.matrix_world
    top = max(v.co.z for v in mesh.vertices)
    import shapely

    faces = [
        shapely.Polygon([(matrix @ mesh.vertices[i].co).to_2d() for i in p.vertices])
        for p in mesh.polygons
        if all(top - mesh.vertices[i].co.z < 0.0005 for i in p.vertices)
    ]
    area = shapely.unary_union([f.buffer(0) for f in faces]) if faces else None
    if area is None or area.geom_type != "Polygon":
        raise logic.RoofError("The floor's outline can't be read")
    area = shapely.simplify(area, 0.0005)
    return list(area.exterior.coords)[:-1], [list(r.coords)[:-1] for r in area.interiors]


class SlopeIntoRoof(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_slope_into_roof"
    bl_label = "Slope Into Roof"
    bl_description = (
        "Turn the selected flat slab into a roof that rises from all its edges. Every side becomes a sloped slab "
        "with the type's layers, and can be edited like any slab"
    )
    bl_options = {"REGISTER", "UNDO"}

    rise: bpy.props.FloatProperty(
        name="Rise per 10",
        description="How much the roof rises on 10 sideways, as in 2:10",
        default=2.0,
        min=0.1,
        max=50,
    )
    eaves: bpy.props.FloatProperty(
        name="Eaves Level", description="Top of the roof at its edge, from zero", subtype="DISTANCE"
    )
    top: bpy.props.FloatProperty(
        name="Opening at the Top",
        description="Width of a square opening at the highest place, for a lantern or a chimney. 0 for none",
        subtype="DISTANCE",
        min=0.0,
        options={"SKIP_SAVE"},
    )

    @classmethod
    def poll(cls, context):
        if len(context.selected_objects) != 1 or flat_slab(context.selected_objects[0]) is None:
            cls.poll_message_set("Select one flat slab with a layered type, drawn along the eaves.")
            return False
        return True

    def invoke(self, context, event):
        obj = context.selected_objects[0]
        self.eaves = max((obj.matrix_world @ Vector(c)).z for c in obj.bound_box)
        return context.window_manager.invoke_props_dialog(self, width=340, confirm_text="Make Roof")

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, "rise")
        layout.label(text=f"{math.degrees(math.atan(self.rise / 10)):.1f} degrees, {self.rise * 10:g} %", icon="BLANK1")
        layout.prop(self, "eaves")
        layout.prop(self, "top")

    def _execute(self, context):
        obj = context.selected_objects[0]
        element, slab_type, _ = flat_slab(obj)
        if element.HasOpenings:
            self.report({"ERROR"}, "Remove the slab's openings first, they can't follow the slope")
            return {"CANCELLED"}
        slope = math.atan(self.rise / 10)
        try:
            outline, holes = outline_of(obj)
            sides = logic.sides(outline, slope, holes, self.top)
        except logic.RoofError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        made = [self.make_side(slab_type, side, part, slope) for side in sides for part in side["parts"]]
        container = ifcopenshell.util.element.get_container(element)
        roof = self.make_roof(element.Name if element.Name not in (None, "Slab") else "Roof", container, len(sides))
        ifcopenshell.api.aggregate.assign_object(
            tool.Ifc.get(), products=[tool.Ifc.get_entity(o) for o in made], relating_object=tool.Ifc.get_entity(roof)
        )
        for part in [roof, *made]:
            tool.Collector.assign(part)
        tool.Geometry.delete_ifc_object(obj)
        bpy.ops.object.select_all(action="DESELECT")
        for part in made:
            part.select_set(True)
        context.view_layer.objects.active = made[0]
        bonsai.bim.handler.refresh_ui_data()
        self.report({"INFO"}, f"Roof with {len(sides)} sides, {math.degrees(slope):.1f} degrees")
        return {"FINISHED"}

    def make_side(self, slab_type, side, part, slope) -> bpy.types.Object:
        from bonsai.bim.module.model.slab import DumbSlabGenerator, DumbSlabPlaner

        flat, sloped = logic.placement(side, self.eaves, slope)
        outer, inner = logic.local_outline(part, flat)
        props = tool.Model.get_model_props()
        before, props.x_angle = props.x_angle, slope
        try:
            generator = DumbSlabGenerator(slab_type)
            generator.derive_from_polyline = lambda: generator  # everything prepared, nothing drawn
            generator.generate("POLYLINE")
        finally:
            props.x_angle = before
        generator.x_angle = slope
        generator.location, generator.polyline = Vector(), outer
        obj = generator.create_slab()
        element = tool.Ifc.get_entity(obj)
        usage = ifcopenshell.util.element.get_material(element)
        ifcopenshell.api.material.edit_layer_usage(  # the top of the roof lies on the slope, the layers go down from it
            tool.Ifc.get(), usage=usage, attributes={"OffsetFromReferenceLine": 0.0, "DirectionSense": "NEGATIVE"}
        )
        DumbSlabPlaner().regenerate_from_occurence(element, usage)
        if inner:
            self.cut_holes(element, inner, slope)
        obj.matrix_world = sloped
        bpy.context.view_layer.update()
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
        if inner:
            tool.Model.reload_body_representation([obj])
        return obj

    def cut_holes(self, element, inner, slope) -> None:
        ifc_file = tool.Ifc.get()
        body = ifcopenshell.util.representation.get_representation(element, "Model", "Body", "MODEL_VIEW")
        extrusion = tool.Model.get_extrusion(body)
        from ifcopenshell.util.shape_builder import ShapeBuilder

        scale = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
        builder = ShapeBuilder(ifc_file)
        curves = [
            builder.polyline([(x / scale, y / math.cos(slope) / scale) for x, y in r[:-1]], closed=True) for r in inner
        ]
        old = extrusion.SweptArea
        extrusion.SweptArea = ifc_file.create_entity(
            "IfcArbitraryProfileDefWithVoids", old.ProfileType, old.ProfileName, old.OuterCurve, curves
        )
        ifc_file.remove(old)

    def make_roof(self, name: str, container, count: int) -> bpy.types.Object:
        obj = bpy.data.objects.new(name, None)
        obj.matrix_world = Matrix.Translation((0, 0, self.eaves))
        roof = bonsai.core.root.assign_class(
            tool.Ifc,
            tool.Collector,
            tool.Root,
            obj=obj,
            ifc_class="IfcRoof",
            predefined_type=None,
            should_add_representation=False,
        )
        attribute = "PredefinedType" if hasattr(roof, "PredefinedType") else "ShapeType"
        setattr(roof, attribute, {1: "SHED_ROOF", 4: "HIP_ROOF"}.get(count, "NOTDEFINED"))
        if container:
            tool.Ifc.run("spatial.assign_container", products=[roof], relating_structure=container)
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
        return obj
