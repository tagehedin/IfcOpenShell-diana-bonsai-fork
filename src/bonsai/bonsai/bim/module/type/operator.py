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

from typing import TYPE_CHECKING, Union

import bpy
import ifcopenshell.api.attribute
import ifcopenshell.api.geometry
import ifcopenshell.api.material
import ifcopenshell.api.type
import ifcopenshell.util.element
import ifcopenshell.util.representation

import bonsai.bim.helper
import bonsai.core.geometry
import bonsai.core.root
import bonsai.core.type as core
import bonsai.tool as tool


class AssignType(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.assign_type"
    bl_label = "Assign Type"
    bl_description = "Assign a type to the selected objects."
    bl_options = {"REGISTER", "UNDO"}
    relating_type: bpy.props.IntProperty()
    related_object: bpy.props.StringProperty()

    if TYPE_CHECKING:
        relating_type: int
        related_object: str

    def _execute(self, context):
        if self.relating_type:
            relating_type = self.relating_type
        else:
            assert (obj := context.active_object)
            props = tool.Type.get_object_type_props(obj)
            relating_type = int(props.relating_type)
        relating_type = tool.Ifc.get().by_id(relating_type)
        if self.related_object:
            related_objects = [bpy.data.objects[self.related_object]]
        else:
            related_objects = tool.Blender.get_selected_objects()
        prefs = tool.Blender.get_addon_preferences()

        # Get the active drawing's target view
        active_target_view = None
        drawing_props = context.scene.DocProperties
        if drawing_props.active_drawing_id:
            active_drawing = tool.Ifc.get().by_id(drawing_props.active_drawing_id)
            if active_drawing:
                active_target_view = tool.Drawing.get_drawing_target_view(active_drawing)

        compatible: list[tuple[bpy.types.Object, ifcopenshell.entity_instance]] = []
        skipped_classes: set[str] = set()
        for obj in related_objects:
            element = tool.Ifc.get_entity(obj)
            if not element or not element.is_a("IfcObject"):
                continue
            if not tool.Type.is_relating_type_compatible(element, relating_type):
                skipped_classes.add(element.is_a())
                continue
            compatible.append((obj, element))

        if skipped_classes:
            self.report(
                {"WARNING"},
                f"Skipped {', '.join(sorted(skipped_classes))}: not a valid occurrence for {relating_type.is_a()}.",
            )

        if not compatible:
            self.report({"ERROR"}, f"No selected object can be typed by {relating_type.is_a()}.")
            return {"CANCELLED"}

        for obj, element in compatible:
            core.assign_type(tool.Ifc, tool.Model, tool.Type, element=element, type=relating_type)

            # Switch to the drawing's target view if available
            if active_target_view and element.Representation:
                for rep in element.Representation.Representations:
                    if rep.ContextOfItems.TargetView == active_target_view:
                        bonsai.core.geometry.switch_representation(
                            tool.Ifc,
                            tool.Geometry,
                            obj=obj,
                            representation=rep,
                        )
                        break

            if prefs.occurrence_name_style == "TYPE":
                obj.name = tool.Model.generate_occurrence_name(relating_type, element.is_a())


class UnassignType(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.unassign_type"
    bl_label = "Unassign Type"
    bl_description = "Unassign a type from the selected objects."
    bl_options = {"REGISTER", "UNDO"}
    related_object: bpy.props.StringProperty()

    if TYPE_CHECKING:
        related_object: str

    @staticmethod
    def _reattach_styles(file: ifcopenshell.file, copied_entities: dict[int, ifcopenshell.entity_instance]) -> None:
        """copy_deep only follows forward references, so IfcStyledItem (an inverse,
        ``StyledByItem``) is not carried onto the copied geometry. Re-create a
        styled item on each copy that points at the same presentation styles as
        the original, so the unmapped occurrence keeps its appearance."""
        for original_id, copied in copied_entities.items():
            original = file.by_id(original_id)
            for styled_item in getattr(original, "StyledByItem", None) or []:
                file.create_entity(
                    "IfcStyledItem",
                    Item=copied,
                    Styles=styled_item.Styles,
                    Name=styled_item.Name,
                )

    @staticmethod
    def unassign_and_unmap(obj: bpy.types.Object) -> None:
        """Unassign the type from ``obj`` and bake a private copy of any mapped
        representation onto it, so the occurrence keeps its geometry, styles, and
        material once the type (the source of all three) is gone."""

        def exclude_callback(attribute):
            return attribute.is_a("IfcProfileDef") and attribute.ProfileName

        file = tool.Ifc.get()
        element = tool.Ifc.get_entity(obj)
        if not element or not element.is_a("IfcObject"):
            return

        # Capture the material inherited from the type before we sever the link,
        # but only if the occurrence has no material of its own to override it.
        own_material = ifcopenshell.util.element.get_material(element, should_inherit=False)
        inherited_material = ifcopenshell.util.element.get_material(element, should_inherit=True)

        ifcopenshell.api.type.unassign_type(file, related_objects=[element])

        if element.Representation:
            new_active_representation = None
            active_representation = tool.Geometry.get_active_representation(obj)
            active_context = active_representation.ContextOfItems
            representations = []
            replaced_representations = []
            for representation in element.Representation.Representations:
                resolved_representation = ifcopenshell.util.representation.resolve_representation(representation)
                if representation == resolved_representation:
                    representations.append(representation)
                else:
                    replaced_representations.append(representation)
                    # We must unmap representations, carrying over their styles.
                    copied_entities: dict[int, ifcopenshell.entity_instance] = {}
                    copied_representation = ifcopenshell.util.element.copy_deep(
                        file,
                        resolved_representation,
                        exclude=["IfcGeometricRepresentationContext"],
                        exclude_callback=exclude_callback,
                        copied_entities=copied_entities,
                    )
                    UnassignType._reattach_styles(file, copied_entities)
                    representations.append(copied_representation)
                    if representation.ContextOfItems == active_context:
                        new_active_representation = copied_representation
            element.Representation.Representations = representations

            if new_active_representation:
                bonsai.core.geometry.switch_representation(
                    tool.Ifc,
                    tool.Geometry,
                    obj=obj,
                    representation=new_active_representation,
                )

            # Remove the old mapped representations that were replaced by copies.
            # Left behind, they are orphans, and deleting the type afterwards empties
            # them into invalid IfcShapeRepresentation($,$,$,$). remove_deep2 keeps the
            # type's RepresentationMap, since the type and other occurrences still use it.
            # Presentation layer assignments (every Revit export has them) don't count as
            # use: remove_representation unassigns the layer itself.
            for representation in replaced_representations:
                if not [i for i in file.get_inverse(representation) if not i.is_a("IfcPresentationLayerAssignment")]:
                    ifcopenshell.api.geometry.remove_representation(file, representation=representation)

        # Bake the inherited material down onto the occurrence now that its type
        # link (and, in the delete-type case, the type itself) is gone. Usages are
        # occurrence-specific and never inherited, so they need no handling here.
        if inherited_material is not None and own_material is None:
            material_type = inherited_material.is_a()
            if material_type not in ("IfcMaterialLayerSetUsage", "IfcMaterialProfileSetUsage"):
                ifcopenshell.api.material.assign_material(
                    file, products=[element], type=material_type, material=inherited_material
                )

    def _execute(self, context):
        if self.related_object:
            related_objects = [bpy.data.objects[self.related_object]]
        else:
            related_objects = tool.Blender.get_selected_objects()

        for obj in related_objects:
            self.unassign_and_unmap(obj)
        return {"FINISHED"}


def _raycast_object(context: bpy.types.Context, event: bpy.types.Event) -> Union[bpy.types.Object, None]:
    from bpy_extras import view3d_utils

    region = rv3d = None
    for area in context.screen.areas:
        if area.type != "VIEW_3D":
            continue
        for r in area.regions:
            if r.type == "WINDOW":
                if r.x <= event.mouse_x <= r.x + r.width and r.y <= event.mouse_y <= r.y + r.height:
                    region = r
                    rv3d = area.spaces[0].region_3d
                    break

    if not region or not rv3d:
        return None

    coord = (event.mouse_x - region.x, event.mouse_y - region.y)
    origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, coord)
    direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, coord)
    origin = tool.Raycast.from_camera(rv3d, origin, direction)

    depsgraph = context.evaluated_depsgraph_get()
    hit, _loc, _norm, _face_index, obj, _matrix = tool.Raycast.visible_ray_cast(context, depsgraph, origin, direction)
    return obj if hit else None


