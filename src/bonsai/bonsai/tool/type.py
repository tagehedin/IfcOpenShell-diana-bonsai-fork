# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2021 Dion Moult <dion@thinkmoult.com>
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

from __future__ import annotations

from typing import TYPE_CHECKING, Union

import bpy
import ifcopenshell
import ifcopenshell.util.element
import ifcopenshell.util.representation
import ifcopenshell.util.type

import bonsai.core.geometry
import bonsai.core.tool
import bonsai.tool as tool

if TYPE_CHECKING:
    from bonsai.bim.module.type.prop import BIMTypeProperties


class Type(bonsai.core.tool.Type):
    @classmethod
    def get_object_type_props(cls, obj: bpy.types.Object) -> BIMTypeProperties:
        return obj.BIMTypeProperties

    @classmethod
    def change_object_data(cls, obj: bpy.types.Object, data: bpy.types.ID, is_global: bool = False) -> None:
        # fork: making a drawing leaves the type showing its plan symbol. Its copies must not take that over: an object
        # keeps showing the kind of shape (3D body, plan) that it showed before.
        before = cls._shown_context(obj.data)
        tool.Geometry.change_object_data(obj, data, is_global)
        if is_global or before is None or cls._shown_context(data) in (None, before):
            return
        if (element := tool.Ifc.get_entity(obj)) is None:
            return
        representation = ifcopenshell.util.representation.get_representation(element, before)
        if representation:
            bonsai.core.geometry.switch_representation(tool.Ifc, tool.Geometry, obj=obj, representation=representation)

    @classmethod
    def _shown_context(cls, data: Union[bpy.types.ID, None]) -> Union[ifcopenshell.entity_instance, None]:
        """The IFC context of the shape a Blender mesh was made from, if it still exists."""
        if tool.Ifc.get() is None or not isinstance(data, tool.Geometry.TYPES_WITH_MESH_PROPERTIES):
            return None
        try:
            representation = tool.Ifc.get().by_id(tool.Geometry.get_mesh_props(data).ifc_definition_id)
        except RuntimeError:
            return None
        return getattr(representation, "ContextOfItems", None)

    @classmethod
    def disable_editing(cls, obj: bpy.types.Object) -> None:
        props = cls.get_object_type_props(obj)
        props.is_editing_type = False

    @classmethod
    def get_body_context(cls) -> ifcopenshell.entity_instance:
        return ifcopenshell.util.representation.get_context(tool.Ifc.get(), "Model", "Body", "MODEL_VIEW")

    @classmethod
    def get_body_representation(
        cls, element: ifcopenshell.entity_instance
    ) -> Union[ifcopenshell.entity_instance, None]:
        if element.is_a("IfcProduct") and element.Representation and element.Representation.Representations:
            for representation in element.Representation.Representations:
                if representation.ContextOfItems.ContextIdentifier == "Body":
                    return representation
        elif element.is_a("IfcTypeProduct") and element.RepresentationMaps:
            for representation_map in element.RepresentationMaps:
                if representation_map.MappedRepresentation.ContextOfItems.ContextIdentifier == "Body":
                    return representation_map.MappedRepresentation

    @classmethod
    def get_ifc_representation_class(cls, element: ifcopenshell.entity_instance) -> Union[str, None]:
        material = ifcopenshell.util.element.get_material(element)
        if material:
            if material.is_a("IfcMaterialProfileSetUsage"):
                return "IfcExtrudedAreaSolid/IfcMaterialProfileSetUsage"
            elif material.is_a("IfcMaterialLayerSetUsage"):
                return "IfcExtrudedAreaSolid/IfcArbitraryProfileDefWithVoids"

    @classmethod
    def get_model_types(cls) -> list[ifcopenshell.entity_instance]:
        return tool.Ifc.get().by_type("IfcTypeProduct")

    @classmethod
    def get_object_data(cls, obj: bpy.types.Object) -> Union[bpy.types.ID, None]:
        return obj.data if obj else None

    @classmethod
    def get_profile_set_usage(cls, element: ifcopenshell.entity_instance) -> Union[ifcopenshell.entity_instance, None]:
        material = ifcopenshell.util.element.get_material(element)
        if material:
            if material.is_a("IfcMaterialProfileSetUsage"):
                return material

    @classmethod
    def get_representation_context(cls, representation: ifcopenshell.entity_instance) -> ifcopenshell.entity_instance:
        return representation.ContextOfItems

    @classmethod
    def get_type_occurrences(cls, element_type: ifcopenshell.entity_instance) -> list[ifcopenshell.entity_instance]:
        return ifcopenshell.util.element.get_types(element_type)

    @classmethod
    def is_relating_type_compatible(
        cls,
        occurrence: ifcopenshell.entity_instance,
        relating_type: ifcopenshell.entity_instance,
    ) -> bool:
        return ifcopenshell.util.type.is_applicable(relating_type, occurrence)

    @classmethod
    def has_material_usage(cls, element: ifcopenshell.entity_instance) -> bool:
        material = ifcopenshell.util.element.get_material(element)
        if material:
            return "Usage" in material.is_a()
        return False

    @classmethod
    def run_geometry_add_representation(
        cls,
        obj: bpy.types.Object,
        context: ifcopenshell.entity_instance,
        ifc_representation_class: Union[str, None] = None,
        profile_set_usage: Union[ifcopenshell.entity_instance, None] = None,
    ) -> ifcopenshell.entity_instance:
        return bonsai.core.geometry.add_representation(
            tool.Ifc,
            tool.Geometry,
            tool.Style,
            tool.Surveyor,
            obj=obj,
            context=context,
            ifc_representation_class=ifc_representation_class,
            profile_set_usage=profile_set_usage,
        )

    @classmethod
    def run_geometry_switch_representation(
        cls,
        obj: bpy.types.Object,
        representation: ifcopenshell.entity_instance,
    ) -> None:
        return bonsai.core.geometry.switch_representation(
            tool.Ifc,
            tool.Geometry,
            obj=obj,
            representation=representation,
        )

    @classmethod
    def record_material_usage_attributes(cls, element: ifcopenshell.entity_instance) -> dict | None:
        if (material := ifcopenshell.util.element.get_material(element)) and "Usage" in material.is_a():
            return material.get_info()

    @classmethod
    def restore_material_usage_attributes(cls, element: ifcopenshell.entity_instance, usage_attributes: dict) -> None:
        if (material := ifcopenshell.util.element.get_material(element)) and material.is_a() == usage_attributes[
            "type"
        ]:
            if usage_attributes["type"] == "IfcMaterialLayerSetUsage":
                for attr in ("LayerSetDirection", "DirectionSense", "OffsetFromReferenceLine", "ReferenceExtent"):
                    setattr(material, attr, usage_attributes.get(attr))
            elif usage_attributes["type"] == "IfcMaterialProfileSetUsage":
                for attr in ("CardinalPoint", "ReferenceExtent"):
                    setattr(material, attr, usage_attributes.get(attr))
