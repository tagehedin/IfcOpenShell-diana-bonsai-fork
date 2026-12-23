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
"""Type-first modelling operators (diana-bonsai-fork, proposal 20).

Make Type, New Type from This Copy, Edit Type Shape, Check/Repair Type Links and Match Properties.
The IFC work is in logic.py; these operators add the Blender side (objects, meshes, selection, reports).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import bpy
import ifcopenshell
import ifcopenshell.util.element
import ifcopenshell.util.representation
import ifcopenshell.util.type

import bonsai.core.geometry
import bonsai.core.type as core_type
import bonsai.tool as tool
from bonsai.bim.module.type_tools import logic

if TYPE_CHECKING:
    from bonsai.bim.module.type_tools.prop import BIMTypeToolsProperties


def get_props() -> BIMTypeToolsProperties:
    return bpy.context.scene.BIMTypeToolsProperties


def _status_module():
    """Renovation status (batch 2) if this build has it."""
    try:
        from bonsai.bim.module.status import status as st

        return st
    except Exception:
        return None


# Classes offered when a plain Blender object (not yet IFC) becomes a type. Kept short on purpose: things that
# are naturally typed by their shape. Walls, slabs and the like are made with their own tools.
_PLAIN_CLASSES = (
    ("IfcFurniture", "Furniture", "Loose or fixed furniture: beds, tables, chairs, cabinets"),
    ("IfcFurnishingElement", "Furnishing", "Furnishing (IFC2X3 files, where Furniture does not exist)"),
    ("IfcSanitaryTerminal", "Sanitary fixture", "WC, washbasin, shower, bathtub, sink"),
    ("IfcLightFixture", "Light fixture", "Luminaires"),
    ("IfcBuildingElementProxy", "Other building element", "Anything that has no better class"),
)
_class_items_cache: list = []


def _plain_class_items(self, context):
    global _class_items_cache
    ifc_file = tool.Ifc.get()
    schema = ifcopenshell.schema_by_name(ifc_file.schema) if ifc_file else None
    items = []
    for name, label, description in _PLAIN_CLASSES:
        if schema is None:
            continue
        try:
            schema.declaration_by_name(name)
        except Exception:
            continue
        if name == "IfcFurnishingElement" and any(i[0] == "IfcFurniture" for i in items):
            continue  # IFC4: Furniture is the right class
        items.append((name, label, description))
    _class_items_cache = items or [("IfcBuildingElementProxy", "Other building element", "")]
    return _class_items_cache


def _body_representation(element: ifcopenshell.entity_instance):
    rep = ifcopenshell.util.representation.get_representation(element, "Model", "Body", "MODEL_VIEW")
    if rep is None and element.Representation and element.Representation.Representations:
        rep = element.Representation.Representations[0]
    return rep


def _ensure_type_mesh_objects(elements) -> None:
    """A type that had no shape is an empty in Blender. Once it has one, give it a mesh object (its copy's mesh
    for now) so Bonsai's mesh rebuild can swap meshes on it; upstream's rebuild cannot start from an empty."""
    for element in elements:
        element_type = ifcopenshell.util.element.get_type(element)
        if element_type is None or not element_type.RepresentationMaps:
            continue
        type_obj = tool.Ifc.get_object(element_type)
        obj = tool.Ifc.get_object(element)
        if type_obj is not None and type_obj.data is None and obj is not None and isinstance(obj.data, bpy.types.Mesh):
            tool.Geometry.recreate_object_with_data(type_obj, obj.data, is_global=False)


def refresh_shapes(elements) -> None:
    """Rebuild the Blender meshes of these elements (and of everything sharing their shapes, types included),
    once per distinct shape."""
    elements = list(elements)
    _ensure_type_mesh_objects(elements)
    done: set[int] = set()
    for element in elements:
        obj = tool.Ifc.get_object(element)
        if not obj:
            continue
        rep = _body_representation(element)
        if rep is None:
            continue
        resolved = ifcopenshell.util.representation.resolve_representation(rep)
        if resolved.id() in done:
            continue
        done.add(resolved.id())
        bonsai.core.geometry.switch_representation(tool.Ifc, tool.Geometry, obj=obj, representation=rep)


def _mesh_rep_alive(obj) -> bool:
    data = obj.data
    if not isinstance(data, bpy.types.Mesh):
        return False
    rep_id = tool.Geometry.get_mesh_props(data).ifc_definition_id
    if not rep_id:
        return False
    try:
        tool.Ifc.get().by_id(rep_id)
    except RuntimeError:
        return False
    return True


def _rebuild_type_meshes(element_types) -> None:
    """Give these types' Blender objects a mesh of their own Body shape, without re-meshing their copies.

    This is the type branch of upstream's tool.Geometry.reimport_element_representations on its own: upstream's
    function always re-meshes every copy that shares the shape, which takes minutes on consultant files whose
    copies each place the shape with their own transformation (Revit). A failure leaves the type object as it was
    (the IFC is already correct; Bonsai rebuilds it on the next load)."""
    import logging

    import ifcopenshell.geom

    import bonsai.bim.import_ifc

    if not element_types:
        return
    logger = logging.getLogger("ImportIFC")
    import_settings = bonsai.bim.import_ifc.IfcImportSettings.factory(bpy.context, None, logger)
    settings = ifcopenshell.geom.settings()
    settings.set("weld-vertices", True)
    settings.set("apply-default-materials", False)
    settings.set("layerset-first", True)
    settings.set("keep-bounding-boxes", True)
    settings.set("dimensionality", ifcopenshell.ifcopenshell_wrapper.CURVES_SURFACES_AND_SOLIDS)
    settings.set("mesher-linear-deflection", import_settings.deflection_tolerance)
    settings.set("mesher-angular-deflection", import_settings.angular_tolerance)
    importer = bonsai.bim.import_ifc.IfcImporter(import_settings)
    importer.file = tool.Ifc.get()
    importer.material_creator.load_existing_materials()
    for element_type in element_types:
        obj = tool.Ifc.get_object(element_type)
        rep = ifcopenshell.util.representation.get_representation(element_type, "Model", "Body", "MODEL_VIEW")
        if obj is None or rep is None:
            continue
        try:
            geometry = ifcopenshell.geom.create_shape(settings, rep, geometry_library=import_settings.geometry_library)
            mesh = importer.create_mesh(element_type, geometry)
            tool.Loader.link_mesh(geometry, mesh)
            old = obj.data
            if isinstance(old, bpy.types.Mesh):
                obj.data = mesh
            else:
                obj = tool.Geometry.recreate_object_with_data(obj, mesh, is_global=False)
            importer.material_creator.create(element_type, obj, mesh, False)
            tool.Geometry.record_object_materials(obj)
            if isinstance(old, bpy.types.Mesh) and old.users == 0:
                bpy.data.meshes.remove(old)
        except Exception as e:  # never leave the repair half done over a preview mesh
            logger.warning(f"Type Links: could not rebuild the mesh of {element_type}: {e}")


def _type_mesh_ok(element_type) -> bool:
    obj = tool.Ifc.get_object(element_type)
    rep = ifcopenshell.util.representation.get_representation(element_type, "Model", "Body", "MODEL_VIEW")
    return bool(
        obj is not None
        and rep is not None
        and isinstance(obj.data, bpy.types.Mesh)
        and tool.Geometry.get_mesh_props(obj.data).ifc_definition_id == rep.id()
    )


def _is_plain_copy(element) -> bool:
    for rep in element.Representation.Representations if element.Representation else ():
        for item in logic.mapped_items(rep):
            if not logic.is_plain_mapping(item):
                return False
    return True


def refresh_after_repair(ifc_file, result: dict) -> int:
    """Update Blender after apply_fixes, cheaply. Type objects get a mesh of their type's shape (one shape each).
    A repaired copy that shows the type's shape as it is takes the type's mesh (Bonsai shares one mesh between a
    type and such copies); copies with their own placement of the shape (Revit) or their own material colour are
    re-meshed together in one batch. Copies whose IFC did not change and whose mesh is still valid are left alone.
    Returns the number of re-meshed copies."""
    changed = set(result["elements"])
    types = [ifc_file.by_id(i) for i in result["types"]]
    to_rebuild = []
    for element_type in types:
        if not element_type.RepresentationMaps or _type_mesh_ok(element_type):
            continue
        # Prefer sharing an unchanged plain copy's mesh that already shows the type's shape (Bonsai's convention).
        rep = ifcopenshell.util.representation.get_representation(element_type, "Model", "Body", "MODEL_VIEW")
        donor = None
        for occurrence in ifcopenshell.util.element.get_types(element_type):
            obj = tool.Ifc.get_object(occurrence) if occurrence.is_a("IfcProduct") else None
            if (
                obj is not None
                and rep is not None
                and isinstance(obj.data, bpy.types.Mesh)
                and tool.Geometry.get_mesh_props(obj.data).ifc_definition_id == rep.id()
                and _is_plain_copy(occurrence)
                and not tool.Geometry.has_material_style_override(occurrence)
            ):
                donor = obj.data
                break
        type_obj = tool.Ifc.get_object(element_type)
        if donor is not None and type_obj is not None:
            old = type_obj.data
            if isinstance(old, bpy.types.Mesh):
                type_obj.data = donor
                if old.users == 0:
                    bpy.data.meshes.remove(old)
            else:
                tool.Geometry.recreate_object_with_data(type_obj, donor, is_global=False)
        else:
            to_rebuild.append(element_type)
    _rebuild_type_meshes(to_rebuild)
    batch: dict[int, ifcopenshell.entity_instance] = {}
    old_meshes = set()
    for element_type in types:
        type_obj = tool.Ifc.get_object(element_type)
        type_ok = _type_mesh_ok(element_type)
        for occurrence in ifcopenshell.util.element.get_types(element_type):
            if not occurrence.is_a("IfcProduct"):
                continue
            obj = tool.Ifc.get_object(occurrence)
            if obj is None:
                continue
            if occurrence.id() not in changed and _mesh_rep_alive(obj):
                continue
            body = _body_representation(occurrence)
            if body is None:
                continue
            if type_ok and _is_plain_copy(occurrence) and not tool.Geometry.has_material_style_override(occurrence):
                if obj.data != type_obj.data:
                    old_meshes.add(obj.data)
                    obj.data = type_obj.data
            else:
                batch[occurrence.id()] = ifcopenshell.util.representation.resolve_representation(body)
    for mesh in old_meshes:
        if isinstance(mesh, bpy.types.Mesh) and mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    if batch:
        tool.Geometry.reimport_elements_batch(batch)
    return len(batch)


def _reselect(context, obj: bpy.types.Object) -> None:
    if obj and obj.name in context.view_layer.objects:
        tool.Blender.select_and_activate_single_object(context, obj)


# ----------------------------------------------------------------------------------------------------------
# Make Type
# ----------------------------------------------------------------------------------------------------------


class MakeType(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.make_type"
    bl_label = "Make Type"
    bl_description = (
        "Turn the active object into a new type and keep it where it is as the type's first copy.\n"
        "Its shape and material move to the type, so editing the shape of any copy changes every copy"
    )
    bl_options = {"REGISTER", "UNDO"}
    name: bpy.props.StringProperty(name="Type Name", description="For example the type mark and a short description")
    ifc_class: bpy.props.EnumProperty(name="Class", items=_plain_class_items)

    if TYPE_CHECKING:
        name: str
        ifc_class: str

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Load an IFC project first.")
            return False
        obj = context.active_object
        if not obj or context.mode != "OBJECT":
            cls.poll_message_set("Select one object, in Object Mode.")
            return False
        element = tool.Ifc.get_entity(obj)
        if element is None:
            if obj.type != "MESH":
                cls.poll_message_set("Only a mesh object can become a type.")
                return False
            return True
        refusal = logic.make_type_refusal(element) if element.is_a("IfcProduct") else "A type cannot become a type."
        if refusal:
            cls.poll_message_set(refusal)
            return False
        return True

    def invoke(self, context, event):
        obj = context.active_object
        element = tool.Ifc.get_entity(obj)
        self.name = logic.clean_name(element.Name if element else obj.name, element.is_a() if element else "")
        return context.window_manager.invoke_props_dialog(self, width=460)

    def _type_class(self, context) -> str | None:
        element = tool.Ifc.get_entity(context.active_object)
        if element:
            return logic.type_class_for(element)
        classes = ifcopenshell.util.type.get_applicable_types(self.ifc_class, schema=tool.Ifc.get().schema)
        return classes[0] if classes else None

    def draw(self, context):
        layout = self.layout
        obj = context.active_object
        element = tool.Ifc.get_entity(obj)
        layout.prop(self, "name")
        if element is None:
            layout.prop(self, "ifc_class")
        type_class = self._type_class(context)
        problem = logic.name_problem(tool.Ifc.get(), self.name, type_class) if type_class else None
        if problem:
            row = layout.row()
            row.alert = True
            row.label(text=problem, icon="ERROR")
        col = layout.column(align=True)
        material = ifcopenshell.util.element.get_material(element, should_inherit=False) if element else None
        if material and material.is_a() in logic.PARAMETRIC_USAGES:
            col.label(text="The new type takes this object's material layers or profile.", icon="INFO")
            col.label(text="Every copy keeps its own length and height.")
        else:
            col.label(text=f"'{obj.name}' stays where it is, as the type's first copy.", icon="INFO")
            col.label(text="Its shape becomes the type's: editing any copy changes all copies.")
        if type_class:
            col.label(text=f"IFC: {type_class}")

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        obj = context.active_object
        type_class = self._type_class(context)
        if not type_class:
            self.report({"ERROR"}, "IFC has no type class for this object.")
            return {"CANCELLED"}
        problem = logic.name_problem(ifc_file, self.name, type_class)
        if problem:
            self.report({"ERROR"}, problem)
            return {"CANCELLED"}

        element = tool.Ifc.get_entity(obj)
        if element is None:
            body = ifcopenshell.util.representation.get_context(ifc_file, "Model", "Body", "MODEL_VIEW")
            if body is None:
                self.report({"ERROR"}, "The project has no 3D Body context to store the shape in.")
                return {"CANCELLED"}
            bpy.ops.bim.assign_class(obj=obj.name, ifc_class=self.ifc_class, context_id=body.id())
            element = tool.Ifc.get_entity(obj)
            if element is None:
                self.report({"ERROR"}, f"Could not make '{obj.name}' an IFC object.")
                return {"CANCELLED"}
        else:
            refusal = logic.make_type_refusal(element)
            if refusal:
                self.report({"ERROR"}, refusal)
                return {"CANCELLED"}

        material = ifcopenshell.util.element.get_material(element, should_inherit=False)
        parametric = bool(material and material.is_a() in logic.PARAMETRIC_USAGES)
        element_type = logic.make_type(ifc_file, element, self.name)

        # Bonsai's convention: a type object shares its mesh with its copies. The moved shape is the same IFC
        # entity the mesh is already linked to, so the mesh is reused as it is.
        data = obj.data if (not parametric and isinstance(obj.data, bpy.types.Mesh)) else None
        type_obj = bpy.data.objects.new(element_type.Name, data)
        tool.Ifc.link(element_type, type_obj)
        tool.Root.set_object_name(type_obj, element_type)
        tool.Collector.assign(type_obj)

        core_type.assign_type(tool.Ifc, tool.Model, tool.Type, element=element, type=element_type)
        if not parametric:
            # Rebuild only when the type got a copy of the shape (taken from another type's or a shared shape),
            # so the mesh is not linked to the type's shape yet.
            body = _body_representation(element)
            resolved = ifcopenshell.util.representation.resolve_representation(body) if body else None
            mesh_rep = tool.Geometry.get_active_representation(tool.Ifc.get_object(element))
            if resolved is not None and resolved != mesh_rep:
                refresh_shapes([element])
        obj = tool.Ifc.get_object(element)
        if tool.Blender.get_addon_preferences().occurrence_name_style == "TYPE":
            obj.name = tool.Model.generate_occurrence_name(element_type, element.is_a())
        if material and not parametric:
            tool.Material.ensure_material_assigned([element], material.is_a(), material)
        _reselect(context, obj)
        self.report(
            {"INFO"},
            f"Made type '{element_type.Name}'. '{obj.name}' is its first copy; editing the shape of any copy now "
            "changes them all.",
        )
        return {"FINISHED"}


# ----------------------------------------------------------------------------------------------------------
# New Type from This Copy ("edit this copy only")
# ----------------------------------------------------------------------------------------------------------


class TypeFromCopy(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.type_from_copy"
    bl_label = "New Type from This Copy"
    bl_description = (
        "Give the active copy a new type of its own, a duplicate of its current type.\n"
        "Use it before editing a copy that should differ from the others: the other copies stay as they are"
    )
    bl_options = {"REGISTER", "UNDO"}
    name: bpy.props.StringProperty(name="New Type Name")

    if TYPE_CHECKING:
        name: str

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Load an IFC project first.")
            return False
        obj = context.active_object
        element = tool.Ifc.get_entity(obj) if obj else None
        if not element or not element.is_a("IfcProduct"):
            cls.poll_message_set("Select a copy of a type.")
            return False
        element_type = ifcopenshell.util.element.get_type(element)
        if not element_type:
            cls.poll_message_set("This object has no type. Use Make Type.")
            return False
        if not tool.Ifc.get_object(element_type):
            cls.poll_message_set("The type has no Blender object to duplicate.")
            return False
        return True

    def invoke(self, context, event):
        element_type = ifcopenshell.util.element.get_type(tool.Ifc.get_entity(context.active_object))
        self.name = logic.next_type_name(tool.Ifc.get(), element_type.Name or element_type.is_a()[3:])
        return context.window_manager.invoke_props_dialog(self, width=460)

    def draw(self, context):
        layout = self.layout
        element = tool.Ifc.get_entity(context.active_object)
        element_type = ifcopenshell.util.element.get_type(element)
        layout.prop(self, "name")
        problem = logic.name_problem(tool.Ifc.get(), self.name, element_type.is_a())
        if problem:
            row = layout.row()
            row.alert = True
            row.label(text=problem, icon="ERROR")
        others = len(ifcopenshell.util.element.get_types(element_type)) - 1
        col = layout.column(align=True)
        col.label(text=f"Only '{context.active_object.name}' moves to the new type.", icon="INFO")
        col.label(text=f"The other {others} copies of '{element_type.Name}' stay as they are.")

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        obj = context.active_object
        element = tool.Ifc.get_entity(obj)
        old_type = ifcopenshell.util.element.get_type(element)
        problem = logic.name_problem(ifc_file, self.name, old_type.is_a())
        if problem:
            self.report({"ERROR"}, problem)
            return {"CANCELLED"}
        old_material = ifcopenshell.util.element.get_material(old_type, should_inherit=False)
        tool.Blender.select_and_activate_single_object(context, obj)
        bpy.ops.bim.duplicate_type(element=old_type.id(), name=self.name, assign_selected_objects=True)
        new_type = ifcopenshell.util.element.get_type(element)
        if new_type is None or new_type == old_type:
            self.report({"ERROR"}, "The type could not be duplicated.")
            return {"CANCELLED"}
        # A layered or profiled copy must point at the new type's own (copied) set, not the old type's, or editing
        # the new type's layers would not reach it (see memory issue_assign_type_material_mismatch).
        new_material = ifcopenshell.util.element.get_material(new_type, should_inherit=False)
        usage = ifcopenshell.util.element.get_material(element, should_inherit=False)
        if old_material and new_material and usage and usage.is_a() in logic.PARAMETRIC_USAGES:
            attr = "ForLayerSet" if usage.is_a("IfcMaterialLayerSetUsage") else "ForProfileSet"
            if getattr(usage, attr) == old_material and new_material != old_material:
                setattr(usage, attr, new_material)
        obj = tool.Ifc.get_object(element)
        _reselect(context, obj)
        self.report(
            {"INFO"}, f"'{obj.name}' now has its own type '{new_type.Name}'. Edit it freely: the other copies stay."
        )
        return {"FINISHED"}


# ----------------------------------------------------------------------------------------------------------
# Edit Type Shape (from any copy)
# ----------------------------------------------------------------------------------------------------------


_link_cache: dict = {"key": None, "time": 0.0, "value": None}


def shape_link_of(obj: bpy.types.Object):
    """How the shape this object shows is shared (see logic.shape_link). Cached for half a second, because panels
    and the header ask on every redraw and a type can have thousands of copies."""
    import time

    element = tool.Ifc.get_entity(obj)
    if element is None or not element.is_a("IfcProduct"):
        return None
    rep = tool.Geometry.get_active_representation(obj)
    if rep is None or not rep.is_a("IfcShapeRepresentation"):
        return None
    # A copy with its own material colour has its own mesh, linked to its mapped representation: look through it.
    rep = ifcopenshell.util.representation.resolve_representation(rep)
    key = (element.id(), rep.id())
    now = time.monotonic()
    if _link_cache["key"] == key and now - _link_cache["time"] < 0.5:
        return _link_cache["value"]
    value = logic.shape_link(element, rep)
    _link_cache.update(key=key, time=now, value=value)
    return value


class EditTypeShape(bpy.types.Operator):
    bl_idname = "bim.edit_type_shape"
    bl_label = "Edit Type Shape"
    bl_description = (
        "Edit the shape of this copy's type, like Revit's Edit Type: every copy of the type changes when you "
        "finish (Tab).\nTo change only this copy, use New Type from This Copy first"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        if not tool.Ifc.get() or not obj or context.mode != "OBJECT":
            cls.poll_message_set("Select a copy of a type, in Object Mode.")
            return False
        link = shape_link_of(obj)
        if link is None or link.element_type is None:
            cls.poll_message_set("This object has no type.")
            return False
        if not link.shared:
            cls.poll_message_set("This copy has a shape of its own: editing it changes only this copy.")
            return False
        if not link.linked_to_type:
            cls.poll_message_set(
                "This copy's shape is not linked to its type. Run Check Type Links (Project tab) first."
            )
            return False
        return True

    def execute(self, context):
        obj = context.active_object
        link = shape_link_of(obj)
        tool.Blender.select_and_activate_single_object(context, obj)
        try:
            element = tool.Ifc.get_entity(obj)
            if tool.Parametric.is_door(element) or tool.Parametric.is_window(element):
                bpy.ops.bim.import_representation_items()  # Tab opens the sizes, this the shape
            else:
                bpy.ops.bim.override_mode_set_edit("INVOKE_DEFAULT")
        except RuntimeError as e:
            self.report({"ERROR"}, f"Could not start editing: {e}")
            return {"CANCELLED"}
        others = link.copies - 1
        self.report(
            {"INFO"},
            f"Editing type '{link.element_type.Name}': "
            + (f"all {link.copies} copies change when you finish (Tab)." if others else "it has no other copies."),
        )
        return {"FINISHED"}


# ----------------------------------------------------------------------------------------------------------
# Check / repair type links
# ----------------------------------------------------------------------------------------------------------


def _store_findings(findings: list[logic.Finding]) -> None:
    props = get_props()
    props.findings.clear()
    for f in sorted(findings, key=lambda x: (not x.fixable, x.kind, x.type_name)):
        item = props.findings.add()
        item.name = f.type_name
        item.kind = f.kind
        item.note = f.note
        item.fixable = f.fixable
        item.count = len(f.element_ids)
        item.element_ids = " ".join(str(i) for i in f.element_ids)
        item.type_id = f.type_id
    props.has_checked = True
    fixable = sum(1 for f in findings if f.fixable)
    manual = len(findings) - fixable
    if not findings:
        props.check_summary = "All type shapes are linked correctly."
    else:
        props.check_summary = f"{fixable} can be repaired, {manual} need your decision."


class CheckTypeLinks(bpy.types.Operator):
    bl_idname = "bim.check_type_links"
    bl_label = "Check Type Links"
    bl_description = (
        "Look through this model's types for copies whose shape is not linked to their type, so editing the type "
        "would not reach them. Nothing is changed"
    )
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Load an IFC project first.")
            return False
        return True

    def execute(self, context):
        props = get_props()
        findings = logic.check_types(tool.Ifc.get(), include_unshared=props.include_unshared)
        _store_findings(findings)
        self.report({"INFO"}, props.check_summary)
        return {"FINISHED"}


class RepairTypeLinks(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.repair_type_links"
    bl_label = "Repair Type Links"
    bl_description = (
        "Link the copies found by Check Type Links to their type's shape. Only shapes that are identical are "
        "relinked, so nothing visible changes. Copies with a different shape are left for you to decide"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Load an IFC project first.")
            return False
        if not any(f.fixable for f in get_props().findings):
            cls.poll_message_set("Run Check Type Links first; there is nothing to repair.")
            return False
        return True

    def invoke(self, context, event):
        props = get_props()
        n = sum(1 for f in props.findings if f.fixable)
        return context.window_manager.invoke_confirm(
            self,
            event,
            title="Repair Type Links",
            message=(
                f"Repair {n} type(s) in this IFC file? Nothing visible changes, and Undo takes it back. "
                "Repair your own model; leave consultants' files to them."
            ),
            confirm_text="Repair",
        )

    def _execute(self, context):
        props = get_props()
        ifc_file = tool.Ifc.get()
        # Check again: the model may have changed since the list was made.
        findings = logic.check_types(ifc_file, include_unshared=props.include_unshared)
        fixable = [f for f in findings if f.fixable]
        if not fixable:
            _store_findings(findings)
            self.report({"INFO"}, "Nothing to repair.")
            return {"FINISHED"}
        result = logic.apply_fixes(ifc_file, fixable)
        refresh_after_repair(ifc_file, result)
        _store_findings(logic.check_types(ifc_file, include_unshared=props.include_unshared))
        self.report(
            {"INFO"},
            f"Repaired {len(result['types'])} type(s); {len(result['elements'])} copies relinked, "
            f"{result['removed_shapes']} duplicate shape(s) removed. {props.check_summary}",
        )
        return {"FINISHED"}


class SelectTypeLinkFinding(bpy.types.Operator):
    bl_idname = "bim.select_type_link_finding"
    bl_label = "Select Copies"
    bl_description = "Select the copies this line is about"
    bl_options = {"REGISTER", "UNDO"}
    index: bpy.props.IntProperty()

    if TYPE_CHECKING:
        index: int

    def execute(self, context):
        props = get_props()
        if self.index >= len(props.findings):
            return {"CANCELLED"}
        ifc_file = tool.Ifc.get()
        objs = []
        for token in props.findings[self.index].element_ids.split():
            try:
                obj = tool.Ifc.get_object(ifc_file.by_id(int(token)))
            except RuntimeError:
                continue
            if obj and obj.name in context.view_layer.objects:
                objs.append(obj)
        if not objs:
            self.report({"WARNING"}, "None of these copies is visible in this scene.")
            return {"CANCELLED"}
        for o in context.selected_objects:
            o.select_set(False)
        for o in objs:
            o.select_set(True)
        context.view_layer.objects.active = objs[0]
        self.report({"INFO"}, f"Selected {len(objs)} object(s).")
        return {"FINISHED"}


# ----------------------------------------------------------------------------------------------------------
# Match Properties
# ----------------------------------------------------------------------------------------------------------


def _match_targets(context, source_obj) -> list[bpy.types.Object]:
    return [o for o in context.selected_objects if o != source_obj and tool.Ifc.get_entity(o)]


class MatchProperties(bpy.types.Operator):
    bl_idname = "bim.match_properties"
    bl_label = "Match Properties"
    bl_description = (
        "Copy the active object's type, material, status and chosen property sets to other objects.\n"
        "With other objects selected, they get them at once; otherwise click objects to paint them, "
        "Esc or right-click to stop"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        element = tool.Ifc.get_entity(obj) if obj and tool.Ifc.get() else None
        if not element or not element.is_a("IfcElement"):
            cls.poll_message_set("Select the building element to copy from.")
            return False
        if context.mode != "OBJECT":
            cls.poll_message_set("Switch to Object Mode.")
            return False
        return True

    def invoke(self, context, event):
        props = get_props()
        obj = context.active_object
        element = tool.Ifc.get_entity(obj)
        previous = {p.name: p.enabled for p in props.match_psets}
        props.match_psets.clear()
        for name in logic.own_pset_names(element):
            item = props.match_psets.add()
            item.name = name
            item.enabled = previous.get(name, False)
        props.match_source = obj.name
        return context.window_manager.invoke_props_dialog(self, width=420, title="Match Properties")

    def draw(self, context):
        props = get_props()
        layout = self.layout
        obj = bpy.data.objects.get(props.match_source)
        element = tool.Ifc.get_entity(obj) if obj else None
        if not element:
            layout.label(text="The source object is gone.", icon="ERROR")
            return
        targets = _match_targets(context, obj)
        layout.label(text=f"Copy from '{obj.name}'", icon="EYEDROPPER")
        element_type = ifcopenshell.util.element.get_type(element)
        col = layout.column(align=True)
        row = col.row()
        row.enabled = element_type is not None
        row.prop(
            props, "match_type", text=f"Type: {element_type.Name}" if element_type else "Type (the source has none)"
        )
        material = ifcopenshell.util.element.get_material(element, should_inherit=False)
        if material and material.is_a() in logic.PARAMETRIC_USAGES:
            text = "Material (layers come with the type)"
        elif material:
            text = f"Material: {getattr(material, 'Name', None) or material.is_a()[3:]}"
        else:
            text = "Material (the source uses its type's)"
        col.prop(props, "match_material", text=text)
        st = _status_module()
        if st is not None:
            status = st.own_status(element)
            row = col.row()
            row.prop(props, "match_status", text=f"Status: {st.LABELS.get(status, 'none')}")
        if props.match_psets:
            box = layout.box()
            box.label(text="Property sets (only ticked ones are copied):")
            for item in props.match_psets:
                box.prop(item, "enabled", text=item.name)
        if targets:
            layout.label(text=f"Apply to the {len(targets)} other selected object(s).", icon="INFO")
        else:
            layout.label(text="Then click objects to paint them. Esc or right-click stops.", icon="INFO")

    def execute(self, context):
        props = get_props()
        source = bpy.data.objects.get(props.match_source)
        if not source:
            return {"CANCELLED"}
        targets = _match_targets(context, source)
        if targets:
            bpy.ops.bim.apply_matched_properties(targets="\t".join(o.name for o in targets))
        else:
            bpy.ops.bim.match_properties_paint("INVOKE_DEFAULT")
        return {"FINISHED"}


class MatchPropertiesPaint(bpy.types.Operator):
    bl_idname = "bim.match_properties_paint"
    bl_label = "Paint Matched Properties"
    bl_description = "Click objects to give them the matched properties. Esc or right-click stops"
    bl_options = {"REGISTER"}

    def invoke(self, context, event):
        if not bpy.data.objects.get(get_props().match_source):
            return {"CANCELLED"}
        context.window.cursor_modal_set("PAINT_BRUSH")
        context.workspace.status_text_set("Match Properties: click objects to paint them. Esc or right-click stops.")
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def _finish(self, context):
        context.window.cursor_modal_restore()
        context.workspace.status_text_set(None)
        return {"FINISHED"}

    def modal(self, context, event):
        if event.type in {"RIGHTMOUSE", "ESC"}:
            return self._finish(context)
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            from bonsai.bim.module.type.operator import _raycast_object

            obj = _raycast_object(context, event)
            source = get_props().match_source
            if obj and obj.name != source and tool.Ifc.get_entity(obj):
                bpy.ops.bim.apply_matched_properties(targets=obj.name)
            return {"RUNNING_MODAL"}
        return (
            {"PASS_THROUGH"} if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE"} else {"RUNNING_MODAL"}
        )


class ApplyMatchedProperties(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.apply_matched_properties"
    bl_label = "Apply Matched Properties"
    bl_description = "Give the target objects the properties chosen in Match Properties"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}
    targets: bpy.props.StringProperty(description="Object names, separated by tabs")

    if TYPE_CHECKING:
        targets: str

    def _execute(self, context):
        props = get_props()
        ifc_file = tool.Ifc.get()
        source_obj = bpy.data.objects.get(props.match_source)
        source = tool.Ifc.get_entity(source_obj) if source_obj else None
        if not source:
            self.report({"ERROR"}, "The source object is gone.")
            return {"CANCELLED"}
        source_type = ifcopenshell.util.element.get_type(source)
        source_material = ifcopenshell.util.element.get_material(source, should_inherit=False)
        psets = [p.name for p in props.match_psets if p.enabled]
        st = _status_module() if props.match_status else None
        source_status = st.own_status(source) if st else None
        prefs = tool.Blender.get_addon_preferences()

        changed = 0
        notes: list[str] = []
        for name in self.targets.split("\t"):
            obj = bpy.data.objects.get(name)
            target = tool.Ifc.get_entity(obj) if obj else None
            if not target or target == source or not target.is_a("IfcElement"):
                continue
            did = False
            if props.match_type and source_type and ifcopenshell.util.element.get_type(target) != source_type:
                if tool.Type.is_relating_type_compatible(target, source_type):
                    core_type.assign_type(tool.Ifc, tool.Model, tool.Type, element=target, type=source_type)
                    if prefs.occurrence_name_style == "TYPE":
                        obj = tool.Ifc.get_object(target)
                        obj.name = tool.Model.generate_occurrence_name(source_type, target.is_a())
                    did = True
                else:
                    notes.append(f"'{obj.name}' is a {target.is_a()[3:]}, which cannot have a {source_type.is_a()[3:]}")
            if props.match_material:
                did |= self._match_material(ifc_file, source_material, target, source_type)
            for pset_name in psets:
                if not logic.pset_applies(ifc_file, pset_name, target):
                    notes.append(f"{pset_name} does not apply to {target.is_a()[3:]}")
                    continue
                did |= logic.copy_pset(ifc_file, source, target, pset_name)
            if st is not None:
                if st.own_status(target) != source_status:
                    st.set_status(ifc_file, [target], source_status)
                    did = True
            changed += int(did)

        message = f"Matched {changed} object(s) to '{source_obj.name}'."
        if notes:
            message += " Skipped: " + "; ".join(sorted(set(notes))[:4]) + "."
        self.report({"WARNING"} if notes else {"INFO"}, message)
        return {"FINISHED"}

    def _match_material(self, ifc_file, source_material, target, source_type=None) -> bool:
        target_material = ifcopenshell.util.element.get_material(target, should_inherit=False)
        if source_material is None:
            # The source shows its type's material. Removing the target's own material makes it follow its type
            # too, but only if that type has a material: otherwise the target would be left with no material at
            # all (review 2026-12-16: a proxy selected with furniture lost its material).
            target_type = ifcopenshell.util.element.get_type(target)
            if target_type is None or ifcopenshell.util.element.get_material(target_type) is None:
                return False
        if target_material and target_material.is_a() in logic.PARAMETRIC_USAGES:
            return False  # layers and profiles follow the type
        if source_material and source_material.is_a() in logic.PARAMETRIC_USAGES:
            return False
        if source_material == target_material:
            return False
        if target_material:
            logic.dissociate_material(ifc_file, target)
        if source_material:
            logic.associate_material(ifc_file, target, source_material)
            tool.Material.ensure_material_assigned([target], source_material.is_a(), source_material)
        else:
            tool.Material.ensure_material_unassigned([target])
        return True