class PickTypeByObject(bpy.types.Operator):
    bl_idname = "bim.pick_type_by_object"
    bl_label = "Pick Type by Object"
    bl_description = "Click on an object in the 3D viewport to assign its IfcElementType to the selected objects"
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context, event):
        context.window.cursor_modal_set("EYEDROPPER")
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            context.window.cursor_modal_restore()
            return self._pick(context, event)
        if event.type in {"RIGHTMOUSE", "ESC"}:
            context.window.cursor_modal_restore()
            return {"CANCELLED"}
        return {"RUNNING_MODAL"}

    def _pick(self, context, event):
        obj = _raycast_object(context, event)
        if not obj:
            self.report({"WARNING"}, "Click inside the 3D viewport on an object")
            return {"CANCELLED"}

        element = tool.Ifc.get_entity(obj)
        if not element:
            self.report({"WARNING"}, f"'{obj.name}' is not linked to an IFC element")
            return {"CANCELLED"}

        element_type = ifcopenshell.util.element.get_type(element)
        if not element_type:
            self.report({"WARNING"}, f"'{obj.name}' has no IfcElementType assigned")
            return {"CANCELLED"}

        assigned = 0
        for target_obj in tool.Blender.get_selected_objects():
            target_element = tool.Ifc.get_entity(target_obj)
            # get_applicable_entities returns ApplicableOccurrence tuples (not class names)
            # since the 2026-12 upstream merge, so ask is_applicable directly.
            if not target_element or not tool.Type.is_relating_type_compatible(target_element, element_type):
                continue
            bpy.ops.bim.assign_type(relating_type=element_type.id(), related_object=target_obj.name)
            assigned += 1

        if not assigned:
            self.report({"WARNING"}, f"No selected object can be assigned an {element_type.is_a()}")
            return {"CANCELLED"}
        return {"FINISHED"}


