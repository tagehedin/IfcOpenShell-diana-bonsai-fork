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
"""Every IfcMaterial has its own IfcSurfaceStyle (diana-bonsai-fork, Martin 2026-12-11).

Why: IfcOpenShell paints a layered wall with the styles of its layer materials. When only some layers have a
style, the styled one is used for the whole wall - a transparent air gap made walls see-through. So:
- a material added in Bonsai gets a style of its own at once (same name, neutral grey, Diffuse = Surface);
- the Object Material panel warns when the element's material set has materials without a style and offers
  to create them.
"""

from __future__ import annotations

import bpy
import ifcopenshell
import ifcopenshell.api.style
import ifcopenshell.util.element
import ifcopenshell.util.representation

import bonsai.tool as tool

DEFAULT_RGB = (0.8, 0.8, 0.8)


def has_style(material: ifcopenshell.entity_instance) -> bool:
    return any(
        item.Styles
        for definition in (material.HasRepresentation or [])
        for rep in definition.Representations
        for item in rep.Items
        if item.is_a("IfcStyledItem")
    )


def link_style(style: ifcopenshell.entity_instance) -> None:
    """The style's Blender material, which Bonsai otherwise only makes when a file is opened. Without it the style
    can't be edited in the list and elements that use it stay grey."""
    if tool.Ifc.get_object(style) is not None:
        return
    blender_material = bpy.data.materials.new(style.Name or "Unnamed")
    blender_material.use_fake_user = True
    tool.Ifc.link(style, blender_material)
    for surface_style in style.Styles or ():
        if surface_style.is_a("IfcSurfaceStyleRendering"):
            tool.Loader.create_surface_style_rendering(blender_material, surface_style)
        elif surface_style.is_a("IfcSurfaceStyleShading"):
            tool.Loader.create_surface_style_shading(blender_material, surface_style)


def ensure_style(ifc_file: ifcopenshell.file, material: ifcopenshell.entity_instance) -> bool:
    """Give a material without a surface style one of its own. True if one was made."""
    if has_style(material):
        return False
    context = ifcopenshell.util.representation.get_context(ifc_file, "Model", "Body", "MODEL_VIEW")
    if context is None:
        return False
    # a style of that name nobody uses yet was made for this material, so no second one of the same name
    style = next(
        (s for s in ifc_file.by_type("IfcSurfaceStyle") if s.Name == material.Name and not ifc_file.get_inverse(s)),
        None,
    )
    if style is None:
        style = ifcopenshell.api.style.add_style(ifc_file, name=material.Name)
        colour = {"Name": None, "Red": DEFAULT_RGB[0], "Green": DEFAULT_RGB[1], "Blue": DEFAULT_RGB[2]}
        ifcopenshell.api.style.add_surface_style(
            ifc_file,
            style=style,
            ifc_class="IfcSurfaceStyleRendering",
            attributes={"SurfaceColour": colour, "DiffuseColour": dict(colour), "ReflectanceMethod": "NOTDEFINED"},
        )
    link_style(style)
    ifcopenshell.api.style.assign_material_style(ifc_file, material=material, style=style, context=context)
    return True


def set_materials(element: ifcopenshell.entity_instance) -> list[ifcopenshell.entity_instance]:
    """The IfcMaterials of an element's layer, profile or constituent set (empty for a single material)."""
    material = ifcopenshell.util.element.get_material(element, should_skip_usage=True)
    if material is None or material.is_a("IfcMaterial"):
        return []
    return [m for m in ifcopenshell.util.element.get_materials(element) if m.is_a("IfcMaterial")]


def missing_styles(element: ifcopenshell.entity_instance) -> list[ifcopenshell.entity_instance]:
    materials = set_materials(element)
    if not any(has_style(m) for m in materials):
        return []  # nothing styled: the element keeps its own colour, no mixed result
    return [m for m in materials if not has_style(m)]


class CreateMissingMaterialStyles(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.create_missing_material_styles"
    bl_label = "Create Missing Material Styles"
    bl_description = (
        "Give every material of this element's material set that has no surface style a style of its own "
        "(same name, neutral grey). Without it the element shows in the style of the one styled layer"
    )
    bl_options = {"REGISTER", "UNDO"}

    def _execute(self, context):
        element = tool.Ifc.get_entity(context.active_object) if context.active_object else None
        if element is None:
            return
        ifc_file = tool.Ifc.get()
        made = [m.Name for m in missing_styles(element) if ensure_style(ifc_file, m)]
        # show the new styles on the selected objects now (re-read their geometry, nothing is written);
        # other objects with these materials show them when the file is opened again
        for obj in set(context.selected_objects) | {context.active_object}:
            if tool.Ifc.get_entity(obj) and (rep := tool.Geometry.get_active_representation(obj)):
                tool.Geometry.reimport_element_representations(obj, rep)
        self.report({"INFO"}, f"Created {len(made)} material styles: {', '.join(made)}" if made else "Nothing missing")


def draw_missing_styles_warning(self, context):
    obj = context.active_object
    element = tool.Ifc.get_entity(obj) if obj else None
    if element is None:
        return
    missing = missing_styles(element)
    if not missing:
        return
    box = self.layout.box()
    box.label(text=f"{len(missing)} materials have no surface style", icon="ERROR")
    box.label(text="The element shows in the style of another layer")
    box.operator("bim.create_missing_material_styles", icon="ADD")


def register():
    from bonsai.bim.module.material.ui import BIM_PT_object_material

    bpy.utils.register_class(CreateMissingMaterialStyles)
    BIM_PT_object_material.append(draw_missing_styles_warning)


def unregister():
    from bonsai.bim.module.material.ui import BIM_PT_object_material

    BIM_PT_object_material.remove(draw_missing_styles_warning)
    bpy.utils.unregister_class(CreateMissingMaterialStyles)