class PaintType(bpy.types.Operator):
    bl_idname = "bim.paint_type"
    bl_label = "Paint Type"
    bl_description = "Click on objects in the 3D viewport to assign this object's IfcElementType to them"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(
            (obj := context.active_object)
            and (element := tool.Ifc.get_entity(obj))
            and ifcopenshell.util.element.get_type(element)
        )

    def invoke(self, context, event):
        assert (obj := context.active_object)
        element = tool.Ifc.get_entity(obj)
        assert element
        element_type = ifcopenshell.util.element.get_type(element)
        if not element_type:
            self.report({"WARNING"}, "Active object has no IfcElementType to paint")
            return {"CANCELLED"}
        self.relating_type_id = element_type.id()
        context.window.cursor_modal_set("PAINT_BRUSH")
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            self._paint(context, event)
            return {"RUNNING_MODAL"}
        if event.type in {"RIGHTMOUSE", "ESC"}:
            context.window.cursor_modal_restore()
            return {"FINISHED"}
        return {"RUNNING_MODAL"}

    def _paint(self, context, event):
        obj = _raycast_object(context, event)
        if not obj:
            return

        element = tool.Ifc.get_entity(obj)
        element_type = tool.Ifc.get().by_id(self.relating_type_id)
        if not element or not tool.Type.is_relating_type_compatible(element, element_type):
            self.report({"WARNING"}, f"Skipped '{obj.name}': not a valid target for this type")
            return

        bpy.ops.bim.assign_type(relating_type=self.relating_type_id, related_object=obj.name)


class EnableEditingType(bpy.types.Operator):
    bl_idname = "bim.enable_editing_type"
    bl_label = "Enable Editing Type"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        assert (obj := context.active_object)
        props = tool.Type.get_object_type_props(obj)
        props.is_editing_type = True
        props.relating_type_object = None
        return {"FINISHED"}


class DisableEditingType(bpy.types.Operator):
    bl_idname = "bim.disable_editing_type"
    bl_label = "Disable Editing Type"
    bl_options = {"REGISTER", "UNDO"}
    obj: bpy.props.StringProperty()

    def execute(self, context):
        obj = bpy.data.objects[self.obj] if self.obj else context.active_object
        assert obj
        props = tool.Type.get_object_type_props(obj)
        props.is_editing_type = False
        return {"FINISHED"}


class SelectType(bpy.types.Operator):
    bl_idname = "bim.select_type"
    bl_label = "Select Type"
    bl_options = {"REGISTER", "UNDO"}
    relating_type: bpy.props.IntProperty()

    def execute(self, context):

        if self.relating_type:  # if operator button sends a relating_type, the iterator only selects this one type
            element = tool.Ifc.get().by_id(self.relating_type)
            obj = tool.Ifc.get_object(element)
            selected_objs = [obj]
        else:  # else, the iterator selects all the types of all the selected objects
            selected_objs = context.selected_objects
            active_obj = context.active_object
            selected_objs.append(active_obj)  # update selected_objs so the active_obj is at the end of the list

        last_relating_type_obj = None
        for obj in selected_objs:
            element = tool.Ifc.get_entity(obj)
            relating_type = ifcopenshell.util.element.get_type(element)
            if relating_type:
                relating_type_obj = tool.Ifc.get_object(relating_type)
                if relating_type_obj:
                    if relating_type_obj.hide_get():
                        relating_type_obj.hide_set(False)
                    relating_type_obj.select_set(True)
                    last_relating_type_obj = relating_type_obj
            if not element.is_a("IfcTypeObject"):
                obj.select_set(False)

        context.view_layer.objects.active = last_relating_type_obj  # makes the active_obj's type the active object

        return {"FINISHED"}

    def find_collection_in_ifcproject(self, context, collection_name):

        ifc_project_collection = None
        for child in context.view_layer.layer_collection.children:
            if "IfcProject" in child.name:
                ifc_project_collection = child
                break

        if ifc_project_collection:
            collection_in_view_layer = ifc_project_collection.children.get(collection_name)
            return collection_in_view_layer


class SelectSimilarType(bpy.types.Operator):
    bl_idname = "bim.select_similar_type"
    bl_label = "Select Similar Type"
    bl_options = {"REGISTER", "UNDO"}
    related_object: bpy.props.StringProperty()

    def execute(self, context):
        self.file = tool.Ifc.get()
        objects = bpy.context.selected_objects

        # store relating types to avoid selecting same elements multiple times
        relating_types = set()

        for related_object in objects:
            relating_type = ifcopenshell.util.element.get_type(tool.Ifc.get_entity(related_object))
            if not relating_type:
                # Keep objects without a type selected (retain current selection)
                continue
            relating_types.add(relating_type)

        result = ""
        for relating_type in relating_types:
            related_objects = ifcopenshell.util.element.get_types(relating_type)

            for element in related_objects:
                obj = tool.Ifc.get_object(element)
                if obj and obj in context.visible_objects:
                    obj.select_set(True)

            # copy selection query to clipboard
            related_objects_class = related_objects[0].is_a()
            relating_type_name = relating_type.Name
            if not result:
                result = f'{related_objects_class}, type="{relating_type_name}"'
            else:
                result += f' + {related_objects_class}, type="{relating_type_name}"'
            bpy.context.window_manager.clipboard = result
            self.report({"INFO"}, f"({result}) was copied to the clipboard.")

        return {"FINISHED"}


class SelectTypeObjects(bpy.types.Operator):
    bl_idname = "bim.select_type_objects"
    bl_label = "Select Type Objects"
    bl_options = {"REGISTER", "UNDO"}
    relating_type: bpy.props.StringProperty()

    def execute(self, context):
        self.file = tool.Ifc.get()
        relating_type = bpy.data.objects.get(self.relating_type) if self.relating_type else context.active_object
        at_least_one_selectable_typed_object = False
        for element in ifcopenshell.util.element.get_types(tool.Ifc.get_entity(relating_type)):
            obj = tool.Ifc.get_object(element)
            if obj and obj in context.selectable_objects:
                obj.select_set(True)
                at_least_one_selectable_typed_object = True
        if at_least_one_selectable_typed_object:
            context.active_object.select_set(False)
            context.view_layer.objects.active = context.selected_objects[0]
        else:
            self.report({"INFO"}, "Typed objects can't be selected : They may be hidden or in an excluded collection.")
        return {"FINISHED"}


class RemoveType(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.remove_type"
    bl_label = "Delete Type"
    bl_description = (
        "Delete this type. Its occurrences are kept but become untyped.\n\n"
        "SHIFT+Click to also delete every occurrence of this type in the project"
    )
    bl_options = {"REGISTER", "UNDO"}
    element: bpy.props.IntProperty()
    also_delete_instances: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE"})

    if TYPE_CHECKING:
        element: int
        also_delete_instances: bool

    @staticmethod
    def _detach_type_material_set(element: ifcopenshell.entity_instance) -> None:
        """Cascade-free removal of the type's IfcMaterialLayerSet / IfcMaterialProfileSet
        association, called just before the type is deleted.

        ``remove_product`` would otherwise route the type's material association
        through ``unassign_material``, which deletes *every* usage of that set
        across the model (documented behaviour, with an upstream TODO calling it
        too aggressive) — stripping the material off the very occurrences we are
        trying to keep. By unhooking the type<->set link by hand here, the type
        has no material at delete time, so that cascade never fires and the set
        plus the occurrences' usages survive intact."""
        file = tool.Ifc.get()
        material = ifcopenshell.util.element.get_material(element, should_inherit=False)
        if not material or material.is_a() not in ("IfcMaterialLayerSet", "IfcMaterialProfileSet"):
            return
        for rel in list(getattr(element, "HasAssociations", None) or []):
            if not (rel.is_a("IfcRelAssociatesMaterial") and rel.RelatingMaterial == material):
                continue
            remaining = [o for o in rel.RelatedObjects if o != element]
            if remaining:
                rel.RelatedObjects = remaining
            else:
                history = rel.OwnerHistory
                file.remove(rel)
                if history:
                    ifcopenshell.util.element.remove_deep2(file, history)

    def invoke(self, context, event):
        self.also_delete_instances = event.shift
        if self.also_delete_instances:
            element = tool.Ifc.get().by_id(self.element)
            count = len(ifcopenshell.util.element.get_types(element))
            return context.window_manager.invoke_confirm(
                self,
                event,
                title="Delete Type and Occurrences",
                message=f"This will delete the type and all {count} of its occurrences.",
                confirm_text="Delete",
            )
        return self.execute(context)

    def _execute(self, context):
        element = tool.Ifc.get().by_id(self.element)
        occurrences = ifcopenshell.util.element.get_types(element)
        if self.also_delete_instances:
            for occurrence in occurrences:
                occurrence_obj = tool.Ifc.get_object(occurrence)
                if occurrence_obj:
                    tool.Geometry.delete_ifc_object(occurrence_obj)
        else:
            # Keep the occurrences: bake their (previously type-mapped) geometry,
            # styles, and inherited material onto each one so nothing is lost when
            # the type is deleted...
            for occurrence in occurrences:
                occ_obj = tool.Ifc.get_object(occurrence)
                if occ_obj:
                    UnassignType.unassign_and_unmap(occ_obj)
            # ...and keep any layer/profile-set material usages alive across the deletion.
            self._detach_type_material_set(element)
        obj = tool.Ifc.get_object(element)
        if obj:
            tool.Geometry.delete_ifc_object(obj)


class RenameType(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.rename_type"
    bl_label = "Rename Type"
    bl_options = {"REGISTER", "UNDO"}
    element: bpy.props.IntProperty()
    name: bpy.props.StringProperty(name="Name")

    def _execute(self, context):
        element = tool.Ifc.get().by_id(self.element)
        obj = tool.Ifc.get_object(element)
        element.Name = self.name
        if obj:
            tool.Root.set_object_name(obj, element)

    def invoke(self, context, event):
        element = tool.Ifc.get().by_id(self.element)
        self.name = element.Name or "Unnamed"
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        self.layout.prop(self, "name")


class AutoRenameOccurrences(bpy.types.Operator):
    bl_idname = "bim.auto_rename_occurrences"
    bl_label = "Auto Rename Occurrences"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        element_type = tool.Ifc.get_entity(obj)
        if element_type and element_type.is_a("IfcTypeObject"):
            for occurrence in ifcopenshell.util.element.get_types(element_type):
                obj = tool.Ifc.get_object(occurrence)
                occurrence.Name = tool.Model.generate_occurrence_name(element_type, occurrence.is_a())
                if obj:
                    tool.Root.set_object_name(obj, occurrence)
        return {"FINISHED"}


class DuplicateType(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.duplicate_type"
    bl_label = "Duplicate Type"
    bl_options = {"REGISTER", "UNDO"}
    # fork: SKIP_SAVE, else a run without the dialog reuses the last copy's name and assigns the selected objects
    element: bpy.props.IntProperty(options={"SKIP_SAVE"})
    name: bpy.props.StringProperty(name="Name", options={"SKIP_SAVE"})
    description: bpy.props.StringProperty(name="Description", options={"SKIP_SAVE"})
    assign_selected_objects: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE"})

    if TYPE_CHECKING:
        element: int
        name: str
        description: str  # ty: ignore[incompatible-attribute-override]
        assign_selected_objects: bool

    @staticmethod
    def _copy_name(element: ifcopenshell.entity_instance) -> str:
        from bonsai.bim.module.littera import auto  # fork: the copy of YDS10-1 is YDS10-2

        if name := auto.next_name(tool.Ifc.get(), element):
            return name
        base = (element.Name or "Unnamed") + " Copy"
        taken = {t.Name for t in tool.Ifc.get().by_type(element.is_a())}
        name, number = base, 2
        while name in taken:
            name, number = f"{base} {number}", number + 1
        return name

    def _execute(self, context):
        element = tool.Ifc.get().by_id(self.element)
        obj = tool.Ifc.get_object(element)
        if not obj:
            return {"FINISHED"}
        new_obj = obj.copy()
        if obj.data:
            new_obj.data = obj.data.copy()
        new = bonsai.core.root.copy_class(tool.Ifc, tool.Collector, tool.Geometry, tool.Root, obj=new_obj)

        # Apply the name and description from the dialog
        # (fork: run from the Type Manager's menu there is no dialog, which gave a type without a name)
        new.Name = self.name or self._copy_name(element)
        if self.description:
            new.Description = self.description
        from bonsai.bim.module.littera import auto

        auto.follow_name(tool.Ifc.get(), new)

        # Update the Blender object name to match the IFC element name
        tool.Root.set_object_name(new_obj, new)

        bpy.ops.bim.load_type_thumbnails()

        # Assign selected objects to the new type if requested
        if self.assign_selected_objects:
            selected_objects = tool.Blender.get_selected_objects()
            prefs = tool.Blender.get_addon_preferences()
            skipped_classes: set[str] = set()
            for selected_obj in selected_objects:
                selected_element = tool.Ifc.get_entity(selected_obj)
                if not selected_element or not selected_element.is_a("IfcObject"):
                    continue
                if not tool.Type.is_relating_type_compatible(selected_element, new):
                    skipped_classes.add(selected_element.is_a())
                    continue
                core.assign_type(tool.Ifc, tool.Model, tool.Type, element=selected_element, type=new)
                if prefs.occurrence_name_style == "TYPE":
                    selected_obj.name = tool.Model.generate_occurrence_name(new, selected_element.is_a())
            if skipped_classes:
                self.report(
                    {"WARNING"},
                    f"Skipped {', '.join(sorted(skipped_classes))}: not a valid occurrence for {new.is_a()}.",
                )

        if obj in context.selectable_objects:  # types are normally hidden: then there is nothing to select
            tool.Blender.select_and_activate_single_object(context, new_obj)
        self.report({"INFO"}, f"Made {new.Name}")

        props = tool.Model.get_model_props()

        ifc_class = new.is_a()
        # Set duplicated type as active in current tool.
        if ifc_class in (i[0] for i in (bonsai.bim.helper.get_enum_items(props, "ifc_class", context) or ()) if i):
            props.ifc_class = new.is_a()
            props.relating_type_id = str(tool.Blender.get_ifc_definition_id(new_obj))
        return {"FINISHED"}

    def invoke(self, context, event):
        element = tool.Ifc.get().by_id(self.element)
        self.name = self._copy_name(element)
        self.description = element.Description or ""
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        self.layout.prop(self, "name")
        self.layout.prop(self, "description")
        selected_objects = tool.Blender.get_selected_objects()
        ifc_objects = [
            obj for obj in selected_objects if tool.Ifc.get_entity(obj) and tool.Ifc.get_entity(obj).is_a("IfcObject")
        ]
        if ifc_objects:
            self.layout.prop(
                self, "assign_selected_objects", text=f"Assign {len(ifc_objects)} Selected Object(s) to New Type"
            )


class EnableEditingTypeAttributes(bpy.types.Operator):
    bl_idname = "bim.enable_editing_type_attributes"
    bl_label = "Enable Editing Type Attributes"
    bl_description = "Enable editing the attributes of the relating type"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        if not obj:
            return {"CANCELLED"}

        element = tool.Ifc.get_entity(obj)
        if not element:
            return {"CANCELLED"}

        element_type = ifcopenshell.util.element.get_type(element)
        if not element_type:
            return {"CANCELLED"}

        props = tool.Type.get_object_type_props(obj)
        props.type_attributes.clear()

        bonsai.bim.helper.import_attributes(element_type, props.type_attributes)
        props.is_editing_type_attributes = True
        return {"FINISHED"}


class DisableEditingTypeAttributes(bpy.types.Operator):
    bl_idname = "bim.disable_editing_type_attributes"
    bl_label = "Disable Editing Type Attributes"
    bl_description = "Disable editing the attributes of the relating type"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = context.active_object
        if not obj:
            return {"CANCELLED"}

        props = tool.Type.get_object_type_props(obj)
        props.type_attributes.clear()
        props.property_unset("is_editing_type_attributes")
        return {"FINISHED"}


class EditTypeAttributes(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.edit_type_attributes"
    bl_label = "Edit Type Attributes"
    bl_description = "Save the changes to the relating type's attributes"
    bl_options = {"REGISTER", "UNDO"}

    def _execute(self, context):
        obj = context.active_object
        if not obj:
            return {"CANCELLED"}

        element = tool.Ifc.get_entity(obj)
        if not element:
            return {"CANCELLED"}

        element_type = ifcopenshell.util.element.get_type(element)
        if not element_type:
            return {"CANCELLED"}

        props = tool.Type.get_object_type_props(obj)
        attributes = bonsai.bim.helper.export_attributes(props.type_attributes)

        ifcopenshell.api.attribute.edit_attributes(tool.Ifc.get(), product=element_type, attributes=attributes)

        type_obj = tool.Ifc.get_object(element_type)
        if type_obj:
            tool.Root.set_object_name(type_obj, element_type)

        bpy.ops.bim.disable_editing_type_attributes()

        return {"FINISHED"}


class RecreateTypeFromElement(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.recreate_type_from_element"
    bl_label = "Recreate Type from Element"
    bl_description = (
        "Copy geometry and surface styles from this element's own representation "
        "into its type's RepresentationMaps, so all instances of the type share "
        "the correct appearance."
    )
    bl_options = {"REGISTER", "UNDO"}

    def _execute(self, context):
        import logging

        import bonsai.bim.import_ifc as import_ifc

        ifc = tool.Ifc.get()
        obj = context.active_object
        element = tool.Ifc.get_entity(obj)
        if not element or not element.is_a("IfcObject"):
            self.report({"WARNING"}, "No IFC element selected.")
            return {"CANCELLED"}

        typed_by = list(element.IsTypedBy)
        if not typed_by:
            self.report({"WARNING"}, "Element has no type assigned.")
            return {"CANCELLED"}

        type_entity = typed_by[0].RelatingType

        # Collect unique RMs from element's own mapped representations
        element_rms = []
        seen_rm_ids: set[int] = set()
        if element.Representation:
            for rep in element.Representation.Representations:
                for item in rep.Items:
                    if item.is_a("IfcMappedItem"):
                        rm = item.MappingSource
                        if rm.id() not in seen_rm_ids:
                            element_rms.append(rm)
                            seen_rm_ids.add(rm.id())

        if not element_rms:
            self.report({"WARNING"}, "Element has no mapped geometry to transfer to the type.")
            return {"CANCELLED"}

        # Assign element's RMs to the type
        type_entity.RepresentationMaps = element_rms

        # Remove stale type Blender object so the importer creates a fresh one
        type_obj = tool.Ifc.get_object(type_entity)
        if type_obj:
            old_mesh = type_obj.data
            tool.Ifc.unlink(element=type_entity)
            bpy.data.objects.remove(type_obj)
            if old_mesh and old_mesh.users == 0:
                bpy.data.meshes.remove(old_mesh)

        # Recreate the type Blender object with correct geometry and materials
        logger = logging.getLogger("ImportIFC")
        ifc_import_settings = import_ifc.IfcImportSettings.factory(context, tool.Ifc.get_path(), logger)
        ifc_importer = import_ifc.IfcImporter(ifc_import_settings)
        ifc_importer.file = ifc
        ifc_importer.has_existing_project = True
        ifc_importer.process_context_filter()
        ifc_importer.material_creator.load_existing_materials()
        for style in ifcopenshell.util.element.get_styles(type_entity):
            if not tool.Ifc.get_object(style):
                ifc_importer.create_style(style)
        ifc_importer.material_creator.load_existing_materials()
        ifc_importer.create_element_type(type_entity)
        ifc_importer.place_objects_in_collections()

        self.report({"INFO"}, f"Type '{type_entity.Name}' recreated from element geometry.")
        return {"FINISHED"}
