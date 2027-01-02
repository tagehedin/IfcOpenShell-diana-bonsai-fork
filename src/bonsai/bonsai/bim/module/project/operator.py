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
#
# This file was modified with the assistance of an AI coding tool.

import datetime
import json
import logging
import multiprocessing
import os
import subprocess
import tempfile
import threading
import time
import traceback
from collections import defaultdict
from collections.abc import Callable
from math import radians
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Union, get_args

import bpy
import ifcopenshell
import ifcopenshell.api.attribute
import ifcopenshell.api.document
import ifcopenshell.api.nest
import ifcopenshell.api.project
import ifcopenshell.api.root
import ifcopenshell.geom
import ifcopenshell.ifcopenshell_wrapper as W
import ifcopenshell.util.element
import ifcopenshell.util.file
import ifcopenshell.util.geolocation
import ifcopenshell.util.representation
import ifcopenshell.util.selector
import ifcopenshell.util.shape
import ifcopenshell.util.shape_builder
import ifcopenshell.util.unit
import numpy as np
from bpy.app.handlers import persistent
from bpy_extras.io_utils import ExportHelper, ImportHelper
from bpy_extras.view3d_utils import (
    region_2d_to_origin_3d,
    region_2d_to_vector_3d,
)
from mathutils import Vector
from mathutils.geometry import intersect_line_plane

import bonsai.bim.handler
import bonsai.bim.helper
import bonsai.core.project as core
import bonsai.tool as tool
from bonsai.bim import export_ifc, import_ifc
from bonsai.bim.ifc import IfcStore
from bonsai.bim.module.model import preview_base
from bonsai.bim.module.model.decorator import FaceAreaDecorator, PolylineDecorator
from bonsai.bim.module.model.polyline import PolylineOperator
from bonsai.bim.module.project import (
    clipping_plane_fill,
    default_units,
    hidden_list,
    link_in_view,
    link_storeys,
    link_visibility,
    mep_sizes,
)
from bonsai.bim.module.project.data import LinksData, ProjectLibraryData
from bonsai.bim.module.project.decorator import (
    ClippingPlaneDecorator,
    MeasureDecorator,
    ProjectDecorator,
)
from bonsai.bim.module.project.measure_decorator import (
    AllToolsTextDecorator,
    BMeasureDecorator,
    DIMDecorator,
    LaserDecorator,
    XYZDecorator,
    ZDecorator,
)
from bonsai.bim.module.project.prop import BreadcrumbType
from bonsai.bim.ui import IFCFileSelector

if TYPE_CHECKING:
    import bpy.stub_internal.rna_enums as rna_enums

    from bonsai.bim.module.project.prop import Link


PresetType = Literal["metric_m", "metric_mm", "imperial_ft", "demo", "wizard"]


class NewProject(bpy.types.Operator):
    bl_idname = "bim.new_project"
    bl_label = "New Project"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Start a new IFC project in a fresh session"
    preset: bpy.props.EnumProperty(items=[(i, i, "") for i in get_args(PresetType)])

    if TYPE_CHECKING:
        preset: PresetType

    def execute(self, context) -> set["rna_enums.OperatorReturnItems"]:
        bpy.ops.wm.read_homefile()
        pprops = tool.Project.get_project_props()
        bim_props = tool.Blender.get_bim_props()

        assert bpy.context.scene
        if self.preset == "metric_m":
            pprops.export_schema = "IFC4"
            bpy.context.scene.unit_settings.system = "METRIC"
            bpy.context.scene.unit_settings.length_unit = "METERS"
            bim_props.area_unit = "SQUARE_METRE"
            bim_props.volume_unit = "CUBIC_METRE"
            pprops.template_file = "0"
        elif self.preset == "metric_mm":
            pprops.export_schema = "IFC4"
            bpy.context.scene.unit_settings.system = "METRIC"
            bpy.context.scene.unit_settings.length_unit = "MILLIMETERS"
            bim_props.area_unit = "SQUARE_METRE"
            bim_props.volume_unit = "CUBIC_METRE"
            pprops.template_file = "0"
        elif self.preset == "imperial_ft":
            pprops.export_schema = "IFC4"
            bpy.context.scene.unit_settings.system = "IMPERIAL"
            bpy.context.scene.unit_settings.length_unit = "FEET"
            bim_props.area_unit = "square foot"
            bim_props.volume_unit = "cubic foot"
            pprops.template_file = "0"
        elif self.preset == "demo":
            pprops.export_schema = "IFC4"
            bpy.context.scene.unit_settings.system = "METRIC"
            bpy.context.scene.unit_settings.length_unit = "MILLIMETERS"
            bim_props.area_unit = "SQUARE_METRE"
            bim_props.volume_unit = "CUBIC_METRE"
            pprops.template_file = "IFC4 Demo Template.ifc"
        elif self.preset == "wizard":
            default_units.propose_millimetres()  # fork

        if self.preset != "wizard":
            bpy.ops.bim.create_project()
        return {"FINISHED"}


class CreateProject(bpy.types.Operator):
    bl_idname = "bim.create_project"
    bl_label = "Create Project"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Create a new IFC project"

    def execute(self, context):
        IfcStore.begin_transaction(self)
        IfcStore.add_transaction_operation(self, rollback=self.rollback, commit=lambda data: True)
        self._execute(context)
        self.transaction_data = {"file": tool.Ifc.get()}
        IfcStore.add_transaction_operation(self, rollback=lambda data: True, commit=self.commit)
        IfcStore.end_transaction(self)
        return {"FINISHED"}

    def _execute(self, context):
        props = tool.Project.get_project_props()
        # Starting fresh should always clear a stuck advanced-loading wizard
        # state (e.g. abandoned mid-configuration on a previous file) rather
        # than leave the New Project Wizard tab hidden for the rest of the
        # session - see issue_advanced_wizard_abandonment_stuck_is_loading.
        props.is_loading = False
        template = None if props.template_file == "0" else props.template_file
        if tool.Blender.is_default_scene():
            for obj in bpy.data.objects:
                bpy.data.objects.remove(obj)
            for mesh in bpy.data.meshes:
                bpy.data.meshes.remove(mesh)
            for mat in bpy.data.materials:
                bpy.data.materials.remove(mat)
        core.create_project(
            tool.Ifc, tool.Georeference, tool.Project, tool.Spatial, schema=props.export_schema, template=template
        )
        self.create_objects_for_orphan_spatial_elements(context)
        tool.Blender.register_toolbar()
        tool.Loader.set_unit_scale(ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get()))

    def create_objects_for_orphan_spatial_elements(self, context: bpy.types.Context) -> None:
        # A project template may have merged its own spatial structure into the IFC file.
        ifc_file = tool.Ifc.get()
        spatial_class = "IfcSpatialStructureElement" if ifc_file.schema == "IFC2X3" else "IfcSpatialElement"
        orphans = {e for e in ifc_file.by_type(spatial_class) if tool.Ifc.get_object(e) is None}
        if not orphans:
            return
        logger = logging.getLogger("ImportIFC")
        ifc_import_settings = import_ifc.IfcImportSettings.factory(context, IfcStore.path, logger)
        ifc_importer = import_ifc.IfcImporter(ifc_import_settings)
        ifc_importer.file = ifc_file
        ifc_importer.process_context_filter()
        ifc_importer.create_generic_elements(orphans)
        ifc_importer.place_objects_in_collections()

    def rollback(self, data):
        IfcStore.file = None

    def commit(self, data):
        IfcStore.file = data["file"]


class SelectLibraryFile(bpy.types.Operator, IFCFileSelector, ImportHelper):
    bl_idname = "bim.select_library_file"
    bl_label = "Select Library File"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = (
        "Select an IFC file that can be used as a library.\n\nALT+click to reload the current loaded library file."
    )
    filter_glob: bpy.props.StringProperty(default="*.ifc;*.ifczip;*.ifcxml", options={"HIDDEN"})
    append_all: bpy.props.BoolProperty(default=False)
    use_relative_path: bpy.props.BoolProperty(name="Use Relative Path", default=False)

    if TYPE_CHECKING:
        filter_glob: str
        append_all: bool
        use_relative_path: bool

    reload_previous_file = False

    def invoke(self, context, event):
        if event.alt:
            old_filepath = IfcStore.library_path
            if not old_filepath:
                self.report({"ERROR"}, "No library file loaded to reload.")
                return {"CANCELLED"}
            self.filepath = old_filepath
            self.reload_previous_file = True
            return self.execute(context)

        return ImportHelper.invoke(self, context, event)

    def execute(self, context):
        IfcStore.begin_transaction(self)
        old_filepath = IfcStore.library_path
        result = self._execute(context)
        self.transaction_data = {"old_filepath": old_filepath, "filepath": self.get_filepath()}
        IfcStore.add_transaction_operation(self)
        IfcStore.end_transaction(self)
        return result

    def _execute(self, context):
        filepath = self.get_filepath()
        ifc_file = tool.Ifc.get()
        library_file: ifcopenshell.file
        library_file = ifcopenshell.open(filepath)
        if library_file.schema_identifier != ifc_file.schema_identifier:
            self.report(
                {"ERROR"},
                f"Schema of library file ({library_file.schema_identifier}) is not compatible with the current IFC file ({ifc_file.schema_identifier}).",
            )
            return {"CANCELLED"}

        IfcStore.library_path = filepath
        IfcStore.library_file = library_file
        bpy.ops.bim.refresh_library()
        if context.area:
            context.area.tag_redraw()
        if self.append_all:
            bpy.ops.bim.append_entire_library()
        ProjectLibraryData.load()
        self.report({"INFO"}, f"Loaded library from {filepath}.")
        return {"FINISHED"}

    def rollback(self, data):
        if data["old_filepath"]:
            IfcStore.library_path = data["old_filepath"]
            IfcStore.library_file = ifcopenshell.open(data["old_filepath"])
        else:
            IfcStore.library_path = ""
            IfcStore.library_file = None

    def commit(self, data):
        IfcStore.library_path = data["filepath"]
        IfcStore.library_file = ifcopenshell.open(data["filepath"])

    def draw(self, context):
        self.layout.prop(self, "append_all", text="Append Entire Library")
        IFCFileSelector.draw(self, context)


def poll_library_file_loaded(cls, context):
    if not IfcStore.library_file:
        cls.poll_message_set("No library file is loaded.")
        return False
    return True


class RefreshLibrary(bpy.types.Operator):
    bl_idname = "bim.refresh_library"
    bl_label = "Refresh Library"
    bl_description = "Refresh the library browser"
    bl_options = {"UNDO"}

    @classmethod
    def poll(cls, context):
        return poll_library_file_loaded(cls, context)

    def execute(self, context):
        self.props = tool.Project.get_project_props()

        self.props.library_elements.clear()
        self.props.library_breadcrumb.clear()

        library_file = IfcStore.library_file
        assert library_file

        if not self.props.show_library_tree:
            for appendable_type in sorted(tool.Project.get_appendable_asset_types()):
                elements = library_file.by_type(appendable_type)
                self.props.add_library_asset_class(appendable_type, len(elements))
            return {"FINISHED"}

        # Library tree.
        # Add entry for unassigned elements.
        elements = set()
        for importable_type in sorted(tool.Project.get_appendable_asset_types()):
            elements.update(library_file.by_type(importable_type))
        rels = tool.Project.get_project_library_rels(library_file)
        elements = {e for e in elements if not tool.Project.is_element_assigned_to_project_library(e, rels)}
        self.props.add_library_project_library("Unassigned", len(elements), 0, False)

        root_context = library_file.by_type("IfcProject")[0]
        hierarchy = tool.Project.get_project_hierarchy(library_file)
        tool.Project.load_project_libraries_to_ui(root_context, hierarchy)
        return {"FINISHED"}


class ChangeLibraryElement(bpy.types.Operator):
    bl_idname = "bim.change_library_element"
    bl_label = "Change Library Element"
    bl_options = {"REGISTER", "UNDO"}
    element_name: bpy.props.StringProperty()
    breadcrumb_type: bpy.props.EnumProperty(items=[(i, i, "") for i in get_args(BreadcrumbType)])
    library_id: bpy.props.IntProperty()

    if TYPE_CHECKING:
        element_name: str
        breadcrumb_type: BreadcrumbType
        library_id: int

    @classmethod
    def poll(cls, context):
        return poll_library_file_loaded(cls, context)

    def execute(self, context):
        self.props = tool.Project.get_project_props()
        self.file = tool.Ifc.get()
        library_file = IfcStore.library_file
        assert library_file
        self.library_file = library_file

        crumb = self.props.library_breadcrumb.add()
        crumb.name = self.element_name
        crumb.breadcrumb_type = self.breadcrumb_type
        if self.breadcrumb_type == "LIBRARY":
            crumb.library_id = self.library_id

        active_project_library = None
        library_elements = None
        project_library_rels = None
        # Reverse to get last library in hierarchy.
        for entry in reversed(self.props.library_breadcrumb):
            if entry.breadcrumb_type == "LIBRARY":
                if entry.library_id == 0:
                    # For unassigned elements.
                    active_project_library = "NO_LIBRARY"
                    project_library_rels = tool.Project.get_project_library_rels(library_file)
                else:
                    active_project_library = library_file.by_id(entry.library_id)
                    library_elements = tool.Project.get_project_library_elements(active_project_library)
                break

        def filter_elements(elements: list[ifcopenshell.entity_instance]) -> list[ifcopenshell.entity_instance]:
            if active_project_library is None:
                return elements
            elif active_project_library == "NO_LIBRARY":
                assert project_library_rels is not None
                return [
                    element
                    for element in elements
                    if not tool.Project.is_element_assigned_to_project_library(element, project_library_rels)
                ]
            else:
                assert library_elements is not None
                return [e for e in elements if e in library_elements]

        self.props.library_elements.clear()

        if self.breadcrumb_type == "LIBRARY":
            hierarchy = tool.Project.get_project_hierarchy(library_file)
            assert active_project_library is not None
            if active_project_library != "NO_LIBRARY" and hierarchy[active_project_library]:
                tool.Project.load_project_libraries_to_ui(active_project_library, hierarchy)

            for appendable_type in sorted(tool.Project.get_appendable_asset_types()):
                elements = library_file.by_type(appendable_type)
                if elements := filter_elements(elements):
                    self.props.add_library_asset_class(appendable_type, len(elements))

        else:  # breadcrumb_type CLASS.
            elements = self.library_file.by_type(self.element_name)
            elements = list(filter_elements(elements))
            ifc_classes_elements: dict[str, list[ifcopenshell.entity_instance]] = defaultdict(list)
            for element in elements:
                ifc_classes_elements[element.is_a()].append(element)

            if len(ifc_classes_elements) == 1 and next(iter(ifc_classes_elements)) == self.element_name:
                for name, ifc_definition_id in sorted(
                    [(self.get_name(e), e.id()) for e in ifc_classes_elements[self.element_name]]
                ):
                    self.add_library_asset(name, ifc_definition_id)
            else:
                for ifc_class in sorted(ifc_classes_elements):
                    if ifc_class == self.element_name:
                        continue
                    self.props.add_library_asset_class(ifc_class, len(ifc_classes_elements[ifc_class]))
                elements_ = ifc_classes_elements[self.element_name]
                for name, ifc_definition_id, ifc_class in sorted(
                    [(self.get_name(e), e.id(), e.is_a()) for e in elements_]
                ):
                    self.add_library_asset(name, ifc_definition_id)

        # Could occur if all elements were assigned to a different library.
        if len(self.props.library_elements) == 0:
            bpy.ops.bim.rewind_library()

        return {"FINISHED"}

    def get_name(self, element: ifcopenshell.entity_instance) -> str:
        attr_name = tool.Project.get_library_element_attr_name(element)
        return getattr(element, attr_name) or "Unnamed"

    def add_library_asset(self, name: str, ifc_definition_id: int) -> None:
        new = self.props.library_elements.add()
        new["name"] = name
        new.ifc_definition_id = ifc_definition_id
        element = self.library_file.by_id(ifc_definition_id)

        # is_declarable.
        project_libraries_exist = bool(
            self.library_file.schema != "IFC2X3" and self.library_file.by_type("IfcProjectLibrary")
        )
        is_declarable = project_libraries_exist and element.is_a("IfcObjectDefinition")
        new.is_declarable = is_declarable

        selected_library = self.props.selected_project_library
        # is_declared.
        if not is_declarable:
            new.is_declared = False
        elif has_context := element.HasContext:
            relating_context: ifcopenshell.entity_instance
            relating_context = has_context[0].RelatingContext
            new.is_declared = relating_context == self.library_file.by_id(int(selected_library))

        # is_appended.
        try:
            if element.is_a("IfcMaterial"):
                next(e for e in self.file.by_type("IfcMaterial") if e.Name == name)
            elif element.is_a("IfcProfileDef"):
                next(e for e in self.file.by_type("IfcProfileDef") if e.ProfileName == name)
            elif element.is_a("IfcPresentationStyle"):
                next(e for e in self.file.by_type(element.is_a()) if e.Name == name)
            else:
                self.file.by_guid(element.GlobalId)
            new.is_appended = True
        except (AttributeError, RuntimeError, StopIteration):
            new.is_appended = False


class RewindLibrary(bpy.types.Operator):
    bl_idname = "bim.rewind_library"
    bl_label = "Rewind Library"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return poll_library_file_loaded(cls, context)

    def execute(self, context):
        self.props = tool.Project.get_project_props()
        total_breadcrumbs = len(self.props.library_breadcrumb)
        if total_breadcrumbs < 2:
            bpy.ops.bim.refresh_library()
            return {"FINISHED"}
        current_element = self.props.library_breadcrumb[total_breadcrumbs - 2]
        element_name = current_element.name
        breadcrumb_type = current_element.breadcrumb_type
        library_id = current_element.library_id
        self.props.library_breadcrumb.remove(total_breadcrumbs - 1)
        self.props.library_breadcrumb.remove(total_breadcrumbs - 2)
        bpy.ops.bim.change_library_element(
            element_name=element_name,
            breadcrumb_type=breadcrumb_type,
            library_id=library_id,
        )
        return {"FINISHED"}


class AssignLibraryDeclaration(bpy.types.Operator):
    bl_idname = "bim.assign_library_declaration"
    bl_label = "Assign Library Declaration"
    bl_description = "Assign element to the active library. If no specific library selected, will assign it to the first library in the file."
    bl_options = {"REGISTER", "UNDO"}
    definition: bpy.props.IntProperty()

    if TYPE_CHECKING:
        definition: int

    @classmethod
    def poll(cls, context):
        return poll_library_file_loaded(cls, context)

    def execute(self, context):
        IfcStore.begin_transaction(self)
        IfcStore.library_file.begin_transaction()
        result = self._execute(context)
        IfcStore.library_file.end_transaction()
        IfcStore.add_transaction_operation(self)
        IfcStore.end_transaction(self)
        return result

    def _execute(self, context):
        props = tool.Project.get_project_props()
        library_file = IfcStore.library_file
        assert library_file

        project_library = library_file.by_id(int(props.selected_project_library))

        ifcopenshell.api.project.assign_declaration(
            library_file,
            definitions=[library_file.by_id(self.definition)],
            relating_context=project_library,
        )

        tool.Project.update_current_library_page()
        return {"FINISHED"}

    def rollback(self, data):
        IfcStore.library_file.undo()

    def commit(self, data):
        IfcStore.library_file.redo()


class UnassignLibraryDeclaration(bpy.types.Operator):
    bl_idname = "bim.unassign_library_declaration"
    bl_label = "Unassign Library Declaration"
    bl_options = {"REGISTER", "UNDO"}
    definition: bpy.props.IntProperty()

    if TYPE_CHECKING:
        definition: int

    @classmethod
    def poll(cls, context):
        return poll_library_file_loaded(cls, context)

    def execute(self, context):
        IfcStore.begin_transaction(self)
        IfcStore.library_file.begin_transaction()
        result = self._execute(context)
        IfcStore.library_file.end_transaction()
        IfcStore.add_transaction_operation(self)
        IfcStore.end_transaction(self)
        return result

    def _execute(self, context):
        props = tool.Project.get_project_props()
        library_file = IfcStore.library_file
        assert library_file

        element = library_file.by_id(self.definition)
        ifcopenshell.api.project.unassign_declaration(
            library_file,
            definitions=[library_file.by_id(self.definition)],
            relating_context=element.HasContext[0].RelatingContext,
        )

        tool.Project.update_current_library_page()
        return {"FINISHED"}

    def rollback(self, data):
        IfcStore.library_file.undo()

    def commit(self, data):
        IfcStore.library_file.redo()


class SaveLibraryFile(bpy.types.Operator):
    bl_idname = "bim.save_library_file"
    bl_label = "Save Library File"

    def execute(self, context):
        IfcStore.library_file.write(IfcStore.library_path)
        self.report({"INFO"}, f"Library saved to {IfcStore.library_path}")
        return {"FINISHED"}


class AppendEntireLibrary(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.append_entire_library"
    bl_label = "Append Entire Library"

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get()

    def _execute(self, context):
        self.file = tool.Ifc.get()
        self.library = IfcStore.library_file

        query = ", ".join(tool.Project.get_appendable_asset_types())
        lib_elements = ifcopenshell.util.selector.filter_elements(self.library, query)
        for element in lib_elements:
            bpy.ops.bim.append_library_element(definition=element.id())
        return {"FINISHED"}


class AppendLibraryElementByQuery(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.append_library_element_by_query"
    bl_label = "Append Library Element By Query"

    query: bpy.props.StringProperty(name="Query")

    if TYPE_CHECKING:
        query: str

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get()

    def _execute(self, context):
        self.file = tool.Ifc.get()
        self.library = IfcStore.library_file

        for element in ifcopenshell.util.selector.filter_elements(self.library, self.query):
            bpy.ops.bim.append_library_element(definition=element.id())
        return {"FINISHED"}

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        self.layout.prop(self, "query")


class AppendLibraryElement(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.append_library_element"
    bl_label = "Append Library Element"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = (
        "Append element to the current project.\n\n"
        "ALT+CLICK to skip reusing materials, profiles, styles based on their name (may result in duplicates)"
    )
    definition: bpy.props.IntProperty()
    prop_index: bpy.props.IntProperty()
    assume_unique_by_name: bpy.props.BoolProperty(name="Assume Unique By Name", default=True, options={"SKIP_SAVE"})

    if TYPE_CHECKING:
        definition: int
        prop_index: int
        assume_unique_by_name: bool

    file: ifcopenshell.file

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Please create or load a project first.")
            return False
        return poll_library_file_loaded(cls, context)

    def invoke(self, context, event):
        if event.type == "LEFTMOUSE" and event.alt:
            self.assume_unique_by_name = False
        return self.execute(context)

    def _execute(self, context):
        self.file = tool.Ifc.get()
        library_file = IfcStore.library_file
        assert library_file
        element = ifcopenshell.api.project.append_asset(
            self.file,
            library=library_file,
            element=library_file.by_id(self.definition),
            assume_asset_uniqueness_by_name=self.assume_unique_by_name,
        )
        if not element:
            return {"FINISHED"}
        if element.is_a("IfcTypeProduct"):
            self.import_type_from_ifc(element, context)
        elif element.is_a("IfcProduct"):
            # NOTE: Non-types are not exposed in UI directly
            # but the code is still used when appending products by query.
            self.import_product_from_ifc(element, context)
            element_type = ifcopenshell.util.element.get_type(element)
            if element_type is not None and tool.Ifc.get_object(element_type) is None:
                self.import_type_from_ifc(element_type, context)
        elif element.is_a("IfcMaterial"):
            self.import_material_from_ifc(element, context)
        elif element.is_a("IfcSurfaceStyle"):
            self.import_presentation_style_from_ifc(element, context)
        else:
            # E.g. other IfcPresentationStyles.
            pass

        try:
            props = tool.Project.get_project_props()
            props.library_elements[self.prop_index].is_appended = True
        except:
            # TODO Remove this terrible code when I refactor this into the core
            pass
        bonsai.bim.handler.refresh_ui_data()
        return {"FINISHED"}

    def import_material_from_ifc(self, element: ifcopenshell.entity_instance, context: bpy.types.Context) -> None:
        self.file = tool.Ifc.get()
        logger = logging.getLogger("ImportIFC")
        ifc_import_settings = import_ifc.IfcImportSettings.factory(context, IfcStore.path, logger)
        ifc_importer = import_ifc.IfcImporter(ifc_import_settings)
        ifc_importer.file = self.file
        self.import_material_styles(element, ifc_importer)

    def import_presentation_style_from_ifc(
        self, style: ifcopenshell.entity_instance, context: bpy.types.Context
    ) -> None:
        self.file = tool.Ifc.get()
        logger = logging.getLogger("ImportIFC")
        ifc_import_settings = import_ifc.IfcImportSettings.factory(context, tool.Ifc.get_path(), logger)
        ifc_importer = import_ifc.IfcImporter(ifc_import_settings)
        ifc_importer.file = self.file
        ifc_importer.create_style(style)

    def import_product_from_ifc(self, element: ifcopenshell.entity_instance, context: bpy.types.Context) -> None:
        self.file = tool.Ifc.get()
        logger = logging.getLogger("ImportIFC")
        ifc_import_settings = import_ifc.IfcImportSettings.factory(context, IfcStore.path, logger)
        ifc_importer = import_ifc.IfcImporter(ifc_import_settings)
        ifc_importer.file = self.file
        ifc_importer.process_context_filter()
        ifc_importer.material_creator.load_existing_materials()
        self.import_materials(element, ifc_importer)
        self.import_styles(element, ifc_importer)
        ifc_importer.create_generic_elements({element})
        ifc_importer.place_objects_in_collections()

    def import_type_from_ifc(self, element: ifcopenshell.entity_instance, context: bpy.types.Context) -> None:
        self.file = tool.Ifc.get()
        logger = logging.getLogger("ImportIFC")
        ifc_import_settings = import_ifc.IfcImportSettings.factory(context, IfcStore.path, logger)

        ifc_importer = import_ifc.IfcImporter(ifc_import_settings)
        ifc_importer.file = self.file
        ifc_importer.process_context_filter()
        ifc_importer.material_creator.load_existing_materials()
        self.import_materials(element, ifc_importer)
        self.import_styles(element, ifc_importer)
        ifc_importer.create_element_type(element)
        ifc_importer.place_objects_in_collections()

    def import_materials(self, element: ifcopenshell.entity_instance, ifc_importer: import_ifc.IfcImporter) -> None:
        for material in ifcopenshell.util.element.get_materials(element):
            if tool.Ifc.get_object_by_identifier(material.id()):
                continue
            self.import_material_styles(material, ifc_importer)

    def import_styles(self, element: ifcopenshell.entity_instance, ifc_importer: import_ifc.IfcImporter) -> None:
        if element.is_a("IfcTypeProduct"):
            representations = element.RepresentationMaps or []
        elif element.is_a("IfcProduct"):
            representations = [element.Representation] if element.Representation else []
        else:
            assert False, element
        for representation in representations or []:
            for element in self.file.traverse(representation):
                if not element.is_a("IfcRepresentationItem") or not element.StyledByItem:
                    continue
                for element2 in self.file.traverse(element.StyledByItem[0]):
                    if element2.is_a("IfcSurfaceStyle") and not tool.Ifc.get_object_by_identifier(element2.id()):
                        ifc_importer.create_style(element2)

    def import_material_styles(
        self,
        material: ifcopenshell.entity_instance,
        ifc_importer: import_ifc.IfcImporter,
    ) -> None:
        if not material.HasRepresentation:
            return
        for element in self.file.traverse(material.HasRepresentation[0]):
            if element.is_a("IfcSurfaceStyle") and not tool.Ifc.get_object_by_identifier(element.id()):
                ifc_importer.create_style(element)


class EditProjectLibrary(bpy.types.Operator):
    bl_idname = "bim.edit_project_library"
    bl_label = "Edit Project Library"
    bl_description = "Apply changes for currently edited library."
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return poll_library_file_loaded(cls, context)

    def execute(self, context):
        IfcStore.begin_transaction(self)
        library_file = IfcStore.library_file
        assert library_file
        library_file.begin_transaction()
        result = self._execute(context)
        library_file.end_transaction()
        IfcStore.add_transaction_operation(self)
        IfcStore.end_transaction(self)
        return result

    def _execute(self, context):
        props = tool.Project.get_project_props()
        library_file = IfcStore.library_file
        assert library_file
        project_library = library_file.by_id(props.editing_project_library_id)
        attributes = bonsai.bim.helper.export_attributes(props.project_library_attributes)
        ifcopenshell.api.attribute.edit_attributes(library_file, project_library, attributes)

        # Update parent library. Tear down the old IfcRelDeclares/IfcRelNests before
        # creating the new one; a library must have exactly one of the two, never both.
        previous_parent_library = tool.Project.get_parent_library(project_library)
        new_parent_library = library_file.by_id(int(props.parent_library))
        if previous_parent_library != new_parent_library:
            if previous_parent_library is not None:
                if previous_parent_library.is_a("IfcProject"):
                    ifcopenshell.api.project.unassign_declaration(
                        library_file, [project_library], previous_parent_library
                    )
                else:
                    ifcopenshell.api.nest.unassign_object(library_file, [project_library])
            if new_parent_library.is_a("IfcProject"):
                ifcopenshell.api.project.assign_declaration(library_file, [project_library], new_parent_library)
            else:
                ifcopenshell.api.nest.assign_object(library_file, [project_library], new_parent_library)

        props.is_editing_project_library = False
        bpy.ops.bim.refresh_library()
        return {"FINISHED"}

    def rollback(self, data):
        IfcStore.library_file.undo()

    def commit(self, data):
        IfcStore.library_file.redo()


class AddProjectLibrary(bpy.types.Operator):
    bl_idname = "bim.add_project_library"
    bl_label = "Add Project Library"
    bl_description = "Add new IfcProjectLibrary to the currently selected library."
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return poll_library_file_loaded(cls, context)

    def execute(self, context):
        IfcStore.begin_transaction(self)
        library_file = IfcStore.library_file
        assert library_file
        library_file.begin_transaction()
        result = self._execute(context)
        library_file.end_transaction()
        IfcStore.add_transaction_operation(self)
        IfcStore.end_transaction(self)
        return result

    def _execute(self, context):
        props = tool.Project.get_project_props()
        library_file = IfcStore.library_file
        assert library_file
        root_context = library_file.by_type("IfcProject")[0]
        project_library = ifcopenshell.api.root.create_entity(library_file, "IfcProjectLibrary")
        ifcopenshell.api.project.assign_declaration(library_file, [project_library], root_context)
        ProjectLibraryData.load()  # Update enum.
        props.selected_project_library = str(project_library.id())
        props.is_editing_project_library = True
        return {"FINISHED"}

    def rollback(self, data):
        IfcStore.library_file.undo()

    def commit(self, data):
        IfcStore.library_file.redo()


class RemoveProjectLibrary(bpy.types.Operator):
    bl_idname = "bim.remove_project_library"
    bl_label = "Remove Project Library"
    bl_description = "Remove the currently selected IfcProjectLibrary."
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return poll_library_file_loaded(cls, context)

    def execute(self, context):
        IfcStore.begin_transaction(self)
        library_file = IfcStore.library_file
        assert library_file
        library_file.begin_transaction()
        result = self._execute(context)
        library_file.end_transaction()
        IfcStore.add_transaction_operation(self)
        IfcStore.end_transaction(self)
        return result

    def _execute(self, context):
        props = tool.Project.get_project_props()
        library_file = IfcStore.library_file
        assert library_file

        project_library = library_file.by_id(int(props.selected_project_library))
        tool.Project.remove_project_library(project_library)

        ProjectLibraryData.load()  # Update enum.
        enum_len = len(ProjectLibraryData.data["project_libraries_enum"])
        if props.is_property_set("selected_project_library"):
            props["selected_project_library"] = min(enum_len - 1, props["selected_project_library"])
        bpy.ops.bim.refresh_library()
        return {"FINISHED"}

    def rollback(self, data):
        IfcStore.library_file.undo()

    def commit(self, data):
        IfcStore.library_file.redo()


class EnableEditingHeader(bpy.types.Operator):
    bl_idname = "bim.enable_editing_header"
    bl_label = "Enable Editing Header"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Edit the IFC header file such as Author, Organization, ..."

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get()

    def execute(self, context):
        self.file = tool.Ifc.get()
        props = tool.Project.get_project_props()
        props.is_editing = True
        header_data = tool.Project.get_header_data()
        props.load_header_data(header_data)
        return {"FINISHED"}


class EditHeader(bpy.types.Operator):
    bl_idname = "bim.edit_header"
    bl_label = "Edit Header"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Save header information"

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get()

    def execute(self, context):
        # NOTE: Though header entities are now generic `entity_instance`
        # we still have a special undo system in place for this operator
        # since general undo system tracks only elements with ids != 0.
        IfcStore.begin_transaction(self)
        self.transaction_data = {}
        self.transaction_data["old"] = self.record_state()
        result = self._execute(context)
        self.transaction_data["new"] = self.record_state()
        IfcStore.add_transaction_operation(self)
        IfcStore.end_transaction(self)
        bonsai.bim.handler.refresh_ui_data()
        return result

    def _execute(self, context):
        self.file = tool.Ifc.get()
        props = tool.Project.get_project_props()
        props.is_editing = True

        self.file.header.file_description.description = (f"ViewDefinition[{props.mvd}]",)
        self.file.header.file_name.author = (props.author_name, props.author_email)
        self.file.header.file_name.organization = (props.organisation_name, props.organisation_email)
        self.file.header.file_name.authorization = props.authorisation
        bpy.ops.bim.disable_editing_header()
        return {"FINISHED"}

    def record_state(self):
        self.file = tool.Ifc.get()
        return {
            "description": self.file.header.file_description.description,
            "author": self.file.header.file_name.author,
            "organisation": self.file.header.file_name.organization,
            "authorisation": self.file.header.file_name.authorization,
        }

    def rollback(self, data):
        file = tool.Ifc.get()
        file.header.file_description.description = data["old"]["description"]
        file.header.file_name.author = data["old"]["author"]
        file.header.file_name.organization = data["old"]["organisation"]
        file.header.file_name.authorization = data["old"]["authorisation"]

    def commit(self, data):
        file = tool.Ifc.get()
        file.header.file_description.description = data["new"]["description"]
        file.header.file_name.author = data["new"]["author"]
        file.header.file_name.organization = data["new"]["organisation"]
        file.header.file_name.authorization = data["new"]["authorisation"]


class DisableEditingHeader(bpy.types.Operator):
    bl_idname = "bim.disable_editing_header"
    bl_label = "Disable Editing Header"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Cancel unsaved header information"

    def execute(self, context):
        props = tool.Project.get_project_props()
        props.is_editing = False
        return {"FINISHED"}


class LoadProject(bpy.types.Operator, IFCFileSelector, ImportHelper):
    bl_idname = "bim.load_project"
    bl_label = "Load Project"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Load an existing IFC project"
    filepath: bpy.props.StringProperty(subtype="FILE_PATH", options={"SKIP_SAVE"})
    filter_glob: bpy.props.StringProperty(default="*.ifc;*.ifczip;*.ifcxml;*.ifcsqlite", options={"HIDDEN"})
    is_advanced: bpy.props.BoolProperty(
        name="Enable Advanced Mode",
        description="Load IFC file with advanced settings. Checking this option will skip loading IFC file and will open advanced load settings",
        default=False,
    )
    use_relative_path: bpy.props.BoolProperty(
        name="Use Relative Path",
        description="Store the IFC project path relative to the .blend file. Requires .blend file to be saved",
        default=False,
    )
    should_start_fresh_session: bpy.props.BoolProperty(
        name="Should Start Fresh Session",
        description="Clear current Blender session before loading IFC. Not supported with 'Use Relative Path' option",
        default=True,
    )
    import_without_ifc_data: bpy.props.BoolProperty(
        name="Import Without IFC Data",
        description=(
            "Import IFC objects as Blender objects without any IFC metadata and authoring capabilities."
            "Can be useful for work with purely IFC geometry"
        ),
        default=False,
    )
    skip_autosave_recovery: bpy.props.BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})
    use_detailed_tooltip: bpy.props.BoolProperty(default=False, options={"HIDDEN"})
    filename_ext = ".ifc"
    skip_recent: bpy.props.BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})

    if TYPE_CHECKING:
        filepath: str
        filter_glob: str
        is_advanced: bool
        use_relative_path: bool
        should_start_fresh_session: bool
        import_without_ifc_data: bool
        skip_autosave_recovery: bool
        use_detailed_tooltip: bool

    @classmethod
    def description(cls, context, properties):
        tooltip = cls.bl_description
        if not properties.use_detailed_tooltip:
            return tooltip

        filepath = properties.filepath
        if not filepath:
            return tooltip
        filepath = Path(filepath)
        tooltip += ".\n"
        if not filepath.exists():
            tooltip += "\nFile does not exist"
            return tooltip

        def get_modified_date(st_mtime: float) -> str:
            mod_time = datetime.datetime.fromtimestamp(st_mtime)

            today = datetime.date.today()
            if mod_time.date() == today:
                return f"Today {mod_time.strftime('%I:%M %p')}"
            elif mod_time.date() == today - datetime.timedelta(days=1):
                return f"Yesterday {mod_time.strftime('%I:%M %p')}"
            return mod_time.strftime("%d %b %Y")

        def get_file_size(size_bytes: float) -> str:
            if size_bytes < 1024 * 1024:  # Less than 1 MiB
                size = size_bytes / 1024
                return f"{size:.0f} KiB"
            else:
                size = size_bytes / (1024 * 1024)
                return f"{size:.1f} MiB"

        extractor = ifcopenshell.util.file.IfcHeaderExtractor(str(filepath))
        header_metadata = extractor.extract()
        if schema := header_metadata.get("schema_name"):
            tooltip += f"\nSchema: {schema}"

        file_stat = filepath.stat()
        tooltip += f"\nModified: {get_modified_date(file_stat.st_mtime)}"
        tooltip += f"\nSize: {get_file_size(file_stat.st_size)}"

        return tooltip

    def check_autosave_recovery(self, context: bpy.types.Context) -> bool:
        if self.skip_autosave_recovery:
            return False
        autosaved_filepath = tool.Autosave.get_newer_autosaved_path(self.get_filepath_abs())
        if not autosaved_filepath:
            return False
        # Fire-and-forget: don't propagate this popup's own RUNNING_MODAL
        # return value up as if *this* operator were running modally too -
        # we never call modal_handler_add() on ourselves, so the window
        # manager would be left tracking a modal operator with no handler,
        # corrupting its operator bookkeeping until it crashes later when
        # the (real) popup modal handler is closed.
        bpy.ops.bim.load_autosaved_recovery_popup(
            "INVOKE_DEFAULT",
            original_filepath=str(self.get_filepath_abs()),
            autosaved_filepath=autosaved_filepath,
            is_advanced=self.is_advanced,
            use_relative_path=self.use_relative_path,
            should_start_fresh_session=self.should_start_fresh_session,
            import_without_ifc_data=self.import_without_ifc_data,
        )
        return True

    def execute(self, context):
        if self.check_autosave_recovery(context):
            return {"FINISHED"}

        if (
            tool.Blender.get_addon_preferences().save_metadata_blend_file
            and self.should_start_fresh_session
            and not self.is_advanced
        ):
            filepath = self.get_filepath()

            # First, load the IFC file temporarily to check for metadata document
            temp_ifc = None
            has_metadata_doc = False
            try:
                temp_ifc = ifcopenshell.open(str(filepath))
                for doc in temp_ifc.by_type("IfcDocumentInformation"):
                    if getattr(doc, "Scope", None) == "BLEND_METADATA":
                        has_metadata_doc = True
                        break
            except:
                pass
            finally:
                temp_ifc = None

            if has_metadata_doc:
                suffix = tool.Blender.get_addon_preferences().metadata_blend_file_suffix
                if str(filepath).lower().endswith(".ifc"):
                    metadata_path = Path(str(filepath)[:-4] + suffix)
                else:
                    metadata_path = Path(str(filepath) + suffix)
                if metadata_path.exists() and metadata_path.is_file():
                    try:
                        bpy.ops.bim.load_blend_metadata_and_ifc(filepath=filepath)
                        self.report({"INFO"}, f"Loaded metadata file: {metadata_path.name}")
                        return {"FINISHED"}
                    except Exception as e:
                        self.report({"WARNING"}, f"Failed to load metadata file, using regular load: {e}")

        @persistent
        def load_handler(*args):
            bpy.app.handlers.load_post.remove(load_handler)
            self.finish_loading_project(context)

        if self.use_relative_path:
            self.should_start_fresh_session = False

        if self.should_start_fresh_session:
            # WARNING: wm.read_homefile clears context which could lead to some
            # operators to fail:
            # https://blender.stackexchange.com/a/282558/135166
            # So we continue using the load_post handler thats triggered when
            # context is already restored
            bpy.app.handlers.load_post.append(load_handler)
            bpy.ops.wm.read_homefile()
            return {"FINISHED"}
        else:
            return self.finish_loading_project(context)

    def finish_loading_project(self, context: bpy.types.Context) -> set["rna_enums.OperatorReturnItems"]:
        try:
            filepath = self.get_filepath()
            if not self.is_existing_ifc_file():
                self.report({"ERROR"}, f"Couldn't find IFC file: '{filepath}'.")
                return {"FINISHED"}

            if self.should_start_fresh_session and tool.Blender.is_default_scene():
                for obj in bpy.data.objects:
                    bpy.data.objects.remove(obj)

            # To be safe from any accidental IFC data in the previous session.
            if not self.is_advanced and not self.should_start_fresh_session:
                shader_assignments = self._save_shader_assignments()
                # diana-bonsai-fork 2026-12-10 (Martin): loaded links stay loaded, with their settings.
                kept_link_empties = tool.Project.remember_links_for_reload()
                # Record names before converting so we can remove the leftover Blender
                # objects/collections after — prevents .001 duplicates when reloading.
                ifc_obj_names = {
                    obj.name
                    for obj in bpy.data.objects
                    if not obj.library and tool.Blender.get_object_bim_props(obj).ifc_definition_id
                } - kept_link_empties
                ifc_col_names = {
                    col.name
                    for col in bpy.data.collections
                    if not col.library
                    and any(
                        col.name.startswith(p)
                        for p in ("IfcProject/", "IfcSite/", "IfcBuilding/", "IfcBuildingStorey/", "IfcSpace/")
                    )
                }
                # Rescue clipping plane objects before removing IFC collections.
                # Clip plane objects are plain Blender meshes (no ifc_definition_id)
                # so they survive the object-delete loop, but they can be inside a
                # storey collection that we're about to remove — which would orphan
                # them and make them invisible. Re-link them to the scene root first.
                scene_root = bpy.context.scene.collection
                for cp in tool.Project.get_project_props().clipping_planes:
                    if cp.obj and not cp.obj.library:
                        try:
                            scene_root.objects.link(cp.obj)
                        except RuntimeError:
                            pass  # already in scene root

                bpy.ops.bim.convert_to_blender()
                # fork: perf 2026-12-16, one batch_remove instead of a remove() per object (each single remove
                # rescans the whole file for users, like UnloadLink before its fix), and the old host meshes go
                # too: before, every reload left them orphaned in memory (renamed "<name>.old" by the importer).
                old_objs = [o for o in bpy.data.objects if not o.library and o.name in ifc_obj_names]
                old_meshes = {o.data for o in old_objs if o.type == "MESH" and o.data and not o.data.library}
                old_cols = [c for c in bpy.data.collections if not c.library and c.name in ifc_col_names]
                bpy.data.batch_remove(old_objs + old_cols)
                bpy.data.batch_remove([m for m in old_meshes if m.users == 0])

            tool.Ifc.set_path(filepath)
            if not tool.Ifc.get():
                self.report(
                    {"ERROR"},
                    f"Error loading IFC file from filepath '{filepath}'. See logs above in the system console for the details.",
                )
                return {"CANCELLED"}
            if not tool.Ifc.get().by_type("IfcProject"):
                self.report(
                    {"ERROR"},
                    "This file contains no IfcProject. It is likely an IFC project library — "
                    "load it via Project Setup → Project Library → Select Library File instead.",
                )
                IfcStore.purge()
                return {"CANCELLED"}
            props = tool.Project.get_project_props()
            props.is_loading = True
            props.total_elements = len(tool.Ifc.get().by_type("IfcElement"))
            props.use_relative_project_path = self.use_relative_path

            metadata_doc = tool.Project.get_metadata_document_information()
            props.should_save_metadata_for_this_file = metadata_doc is not None

            tool.Blender.register_toolbar()
            if not self.skip_recent:
                tool.Project.add_recent_ifc_project(self.get_filepath_abs())

            if self.is_advanced:
                pass
            elif len(tool.Ifc.get().by_type("IfcElement")) > 30000:
                self.report({"WARNING"}, "Warning: large model. Please review advanced settings to continue.")
            else:
                bpy.ops.bim.load_project_elements()
                if self.import_without_ifc_data:
                    bpy.ops.bim.convert_to_blender()
                elif not self.should_start_fresh_session:
                    self._restore_shader_assignments(shader_assignments)
                    # Recompute clip planes — plane objects may have been deleted
                    # during the reload, leaving the viewport clipping with no
                    # object to reference. refresh_clipping_planes disables clip
                    # planes automatically when the planes list becomes empty.
                    # diana-bonsai-fork audit 2026-12-15: only if not already running - each reload
                    # used to add one more refresh modal, all of them working on every event.
                    try:
                        if not RefreshClippingPlanes.is_running:
                            bpy.ops.bim.refresh_clipping_planes("INVOKE_DEFAULT")
                    except Exception:
                        pass
        except:
            bonsai.last_error = traceback.format_exc()
            raise
        # Clear the blend warning and update stored timestamp after a successful reload.
        ifc = tool.Ifc.get()
        if ifc:
            bim_props = tool.Blender.get_bim_props()
            bim_props.ifc_timestamp = ifc.header.file_name.time_stamp if ifc.header.file_name else ""
            bim_props.has_blend_warning = False
        tool.Autosave.reset_timer()
        return {"FINISHED"}

    def invoke(self, context, event):
        if self.filepath:
            if self.check_autosave_recovery(context):
                return {"FINISHED"}
            return self.execute(context)
        return ImportHelper.invoke(self, context, event)

    def draw(self, context):
        if self.use_relative_path:
            self.should_start_fresh_session = False
        self.layout.prop(self, "is_advanced")
        self.layout.prop(self, "should_start_fresh_session")
        self.layout.prop(self, "import_without_ifc_data")
        IFCFileSelector.draw(self, context)

    def _save_shader_assignments(self) -> dict:
        ifc = tool.Ifc.get()
        if not ifc:
            return {}
        assignments = {}
        for obj in bpy.data.objects:
            if obj.library or not obj.data:
                continue
            props = tool.Blender.get_object_bim_props(obj)
            if not props.ifc_definition_id:
                continue
            try:
                element = ifc.by_id(props.ifc_definition_id)
                global_id = getattr(element, "GlobalId", None)
                if not global_id:
                    continue
                # Only save materials that are custom (not IFC-backed surface styles).
                # IFC-backed materials (ifc_definition_id != 0) are recreated correctly
                # by load_project_elements and don't need saving.
                mats = []
                has_custom = False
                for m in obj.data.materials:
                    if m is None:
                        mats.append("")
                    elif tool.Style.get_material_style_props(m).ifc_definition_id == 0:
                        mats.append(m.name)
                        has_custom = True
                    else:
                        mats.append("")  # placeholder — will be restored from IFC
                uvs = {}
                for uv_layer in obj.data.uv_layers:
                    uvs[uv_layer.name] = [list(loop.uv) for loop in uv_layer.data]
                if has_custom or uvs:
                    assignments[global_id] = {
                        "materials": mats,
                        "uvs": uvs,
                        "loop_count": len(obj.data.loops) if hasattr(obj.data, "loops") else 0,
                    }
            except Exception:
                continue
        return assignments

    def _restore_shader_assignments(self, assignments: dict) -> None:
        if not assignments:
            return
        ifc = tool.Ifc.get()
        if not ifc:
            return
        restored = skipped_uvs = 0
        seen_meshes = set()
        for obj in bpy.data.objects:
            if obj.library or not obj.data:
                continue
            if id(obj.data) in seen_meshes:
                continue
            props = tool.Blender.get_object_bim_props(obj)
            if not props.ifc_definition_id:
                continue
            try:
                element = ifc.by_id(props.ifc_definition_id)
                global_id = getattr(element, "GlobalId", None)
                if not global_id or global_id not in assignments:
                    continue
                saved = assignments[global_id]
                saved_mats = saved.get("materials", [])
                while len(obj.data.materials) < len(saved_mats):
                    obj.data.materials.append(None)
                for i, name in enumerate(saved_mats):
                    if not name:
                        continue
                    mat = bpy.data.materials.get(name)
                    if mat:
                        obj.data.materials[i] = mat
                saved_uvs = saved.get("uvs", {})
                cur_loops = len(obj.data.loops) if hasattr(obj.data, "loops") else 0
                if saved_uvs and cur_loops == saved.get("loop_count", -1):
                    for uv_name, uv_data in saved_uvs.items():
                        if uv_name not in obj.data.uv_layers:
                            obj.data.uv_layers.new(name=uv_name)
                        uv_layer = obj.data.uv_layers[uv_name]
                        for loop, uv in zip(uv_layer.data, uv_data):
                            loop.uv = uv
                elif saved_uvs:
                    skipped_uvs += 1
                seen_meshes.add(id(obj.data))
                restored += 1
            except Exception:
                continue
        print(f"[SHADER RESTORE] Restored {restored} objects, skipped UVs for {skipped_uvs} (geometry changed)")


class ClearRecentIFCProjects(bpy.types.Operator):
    bl_idname = "bim.clear_recent_ifc_projects"
    bl_label = "Clear Recent IFC Projects List"
    bl_options = {"REGISTER"}

    def execute(self, context):
        tool.Project.clear_recent_ifc_projects()
        return {"FINISHED"}


class RevertProject(bpy.types.Operator, IFCFileSelector):
    bl_idname = "bim.revert_project"
    bl_label = "Revert IFC Project"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Revert to a fresh session discarding all unsaved changes"

    @classmethod
    def poll(cls, context):
        props = tool.Blender.get_bim_props()
        if not props.ifc_file:
            cls.poll_message_set("IFC project need to be loaded and saved on the disk.")
            return False
        return True

    def execute(self, context):
        props = tool.Blender.get_bim_props()
        bpy.ops.bim.load_project(should_start_fresh_session=True, filepath=props.ifc_file)
        return {"FINISHED"}


class LoadProjectElements(bpy.types.Operator):
    bl_idname = "bim.load_project_elements"
    bl_label = "Load Project Elements"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        self.props = tool.Project.get_project_props()
        self.file = tool.Ifc.get()
        start = time.time()
        logger = logging.getLogger("ImportIFC")
        path_log = tool.Blender.get_data_dir_path("process.log")
        if not os.access(path_log.parent, os.W_OK):
            path_log = os.path.join(
                tempfile.mkdtemp(dir=tool.Blender.get_addon_preferences().tmp_dir or None), "process.log"
            )
        # fork: perf rank 7 - only Bonsai's ImportIFC/ExportIFC loggers write process.log (INFO+), the root logger
        # stays as it was (basicConfig put it at DEBUG and every library's debug output went to the file).
        from bonsai.bim import process_log

        process_log.setup(path_log)
        props = tool.Blender.get_bim_props()
        settings = import_ifc.IfcImportSettings.factory(context, props.ifc_file, logger)
        settings.has_filter = self.props.filter_mode != "NONE"
        settings.should_filter_spatial_elements = self.props.should_filter_spatial_elements
        if self.props.filter_mode == "DECOMPOSITION":
            settings.elements = self.get_decomposition_elements()
        elif self.props.filter_mode == "IFC_CLASS":
            settings.elements = self.get_ifc_class_elements()
        elif self.props.filter_mode == "IFC_TYPE":
            settings.elements = self.get_ifc_type_elements()
        elif self.props.filter_mode == "WHITELIST":
            settings.elements = self.get_whitelist_elements()
        elif self.props.filter_mode == "BLACKLIST":
            settings.elements = self.get_blacklist_elements()
        settings.logger.info("Starting import")
        ifc_importer = import_ifc.IfcImporter(settings)
        ifc_importer.execute()
        settings.logger.info("Import finished in {:.2f} seconds".format(time.time() - start))
        print("Import finished in {:.2f} seconds".format(time.time() - start))
        props = tool.Project.get_project_props()
        props.is_loading = False

        # Stash elements the kernel skipped opening cuts on (HasOpenings > void_limit).
        # The Project panel banner offers the user a one-click recut.
        props.pending_opening_recut.clear()
        if ifc_importer.gross_elements:
            for element in ifc_importer.gross_elements:
                item = props.pending_opening_recut.add()
                item.ifc_definition_id = element.id()
            self.report(
                {"WARNING"},
                f"{len(ifc_importer.gross_elements)} element(s) had too many openings and were loaded without cuts. "
                f"Apply manually from the Project panel.",
            )

        props.pending_array_repair.clear()
        if ifc_importer.broken_arrays:
            for element in ifc_importer.broken_arrays:
                item = props.pending_array_repair.add()
                item.ifc_definition_id = element.id()
            self.report(
                {"WARNING"},
                f"{len(ifc_importer.broken_arrays)} array parent(s) reference missing child GUIDs. "
                f"Inspect from the Project panel.",
            )

        tool.Project.load_default_thumbnails()
        tool.Project.set_default_context()
        tool.Project.set_default_modeling_dimensions()
        tool.Root.reload_grid_decorator()
        # fork: line weights saved in the IFC came back only with a .blend; without one every drawing got the defaults
        bpy.ops.bim.load_layer_styles_from_ifc()
        # fork: Blocks are stored in the IFC as groups; rebuild their anchors and tags.
        try:
            from bonsai.bim.module.block import ifc_store as block_ifc_store

            block_ifc_store.on_project_loaded()
        except Exception as error:
            self.report({"WARNING"}, f"Blocks could not be restored from the IFC: {error}")
        bonsai.bim.handler.refresh_ui_data()
        for screen in bpy.data.screens:
            for area in screen.areas:
                if area.type == "VIEW_3D":
                    bonsai.bim.handler.viewport_shading_changed_callback(area)
        return {"FINISHED"}

    def get_decomposition_elements(self) -> set[ifcopenshell.entity_instance]:
        containers: set[ifcopenshell.entity_instance] = set()
        for filter_category in self.props.filter_categories:
            if not filter_category.is_selected:
                continue
            container = self.file.by_id(filter_category.ifc_definition_id)
            while container:
                containers.add(container)
                container = ifcopenshell.util.element.get_aggregate(container)
                if self.file.schema == "IFC2X3" and container.is_a("IfcProject"):
                    container = None
                elif self.file.schema != "IFC2X3" and container.is_a("IfcContext"):
                    container = None
        elements: set[ifcopenshell.entity_instance] = set()
        for container in containers:
            for rel in container.ContainsElements:
                elements.update(rel.RelatedElements)
        self.append_decomposed_elements(elements)
        return elements

    def append_decomposed_elements(self, elements: set[ifcopenshell.entity_instance]) -> None:
        decomposed_elements: set[ifcopenshell.entity_instance] = set()
        for element in elements:
            if element.IsDecomposedBy:
                for subelement in element.IsDecomposedBy[0].RelatedObjects:
                    decomposed_elements.add(subelement)
            # IfcSurfaceFeature (e.g. road markings) adhere to a host element
            # via IfcRelAdheresToElement, a [1:1] hierarchical relationship in
            # the same family as aggregation, containment and nesting (IFC4.3).
            for rel in getattr(element, "HasSurfaceFeatures", ()):
                decomposed_elements.update(rel.RelatedSurfaceFeatures)
        if decomposed_elements:
            self.append_decomposed_elements(decomposed_elements)
        elements.update(decomposed_elements)

    def get_ifc_class_elements(self) -> set[ifcopenshell.entity_instance]:
        elements: set[ifcopenshell.entity_instance] = set()
        for filter_category in self.props.filter_categories:
            if not filter_category.is_selected:
                continue
            elements.update(self.file.by_type(filter_category.name, include_subtypes=False))
        return elements

    def get_ifc_type_elements(self) -> set[ifcopenshell.entity_instance]:
        elements: set[ifcopenshell.entity_instance] = set()
        for filter_category in self.props.filter_categories:
            if not filter_category.is_selected:
                continue
            elements.update(ifcopenshell.util.element.get_types(self.file.by_id(filter_category.ifc_definition_id)))
        return elements

    def get_whitelist_elements(self) -> set[ifcopenshell.entity_instance]:
        return set(ifcopenshell.util.selector.filter_elements(self.file, self.props.filter_query))

    def get_blacklist_elements(self) -> set[ifcopenshell.entity_instance]:
        return set(self.file.by_type("IfcElement")) - set(
            ifcopenshell.util.selector.filter_elements(self.file, self.props.filter_query)
        )


class ToggleFilterCategories(bpy.types.Operator):
    bl_idname = "bim.toggle_filter_categories"
    bl_label = "Toggle Filter Categories"
    bl_options = {"REGISTER", "UNDO"}
    should_select: bpy.props.BoolProperty(name="Should Select", default=True)

    if TYPE_CHECKING:
        should_select: bool

    def execute(self, context):
        props = tool.Project.get_project_props()
        for filter_category in props.filter_categories:
            filter_category.is_selected = self.should_select
        return {"FINISHED"}


class LinkIfc(bpy.types.Operator, ImportHelper, tool.Ifc.Operator):
    bl_idname = "bim.link_ifc"
    bl_label = "Link IFC"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Reference in a read-only IFC model in the background"

    files: bpy.props.CollectionProperty(name="Files", type=bpy.types.OperatorFileListElement)
    directory: bpy.props.StringProperty(subtype="DIR_PATH")
    filter_glob: bpy.props.StringProperty(default="*.ifc", options={"HIDDEN"})
    use_relative_path: bpy.props.BoolProperty(
        name="Use Relative Path",
        description="Whether to store linked model path relative to the currently opened IFC file.",
        default=True,
    )
    use_cache: bpy.props.BoolProperty(name="Use Cache", default=True)
    query: bpy.props.StringProperty(
        name="Query",
        description=(
            "Custom selector query to use to load element from a linked model. E.g. 'IfcElement'.\n\n"
            "Default query - IfcElement, but excluding IfcProxy, IfcSpatialStructureElement, IfcSpatialElement, IfcFeatureElement."
        ),
    )
    detect_pipe_duct_profiles: bpy.props.BoolProperty(
        name="Detect Pipe/Duct Profiles",
        description="Scan the link for circular/rectangular pipe and duct cross-sections so BMeasure can snap to their center — costs extra time on load for MEP-heavy files (roughly doubles it), off by default, turn on when you need it",
        default=False,
    )

    filename_ext = ".ifc"

    if TYPE_CHECKING:
        filepath: str
        files: list[bpy.types.OperatorFileListElement]
        directory: str
        filter_glob: str
        use_relative_path: bool
        use_cache: bool
        query: str
        detect_pipe_duct_profiles: bool

    def draw(self, context):
        assert self.layout
        pprops = tool.Project.get_project_props()
        row = self.layout.row()
        row.prop(self, "use_relative_path")
        row = self.layout.row()
        row.prop(self, "use_cache")
        row = self.layout.row()
        row.label(text="False Origin Mode:")
        row = self.layout.row()
        row.prop(pprops, "false_origin_mode", text="")
        if pprops.false_origin_mode == "AUTOMATIC":
            self.layout.prop(pprops, "false_origin_keep_height")
        if pprops.false_origin_mode == "MANUAL":
            row = self.layout.row()
            row.prop(pprops, "false_origin")
            row = self.layout.row()
            row.prop(pprops, "project_north")
        self.layout.prop(self, "query", placeholder="IfcElement")
        self.layout.prop(self, "detect_pipe_duct_profiles")

    def _execute(self, context):
        start = time.time()
        files = [f.name for f in self.files] if self.files else [self.filepath]

        if not files or all(not f or not f.strip() for f in files):
            self.report({"ERROR"}, "No file selected")
            return {"CANCELLED"}

        existing_links = tool.Project.get_linked_models_documents() if tool.Ifc.get() else {}
        for filename in files:
            if not filename or not filename.strip():
                continue
            filepath = Path(self.directory) / filename
            if bpy.data.filepath and filepath.samefile(bpy.data.filepath):
                self.report({"INFO"}, "Can't link the current .blend file")
                continue
            props = tool.Project.get_project_props()
            filepath = tool.Ifc.get_uri(filepath, use_relative_path=self.use_relative_path)

            new = props.links.add()
            if tool.Ifc.get():
                if not (document := existing_links.get(filepath)):
                    document = ifcopenshell.api.document.add_information(tool.Ifc.get())
                    document.Name = Path(filepath).name
                    document.Scope = "LINKED_MODEL"
                reference = ifcopenshell.api.document.add_reference(tool.Ifc.get(), information=document)
                reference[1] = ",".join([str(o) for o in np.eye(4).flatten().tolist()])
                reference.Location = filepath.replace("\\", "/")
                new.ifc_definition_id = reference.id()
            new.name = filepath
            new.filepath = filepath
            new.query = self.query
            new.detect_pipe_duct_profiles = self.detect_pipe_duct_profiles
            bpy.ops.bim.load_link(
                link_index=-1,
                use_cache=self.use_cache,
                query=self.query,
                detect_pipe_duct_profiles=self.detect_pipe_duct_profiles,
            )
            # diana-bonsai-fork: a model can lie far from where one looks
            link_in_view.look_at(context, tool.Project.get_link_empty_handle(props.links[-1]))


class UnlinkIfc(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.unlink_ifc"
    bl_label = "Unlink IFC"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Remove the selected file from the link list"

    link_index: bpy.props.IntProperty(name="Link Index")

    if TYPE_CHECKING:
        link_index: int

    def _execute(self, context):
        props = tool.Project.get_project_props()
        if self.link_index >= len(props.links):
            self.report({"ERROR"}, "Invalid link index")
            return {"CANCELLED"}
        link = props.links[self.link_index]
        bpy.ops.bim.unload_link(link_index=self.link_index)
        if tool.Ifc.get() and (reference := tool.Project.get_link_reference(link)) is not None:  # fork: stale id
            document = tool.Document.get_reference_document(reference)
            ifcopenshell.api.document.remove_reference(tool.Ifc.get(), reference)
            if document and not tool.Document.get_document_references(document):
                ifcopenshell.api.document.remove_information(tool.Ifc.get(), document)
        props.links.remove(self.link_index)


class UnloadLink(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.unload_link"
    bl_label = "Unload Link"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Unload the selected linked file"

    link_index: bpy.props.IntProperty(name="Link Index")

    if TYPE_CHECKING:
        link_index: int

    def _execute(self, context):
        props = tool.Project.get_project_props()
        if self.link_index >= len(props.links):
            self.report({"ERROR"}, "Invalid link index")
            return {"CANCELLED"}
        link = props.links[self.link_index]
        if obj := tool.Project.get_link_empty_handle(link):
            collection = obj.instance_collection
            library = collection.library if collection else None
            link_storeys.forget(obj)  # fork
            tool.Ifc.unlink(obj=obj)
            bpy.data.objects.remove(obj)
            # diana-bonsai-fork: the same IFC linked twice shares one library - keep it while
            # another link's handle still shows a collection from it.
            if library and any(
                o.instance_collection and o.instance_collection.library == library
                for o in bpy.data.objects
                if o.library is None
            ):
                library = None
            if library:
                # Remove ALL data blocks from this library so nothing lingers in the outliner.
                # One batch_remove instead of a remove() per block: each single remove
                # rescans the whole file for users (~25 ms each with big links loaded),
                # which made unloading a 1700-object link take a minute; the batch
                # does one pass (0.2 s).
                bpy.data.batch_remove(
                    [
                        b
                        for collection in (bpy.data.objects, bpy.data.collections, bpy.data.meshes, bpy.data.materials)
                        for b in collection
                        if b.library == library
                    ]
                )
                bpy.data.libraries.remove(library)
        link.is_loaded = False
        ProjectDecorator.uninstall()


def build_link_cache_command(
    filepath: Path, tmp_blend_filepath: Path, query: str, detect_pipe_duct_profiles: bool
) -> list[str]:
    """Command line for a background Blender that builds a link's cache (.cache.blend at
    tmp_blend_filepath, plus .cache.sqlite/.cache.json/.cache.storeys.json next to the IFC).
    Used by LoadLink (waits for it) and by link_jobs (runs it in the background)."""
    pprops = tool.Project.get_project_props()
    gprops = tool.Georeference.get_georeference_props()
    # Wall-clock time just before the spawn, baked into the script so the
    # child can report how long its own startup took.
    spawn_time = time.time()
    # fork: Lean link cache (lean_links.py): as this IFC's cache is now, or a pending Lean switch.
    from bonsai.bim.module.project import lean_links

    lean = lean_links.wanted(filepath)

    code = f"""
import bpy
import sys
import time

def run():
    print(f"[Bonsai] Background Blender ready after {{time.time() - {spawn_time!r}:.1f}}s (startup + Bonsai registration)", flush=True)
    import bonsai.tool as tool
    gprops = tool.Georeference.get_georeference_props()
    # Our model origin becomes their host model origin
    gprops.has_blender_offset = {gprops.has_blender_offset}
    gprops.blender_offset_x = "{gprops.blender_offset_x}"
    gprops.blender_offset_y = "{gprops.blender_offset_y}"
    gprops.blender_offset_z = "{gprops.blender_offset_z}"
    gprops.blender_x_axis_abscissa = "{gprops.blender_x_axis_abscissa}"
    gprops.blender_x_axis_ordinate = "{gprops.blender_x_axis_ordinate}"
    pprops = tool.Project.get_project_props()
    pprops.distance_limit = {pprops.distance_limit}
    pprops.false_origin_mode = "{pprops.false_origin_mode}"
    pprops.false_origin_keep_height = {pprops.false_origin_keep_height}
    pprops.false_origin = "{pprops.false_origin}"
    pprops.project_north = "{pprops.project_north}"
    # Use absolute path to be safe from cwd changes.
    try:
        bpy.ops.bim.load_linked_project(
            filepath=r"{str(filepath)}",
            query={repr(query)},
            detect_pipe_duct_profiles={detect_pipe_duct_profiles},
        )
    except RuntimeError as e:
        # Operator failed (returned CANCELLED with error report)
        print(f"Failed to load linked project: {{e}}")
        sys.exit(1)
    # Storey elevations for the N-panel storey sync, from the IFC that is open here anyway.
    # Optional: a failure only means the first storey toggle reads the raw IFC instead.
    try:
        from pathlib import Path
        from bonsai.bim.module.spatial.operator import write_link_storey_sidecar
        if (link_ifc := tool.Ifc.get()) is not None:
            write_link_storey_sidecar(Path(r"{str(filepath)}"), link_ifc)
            print("[Bonsai] Wrote storey elevation cache", flush=True)
    except Exception as e:
        print(f"[Bonsai] Storey elevation cache skipped: {{e}}", flush=True)
    # fork: Lean link cache (lean_links.py): merge the link's objects before saving; records the setting.
    try:
        from bonsai.bim.module.project import lean_links
        lean_links.worker_step(r"{str(filepath)}", {lean!r})
    except Exception as e:
        print(f"[Bonsai] Lean link step skipped: {{e}}", flush=True)
    # Use str instead of as_posix to avoid issues with Windows shared paths.
    print("[Bonsai] Saving link cache .blend...", flush=True)
    t = time.time()
    bpy.ops.wm.save_as_mainfile(filepath=r"{str(tmp_blend_filepath)}")
    print(f"[Bonsai] Saved link cache in {{time.time() - t:.1f}}s", flush=True)
    # diana-bonsai-fork: the link's simplified navigation model, made once per link version from the
    # objects made here (nav_sidecar.py). Optional: without it, the user's Blender makes it in the background.
    try:
        from bonsai.bim.module.project import nav_sidecar
        nav_sidecar.write_from_objects(
            bpy.data.objects, nav_sidecar.sidecar_for_ifc(r"{str(filepath)}"), r"{str(tmp_blend_filepath)}"
        )
    except Exception as e:
        print(f"[Bonsai] Simplified navigation model skipped: {{e}}", flush=True)
    # fork: Link Check data and the element fingerprint for the change report (link_check.py). Optional.
    try:
        from bonsai.bim.module.project import link_check
        link_check.write_worker_sidecars(
            r"{str(filepath)}", tool.Ifc.get(), bpy.data.objects, r"{str(tmp_blend_filepath)}"
        )
    except Exception as e:
        print(f"[Bonsai] Link Check data skipped: {{e}}", flush=True)

try:
    run()
except Exception as e:
    import traceback
    traceback.print_exc()
    exit(1)
    """

    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as temp_file:
        temp_file.write(code)
    return [
        bpy.app.binary_path,
        "-b",
        # Explicitly ask to enable Bonsai for this Blender instance
        # as Bonsai may be just enabled and user preferences are not saved.
        "--addons",
        tool.Blender.get_blender_addon_package_name(),
        "--python",
        temp_file.name,
        "--python-exit-code",
        "1",
    ]


def _reapply_link_state_after_load(link: "Link", empty: bpy.types.Object, collection: bpy.types.Collection) -> None:
    """diana-bonsai-fork: a (re)load makes a new handle and library, which start visible, solid,
    selectable, white and with every storey shown. Give back what the user set: the Links panel's
    Hidden / Wireframe / Not selectable, the Override Link Colors colour, and the link storeys of
    host storeys that are hidden (sync_linked_storeys only reacts to changes)."""
    try:
        if link.is_wireframe or not link.is_selectable:
            display_type = "WIRE" if link.is_wireframe else "TEXTURED"
            for c in [collection, *collection.children_recursive]:
                if not link.is_selectable:
                    c.hide_select = True
                if link.is_wireframe:
                    for obj in c.objects:
                        if "IfcOpeningElement" not in obj.name:
                            obj.display_type = display_type
            if link.is_wireframe:
                empty.display_type = display_type
            if not link.is_selectable:
                empty.hide_select = True
        if link.is_hidden and bpy.context.view_layer.objects.get(empty.name):
            empty.hide_set(True)
    except Exception as e:
        print(f"[Bonsai] Re-applying the link's Links-panel state failed: {e!r}")
    try:
        clash_props = tool.Clash.get_clash_props()
        if clash_props.use_link_color_override:
            from bonsai.bim.module.clash.prop import _sync_link_color_overrides

            _sync_link_color_overrides(clash_props)
            item = next((o for o in clash_props.link_color_overrides if o.name == link.name), None)
            if item and item.enabled:
                empty.color = (item.color[0], item.color[1], item.color[2], 1.0)
    except Exception as e:
        print(f"[Bonsai] Re-applying the link colour override failed: {e!r}")
    try:
        from bonsai.bim.module.spatial.operator import sync_hidden_storeys_to_links

        sync_hidden_storeys_to_links([link])
    except Exception as e:
        print(f"[Bonsai] Re-applying hidden storeys to the link failed: {e!r}")


class LoadLink(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.load_link"
    bl_label = "Load Link"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Load the selected file"

    link_index: bpy.props.IntProperty(name="Link Index")
    use_cache: bpy.props.BoolProperty(name="Use Cache", default=True)
    query: bpy.props.StringProperty()
    detect_pipe_duct_profiles: bpy.props.BoolProperty(name="Detect Pipe/Duct Profiles", default=False)

    if TYPE_CHECKING:
        link_index: int
        use_cache: bool
        query: str
        detect_pipe_duct_profiles: bool

    def _execute(self, context):
        self.link = tool.Project.get_project_props().links[self.link_index]
        if not bpy.app.background:
            # diana-bonsai-fork 2026-12-09: a link being rebuilt in the background loads when its new
            # cache is ready; loading now would read the files the worker is rewriting.
            from bonsai.bim.module.project.link_jobs import LinkJobs

            if LinkJobs.request_load(self.link.filepath):
                self.report({"INFO"}, f"'{self.link.name}' is being reloaded in the background; it loads when ready")
                return {"FINISHED"}
        # Fall back to the Link's stored query/flag so callers that omit them
        # still replay the settings the link was created with.
        if not self.query and self.link.query:
            self.query = self.link.query
        if not self.properties.is_property_set("detect_pipe_duct_profiles"):
            self.detect_pipe_duct_profiles = self.link.detect_pipe_duct_profiles
        filepath = Path(tool.Ifc.resolve_uri(self.link.filepath))
        if not filepath.exists():
            self.report({"ERROR"}, f"File does not exist: '{filepath}'")
            return {"CANCELLED"}
        self.filepath_ = filepath
        if filepath.suffix.lower().endswith(".ifc"):
            return self.link_ifc()

    def link_blend(self, filepath: Path) -> None:
        with bpy.data.libraries.load(str(filepath), link=True) as (data_from, data_to):
            data_to.collections = [c for c in data_from.collections if "IfcProject" in c]

        # Find the linked root collection (sub-collections are implicit dependencies and also appear in bpy.data.collections)
        for collection in bpy.data.collections:
            if not collection.library:
                continue
            if Path(bpy.path.abspath(collection.library.filepath)) != filepath:
                continue
            if "IfcProject" not in collection.name:
                continue
            # Create unique empty instance for this link
            empty_name = collection.name
            empty = bpy.data.objects.new(empty_name, None)
            empty.instance_type = "COLLECTION"
            empty.instance_collection = collection
            empty.matrix_world = tool.Project.calculate_link_matrix(self.link)

            tool.Project.set_link_empty_handle(self.link, empty)
            assert bpy.context.scene
            bpy.context.scene.collection.objects.link(empty)
            self.link.is_loaded = True
            if tool.Ifc.get():  # For non-IFC projects, locking has no meaning
                tool.Geometry.lock_object(empty)
            tool.Blender.select_and_activate_single_object(bpy.context, empty)
            _reapply_link_state_after_load(self.link, empty, collection)
            break
        else:
            print(f"WARNING: No IfcProject collection found in {filepath}")
            self.link.is_loaded = False

    def link_ifc(self) -> Union[set[str], None]:
        blend_filepath = self.filepath_.with_suffix(".ifc.cache.blend")
        json_filepath = self.filepath_.with_suffix(".ifc.cache.json")

        def should_clear_cache() -> bool:
            # Nothing to clear if the cache file was never created (e.g. a
            # fresh link). Check this first so os.remove below is never
            # called on a non-existent path, regardless of use_cache.
            if not blend_filepath.exists():
                return False
            if not self.use_cache:
                return True
            data = json.loads(json_filepath.read_text())
            # Empty 'query' - model loaded without custom query.
            # Missing 'query' - model was loaded before custom queries were introduced in Bonsai.
            query = data.get("query", "")
            if query != self.query:
                return True
            # Missing 'detect_pipe_duct_profiles' - cache predates this feature, treat as
            # the old always-on behaviour so existing caches with pipe data aren't
            # needlessly invalidated.
            if data.get("detect_pipe_duct_profiles", True) != self.detect_pipe_duct_profiles:
                return True
            # diana-bonsai-fork 2026-12-09: caches with 2D plan symbols built before edge_ids existed
            # can't show those symbols in their layer colours (CAD View) - rebuild them once.
            # Reading the collection names is cheap; links without 2D symbols are left alone.
            if not data.get("edge_ids") and _cache_has_2d_symbols(blend_filepath):
                return True
            # fork 2026-12-17: caches from before link colours = opened-IFC colours rebuild once (link_colour.py)
            from bonsai.bim.module.project import link_colour

            if not link_colour.cache_is_current(data, json_filepath, blend_filepath):
                return True
            # fork: a Lean switch is waiting for this link's cache (lean_links.py).
            from bonsai.bim.module.project import lean_links

            if bool(data.get(lean_links.CACHE_KEY, False)) != lean_links.wanted(self.filepath_):
                return True
            return False

        needs_rebuild = should_clear_cache() or not blend_filepath.exists()

        if needs_rebuild:
            # Rebuild into a temp path and only replace the existing cache once the
            # subprocess has actually succeeded - if it crashes partway (for any
            # reason), the previous working cache is left intact instead of being
            # deleted upfront with nothing to replace it.
            tmp_blend_filepath = blend_filepath.with_suffix(".tmp.blend")
            command = build_link_cache_command(
                self.filepath_, tmp_blend_filepath, self.query, self.detect_pipe_duct_profiles
            )
            t = time.time()
            # This spawns a whole separate Blender process, which has to finish its
            # own full startup (registering every enabled addon, including Bonsai's
            # own dependency tree) before any of our code below runs - there's no
            # way to get feedback earlier than this from inside that subprocess, so
            # print here instead, on the parent side, right before the wait begins.
            print(
                f"[Bonsai] Reloading '{self.filepath_.name}' in a background Blender process "
                "(starting Blender + Bonsai, usually the longest silent wait)...",
                flush=True,
            )
            run = subprocess.run(command)
            if run.returncode == 1 or not tmp_blend_filepath.exists() or tmp_blend_filepath.stat().st_mtime < t:
                print("An error occurred while processing your IFC.")
                if tmp_blend_filepath.exists():
                    os.remove(tmp_blend_filepath)
                if not blend_filepath.exists():
                    return {"CANCELLED"}
                # else: fall through and reuse the still-intact previous cache
            else:
                if blend_filepath.exists():
                    os.remove(blend_filepath)
                tmp_blend_filepath.rename(blend_filepath)

        self.set_model_origin_from_link()
        self.set_georeferencing_indicator()
        self.link_blend(blend_filepath)
        if needs_rebuild:
            # fork: change report + Link Check for the rebuilt cache (link_check.py); never raises.
            from bonsai.bim.module.project import link_check

            link_check.after_link_rebuilt(self.link.filepath, self.filepath_, self.link.name)

    def set_model_origin_from_link(self) -> None:
        if tool.Ifc.get():
            return  # The current model's coordinates always take priority.

        if len(tool.Project.get_project_props().links) > 1:
            return  # Only the first link sets the origin

        json_filepath = self.filepath_.with_suffix(".ifc.cache.json")
        if not json_filepath.exists():
            return

        with open(json_filepath, "r") as f:
            data = json.load(f)

        gprops = tool.Georeference.get_georeference_props()
        for prop in ("model_origin", "model_origin_si", "model_project_north"):
            if (value := data.get(prop, None)) is not None:
                setattr(gprops, prop, value)

    def set_georeferencing_indicator(self) -> None:
        if not tool.Ifc.get():
            self.link.georeferenced = "NONE"
            return
        if not (crs_name := (ifcopenshell.util.geolocation.get_crs(tool.Ifc.get()) or {}).get("Name", "")):
            self.link.georeferenced = "NONE"
            return
        if (reference := tool.Project.get_link_reference(self.link)) is None:  # fork: stale id
            self.link.georeferenced = "NONE"
            return
        json_filepath = Path(reference.Location).with_suffix(".ifc.cache.json")
        if not json_filepath.exists():
            self.link.georeferenced = "NONE"
            return
        with open(json_filepath, "r") as f:
            data = json.load(f)
        if not data["model_is_georeferenced"]:
            self.link.georeferenced = "NONE"
        else:
            self.link.georeferenced = "FULL_COMPATIBLE" if crs_name == data["model_crs"] else "NOT_COMPATIBLE"


class ReloadLink(bpy.types.Operator):
    bl_idname = "bim.reload_link"
    bl_label = "Reload Link"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Reload the selected file"

    link_index: bpy.props.IntProperty(name="Link Index")
    query: bpy.props.StringProperty(
        name="Query",
        description=(
            "Custom selector query to use to load element from a linked model. E.g. 'IfcElement'.\n\n"
            "Default query - IfcElement, but excluding IfcProxy, IfcSpatialStructureElement, IfcSpatialElement, IfcFeatureElement."
        ),
    )
    detect_pipe_duct_profiles: bpy.props.BoolProperty(
        name="Detect Pipe/Duct Profiles",
        description="Scan the link for circular/rectangular pipe and duct cross-sections so BMeasure can snap to their center — costs extra time on load for MEP-heavy files (roughly doubles it), off by default, turn on when you need it",
        default=False,
    )

    if TYPE_CHECKING:
        link_index: int
        query: str
        detect_pipe_duct_profiles: bool

    def invoke(self, context, event):
        link = tool.Project.get_project_props().links[self.link_index]
        self.query = link.query
        self.detect_pipe_duct_profiles = link.detect_pipe_duct_profiles
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        assert self.layout
        self.layout.prop(self, "query", placeholder="IfcElement")
        self.layout.prop(self, "detect_pipe_duct_profiles")

    def execute(self, context):
        if self.link_index >= len(tool.Project.get_project_props().links):
            self.report({"ERROR"}, "Invalid link index")
            return {"CANCELLED"}
        link = tool.Project.get_project_props().links[self.link_index]
        # An unset query/flag means the operator was called without the dialog
        # (e.g. from a script) - preserve the link's stored settings instead
        # of overwriting them with the property defaults.
        if self.properties.is_property_set("query"):
            link.query = self.query
        if self.properties.is_property_set("detect_pipe_duct_profiles"):
            link.detect_pipe_duct_profiles = self.detect_pipe_duct_profiles
        if not bpy.app.background:
            # Rebuild in a background Blender while the old link stays loaded; swapped when done.
            from bonsai.bim.module.project.link_jobs import LinkJobs

            if LinkJobs.queue([self.link_index]):
                self.report({"INFO"}, f"Reloading '{link.name}' in the background - keep working")
            else:
                self.report({"INFO"}, f"'{link.name}' is already being reloaded")
            return {"FINISHED"}
        bpy.ops.bim.unload_link(link_index=self.link_index)
        return bpy.ops.bim.load_link(
            link_index=self.link_index,
            use_cache=False,
            query=link.query,
            detect_pipe_duct_profiles=link.detect_pipe_duct_profiles,
        ) or {"FINISHED"}


class UnloadSelectedLinks(bpy.types.Operator):
    bl_idname = "bim.unload_selected_links"
    bl_label = "Unload Selected Links"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Unload every checked link"

    def execute(self, context):
        props = tool.Project.get_project_props()
        indices = [i for i, link in enumerate(props.links) if link.selected]
        if not indices:
            self.report({"ERROR"}, "No links checked")
            return {"CANCELLED"}
        for i in indices:
            bpy.ops.bim.unload_link(link_index=i)
        return {"FINISHED"}


class ReloadSelectedLinks(bpy.types.Operator):
    bl_idname = "bim.reload_selected_links"
    bl_label = "Reload Selected Links"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Reload every checked link, reusing each link's own stored query settings"

    def execute(self, context):
        props = tool.Project.get_project_props()
        indices = [i for i, link in enumerate(props.links) if link.selected]
        if not indices:
            self.report({"ERROR"}, "No links checked")
            return {"CANCELLED"}
        for i in indices:
            bpy.ops.bim.reload_link(link_index=i)
        return {"FINISHED"}


class UnlinkSelectedLinks(bpy.types.Operator):
    bl_idname = "bim.unlink_selected_links"
    bl_label = "Unlink Selected Links"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Remove every checked link from the link list"

    def invoke(self, context, event):
        props = tool.Project.get_project_props()
        n = sum(1 for link in props.links if link.selected)
        if n > 1:
            return context.window_manager.invoke_confirm(
                self, event, message=f"Unlink {n} checked links?", title="Unlink Selected Links"
            )
        return self.execute(context)

    def execute(self, context):
        props = tool.Project.get_project_props()
        # Descending order: unlink_ifc removes the item from props.links, which
        # would shift every later index out from under a forward loop.
        indices = sorted((i for i, link in enumerate(props.links) if link.selected), reverse=True)
        if not indices:
            self.report({"ERROR"}, "No links checked")
            return {"CANCELLED"}
        for i in indices:
            bpy.ops.bim.unlink_ifc(link_index=i)
        return {"FINISHED"}


_stale_link_paths: set[str] = set()


def _is_link_outdated(link) -> bool:
    """Return True if the IFC source file is newer than the cached .blend."""
    try:
        return _is_outdated(_link_source(link))
    except Exception:
        return False


def _link_source(link) -> Path:
    ifc_path = Path(tool.Ifc.resolve_uri(link.filepath))
    # resolve_uri returns the raw relative path when no IFC is open;
    # fall back to the blend file directory in that case.
    if not ifc_path.is_absolute() and bpy.data.filepath:
        ifc_path = Path(bpy.data.filepath).parent / link.filepath
    return ifc_path


def _is_outdated(ifc_path: Path) -> bool:
    """fork: only files, nothing of Blender's, so that a thread can ask."""
    try:
        cache_path = ifc_path.with_suffix(".ifc.cache.blend")
        if not ifc_path.exists() or not cache_path.exists():
            return False
        return ifc_path.stat().st_mtime > cache_path.stat().st_mtime
    except Exception:
        return False


def _cache_has_2d_symbols(blend_filepath: Path) -> bool:
    """Does a link cache contain "(2D)" plan-symbol collections? Reads names only."""
    try:
        with bpy.data.libraries.load(str(blend_filepath), link=True) as (data_from, _data_to):
            return any(name.endswith(" (2D)") for name in data_from.collections)
    except Exception:
        return False


def scan_outdated_links() -> list[str]:
    """Check all links for staleness, cache results in _stale_link_paths.

    Returns list of stale filepaths.
    """
    global _stale_link_paths
    props = tool.Project.get_project_props()
    _stale_link_paths = {link.filepath for link in props.links if _is_link_outdated(link)}
    return list(_stale_link_paths)


def scan_outdated_links_in_background(then: Callable[[list[str]], None]) -> None:
    """fork: after a file was opened. On an office network every question about a file takes time."""
    sources, stale = {}, set()
    for link in tool.Project.get_project_props().links:
        try:
            sources[link.filepath] = _link_source(link)
        except Exception:
            pass
    if not sources:
        _stale_link_paths.clear()
        return

    def look() -> None:
        stale.update(name for name, path in sources.items() if _is_outdated(path))

    def wait():
        global _stale_link_paths
        if thread.is_alive():
            return 0.5
        if {link.filepath for link in tool.Project.get_project_props().links} >= set(sources):  # still this project
            _stale_link_paths = stale
            then(list(stale))
        return None

    thread = threading.Thread(target=look, daemon=True)
    thread.start()
    bpy.app.timers.register(wait, first_interval=0.5)


class RelinkIfc(bpy.types.Operator, ImportHelper):
    bl_idname = "bim.reload_link_from"
    bl_label = "Reload From..."
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Choose a new source IFC file for the selected link (use when project has moved)"

    filter_glob: bpy.props.StringProperty(default="*.ifc", options={"HIDDEN"})
    link_index: bpy.props.IntProperty(name="Link Index", default=0)
    use_relative_path: bpy.props.BoolProperty(
        name="Use Relative Path",
        description="Store new path relative to the current IFC file",
        default=True,
    )
    filename_ext = ".ifc"

    if TYPE_CHECKING:
        filepath: str
        link_index: int
        use_relative_path: bool

    def invoke(self, context, event):
        props = tool.Project.get_project_props()
        if 0 <= self.link_index < len(props.links):
            self.filepath = bpy.path.abspath(props.links[self.link_index].filepath)
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        props = tool.Project.get_project_props()
        if self.link_index >= len(props.links):
            self.report({"ERROR"}, "Invalid link index")
            return {"CANCELLED"}
        link = props.links[self.link_index]
        reference = tool.Project.get_link_reference(link)  # fork: found by the OLD path, before it changes
        new_filepath = self.filepath
        if tool.Ifc.get():
            new_filepath = tool.Ifc.get_uri(Path(new_filepath), use_relative_path=self.use_relative_path)
        link.filepath = new_filepath
        link.name = new_filepath
        if reference is not None:
            reference.Location = new_filepath.replace("\\", "/")
        if link.is_loaded:
            bpy.ops.bim.unload_link(link_index=self.link_index)
        result = bpy.ops.bim.load_link(link_index=self.link_index, use_cache=False) or {"FINISHED"}
        scan_outdated_links()
        return result


class ReloadLatestLinks(bpy.types.Operator):
    bl_idname = "bim.reload_latest_links"
    bl_label = "Reload Latest"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Reload all links where the IFC file is newer than the cached version (shown in red)"

    def execute(self, context):
        props = tool.Project.get_project_props()
        outdated_indices = [i for i, link in enumerate(props.links) if _is_link_outdated(link)]
        total = len(outdated_indices)
        if not bpy.app.background:
            from bonsai.bim.module.project.link_jobs import LinkJobs

            n = LinkJobs.queue(outdated_indices)
            self.report(
                {"INFO"}, f"Reloading {n} outdated link(s) in the background" if total else "All links are up to date"
            )
            return {"FINISHED"}
        for n, i in enumerate(outdated_indices, start=1):
            link = props.links[i]
            print(f"[Bonsai] Reload Latest: outdated link {n}/{total} - '{link.name}'", flush=True)
            if link.is_loaded:
                bpy.ops.bim.unload_link(link_index=i)
            bpy.ops.bim.load_link(link_index=i, use_cache=False)
        scan_outdated_links()
        if total:
            self.report({"INFO"}, f"Reloaded {total} outdated link(s)")
        else:
            self.report({"INFO"}, "All links are up to date")
        return {"FINISHED"}


class ReloadAllLinks(bpy.types.Operator):
    bl_idname = "bim.reload_all_links"
    bl_label = "Reload All"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Reload all links from their IFC source files"

    def execute(self, context):
        props = tool.Project.get_project_props()
        count = len(props.links)
        if not bpy.app.background:
            from bonsai.bim.module.project.link_jobs import LinkJobs

            n = LinkJobs.queue(list(range(count)))
            self.report({"INFO"}, f"Reloading {n} link(s) in the background")
            return {"FINISHED"}
        for i, link in enumerate(props.links):
            print(f"[Bonsai] Reload All: link {i + 1}/{count} - '{link.name}'", flush=True)
            if link.is_loaded:
                bpy.ops.bim.unload_link(link_index=i)
            bpy.ops.bim.load_link(link_index=i, use_cache=False)
        scan_outdated_links()
        self.report({"INFO"}, f"Reloaded {count} link(s)")
        return {"FINISHED"}


class LoadAllLinks(bpy.types.Operator):
    bl_idname = "bim.load_all_links"
    bl_label = "Load All Links"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Load all unloaded links from cache"

    def execute(self, context):
        props = tool.Project.get_project_props()
        count = 0
        deferred = 0
        from bonsai.bim.module.project.link_jobs import LinkJobs

        for i, link in enumerate(props.links):
            if not link.is_loaded:
                # diana-bonsai-fork: a link being rebuilt in the background loads when ready (LoadLink).
                if not bpy.app.background and LinkJobs.is_busy(link.filepath):
                    deferred += 1
                bpy.ops.bim.load_link(link_index=i, use_cache=True)
                count += 1
        message = f"Loaded {count - deferred} link(s)"
        if deferred:
            message += f"; {deferred} being reloaded in the background, they load when ready"
        self.report({"INFO"}, message)
        return {"FINISHED"}


class ToggleLinkSelectability(bpy.types.Operator):
    bl_idname = "bim.toggle_link_selectability"
    bl_label = "Toggle Link Selectability"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Toggle selectability"

    link_index: bpy.props.IntProperty(name="Link Index")

    if TYPE_CHECKING:
        link_index: int

    def execute(self, context):
        props = tool.Project.get_project_props()
        if self.link_index >= len(props.links):
            self.report({"ERROR"}, "Invalid link index")
            return {"CANCELLED"}
        link = props.links[self.link_index]
        self.library_filepath = tool.Project.get_link_cache_blend_path(link.filepath)
        link.is_selectable = (is_selectable := not link.is_selectable)
        for collection in self.get_linked_collections():
            collection.hide_select = not is_selectable
        if handle := tool.Project.get_link_empty_handle(link):
            handle.hide_select = not is_selectable
        return {"FINISHED"}

    def get_linked_collections(self) -> list[bpy.types.Collection]:
        return [
            c
            for c in bpy.data.collections
            if "IfcProject" in c.name
            and c.library
            and Path(bpy.path.abspath(c.library.filepath)).resolve() == self.library_filepath
        ]


class ToggleLinkVisibility(bpy.types.Operator):
    bl_idname = "bim.toggle_link_visibility"
    bl_label = "Toggle Link Visibility"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Toggle visibility between SOLID and WIREFRAME"

    link_index: bpy.props.IntProperty(name="Link Index")
    mode: bpy.props.EnumProperty(
        name="Visibility Mode",
        items=[("WIREFRAME", "WIREFRAME", ""), ("VISIBLE", "VISIBLE", "")],
    )

    if TYPE_CHECKING:
        link_index: int
        mode: Literal["WIREFRAME", "VISIBLE"]

    def execute(self, context):
        props = tool.Project.get_project_props()
        if self.link_index >= len(props.links):
            self.report({"ERROR"}, "Invalid link index")
            return {"CANCELLED"}
        link = props.links[self.link_index]
        self.library_filepath = tool.Project.get_link_cache_blend_path(link.filepath)
        if self.mode == "WIREFRAME":
            self.toggle_wireframe(link)
        elif self.mode == "VISIBLE":
            self.toggle_visibility(link)
        return {"FINISHED"}

    def toggle_wireframe(self, link: "Link") -> None:
        linked_collections = self.get_linked_collections()

        link.is_wireframe = not link.is_wireframe
        display_type = "WIRE" if link.is_wireframe else "TEXTURED"
        for collection in linked_collections:
            objs = filter(lambda obj: "IfcOpeningElement" not in obj.name, collection.all_objects)
            for obj in objs:
                obj.display_type = display_type
        if handle := tool.Project.get_link_empty_handle(link):
            handle.display_type = display_type

    def toggle_visibility(self, link: "Link") -> None:
        linked_collections = self.get_linked_collections()

        link.is_hidden = (is_hidden := not link.is_hidden)
        layer_collections = tool.Blender.get_layer_collections_mapping(linked_collections)
        for layer_collection in layer_collections.values():
            layer_collection.exclude = is_hidden
        if handle := tool.Project.get_link_empty_handle(link):
            handle.hide_set(is_hidden)

    def get_linked_collections(self) -> list[bpy.types.Collection]:
        return [
            c
            for c in bpy.data.collections
            if "IfcProject" in c.name
            and c.library
            and Path(bpy.path.abspath(c.library.filepath)).resolve() == self.library_filepath
        ]


class ToggleSelectedLinksSelectability(bpy.types.Operator):
    bl_idname = "bim.toggle_selected_links_selectability"
    bl_label = "Toggle Selected Links Selectability"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Toggle selectability for every checked link"

    def execute(self, context):
        props = tool.Project.get_project_props()
        indices = [i for i, link in enumerate(props.links) if link.selected]
        if not indices:
            self.report({"ERROR"}, "No links checked")
            return {"CANCELLED"}
        for i in indices:
            bpy.ops.bim.toggle_link_selectability(link_index=i)
        return {"FINISHED"}


class ToggleSelectedLinksVisibility(bpy.types.Operator):
    bl_idname = "bim.toggle_selected_links_visibility"
    bl_label = "Toggle Selected Links Visibility"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Toggle visibility (or wireframe) for every checked link"

    mode: bpy.props.EnumProperty(
        name="Visibility Mode",
        items=[("WIREFRAME", "WIREFRAME", ""), ("VISIBLE", "VISIBLE", "")],
    )

    if TYPE_CHECKING:
        mode: Literal["WIREFRAME", "VISIBLE"]

    def execute(self, context):
        props = tool.Project.get_project_props()
        indices = [i for i, link in enumerate(props.links) if link.selected]
        if not indices:
            self.report({"ERROR"}, "No links checked")
            return {"CANCELLED"}
        for i in indices:
            bpy.ops.bim.toggle_link_visibility(link_index=i, mode=self.mode)
        return {"FINISHED"}


class ToggleLinkStoreyVisibility(bpy.types.Operator):
    bl_idname = "bim.toggle_link_storey_visibility"
    bl_label = "Toggle Storey Visibility"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Show/hide this storey in the viewport to control snapping"

    link_index: bpy.props.IntProperty(name="Link Index")
    storey_collection_name: bpy.props.StringProperty(name="Storey Collection Name")

    if TYPE_CHECKING:
        link_index: int
        storey_collection_name: str

    def execute(self, context):
        props = tool.Project.get_project_props()
        if self.link_index >= len(props.links):
            self.report({"ERROR"}, "Invalid link index")
            return {"CANCELLED"}
        link = props.links[self.link_index]
        library_filepath = tool.Project.get_link_cache_blend_path(link.filepath)
        storey_col = next(
            (
                c
                for c in bpy.data.collections
                if c.name == self.storey_collection_name
                and c.library
                and Path(bpy.path.abspath(c.library.filepath)).resolve() == library_filepath
            ),
            None,
        )
        if storey_col is None:
            self.report({"WARNING"}, f"Storey collection '{self.storey_collection_name}' not found.")
            return {"CANCELLED"}
        # Set the collection flag, not per-object flags: object property writes
        # on library-linked data are reverted by the post-operator undo push.
        if handle := tool.Project.get_link_empty_handle(link):  # fork
            link_storeys.set_hidden(handle, {storey_col.name: not link_storeys.is_hidden(handle, storey_col)})
        else:
            storey_col.hide_viewport = not storey_col.hide_viewport
        return {"FINISHED"}


def poll_active_link_with_handle(cls, context):
    link = tool.Project.get_project_props().active_link
    if not link:
        cls.poll_message_set("No link is selected.")
        return False
    if not tool.Project.get_link_empty_handle(link):
        cls.poll_message_set("Link has no empty handle (probably it was deleted).")
        return False
    return True


class EnableEditingLink(bpy.types.Operator):
    bl_idname = "bim.enable_editing_link"
    bl_label = "Enable Editing Link"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Enable editing link location"

    @classmethod
    def poll(cls, context):
        return poll_active_link_with_handle(cls, context)

    def execute(self, context):
        link = tool.Project.get_project_props().active_link
        link.is_editing = True
        obj = tool.Project.get_link_empty_handle(link)
        tool.Geometry.unlock_object(obj)
        return {"FINISHED"}


class DisableEditingLink(bpy.types.Operator):
    bl_idname = "bim.disable_editing_link"
    bl_label = "Disable Editing Link"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Disable editing link and restore to previously saved location"

    @classmethod
    def poll(cls, context):
        return poll_active_link_with_handle(cls, context)

    def execute(self, context):
        link = tool.Project.get_project_props().active_link
        link.is_editing = False
        obj = tool.Project.get_link_empty_handle(link)
        obj.matrix_world = tool.Project.calculate_link_matrix(link)
        tool.Geometry.lock_object(obj)
        return {"FINISHED"}


class EditLink(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.edit_link"
    bl_label = "Edit Link"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Disable editing link and restore to previously saved location"

    @classmethod
    def poll(cls, context):
        return poll_active_link_with_handle(cls, context)

    def _execute(self, context):
        link = tool.Project.get_project_props().active_link
        link.is_editing = False
        obj = tool.Project.get_link_empty_handle(link)
        new_obj_matrix = obj.matrix_world

        filepath = Path(tool.Ifc.resolve_uri(link.filepath))
        with open(filepath.with_suffix(".ifc.cache.json"), "r") as f:
            metadata = json.load(f)

        rot = ifcopenshell.util.shape_builder.np_rotation_matrix(
            radians(-float(metadata["model_project_north"])), 4, "Z"
        )
        global_matrix = rot @ np.eye(4)
        global_matrix[:, 3][:3] = [float(o) for o in metadata["model_origin_si"].split(",")]

        gprops = tool.Georeference.get_georeference_props()
        rot = ifcopenshell.util.shape_builder.np_rotation_matrix(radians(-float(gprops.model_project_north)), 4, "Z")
        local_matrix = rot @ np.eye(4)
        local_matrix[:, 3][:3] = [float(o) for o in gprops.model_origin_si.split(",")]

        # obj_matrix is typically calculated as:
        # obj_matrix = np.linalg.inv(local_matrix) @ transformation @ global_matrix
        identity_blender_matrix = np.linalg.inv(local_matrix) @ global_matrix
        if np.allclose(np.array(new_obj_matrix), identity_blender_matrix, atol=1e-5):
            link.has_transformation = False
            transformation = ",".join(map(str, np.eye(4).reshape(-1)))
        else:
            transformed_global_matrix = local_matrix @ np.array(new_obj_matrix)
            transformation = transformed_global_matrix @ np.linalg.inv(global_matrix)
            link.has_transformation = True
            transformation = ",".join(map(str, transformation.reshape(-1)))

        if tool.Ifc.get() and (reference := tool.Project.get_link_reference(link)) is not None:  # fork: stale id
            reference[1] = transformation
        else:
            link.transformation = transformation

        obj.matrix_world = tool.Project.calculate_link_matrix(link)
        tool.Geometry.lock_object(obj)


class SelectLinkHandle(bpy.types.Operator):
    bl_idname = "bim.select_link_handle"
    bl_label = "Select Link Handle"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Select link empty object handle"

    link_index: bpy.props.IntProperty(name="Link Index")

    if TYPE_CHECKING:
        link_index: int

    def execute(self, context):
        props = tool.Project.get_project_props()
        if self.link_index >= len(props.links):
            self.report({"ERROR"}, "Invalid link index")
            return {"CANCELLED"}
        link = props.links[self.link_index]
        handle = tool.Project.get_link_empty_handle(link)
        if not handle:
            self.report({"ERROR"}, "Link has no empty handle (probably it was deleted).")
            return {"CANCELLED"}
        tool.Blender.select_and_activate_single_object(context, handle)
        return {"FINISHED"}


class SelectSelectedLinkHandles(bpy.types.Operator):
    bl_idname = "bim.select_selected_link_handles"
    bl_label = "Select Selected Link Handles"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Select the empty object handle for every checked link, e.g. to move them together"

    def execute(self, context):
        props = tool.Project.get_project_props()
        checked = [link for link in props.links if link.selected]
        if not checked:
            self.report({"ERROR"}, "No links checked")
            return {"CANCELLED"}
        handles = [h for link in checked if (h := tool.Project.get_link_empty_handle(link))]
        if not handles:
            self.report({"ERROR"}, "None of the checked links have an empty handle (probably deleted).")
            return {"CANCELLED"}
        for obj in context.selected_objects:
            obj.select_set(False)
        for obj in handles:
            obj.select_set(True)
        context.view_layer.objects.active = handles[-1]
        return {"FINISHED"}


class SelectLinkedModelElement(bpy.types.Operator):
    bl_idname = "bim.select_linked_model_element"
    bl_label = "Select Linked Model Element"
    bl_options = {"REGISTER"}
    bl_description = "Select an element in the currently selected linked model by providing GlobalId."

    guid: bpy.props.StringProperty(name="GlobalId")

    if TYPE_CHECKING:
        guid: str

    def invoke(self, context, event):
        assert context.window_manager
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context) -> set["rna_enums.OperatorReturnItems"]:
        guid = self.guid.strip()
        if not guid:
            self.report({"ERROR"}, "GlobalId is not provided.")
            return {"CANCELLED"}

        props = tool.Project.get_project_props()
        active_link = props.active_link
        assert active_link is not None
        assert active_link.is_loaded

        # Not tool.Project.Link.get_obj_by_guid: it only looks at the link's top-level collection,
        # while chunks live in nested per-storey collections, so it never found anything.
        guid_obj = link_visibility.find_chunk(active_link, guid)
        if not guid_obj:
            filepath = active_link.filepath
            self.report({"INFO"}, f"Element with GlobalId '{guid}' not found in the linked model at '{filepath}'.")
            return {"CANCELLED"}

        tool.Project.Link.select_linked_element(context, guid_obj, guid)
        self.report({"INFO"}, f"Element with GlobalId '{guid}' is selected.")
        return {"FINISHED"}


def first_blend_file(old_ifc: str, new_ifc: str, blend_file: str) -> str:
    """fork: where the .blend goes when a new project is saved for the first time, or "" to keep the open one.

    A .blend from another folder is a template or another project's file, so this project gets its own beside the IFC."""
    from bonsai.bim.module.simple import welcome

    if old_ifc or not new_ifc.lower().endswith(".ifc") or not (blend_file or welcome.is_new(bpy.context.scene)):
        return ""
    if blend_file and os.path.realpath(os.path.dirname(blend_file)) == os.path.realpath(os.path.dirname(new_ifc)):
        return ""
    stem = os.path.splitext(new_ifc)[0]
    blend, n = f"{stem}.blend", 2
    while os.path.exists(blend):  # another project's
        blend, n = f"{stem}-{n}.blend", n + 1
    return blend


# fork: the open .blend is a template that a new project was begun in, and the project's own could not be saved
_template_blend_file = ""


class ExportIFC(bpy.types.Operator, ExportHelper):
    bl_idname = "bim.save_project"
    bl_label = "Save IFC"
    # Prevents crash on Blender 4.4.0.
    bl_description = "Save active IFC file by the provided filepath."
    bl_options = {"REGISTER", "UNDO"}
    filename_ext = ".ifc"
    supported_filexts = (".ifc", ".ifczip", ".ifcjson")
    filter_glob: bpy.props.StringProperty(default=";".join(f"*{ext}" for ext in supported_filexts), options={"HIDDEN"})
    json_version: bpy.props.EnumProperty(items=[("4", "4", ""), ("5a", "5a", "")], name="IFC JSON Version")
    json_compact: bpy.props.BoolProperty(name="Export Compact IFCJSON", default=False)
    should_save_as: bpy.props.BoolProperty(name="Should Save As", default=False, options={"HIDDEN"})
    use_relative_path: bpy.props.BoolProperty(name="Use Relative Path", default=False)
    skip_recent: bpy.props.BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})

    if TYPE_CHECKING:
        filter_glob: str
        json_version: str
        json_compact: bool
        should_save_as: bool
        use_relative_path: bool

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get()

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "json_version")
        layout.prop(self, "json_compact")
        if bpy.data.is_saved:
            layout.prop(self, "use_relative_path")

        layout.separator()
        layout.label(text="Supported formats for export:")
        layout.label(text=",".join(self.supported_filexts))

    def invoke(self, context, event):
        if not tool.Ifc.get():
            bpy.ops.wm.save_mainfile("INVOKE_DEFAULT")
            return {"FINISHED"}

        self.use_relative_path = tool.Project.get_project_props().use_relative_project_path
        props = tool.Blender.get_bim_props()
        filepath = props.ifc_file
        if not filepath or self.should_save_as:
            if not filepath and not self.filepath and not bpy.data.filepath:  # fork: not "Untitled"
                from bonsai.bim.module.simple import welcome

                self.filepath = os.path.join(os.path.expanduser("~"), welcome.file_name())
            return ExportHelper.invoke(self, context, event)
        self.filepath = str(tool.Blender.ensure_blender_path_is_abs(Path(filepath)))
        return self.execute(context)

    def check(self, context):
        # ExportHelper is automatically adjusting suffix to `filename_ext`.
        filepath = Path(self.filepath)
        suffix = filepath.suffix.lower()
        if suffix != self.filename_ext and suffix in self.supported_filexts:
            self.filename_ext = suffix
        return ExportHelper.check(self, context)

    def execute(self, context):
        project_props = tool.Project.get_project_props()
        prefs = tool.Blender.get_addon_preferences()
        project_props.use_relative_project_path = self.use_relative_path
        old_history_size, old_undo_steps = None, None
        if prefs.should_disable_undo_on_save:
            old_history_size = tool.Ifc.get().history_size
            old_undo_steps = context.preferences.edit.undo_steps
            tool.Ifc.get().history_size = 0
            context.preferences.edit.undo_steps = 0
        IfcStore.execute_ifc_operator(self, context)
        if prefs.should_disable_undo_on_save:
            assert old_history_size is not None and old_undo_steps is not None
            tool.Ifc.get().history_size = old_history_size
            context.preferences.edit.undo_steps = old_undo_steps
        return {"FINISHED"}

    def _execute(self, context):
        project_props = tool.Project.get_project_props()
        project_props.use_relative_project_path = self.use_relative_path

        # Fallback if filepath is not set
        if not getattr(self, "filepath", None) or self.filepath.strip() in ("", ".ifc"):
            props = tool.Blender.get_bim_props()
            if props.ifc_file:
                self.filepath = str(tool.Blender.ensure_blender_path_is_abs(Path(props.ifc_file)))
            else:
                self.report({"ERROR"}, "No filepath available for saving.")
                return {"CANCELLED"}

        committed, failed_commits = tool.Parametric.commit_pending_edits()
        # fork: Blocks are stored in the IFC; write instance origins moved since the last block operation.
        try:
            from bonsai.bim.module.block import ifc_store as block_ifc_store

            block_ifc_store.sync_before_save()
        except Exception as error:
            self.report({"WARNING"}, f"Block data not updated before save: {error}")
        # diana-bonsai-fork 2026-12-14: no window/door may be saved with its hole in the old place (e.g. redo, then
        # save at once: the automatic Regen would come after the save).
        try:
            from bonsai.bim.module.model import fill_autoregen

            fill_stats = fill_autoregen.sync_before_save()
            if any(fill_stats.values()):
                print(f"Moved fillings before save: {fill_stats}")
            from bonsai.bim.module.model import fill_inset

            if inset_count := fill_inset.sync_all_insets():
                print(f"Inset written for {inset_count} window(s)/door(s)")
        except Exception as error:
            self.report({"WARNING"}, f"Moved windows/doors not updated: {error}")
        # diana-bonsai-fork 2026-12-16: window trim is part of the window type (window_trim); save generates nothing.
        # Windows that no longer fit their type are listed by the Save Guard (Modellkontroll).
        # diana-bonsai-fork 2026-12-11: the BIP pset (A-Sidan's Revit export definition) is recomputed from the
        # model on every save. It must never stop a save: on error, report and save anyway.
        bip_note = ""
        try:
            from bonsai.bim.module.project import bip_pset

            bip_stats = bip_pset.sync(tool.Ifc.get())
            if bip_stats["changed"] or bip_stats["removed"]:
                print(f"BIP pset: {bip_stats['changed']} updated, {bip_stats['removed']} removed")
            # fork: say when BIP is left alone, so a model that stops following type edits is not a mystery
            if app := bip_stats.get("skipped_foreign"):
                bip_note = f"BIP not updated: made in {app}"
                print(f"BIP pset not updated: the model was made in {app}")
            if n := bip_stats.get("foreign_psets"):
                bip_note = f"BIP: {n} element(s) keep another program's values"
                print(f"BIP pset: {n} element(s) keep the BIP values another program wrote")
        except Exception as error:
            self.report({"WARNING"}, f"BIP pset not updated: {error}")
        # Previews are session-transient — discard rather than commit. Sibling
        # gizmo polls gate on each preview's is_active flag, and a stuck flag
        # persisted through the save would silently hide them on reload.
        preview_base.discard_pending_previews(context.scene)
        # Suffix is appended to the IFC save-success report below so the auto-commit
        # info isn't immediately overwritten by the success message in Blender's
        # status bar (only the latest self.report({"INFO"}, ...) sticks).
        commit_suffix = f" (auto-committed {committed} pending parametric edit(s))" if committed else ""
        if bip_note:  # fork: shown in the status bar with the save message
            commit_suffix += f" ({bip_note})"
        if failed_commits:
            names = ", ".join(o.name for o in failed_commits)
            msg = f"Auto-commit failed for {len(failed_commits)} object(s): {names}"
            print(f"Bonsai: {msg} (their drafts are NOT saved to the IFC file).")
            self.report({"ERROR"}, msg)
        start = time.time()
        logger = logging.getLogger("ExportIFC")
        path_log = tool.Blender.get_data_dir_path("process.log")
        if not os.access(path_log.parent, os.W_OK):
            path_log = os.path.join(
                tempfile.mkdtemp(dir=tool.Blender.get_addon_preferences().tmp_dir or None), "process.log"
            )
        # fork: perf rank 7 - only Bonsai's ImportIFC/ExportIFC loggers write process.log (INFO+), the root logger
        # stays as it was (basicConfig put it at DEBUG and every library's debug output went to the file).
        from bonsai.bim import process_log

        process_log.setup(path_log)
        extension = self.filepath.split(".")[-1]
        if extension == "ifczip":
            output_file = bpy.path.ensure_ext(self.filepath, ".ifczip")
        elif extension == "ifcjson":
            output_file = bpy.path.ensure_ext(self.filepath, ".ifcjson")
        else:
            output_file = bpy.path.ensure_ext(self.filepath, ".ifc")
        output_file = Path(output_file).as_posix().replace("\\", "/")

        settings = export_ifc.IfcExportSettings.factory(context, output_file, logger)
        settings.json_version = self.json_version
        settings.json_compact = self.json_compact

        pprops = tool.Project.get_project_props()
        if tool.Blender.get_addon_preferences().save_metadata_blend_file and pprops.should_save_metadata_for_this_file:
            suffix = tool.Blender.get_addon_preferences().metadata_blend_file_suffix
            if output_file.lower().endswith(".ifc"):
                metadata_filename = os.path.basename(output_file)[:-4] + suffix
            else:
                metadata_filename = os.path.basename(output_file) + suffix

            if not tool.Project.get_metadata_document_information():
                tool.Project.create_metadata_document_information(metadata_filename)
            else:
                tool.Project.update_metadata_document_information(metadata_filename)
        else:
            if not pprops.should_save_metadata_for_this_file:
                tool.Project.remove_metadata_document_information()

        ifc_exporter = export_ifc.IfcExporter(settings)
        print("Starting export")
        settings.logger.info("Starting export")
        from bonsai.bim.module.sheet_view import session as sheet_view  # fork: view placements of an open sheet

        sheet_view.on_project_save()  # not in the exporter: an automatic backup must not touch the user's files
        ifc_exporter.export()
        settings.logger.info("Export finished in {:.2f} seconds".format(time.time() - start))
        print("Export finished in {:.2f} seconds".format(time.time() - start))
        # New project created in Bonsai should be in recent projects too.
        if not self.skip_recent:
            tool.Project.add_recent_ifc_project(Path(output_file))
        props = tool.Project.get_project_props()
        bim_props = tool.Blender.get_bim_props()
        # fork: a new project begun in an opened template must not overwrite the template
        global _template_blend_file
        still_in_template = bool(bpy.data.filepath) and bpy.data.filepath == _template_blend_file
        old_ifc = "" if still_in_template else bim_props.ifc_file
        own_blend_file = first_blend_file(old_ifc, output_file, bpy.data.filepath)
        if props.use_relative_project_path and bpy.data.is_saved and not own_blend_file:
            output_file = os.path.relpath(output_file, os.path.dirname(bpy.data.filepath))
        if bim_props.ifc_file != output_file and extension not in ("ifczip", "ifcjson"):
            tool.Ifc.set_path(output_file)
        bim_props.is_dirty = False
        # A successful save means the disk file is now in sync with this session,
        # so any "IFC Has Changed Since Last Save" warning is stale - re-sync the
        # recorded timestamp and clear it, same as LoadProject does after a reload.
        ifc = tool.Ifc.get()
        bim_props.ifc_timestamp = ifc.header.file_name.time_stamp if ifc.header.file_name else ""
        bim_props.has_blend_warning = False

        pprops = tool.Project.get_project_props()
        if tool.Blender.get_addon_preferences().save_metadata_blend_file and pprops.should_save_metadata_for_this_file:
            try:
                bpy.ops.bim.save_blend_metadata_file()
                suffix = tool.Blender.get_addon_preferences().metadata_blend_file_suffix
                if output_file.lower().endswith(".ifc"):
                    blendmetadata_path = output_file[:-4] + suffix
                else:
                    blendmetadata_path = output_file + suffix
                self.report(
                    {"INFO"},
                    f'IFC Project "{os.path.basename(output_file)}" And Metadata File Saved to: {os.path.basename(blendmetadata_path)}{commit_suffix}',
                )
            except Exception as e:
                self.report({"ERROR"}, f"Failed to save blend metadata file: {e}")
        else:
            # fork: also when Blender sees no change. The IFC just got a new time stamp, and a .blend that still holds the
            # old one is met with a false "Your IFC Has Changed Since Last Save" the next time it is opened.
            save_blend_file = bool(own_blend_file or (bpy.data.is_saved and bpy.data.filepath))
            if save_blend_file:
                try:
                    if own_blend_file:
                        if props.use_relative_project_path:  # relative to the new .blend, not to the open one
                            bim_props.ifc_file = os.path.relpath(output_file, os.path.dirname(own_blend_file))
                        bpy.ops.wm.save_as_mainfile(filepath=own_blend_file)
                    else:
                        bpy.ops.wm.save_mainfile(filepath=bpy.data.filepath)
                except RuntimeError as error:  # read-only, or its folder is gone. The IFC is already saved
                    save_blend_file = False
                    if own_blend_file:  # the next save must not write over the template either
                        _template_blend_file, bim_props.ifc_file = bpy.data.filepath, output_file
                    self.report({"WARNING"}, f"The IFC is saved, but the .blend file is not: {error}")
            self.report(
                {"INFO"},
                f'IFC Project "{os.path.basename(output_file)}" {"" if not save_blend_file else "And Current Blend File Are"} Saved{commit_suffix}',
            )
        # fork: Save Guard - quick model check of what was just saved; warns, never blocks (bim/module/health).
        try:
            from bonsai.bim.module.health import save_guard

            save_guard.after_save(self, context)
        except Exception as error:
            print(f"Bonsai Save Guard skipped: {error}")

        bonsai.bim.handler.refresh_ui_data()
        tool.Autosave.reset_timer()

    @classmethod
    def description(cls, context, properties):
        if properties.should_save_as:
            return "Save the IFC file under a new name, or relocate file"
        return "Save the IFC file.  Will save both .IFC/.BLEND files if synced together"


class LoadAutosavedRecoveryPopup(bpy.types.Operator):
    bl_idname = "bim.load_autosaved_recovery_popup"
    bl_label = "Recover Autosaved File"
    bl_options = {"REGISTER", "UNDO"}

    original_filepath: bpy.props.StringProperty(options={"SKIP_SAVE"})
    autosaved_filepath: bpy.props.StringProperty(options={"SKIP_SAVE"})
    is_advanced: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE"})
    use_relative_path: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE"})
    should_start_fresh_session: bpy.props.BoolProperty(default=True, options={"SKIP_SAVE"})
    import_without_ifc_data: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE"})

    def draw(self, context):
        layout = self.layout
        layout.label(text="A newer autosaved copy was found:", icon="INFO")
        layout.label(text=os.path.basename(self.autosaved_filepath))
        layout.separator()
        layout.label(text="Do you want to load the autosaved version instead?")
        layout.label(text="(Cancel will load the original)")

    def invoke(self, context, event):
        # invoke_props_dialog is modal - unlike invoke_popup/popup_menu, it
        # isn't dismissed by the mouse simply leaving its bounds. It always
        # renders both a fixed "Cancel" button and this confirm_text one, so
        # the question is framed as Yes/Cancel rather than adding separate
        # Load buttons on top.
        return context.window_manager.invoke_props_dialog(
            self, width=420, title="Recover Autosaved File", confirm_text="Yes"
        )

    def _load_kwargs(self, filepath: str, skip_recent: bool) -> dict:
        return dict(
            filepath=filepath,
            skip_autosave_recovery=True,  # Prevent infinite loop
            is_advanced=self.is_advanced,
            use_relative_path=self.use_relative_path,
            should_start_fresh_session=self.should_start_fresh_session,
            import_without_ifc_data=self.import_without_ifc_data,
            skip_recent=skip_recent,
        )

    @staticmethod
    def _defer(callback) -> None:
        def on_timer() -> None:
            callback()
            return None

        # bim.load_project (with should_start_fresh_session, our default)
        # calls wm.read_homefile(), which tears down the window
        # manager/screens/regions. Calling that synchronously from this
        # dialog's execute()/cancel() - themselves invoked from deep inside
        # Blender's modal handling for this popup's button click - frees
        # data that the still-on-stack caller dereferences once we return,
        # segfaulting Blender. Deferring by one timer tick runs the reload
        # after the popup's own modal handling has fully unwound. The
        # callback only closes over plain values (not `self`), since the
        # operator instance itself may no longer be valid by the time the
        # timer fires.
        bpy.app.timers.register(on_timer, first_interval=0.0)

    def execute(self, context):
        kwargs = self._load_kwargs(self.autosaved_filepath, skip_recent=True)
        original_filepath = self.original_filepath

        def load_and_repoint() -> None:
            bpy.ops.bim.load_project(**kwargs)
            # Re-point tracking at the original path so future saves write
            # back to it, not "_autosaved.ifc".
            tool.Ifc.set_path(original_filepath)

        self._defer(load_and_repoint)
        return {"FINISHED"}

    def cancel(self, context):
        # Also reached via Escape or a click outside the dialog, not just Cancel.
        kwargs = self._load_kwargs(self.original_filepath, skip_recent=False)
        self._defer(lambda: bpy.ops.bim.load_project(**kwargs))


class AutosavePrompt(bpy.types.Operator):
    bl_idname = "bim.autosave_prompt"
    bl_label = "Autosave Reminder"
    bl_options = set()

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(
            self, width=400, confirm_text="Save", title="Autosave Reminder"
        )

    def draw(self, context):
        layout = self.layout
        layout.label(text="The autosave timer has expired.", icon="INFO")
        layout.label(text="Would you like to save your IFC project now?")

    def execute(self, context):
        # Get current IFC path
        props = tool.Blender.get_bim_props()
        current_ifc_path = props.ifc_file

        if not current_ifc_path:
            self.report({"WARNING"}, "No IFC file path set. Please save manually.")
            tool.Autosave.reset_timer()
            return {"CANCELLED"}

        # Call save_project with explicit filepath using EXEC_DEFAULT
        result = bpy.ops.bim.save_project(
            "EXEC_DEFAULT", filepath=current_ifc_path, should_save_as=False, skip_recent=True
        )

        tool.Autosave.reset_timer()
        return result

    def cancel(self, context):
        tool.Autosave.reset_timer()
        return {"CANCELLED"}


def _has_contextless_shape(element) -> bool:
    """fork 2026-12-22: a shape whose ContextOfItems is empty (invalid IFC, seen in MagiCAD 2016 IFC2X3 exports)."""
    representation = getattr(element, "Representation", None)
    if representation is None:
        return False
    for rep in representation.Representations or []:
        if rep.ContextOfItems is None:
            return True
        for item in rep.Items or []:
            if item.is_a("IfcMappedItem") and item.MappingSource.MappedRepresentation.ContextOfItems is None:
                return True
    return False


def _settings_without_context_filter(settings):
    """fork 2026-12-22: a copy of geometry settings without context-ids (an empty list would filter out everything)."""
    fallback = ifcopenshell.geom.settings()
    for name in settings.setting_names():
        if name in ("context-ids", "context-types", "context-identifiers", "context-priorities"):
            continue
        try:
            fallback.set(name, settings.get(name))
        except Exception:
            pass
    return fallback


class LoadLinkedProject(bpy.types.Operator, ImportHelper):
    bl_idname = "bim.load_linked_project"
    bl_label = "Load Project For Viewing Only"
    bl_description = "Operator is used to load a project .cache.blend to then link it to the IFC file."
    bl_options = {"REGISTER", "UNDO"}

    query: bpy.props.StringProperty()
    """See ``bim.link_ifc``."""
    detect_pipe_duct_profiles: bpy.props.BoolProperty(default=False)
    """See ``bim.link_ifc``."""

    if TYPE_CHECKING:
        query: str
        detect_pipe_duct_profiles: bool

    file: ifcopenshell.file
    meshes: dict[str, bpy.types.Mesh]
    # Material names is derived from diffuse as in 'r-g-b-a'.
    blender_mats: dict[str, bpy.types.Material]

    def invoke(self, context, event):
        # Invoke is for debugging purposes, users are not intended to use this method really.
        return ImportHelper.invoke(self, context, event)

    def execute(self, context):
        import ifcpatch

        self._start = time.time()

        pprops = tool.Project.get_project_props()
        gprops = tool.Georeference.get_georeference_props()

        self.filepath = Path(self.filepath).as_posix()
        size_mb = os.path.getsize(self.filepath) / 1e6 if os.path.exists(self.filepath) else 0.0
        self._log(f"Opening {os.path.basename(self.filepath)} ({size_mb:.0f} MB)...")

        self.collection = bpy.data.collections.new("IfcProject/" + os.path.basename(self.filepath))

        try:
            self.file = ifcopenshell.open(self.filepath)
        except Exception as e:
            self.report({"ERROR"}, f"Failed to open IFC file: {str(e)}")
            bpy.data.collections.remove(self.collection)
            return {"CANCELLED"}

        tool.Ifc.set(self.file)
        self._log(f"Opened IFC ({self.file.schema})")
        self._log("Writing property database...")

        self.db_filepath = self.filepath + ".cache.sqlite"
        db = ifcpatch.execute(
            {
                "input": self.filepath,
                "file": self.file,
                "recipe": "ExtractPropertiesToSQLite",
                "arguments": [self.detect_pipe_duct_profiles],
            }
        )
        ifcpatch.write(db, self.db_filepath)
        self._log("Wrote property database")

        logger = logging.getLogger("ImportIFC")
        self.unit_scale = ifcopenshell.util.unit.calculate_unit_scale(self.file)
        tool.Loader.set_unit_scale(self.unit_scale)
        tool.Loader.set_settings(import_ifc.IfcImportSettings.factory(context, IfcStore.path, logger))
        tool.Loader.settings.contexts = ifcopenshell.util.representation.get_prioritised_contexts(self.file)
        tool.Loader.settings.context_settings = tool.Loader.create_settings()
        tool.Loader.settings.gross_context_settings = tool.Loader.create_settings(is_gross=True)

        if self.query:
            self.elements = ifcopenshell.util.selector.filter_elements(self.file, self.query)
        else:
            self.elements = set(self.file.by_type("IfcElement"))
            if self.file.schema in ("IFC2X3", "IFC4"):
                self.elements |= set(self.file.by_type("IfcProxy"))
            if self.file.schema == "IFC2X3":
                self.elements |= set(self.file.by_type("IfcSpatialStructureElement"))
            else:
                self.elements |= set(self.file.by_type("IfcSpatialElement"))
            self.elements -= set(self.file.by_type("IfcFeatureElement"))
        self._log(f"Selected {len(self.elements)} elements, sorting them into storeys...")

        # Create storey sub-collections so each storey can be hidden independently in the viewport
        guid_to_storey: dict[str, int | None] = {}
        storey_collections: dict[int | None, bpy.types.Collection] = {}
        storeys = sorted(self.file.by_type("IfcBuildingStorey"), key=lambda s: s.Elevation or 0.0)
        if storeys:
            for storey in storeys:
                name = storey.Name or f"Storey {storey.id()}"
                col = bpy.data.collections.get(name) or bpy.data.collections.new(name)
                if col.name not in self.collection.children:
                    self.collection.children.link(col)
                storey_collections[storey.id()] = col
            unassigned_col = bpy.data.collections.get("(Unassigned)") or bpy.data.collections.new("(Unassigned)")
            if unassigned_col.name not in self.collection.children:
                self.collection.children.link(unassigned_col)
            storey_collections[None] = unassigned_col
        else:
            storey_collections[None] = self.collection
        for element in self.elements:
            if element.is_a("IfcBuildingStorey"):
                guid_to_storey[element.GlobalId] = element.id()
            else:
                storey = ifcopenshell.util.element.get_container(element, ifc_class="IfcBuildingStorey")
                guid_to_storey[element.GlobalId] = storey.id() if storey else None

        self._log("Resolving false origin...")
        if tool.Loader.settings.false_origin_mode == "MANUAL" and tool.Loader.settings.false_origin:
            tool.Loader.set_manual_blender_offset(self.file)
        elif tool.Loader.settings.false_origin_mode == "AUTOMATIC":
            tool.Loader.guess_false_origin(self.file)

        tool.Georeference.set_model_origin()
        self.json_filepath = self.filepath + ".cache.json"
        from bonsai.bim.module.project import link_colour  # fork 2026-12-17

        data = {
            "model_is_georeferenced": gprops.model_is_georeferenced,
            "model_crs": gprops.model_crs,
            "model_origin": gprops.model_origin,
            "model_origin_si": gprops.model_origin_si,
            "model_project_north": gprops.model_project_north,
            "has_blender_offset": gprops.has_blender_offset,
            "blender_offset_x": gprops.blender_offset_x,
            "blender_offset_y": gprops.blender_offset_y,
            "blender_offset_z": gprops.blender_offset_z,
            "blender_x_axis_abscissa": gprops.blender_x_axis_abscissa,
            "blender_x_axis_ordinate": gprops.blender_x_axis_ordinate,
            "distance_limit": pprops.distance_limit,
            "false_origin_mode": pprops.false_origin_mode,
            "false_origin": pprops.false_origin,
            "project_north": pprops.project_north,
            "query": self.query,
            "detect_pipe_duct_profiles": self.detect_pipe_duct_profiles,
            # diana-bonsai-fork 2026-12-09: 2D chunks carry per-element edge_ids (CAD View colours).
            "edge_ids": True,
            # fork 2026-12-17: materials use the opened-IFC colour rule (link_colour.py)
            link_colour.CACHE_KEY: link_colour.RULE_VERSION,
        }
        with open(self.json_filepath, "w") as f:
            json.dump(data, f)

        # Determine up front which elements have a "Plan" context representation
        # (e.g. 2D footprints), so pass 1 can bake their 3D geometry into a
        # separate "(3D for 2D)" sub-collection that gets hidden alongside the
        # "(2D)" sub-collection when a Plan-view drawing is activated (see
        # tool.Project.activate_links_2d / deactivate_links_2d). Elements with
        # no 2D representation stay in the normal storey collection and remain
        # visible in both model and drawing views.
        # Only "Body"/"Facetation" Plan representations are real 2D footprints
        # (matching tool.Drawing.get_drawing_context_filters for PLAN_VIEW /
        # REFLECTED_PLAN_VIEW). "Plan/Axis" (e.g. wall centrelines) are not
        # footprints and shouldn't trigger hiding an element's 3D body.
        plan_contexts = [
            c
            for c in tool.Loader.settings.contexts
            if c.ContextType == "Plan" and getattr(c, "ContextIdentifier", None) in ("Body", "Facetation")
        ]
        elements_with_plan_rep: set[ifcopenshell.entity_instance] = set()
        if plan_contexts:
            for element in self.elements:
                for context in plan_contexts:
                    if ifcopenshell.util.representation.get_representation(
                        element,
                        context.ContextType,
                        getattr(context, "ContextIdentifier", None),
                        getattr(context, "TargetView", None),
                    ):
                        elements_with_plan_rep.add(element)
                        break

        storey_collections_2d: dict[int | None, bpy.types.Collection] = {}
        storey_collections_3d_for_2d: dict[int | None, bpy.types.Collection] = {}

        def get_3d_for_2d_collection(storey_id: int | None) -> bpy.types.Collection:
            col = storey_collections_3d_for_2d.get(storey_id)
            if col is None:
                parent = storey_collections.get(storey_id, storey_collections[None])
                col = bpy.data.collections.new(f"{parent.name} (3D for 2D)")
                parent.children.link(col)
                storey_collections_3d_for_2d[storey_id] = col
            return col

        def get_collection_3d(storey_id: int | None, element: ifcopenshell.entity_instance) -> bpy.types.Collection:
            if element in elements_with_plan_rep:
                return get_3d_for_2d_collection(storey_id)
            return storey_collections.get(storey_id, storey_collections[None])

        for settings in tool.Loader.settings.context_settings:
            if not self.elements:
                break
            results = self.bake_geometry_pass(settings, self.elements, get_collection_3d, guid_to_storey, gprops)
            self.elements -= results

        # fork 2026-12-22: shapes that name no context (old MagiCAD IFC2X3 exports leave ContextOfItems empty in
        # their mapped shapes) match no context pass above and the link came in empty. One last pass without the
        # context filter, only for elements with such shapes.
        if self.elements and tool.Loader.settings.context_settings:
            contextless = {e for e in self.elements if _has_contextless_shape(e)}
            if contextless:
                fallback = _settings_without_context_filter(tool.Loader.settings.context_settings[0])
                results = self.bake_geometry_pass(fallback, contextless, get_collection_3d, guid_to_storey, gprops)
                self._log(f"{len(results)} elements whose shapes name no context loaded without the context filter")
                self.elements -= results

        bpy.context.scene.collection.children.link(self.collection)

        # Second pass: bake the "Plan" context representations of the elements
        # identified above into a parallel "(2D)" sub-collection per storey.
        def get_2d_collection(storey_id: int | None, element: ifcopenshell.entity_instance) -> bpy.types.Collection:
            col = storey_collections_2d.get(storey_id)
            if col is None:
                parent = storey_collections.get(storey_id, storey_collections[None])
                col = bpy.data.collections.new(f"{parent.name} (2D)")
                parent.children.link(col)
                storey_collections_2d[storey_id] = col
            return col

        self.elements_2d = set(elements_with_plan_rep)
        plan_context_ids = {c.id() for c in plan_contexts}
        for context, settings in zip(tool.Loader.settings.contexts, tool.Loader.settings.context_settings):
            if context.id() not in plan_context_ids:
                continue
            if not self.elements_2d:
                break
            results = self.bake_geometry_pass(settings, self.elements_2d, get_2d_collection, guid_to_storey, gprops)
            self.elements_2d -= results

        # Hide 2D collections by default - they're swapped in by
        # tool.Project.activate_links_2d when a Plan-view drawing is active.
        for col in storey_collections_2d.values():
            for obj in col.objects:
                obj.hide_viewport = True

        self._log("Finished building link geometry")
        return {"FINISHED"}

    def _log(self, message: str) -> None:
        # Runs inside the background Blender of a link (re)load - flush so each
        # stage shows up in the parent's terminal as it happens.
        print(f"[Bonsai] [{time.time() - self._start:6.1f}s] {message}", flush=True)

    def bake_geometry_pass(
        self,
        settings: ifcopenshell.geom.settings,
        elements: set[ifcopenshell.entity_instance],
        get_collection: Callable[[Union[int, None], ifcopenshell.entity_instance], bpy.types.Collection],
        guid_to_storey: dict[str, Union[int, None]],
        gprops,
    ) -> set[ifcopenshell.entity_instance]:
        """Iterate one geometric context and bake matching elements' shapes into
        per-storey collections (chunked for low-poly geometry, individual objects
        for high-poly geometry). Returns the set of elements that were processed."""
        results: set[ifcopenshell.entity_instance] = set()
        try:
            context = self.file.by_id(settings.get("context-ids")[0])
            context_name = "/".join(
                str(v)
                for v in (
                    context.ContextType,
                    getattr(context, "ContextIdentifier", None),
                    getattr(context, "TargetView", None),
                )
                if v
            )
        except Exception:
            context_name = "?"
        pass_label = f"Geometry pass ({len(elements)} elements, context {context_name})"
        # Initialising can take a while on big element sets, so announce it up
        # front there. Small leftover passes (other contexts, usually empty)
        # only get a line once we know they actually found geometry.
        announced = len(elements) >= 1000
        if announced:
            self._log(f"{pass_label}: initialising iterator on {multiprocessing.cpu_count()} threads...")
        iterator = ifcopenshell.geom.iterator(settings, self.file, multiprocessing.cpu_count(), include=elements)
        self.meshes = {}
        self.blender_mats = {}
        blender_mats: dict[tuple[float, ...], bpy.types.Material] = {}
        # fork 2026-12-17: link colours = opened-IFC colours (link_colour.py); rows are Solid RGBA + Base Color RGBA
        from bonsai.bim.module.project import link_colour

        self.link_colours = getattr(self, "link_colours", None) or link_colour.LinkColours(self.file)
        default_mat = np.array([link_colour.NO_MATERIAL], dtype=np.float32)
        chunk_size = 10000

        # Chunk buffers keyed by target collection (as returned by get_collection)
        col_bufs: dict[bpy.types.Collection, dict] = {}

        def _empty_buf() -> dict:
            return {
                "guids": [],
                "guid_ids": [],
                "edge_ids": [],
                "verts": [],
                "faces": [],
                "edges": [],
                "materials": [],
                "material_ids": [],
                "material_offset": 0,
                "offset": 0,
            }

        def _flush_buf(target_col: bpy.types.Collection) -> None:
            buf = col_bufs.get(target_col)
            if not buf or not buf["verts"]:
                return
            mats = np.concatenate(buf["materials"])
            midx = np.concatenate(buf["material_ids"])
            mats, mapping = np.unique(mats, axis=0, return_inverse=True)
            midx = mapping[midx]
            mat_results: list[bpy.types.Material] = []
            for mat in mats:
                mat = tuple(mat)
                blender_mat = blender_mats.get(mat, None)
                if not blender_mat:
                    blender_mat = bpy.data.materials.new("Chunk")
                    link_colour.apply(blender_mat, mat)  # fork: Solid colour + Base Color + Alpha
                    blender_mats[mat] = blender_mat
                mat_results.append(blender_mat)
            edges = np.concatenate(buf["edges"]) if buf["edges"] else np.array([], dtype=np.int32)
            self.create_object(
                target_col,
                np.concatenate(buf["verts"]),
                np.concatenate(buf["faces"]),
                edges,
                mat_results,
                midx,
                buf["guids"],
                buf["guid_ids"],
                buf["edge_ids"],
            )
            col_bufs[target_col] = _empty_buf()

        initialized = iterator.initialize()
        if initialized:
            self._log("Iterator ready, baking shapes..." if announced else f"{pass_label}: baking shapes...")
        elif announced:
            self._log("Iterator found no geometry in this context")
        last_reported = 0
        if initialized:
            while True:  # Main loop.
                if (progress := iterator.progress()) >= last_reported + 10:
                    last_reported = progress - progress % 10
                    self._log(f"  {last_reported}% ({len(results)} shapes baked)")
                shape = iterator.get()
                assert isinstance(shape, W.triangulation_element)
                element = self.file.by_id(shape.id)
                results.add(element)
                geometry = shape.geometry

                storey_id = guid_to_storey.get(shape.guid)
                target_col = get_collection(storey_id, element)

                # Elements with a lot of geometry benefit from instancing to save memory
                if ifcopenshell.util.shape.get_faces(geometry).shape[0] > 333:  # 333 tris
                    self.process_occurrence(shape, target_col)
                    if not iterator.next():
                        for col in list(col_bufs.keys()):
                            _flush_buf(col)
                        break  # Break from main loop.
                    continue

                buf = col_bufs.setdefault(target_col, _empty_buf())

                # fork 2026-12-17: colours from the IFC style, same rule as opening the IFC (link_colour.py)
                ms = np.array(
                    [default_mat[0]] + [self.link_colours.colours(m) for m in shape.geometry.materials],
                    dtype=np.float32,
                )
                mi = ifcopenshell.util.shape.get_faces_material_style_ids(shape.geometry)
                buf["materials"].append(ms)
                buf["material_ids"].append(mi + buf["material_offset"] + 1)
                buf["material_offset"] += len(ms)

                matrix = np.frombuffer(shape.transformation_buffer).reshape((4, 4), order="F")
                if gprops.has_blender_offset:
                    matrix = ifcopenshell.util.geolocation.global2local(
                        matrix,
                        float(gprops.blender_offset_x) * self.unit_scale,
                        float(gprops.blender_offset_y) * self.unit_scale,
                        float(gprops.blender_offset_z) * self.unit_scale,
                        float(gprops.blender_x_axis_abscissa),
                        float(gprops.blender_x_axis_ordinate),
                    )
                vs = ifcopenshell.util.shape.get_vertices(shape.geometry)
                vs = np.hstack((vs, np.ones((len(vs), 1))))
                vs = (np.asmatrix(matrix) * np.asmatrix(vs).T).T.A
                vs = vs[:, :3].ravel()
                fs = ifcopenshell.util.shape.get_faces(shape.geometry).ravel()
                es = ifcopenshell.util.shape.get_edges(shape.geometry).ravel()
                buf["verts"].append(vs)
                buf["faces"].append(fs + buf["offset"])
                buf["edges"].append(es + buf["offset"])
                buf["offset"] += len(vs) // 3

                buf["guids"].append(shape.guid)
                if buf["guid_ids"]:
                    buf["guid_ids"].append((len(fs) // 3) + buf["guid_ids"][-1])
                else:
                    buf["guid_ids"].append(len(fs) // 3)
                # Same for edges (cumulative edge count per element), so line-only 2D chunks can be
                # traced back to their elements too (CAD View layer colours, diana-bonsai-fork).
                buf["edge_ids"].append((len(es) // 2) + (buf["edge_ids"][-1] if buf["edge_ids"] else 0))

                if buf["offset"] > chunk_size:
                    _flush_buf(target_col)

                if not iterator.next():
                    for col in list(col_bufs.keys()):
                        _flush_buf(col)
                    break  # Break main loop.
        return results

    def process_occurrence(self, shape: W.triangulation_element, collection: bpy.types.Collection) -> None:
        element = self.file.by_id(shape.id)

        mat = ifcopenshell.util.shape.get_shape_matrix(shape)

        geometry = shape.geometry
        mesh = self.meshes.get(geometry.id, None)
        if not mesh:
            verts = ifcopenshell.util.shape.get_vertices(geometry)
            material_ids = geometry.material_ids
            mesh = tool.Loader.create_mesh_from_shape(geometry, mesh)

            gprops = tool.Georeference.get_georeference_props()
            if gprops.has_blender_offset and verts.size and tool.Loader.is_point_far_away(verts[0], is_meters=True):
                vert: np.ndarray = verts[0]
                # Shift geometry close to the origin based off that first vert it found
                offset = ifcopenshell.util.shape_builder.np_translation_matrix(-vert)
                mat = offset @ mat

                mesh["has_cartesian_point_offset"] = True
                mesh["cartesian_point_offset"] = ",".join(vert.astype(str))
            else:
                mesh["has_cartesian_point_offset"] = False

            material_to_slot: dict[int, int] = {}
            max_slot_index = 0

            # fork 2026-12-17: colours from the IFC style, same rule as opening the IFC (link_colour.py)
            from bonsai.bim.module.project import link_colour

            if getattr(self, "link_colours", None) is None:
                self.link_colours = link_colour.LinkColours(self.file)
            for i, material in enumerate(geometry.materials):
                colours = self.link_colours.colours(material)
                material_name = link_colour.material_name(colours)
                blender_mat = self.blender_mats.get(material_name, None)
                if not blender_mat:
                    blender_mat = bpy.data.materials.new(material_name)
                    link_colour.apply(blender_mat, colours)
                    self.blender_mats[material_name] = blender_mat
                slot_index = mesh.materials.find(material.name)
                if slot_index == -1:
                    mesh.materials.append(blender_mat)
                    slot_index = max_slot_index
                    max_slot_index += 1
                material_to_slot[i] = slot_index

            material_index = np.array([(material_to_slot[i] if i != -1 else 0) for i in material_ids], dtype="I")

            mesh.polygons.foreach_set("material_index", material_index)
            mesh.update()

            self.meshes[geometry.id] = mesh

        obj = bpy.data.objects.new(tool.Loader.get_name(element), mesh)
        obj.matrix_world = tool.Loader.apply_blender_offset_to_matrix_world(obj, mat)

        obj["guids"] = [shape.guid]
        obj["guid_ids"] = [len(mesh.polygons)]
        obj["db"] = self.db_filepath
        obj["ifc_filepath"] = self.filepath

        collection.objects.link(obj)

    def create_object(
        self,
        collection: bpy.types.Collection,
        verts: np.ndarray,
        faces: np.ndarray,
        edges: np.ndarray,
        materials: list[bpy.types.Material],
        material_ids: np.ndarray,
        guids: list[str],
        guid_ids: list[int],
        edge_ids: list[int] | None = None,
    ) -> None:
        num_vertices = len(verts) // 3
        if not num_vertices:
            return

        mesh = tool.Loader.create_mesh_from_shape(verts=verts.reshape(-1, 3), faces=faces.reshape(-1, 3))

        for material in materials:
            mesh.materials.append(material)
        if material_ids.size > 0 and len(mesh.polygons) == len(material_ids):
            mesh.polygons.foreach_set("material_index", material_ids)

        # Curve-only representations (e.g. 2D Plan/FootPrint annotations) have
        # no faces, so fall back to the edges from the original tessellation.
        if not faces.size and edges.size:
            num_edges = len(edges) // 2
            mesh.edges.add(num_edges)
            mesh.edges.foreach_set("vertices", edges)
            is_wire_only = True
        else:
            is_wire_only = False

        mesh.update()

        obj = bpy.data.objects.new("Chunk", mesh)
        obj["guids"] = list(guids)
        obj["guid_ids"] = list(guid_ids)
        if is_wire_only and edge_ids:
            obj["edge_ids"] = list(edge_ids)
        obj["db"] = self.db_filepath
        obj["ifc_filepath"] = self.filepath

        collection.objects.link(obj)


class QueryLinkedElement(bpy.types.Operator):
    bl_idname = "bim.query_linked_element"
    bl_label = "Query Linked Element"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        assert context.area
        return context.area.type == "VIEW_3D"

    def execute(self, context) -> set["rna_enums.OperatorReturnItems"]:
        LinksData.linked_data = {}
        props = tool.Project.get_project_props()
        props.queried_obj = None
        hidden_list.query(context, None)  # fork

        assert context.screen
        for area in context.screen.areas:
            if area.type == "PROPERTIES":
                for region in area.regions:
                    if region.type == "WINDOW":
                        region.tag_redraw()
            elif area.type == "VIEW_3D":
                area.tag_redraw()

        assert context.region and context.region_data
        region = context.region
        rv3d = context.region_data
        coord = (self.mouse_x, self.mouse_y)
        origin = region_2d_to_origin_3d(region, rv3d, coord)
        direction = region_2d_to_vector_3d(region, rv3d, coord)
        hit, location, normal, face_index, obj, instance_matrix = tool.Blender.ray_cast_scene(
            context, origin, direction
        )
        if not hit:
            self.report({"INFO"}, "No object found.")
            return {"FINISHED"}

        if not tool.Project.Link.is_linked_element(obj):
            # fork: an element of the open model answers too
            obj = obj.original
            element = tool.Ifc.get_entity(obj)
            if element is None or not getattr(element, "GlobalId", None):
                self.report({"INFO"}, "Object is not an IFC element.")
                return {"FINISHED"}
            tool.Project.Link.deselect_queried_linked_element()
            hidden_list.query(context, obj)
            self.report({"INFO"}, f"Loaded data for {element.GlobalId}")
            return {"FINISHED"}

        guid = tool.Project.Link.get_guid_by_face_index(obj, face_index)
        assert guid is not None
        tool.Project.Link.select_linked_element(context, obj, guid, instance_matrix)

        self.report({"INFO"}, f"Loaded data for {guid}")
        ProjectDecorator.install(bpy.context)
        return {"FINISHED"}

    def invoke(self, context, event):
        self.mouse_x = event.mouse_region_x
        self.mouse_y = event.mouse_region_y
        return self.execute(context)


class DeselectQueriedLinkedElement(bpy.types.Operator):
    bl_idname = "bim.deselect_queried_linked_element"
    bl_label = "Deselect Queried Element"
    bl_description = "Clear the queried element: its highlight and its info (ESC in the Explore Tool)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context) -> set["rna_enums.OperatorReturnItems"]:
        from bonsai.bim.module.simple import explore_menu

        if explore_menu.close(context):  # fork: Esc first closes the rows that Explore opened in Simple
            context.area.tag_redraw()
            return {"FINISHED"}
        if hidden_list.queried(context.scene):  # fork: an element of the open model
            hidden_list.query(context, None)
            for area in context.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()
            return {"FINISHED"}
        if not tool.Project.get_project_props().queried_obj:
            return {"CANCELLED"}
        tool.Project.Link.deselect_queried_linked_element()
        LinksData.linked_data = {}
        assert context.screen
        for area in context.screen.areas:
            if area.type in {"VIEW_3D", "PROPERTIES"}:
                area.tag_redraw()
        return {"FINISHED"}


class HideQueriedLinkedElement(bpy.types.Operator):
    bl_idname = "bim.hide_queried_linked_element"
    bl_label = "Hide Queried Linked Element"
    bl_description = (
        "Hide the queried element.\n\n"
        "SHIFT+Click (or SHIFT+H in Explore Tool) to hide everything "
        "in the currently selected model, but the queried element.\n"
        "ALT+Click (or ALT+H in Explore Tool) to show everything that was hidden again."
    )
    bl_options = {"REGISTER", "UNDO"}

    unhide_all: bpy.props.BoolProperty(options={"SKIP_SAVE"})
    hide_all_except: bpy.props.BoolProperty(options={"SKIP_SAVE"})

    if TYPE_CHECKING:
        unhide_all: bool
        hide_all_except: bool

    def invoke(self, context, event):
        self.unhide_all = event.alt
        self.hide_all_except = event.shift
        return self.execute(context)

    def execute(self, context) -> set["rna_enums.OperatorReturnItems"]:
        props = tool.Project.get_project_props()

        if self.unhide_all:
            return self.run_unhide_all()

        if element := hidden_list.queried_element(context):  # fork: an element of the open model
            if self.hide_all_except:
                hidden_list.isolate(context, [element], f"{element.is_a()} {element.Name or element.GlobalId}")
            else:
                hidden_list.hide_element(context, element)
                hidden_list.query(context, None)
            return {"FINISHED"}

        if self.hide_all_except:
            return self.run_hide_all_except()

        obj = props.queried_obj
        if not obj:
            self.report({"INFO"}, "No object is queried to hide.")
            return {"FINISHED"}
        guid = props.queried_guid
        # Shared, diff-based and undoable (see link_visibility.py) instead of
        # tool.Project.Link.hide_linked_element.
        link_visibility.hide_elements(context, {guid}, label="Hide Queried Element")
        tool.Project.Link.deselect_queried_linked_element()

        self.report({"INFO"}, "Queried object is now hidden.")
        return {"FINISHED"}

    def run_unhide_all(self) -> set["rna_enums.OperatorReturnItems"]:
        props = tool.Project.get_project_props()
        hidden_list.show_all(bpy.context)  # fork: what was hidden in the open model
        if not props.links:
            return {"FINISHED"}
        # Only touches what's actually hidden - a no-op costs a few ms instead of rewriting every chunk.
        link_visibility.unhide_all(bpy.context)
        self.report({"INFO"}, "Everything that was hidden shows again.")
        return {"FINISHED"}

    def run_hide_all_except(self) -> set["rna_enums.OperatorReturnItems"]:
        props = tool.Project.get_project_props()
        obj = props.queried_obj
        if not obj:
            self.report({"INFO"}, "No object is queried.")
            return {"FINISHED"}
        # Derive the link from the queried object itself, not props.active_link -
        # that's just whichever row is selected in the separate Links UI list,
        # which querying an element in the viewport never syncs.
        link = tool.Project.get_link_by_object(obj)
        if not link:
            self.report({"INFO"}, "Could not determine which linked model the queried object belongs to.")
            return {"FINISHED"}
        guid = props.queried_guid
        print(f"[Hide All Except] Queried object: {obj.name!r} ({guid}) -> link: {link.name!r}")
        # Hides the link handle and shows just this element's chunk through a small isolation
        # collection, instead of hiding every chunk of the link one by one.
        link_visibility.isolate(bpy.context, link, {guid})
        self.report({"INFO"}, "All other linked model geometry is now hidden.")
        return {"FINISHED"}


class HideQueriedElementIfcClass(bpy.types.Operator):
    bl_idname = "bim.hide_queried_element_ifc_class"
    bl_label = "Hide IFC Class"
    bl_description = "Hide every element of the queried element's IFC class within its own model"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context) -> set["rna_enums.OperatorReturnItems"]:
        from bonsai.bim.module.project.data import LinksData

        if element := hidden_list.queried_element(context):  # fork: an element of the open model
            hidden_list.hide_class(context, element.is_a())
            hidden_list.query(context, None)
            return {"FINISHED"}
        props = tool.Project.get_project_props()
        obj = props.queried_obj
        if not obj:
            self.report({"INFO"}, "No object is queried.")
            return {"FINISHED"}
        ifc_class = LinksData.linked_data.get("attributes", {}).get("IFC Class")
        if not ifc_class:
            self.report({"INFO"}, "Could not determine the queried element's IFC class.")
            return {"FINISHED"}
        link = tool.Project.get_link_by_object(obj)
        if not link:
            self.report({"INFO"}, "Could not determine which linked model the queried object belongs to.")
            return {"FINISHED"}
        print(
            f"[Hide IFC Class] Queried object: {obj.name!r} ({props.queried_guid}, class={ifc_class!r}) "
            f"-> searching link: {link.name!r}"
        )
        guids = link_visibility.with_geometry(link, link_visibility.class_guids(link, ifc_class))
        link_visibility.hide_elements(context, guids, label=f"Hide IFC Class {ifc_class}")
        self.report({"INFO"}, f"Hid {len(guids)} {ifc_class} element(s).")
        return {"FINISHED"}


class IsolateQueriedElementIfcClass(bpy.types.Operator):
    bl_idname = "bim.isolate_queried_element_ifc_class"
    bl_label = "Isolate IFC Class"
    bl_description = (
        "Show only the elements of the queried element's IFC class within its linked model "
        "(other linked models keep their visibility, like Hide All Except). Unhide All restores everything"
    )
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context) -> set["rna_enums.OperatorReturnItems"]:
        from bonsai.bim.module.project.data import LinksData

        if element := hidden_list.queried_element(context):  # fork: an element of the open model
            same = tool.Ifc.get().by_type(element.is_a(), include_subtypes=False)
            hidden_list.isolate(context, same, f"{element.is_a()} (all {len(same)})")
            return {"FINISHED"}
        props = tool.Project.get_project_props()
        obj = props.queried_obj
        if not obj:
            self.report({"INFO"}, "No object is queried.")
            return {"FINISHED"}
        ifc_class = LinksData.linked_data.get("attributes", {}).get("IFC Class")
        if not ifc_class:
            self.report({"INFO"}, "Could not determine the queried element's IFC class.")
            return {"FINISHED"}
        link = tool.Project.get_link_by_object(obj)
        if not link:
            self.report({"INFO"}, "Could not determine which linked model the queried object belongs to.")
            return {"FINISHED"}
        print(f"[Isolate IFC Class] Queried object: {obj.name!r} (class={ifc_class!r}) -> link: {link.name!r}")
        guids = link_visibility.with_geometry(link, link_visibility.class_guids(link, ifc_class))
        link_visibility.isolate(context, link, guids, label=f"Isolate IFC Class {ifc_class}")
        self.report({"INFO"}, f"Showing only {len(guids)} {ifc_class} element(s) in {link.name}.")
        return {"FINISHED"}


class AppendInspectedLinkedElement(AppendLibraryElement):
    bl_idname = "bim.append_inspected_linked_element"
    bl_label = "Append Inspected Linked Element"
    bl_description = "Append inspected linked element"
    bl_options = {"REGISTER", "UNDO"}

    def _execute(self, context):
        from bonsai.bim.module.project.data import LinksData

        props = tool.Project.get_project_props()
        if not LinksData.linked_data:
            self.report({"INFO"}, "No linked element found.")
            return {"CANCELLED"}

        guid = LinksData.linked_data["attributes"].get("GlobalId")
        if guid is None:
            self.report({"INFO"}, "Cannot find Global Id for element.")
            return {"CANCELLED"}

        queried_obj = props.queried_obj
        assert queried_obj

        ifc_file = tool.Ifc.get()
        linked_ifc_file: ifcopenshell.file
        linked_ifc_file = ifcopenshell.open(queried_obj["ifc_filepath"])
        if ifc_file.schema_identifier != linked_ifc_file.schema_identifier:
            self.report(
                {"ERROR"},
                f"Schema of linked file ({linked_ifc_file.schema_identifier}) is not compatible with the current IFC file ({ifc_file.schema_identifier}).",
            )
            return {"CANCELLED"}

        element_to_append = linked_ifc_file.by_guid(guid)
        element = ifcopenshell.api.project.append_asset(
            tool.Ifc.get(),
            library=linked_ifc_file,
            element=element_to_append,
        )
        self.import_product_from_ifc(element, context)
        element_type = ifcopenshell.util.element.get_type(element)
        if element_type and tool.Ifc.get_object(element_type) is None:
            self.import_type_from_ifc(element_type, context)

        return {"FINISHED"}


class EnableCulling(bpy.types.Operator):
    bl_idname = "bim.enable_culling"
    bl_label = "Enable Culling"
    bl_options = {"REGISTER"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.last_view_corners = None
        self.total_mousemoves = 0
        self.cullable_objects = []

    def modal(self, context, event) -> set["rna_enums.OperatorReturnItems"]:
        if not LinksData.enable_culling:
            for obj in bpy.context.visible_objects:
                if obj.type == "MESH" and obj.name.startswith("Ifc"):
                    obj.display_type = "SOLID"
            self.cullable_objects = []
            return {"CANCELLED"}

        # Even if the view is changing, there are certain scenarios where we
        # don't want to apply culling. For example, if we scroll to zoom but
        # are simultaneously moving our mouse, or if we `Zoom to Selected`. A
        # dumb but seemingly effective way is to count MOUSEMOVE events. If at
        # least 3 consecutive events occur, you're probably not doing some
        # other navigational thing.
        if event.type == "MOUSEMOVE":
            self.total_mousemoves += 1
        else:
            self.total_mousemoves = 0

        # Fork: events can arrive without a 3D view region (e.g. its region was rebuilt) - skip
        # them instead of failing, which ended culling while its button still read "on".
        if context.region_data is None:
            return {"PASS_THROUGH"}

        if self.total_mousemoves > 2 and self.is_view_changed(context):
            self.total_mousemoves = 0
            camera_position = context.region_data.view_matrix.inverted().translation
            for obj in self.cullable_objects:
                if obj.type == "MESH" and obj.name.startswith("Ifc"):
                    if self.is_object_in_view(obj, context, camera_position):
                        obj.display_type = "SOLID"
                    elif obj.display_type != "BOUNDS":
                        obj.display_type = "BOUNDS"

        return {"PASS_THROUGH"}

    def is_view_changed(self, context: bpy.types.Context) -> bool:
        view_matrix = context.region_data.view_matrix
        projection_matrix = context.region_data.window_matrix
        vp_matrix = projection_matrix @ view_matrix

        # Get NDC coordinates of the viewport corners
        viewport_corners = [Vector((-1, -1, 0)), Vector((1, -1, 0)), Vector((1, 1, 0)), Vector((-1, 1, 0))]
        ndc_corners = [vp_matrix @ Vector((corner.x, corner.y, -1, 1)) for corner in viewport_corners]
        ndc_corners = [(corner / corner.w).xy for corner in ndc_corners]

        if self.last_view_corners != ndc_corners:
            self.last_view_corners = ndc_corners
            return True
        return False

    def is_object_in_view(self, obj: bpy.types.Object, context: bpy.types.Context, camera_position: Vector) -> bool:
        # Get the view matrix and the projection matrix from the active viewport
        view_matrix = context.region_data.view_matrix
        projection_matrix = context.region_data.window_matrix
        # Calculate the combined view projection matrix
        vp_matrix = projection_matrix @ view_matrix
        obj_matrix_world = obj.matrix_world

        # Transform each corner of the bounding box using the view projection matrix
        # and check if it's inside the normalized device coordinates (NDC) space
        for corner in [obj_matrix_world @ Vector(corner) for corner in obj.bound_box]:
            ndc = vp_matrix @ corner.to_4d()
            ndc /= ndc.w
            if -1 <= ndc.x <= 1 and -1 <= ndc.y <= 1 and 0 <= ndc.z <= 1:
                # At least one corner is inside the view, so the object is visible
                break
        else:
            return False

        # Check if the object is too far away from the camera
        object_center = obj.matrix_world.translation
        distance_threshold = 900  # 30m squared
        if (camera_position - object_center).length_squared > distance_threshold:
            # The object is too far away, so consider it not visible
            return False
        return True

    def invoke(self, context: bpy.types.Context, event: bpy.types.Event) -> set["rna_enums.OperatorReturnItems"]:
        LinksData.enable_culling = True
        self.cullable_objects = []
        for obj in bpy.context.visible_objects:
            if obj.type == "MESH" and obj.name.startswith("Ifc") and max(obj.dimensions) < 0.6:
                self.cullable_objects.append(obj)
                camera_position = context.region_data.view_matrix.inverted().translation
                if not self.is_object_in_view(obj, context, camera_position):
                    obj.display_type = "BOUNDS"
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}


class DisableCulling(bpy.types.Operator):
    bl_idname = "bim.disable_culling"
    bl_label = "Disable Culling"
    bl_options = {"REGISTER"}

    def execute(self, context):
        LinksData.enable_culling = False
        return {"FINISHED"}


class RefreshClippingPlanes(bpy.types.Operator):
    bl_idname = "bim.refresh_clipping_planes"
    bl_label = "Refresh Clipping Planes"
    bl_options = {"REGISTER"}

    is_running: bool = False  # class-level guard — prevents multiple concurrent modals

    # 2026-09-08: per-tick GPU clip refresh below is deliberately kept
    # exactly as shipped (see git history around commit c5bd2c025 for a
    # once-per-drag alternative that was reverted after being implicated in
    # an orbit/zoom sluggishness on Windows, confirmed by A/B testing but
    # never root-caused - see feature_clipping_plane_fill.md memory).
    #
    # Fill suppression *during* a drag is still handled here (below), but
    # firing fill regeneration once the drag *ends* is NOT - that used to be
    # inferred here too, by tracking window.modal_operators transitioning
    # True->False across ticks, but a live caller-tracking diagnostic caught
    # this modal() firing in rapid sub-millisecond bursts (1000+ calls/sec)
    # at times, each burst able to trigger real ~4s regenerate() runs back
    # to back - this modal() ticks on every event from every tool, so
    # inferring one specific gizmo's drag-end from it was fragile. That
    # responsibility now lives directly in gizmo.py's ClippingPlane
    # GizmoGroup instead, which actually owns the arrow gizmo's drag and
    # doesn't need to infer anything about it.
    #
    # Separately: fill suppression used to be tracked via plain
    # LEFTMOUSE/MIDDLEMOUSE/RIGHTMOUSE PRESS/RELEASE - broken, because a
    # gizmo-owned drag's own RELEASE event never reaches this background
    # modal (only its PRESS does, confirmed live), so that flag got stuck
    # "button down" forever after the first arrow-gizmo drag in a session,
    # silently disabling fill regeneration for the rest of it (the
    # "fill doesn't update, have to toggle the checkbox" bug). Fixed by
    # reading window.modal_operators directly instead - live, accurate
    # state, not something we track ourselves.
    _GIZMO_DRAG_OPERATOR = "GIZMOGROUP_OT_gizmo_tweak"

    @classmethod
    def _is_gizmo_dragging(cls, context: bpy.types.Context) -> bool:
        window = context.window
        if not window:
            return False
        return any(op.bl_idname == cls._GIZMO_DRAG_OPERATOR for op in window.modal_operators)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.total_planes = None  # not known yet: started after the last plane was deleted, it still takes the cut away
        self.camera = None
        self._last_plane_matrices: dict[bpy.types.Object, tuple[float, ...]] = {}

    def invoke(self, context, event):
        RefreshClippingPlanes.is_running = True
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def cancel(self, context):
        RefreshClippingPlanes.is_running = False

    @staticmethod
    def _snapshot_matrix(obj: bpy.types.Object) -> tuple[float, ...]:
        # Plain floats, not tuple(obj.matrix_world) - mathutils Vectors stay
        # live-linked to the object, so a naive tuple() doesn't freeze a
        # snapshot (confirmed live earlier this session: comparing a
        # "captured" live-linked tuple against itself later is always
        # trivially equal, since it's still tracking the current transform).
        return tuple(f for row in obj.matrix_world for f in row)

    @classmethod
    def _plane_moved(cls, obj: bpy.types.Object, last: "tuple[float, ...] | None") -> bool:
        # Not tool.Ifc.is_moved() - that's a shared, general-purpose utility
        # used across Bonsai for IFC placement-commit decisions, and its
        # rotation check (angle between two rotation matrices via arccos)
        # was found live to permanently read ~0.1 degrees - just over its
        # own 0.1 degree tolerance - for one specific clip plane's exact
        # orientation, a genuine float32 precision edge case in that
        # formula, not a real difference (the matrices print identically).
        # That made should_refresh permanently true for the whole session,
        # so refresh_clipping_planes() and schedule_regenerate() fired on
        # every single tick, forever, once that plane existed - this is
        # what actually caused the "sluggish the whole time fill is active"
        # reports, not the drag-detection mechanism. A plain per-element
        # comparison with a fixed tolerance has no such blowup.
        if last is None:
            return True
        current = cls._snapshot_matrix(obj)
        return any(abs(a - b) > 1e-5 for a, b in zip(current, last))

    def modal(self, context, event):
        # diana-bonsai-fork audit 2026-12-15: an exception would end this modal while is_running stays True,
        # and nothing restarts it (CreateClippingPlane/BCF2/reload check the flag), so planes stopped
        # updating the cut for the rest of the session. One bad tick is logged and skipped instead.
        try:
            return self._modal(context, event)
        except Exception:
            traceback.print_exc()
            return {"PASS_THROUGH"}

    def _modal(self, context, event):
        is_gizmo_dragging = self._is_gizmo_dragging(context)

        should_refresh = False
        props = tool.Project.get_project_props()

        self.clean_deleted_planes(context)

        for clipping_plane in props.clipping_planes:
            obj = clipping_plane.obj
            if obj and self._plane_moved(obj, self._last_plane_matrices.get(obj)):
                should_refresh = True
                break

        if (camera := context.scene.camera) and camera.visible_get() and tool.Ifc.get_entity(camera):
            camera = context.scene.camera
        else:
            camera = None

        if self.camera != camera:
            should_refresh = True
        elif self.camera and tool.Ifc.is_moved(self.camera, ifc_only=False):
            should_refresh = True

        total_planes = len(props.clipping_planes)
        if should_refresh or total_planes != self.total_planes:
            self.camera = camera
            if self.refresh_clipping_planes(context) != {"FINISHED"}:
                # No 3D view in this screen (e.g. a maximised Outliner): try again on a later tick.
                return {"PASS_THROUGH"}
            # The GPU clip planes above stay live during a drag (cheap, and
            # that's the point of dragging - seeing the cut move). The fill
            # rebuild is the expensive part (bisect + per-chunk sqlite
            # lookups across every candidate), so it's skipped entirely while
            # the arrow gizmo is actively being dragged - gizmo.py fires it
            # once, directly, the moment the drag actually ends (see the
            # class docstring above). G/R/S needs none of this: it already
            # fully captures every event for its own duration, so should_refresh
            # only ever becomes true here right after it finishes, same as
            # always - firing fill then is correct, not something to suppress.
            if props.clipping_plane_fill and not is_gizmo_dragging:
                clipping_plane_fill.schedule_regenerate()
            for clipping_plane in props.clipping_planes:
                if clipping_plane.obj:
                    tool.Geometry.record_object_position(clipping_plane.obj)
                    self._last_plane_matrices[clipping_plane.obj] = self._snapshot_matrix(clipping_plane.obj)
            self.total_planes = total_planes
        return {"PASS_THROUGH"}

    def clean_deleted_planes(self, context: bpy.types.Context) -> None:
        props = tool.Project.get_project_props()
        while True:
            for i, clipping_plane in enumerate(props.clipping_planes):
                if clipping_plane.obj:
                    try:
                        clipping_plane.obj.name
                    except:
                        props.clipping_planes.remove(i)
                        break
                else:
                    props.clipping_planes.remove(i)
                    break
            else:
                break

    def refresh_clipping_planes(self, context):
        # KNOWN GAP (deliberately deferred 2026-07-07): this writes
        # region_data.clip_planes/use_clip_planes from Project clipping
        # planes ONLY — Clip Box (bonsai/tool/clip_box.py) drives the same
        # RegionView3D properties independently and can overwrite this
        # wholesale, or vice versa. Only matters if both features are used
        # at once; see the matching notes on ClipBox.refresh()/
        # apply_clip_planes() and session_next_actions.md "Unify Clip Box /
        # Project clipping planes" before changing this for that case
        # (e.g. after a future upstream Clip Box merge).
        from itertools import cycle

        import bmesh

        # diana-bonsai-fork audit 2026-12-15: no 3D view in the current screen (maximised Outliner etc.)
        # used to raise StopIteration here and kill the refresh modal.
        screen = bpy.context.screen
        area = next((a for a in screen.areas if a.type == "VIEW_3D"), None) if screen else None
        region = next((r for r in area.regions if r.type == "WINDOW"), None) if area else None
        data = region.data if region else None
        if data is None:
            return {"CANCELLED"}

        props = tool.Project.get_project_props()
        # See 6452 and 6478.
        # if not len(props.clipping_planes) and not self.camera:
        if not len(props.clipping_planes):
            data.use_clip_planes = False
        else:
            with bpy.context.temp_override(area=area, region=region):
                # clip_border()'s only job here is flipping use_clip_planes on
                # - the actual clip_planes VALUES below are computed and
                # written independently, regardless of anything clip_border()
                # itself does. But it's a real border-select-style operator:
                # internally it samples the viewport's depth buffer to define
                # its clip volume, an expensive GPU readback that scales with
                # how much geometry is actually visible/unclipped at call
                # time. Confirmed live via `py-spy dump` on a genuinely hung
                # Blender process (2026-09-07): moving a plane to a position
                # that clips nothing suddenly leaves far more of a heavy
                # multi-link scene visible for that readback, and this call
                # was blocking the main thread for a very long time - reported
                # as "almost unresponsive," recoverable only by deleting the
                # plane or disabling fill (both stop further refreshes from
                # re-triggering this same call). Only needed once, to turn
                # use_clip_planes on in the first place - every call after
                # that was pure redundant cost. This call happens on every
                # single mousemove tick during a drag (per-tick refresh, not
                # once-per-drag), so this guard matters even more here than
                # a once-per-drag version of this fix would need it to.
                if not data.use_clip_planes:
                    # fork: the whole view; without a size Blender's box is empty, and nothing can be picked in Edit Mode
                    bpy.ops.view3d.clip_border(xmin=0, ymin=0, xmax=region.width, ymax=region.height)

                clip_planes = []
                for clipping_plane in tool.Project.get_project_props().clipping_planes:
                    obj = clipping_plane.obj
                    if not obj:
                        continue

                    bm = bmesh.new()
                    bm.from_mesh(obj.data)

                    world_matrix = obj.matrix_world

                    bm.faces.ensure_lookup_table()
                    if not bm.faces:  # plane mesh with its face deleted in Edit Mode: no cut from it
                        bm.free()
                        continue
                    face = bm.faces[0]
                    center = world_matrix @ face.calc_center_median()
                    normal = world_matrix.to_3x3() @ face.normal * -1
                    center += normal * -0.01

                    normal.normalize()
                    distance = -center.dot(normal)
                    clip_plane = (normal.x, normal.y, normal.z, distance)
                    clip_planes.append(clip_plane)
                    bm.free()

                # See 6452 and 6478.
                # if self.camera:
                #     normal = self.camera.matrix_world.col[2].to_3d()
                #     normal *= -1
                #     center = self.camera.matrix_world.translation
                #     distance = -center.dot(normal)
                #     clip_plane = (normal.x, normal.y, normal.z, distance)
                #     clip_planes.append(clip_plane)

                if clip_planes:
                    clip_planes = cycle(clip_planes)
                    data.clip_planes = [tuple(next(clip_planes)) for i in range(0, 6)]
                else:
                    data.use_clip_planes = False
        data.update()
        region.tag_redraw()
        if not tool.ClipBox.get_active_planes():
            planes = [tuple(p) for p in data.clip_planes] if data.use_clip_planes else None
            tool.ClipBox.cut_every_tab(planes, but=data)
        # diana-bonsai-fork 2026-12-09: only 3D views show the cut. Upstream redrew EVERY area here, and this
        # runs on every mouse step of a clip plane drag, so open panels (e.g. Links, slow on Windows) were
        # rebuilt on every step too.
        [a.tag_redraw() for a in bpy.context.screen.areas if a.type == "VIEW_3D"]
        return {"FINISHED"}


_CLIPPING_PLANE_COLLECTION_NAME = "Clipping Planes"


def _get_clipping_plane_collection(context: bpy.types.Context) -> bpy.types.Collection:
    # A dedicated collection outside the IFC spatial hierarchy - ClippingPlane
    # objects aren't IFC elements and shouldn't end up nested under whatever
    # IfcBuildingStorey happens to be the active collection at creation time.
    collection = bpy.data.collections.get(_CLIPPING_PLANE_COLLECTION_NAME)
    if collection is None:
        collection = bpy.data.collections.new(_CLIPPING_PLANE_COLLECTION_NAME)
    if not context.scene.collection.children.get(collection.name):
        context.scene.collection.children.link(collection)
    return collection


# diana-bonsai-fork audit 2026-12-15: shared by Load Clipping Planes and the clash Saved View restore, which
# cannot call bim.create_clipping_plane (it is an interactive modal now: called from code it does nothing).
def add_clipping_plane_object(
    context: bpy.types.Context, matrix_world=None, name: str = "ClippingPlane"
) -> bpy.types.Object:
    """Make a clipping plane object like CreateClippingPlane does and register it in props.clipping_planes.
    Call start_clipping_plane_display() once afterwards so the cut follows the planes."""
    vertices = [(-0.5, -0.5, 0), (0.5, -0.5, 0), (0.5, 0.5, 0), (-0.5, 0.5, 0)]
    mesh = bpy.data.meshes.new(name="ClippingPlane")
    mesh.from_pydata(vertices, [], [(0, 1, 2, 3)])
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    obj.show_in_front = True
    obj.display_type = "WIRE"
    _get_clipping_plane_collection(context).objects.link(obj)
    if matrix_world is not None:
        obj.matrix_world = matrix_world
    tool.Project.get_project_props().clipping_planes.add().obj = obj
    return obj


def start_clipping_plane_display(context: bpy.types.Context) -> None:
    """Install the plane decorator and start the refresh modal (once) that keeps the viewport cut in sync."""
    if not tool.Project.get_project_props().clipping_planes:
        return
    ClippingPlaneDecorator.install(context)
    if not RefreshClippingPlanes.is_running:
        bpy.ops.bim.refresh_clipping_planes("INVOKE_DEFAULT")


class CreateClippingPlane(bpy.types.Operator):
    bl_idname = "bim.create_clipping_plane"
    bl_label = "Create Clipping Plane"
    bl_description = (
        "Move mouse over a surface and click to place a clipping plane aligned to it. Press Escape to cancel"
    )
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context, event):
        props = tool.Project.get_project_props()
        for i in range(len(props.clipping_planes) - 1, -1, -1):
            cp = props.clipping_planes[i]
            stale = not cp.obj
            if not stale:
                try:
                    cp.obj.name
                except Exception:
                    stale = True
            if stale:
                props.clipping_planes.remove(i)
        if len(props.clipping_planes) > 5:
            self.report({"INFO"}, "Maximum of six clipping planes allowed.")
            return {"FINISHED"}

        vertices = [(-0.5, -0.5, 0), (0.5, -0.5, 0), (0.5, 0.5, 0), (-0.5, 0.5, 0)]
        mesh = bpy.data.meshes.new(name="ClippingPlane")
        mesh.from_pydata(vertices, [], [(0, 1, 2, 3)])
        mesh.update()
        self.preview_obj = bpy.data.objects.new("ClippingPlane", mesh)
        self.preview_obj.show_in_front = True
        self.preview_obj.display_type = "WIRE"
        _get_clipping_plane_collection(context).objects.link(self.preview_obj)

        self.last_location = context.scene.cursor.location.copy()
        self.last_normal = Vector((0, 0, 1))
        self._place_preview(self.last_location, self.last_normal)

        ClippingPlaneDecorator.preview_obj = self.preview_obj
        ClippingPlaneDecorator.install(context)

        context.window_manager.modal_handler_add(self)
        context.workspace.status_text_set("LMB: Place clipping plane   |   Esc / RMB: Cancel")
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type == "MOUSEMOVE":
            region = context.region
            rv3d = context.region_data
            if region and rv3d:
                coord = (event.mouse_region_x, event.mouse_region_y)
                origin = region_2d_to_origin_3d(region, rv3d, coord)
                direction = region_2d_to_vector_3d(region, rv3d, coord)
                self.preview_obj.hide_set(True)
                hit, location, normal, _face_index, _obj, _matrix = tool.Blender.ray_cast_scene(
                    context, origin, direction
                )
                self.preview_obj.hide_set(False)
                if hit:
                    self.last_location = location
                    self.last_normal = normal
                    self._place_preview(location, normal)
            return {"RUNNING_MODAL"}

        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            return self._confirm(context)

        if event.type in {"RIGHTMOUSE", "ESC"}:
            return self._cancel(context)

        return {"PASS_THROUGH"}

    def _place_preview(self, location, normal):
        z_axis = Vector((0, 0, 1))
        rotation_matrix = z_axis.rotation_difference(normal).to_matrix().to_4x4()
        self.preview_obj.matrix_world = rotation_matrix
        self.preview_obj.matrix_world.translation = location

    def _confirm(self, context):
        context.workspace.status_text_set(None)
        ClippingPlaneDecorator.preview_obj = None
        new = tool.Project.get_project_props().clipping_planes.add()
        new.obj = self.preview_obj
        tool.Blender.set_active_object(self.preview_obj)
        ClippingPlaneDecorator.install(context)
        if not RefreshClippingPlanes.is_running:
            bpy.ops.bim.refresh_clipping_planes("INVOKE_DEFAULT")
        return {"FINISHED"}

    def _cancel(self, context):
        context.workspace.status_text_set(None)
        ClippingPlaneDecorator.preview_obj = None
        bpy.data.objects.remove(self.preview_obj, do_unlink=True)
        if not tool.Project.get_project_props().clipping_planes:
            ClippingPlaneDecorator.uninstall()
        return {"CANCELLED"}


class FlipClippingPlane(bpy.types.Operator):
    bl_idname = "bim.flip_clipping_plane"
    bl_label = "Flip Clipping Plane"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not tool.Project.get_project_props().clipping_planes_objs:
            cls.poll_message_set("There is no clipping plane to flip.")
            return False
        return True

    def execute(self, context):
        # fork: the only plane needs no selecting, and Shift+F with something else active is no longer a Python error
        planes, obj = tool.Project.get_project_props().clipping_planes_objs, context.active_object
        if obj not in planes:
            if len(planes) != 1:
                self.report({"WARNING"}, "Select the clipping plane to flip")
                return {"CANCELLED"}
            obj = planes[0]
        obj.rotation_euler[0] += radians(180)
        obj.rotation_euler[0] %= radians(360)
        context.view_layer.update()
        return {"FINISHED"}


CLIPPING_PLANES_FILE_NAME = "ClippingPlanes.json"  # TODO un-hardcode :=


class BIM_OT_save_clipping_planes(bpy.types.Operator):
    bl_idname = "bim.save_clipping_planes"
    bl_label = "Save Clipping Planes"
    bl_description = "Save Clipping Planes to Disk"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if IfcStore.path:
            return tool.Project.get_project_props().clipping_planes
        cls.poll_message_set("Please Save The IFC File")

    def execute(self, context):
        clipping_planes_to_serialize = defaultdict(dict)
        clipping_planes = tool.Project.get_project_props().clipping_planes
        for clipping_plane in clipping_planes:
            obj = clipping_plane.obj
            assert obj
            name = obj.name
            clipping_planes_to_serialize[name]["location"] = obj.location[0:3]
            clipping_planes_to_serialize[name]["rotation"] = obj.rotation_euler[0:3]
        with open(Path(IfcStore.path).with_name(CLIPPING_PLANES_FILE_NAME), "w") as file:
            json.dump(clipping_planes_to_serialize, file, indent=4)
        return {"FINISHED"}


class BIM_OT_load_clipping_planes(bpy.types.Operator):
    bl_idname = "bim.load_clipping_planes"
    bl_label = "Load Clipping Planes"
    bl_description = "Load Clipping Planes from Disk"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if filepath := IfcStore.path:
            if Path(filepath).with_name(CLIPPING_PLANES_FILE_NAME).exists():
                return True
            else:
                cls.poll_message_set(f"No Clipping Planes File in Folder {filepath}")
        else:
            cls.poll_message_set("Please Save The IFC File")

    def execute(self, context):
        # diana-bonsai-fork audit 2026-12-15: read the file BEFORE removing the current planes, and make the
        # planes directly - bim.create_clipping_plane is an interactive modal now and does nothing when
        # called from code, so this used to delete the planes and then fail with an IndexError.
        from mathutils import Euler

        try:
            with open(Path(IfcStore.path).with_name(CLIPPING_PLANES_FILE_NAME), "r") as file:
                clipping_planes_dict = json.load(file)
            planes = [
                (str(name), Vector(values["location"][:3]), Euler(values["rotation"][:3]))
                for name, values in clipping_planes_dict.items()
            ]
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            self.report({"ERROR"}, f"Could not read {CLIPPING_PLANES_FILE_NAME}: {e}")
            return {"CANCELLED"}
        props = tool.Project.get_project_props()
        if len(planes) > 6:
            self.report({"WARNING"}, f"{len(planes)} planes in the file, only the first six are used.")
            planes = planes[:6]
        bpy.data.batch_remove([o for o in props.clipping_planes_objs if o])
        props.clipping_planes.clear()
        for name, location, rotation in planes:
            obj = add_clipping_plane_object(context, name=name)
            obj.location = location
            obj.rotation_euler = rotation
        context.view_layer.update()
        start_clipping_plane_display(context)
        return {"FINISHED"}


class IFCFileHandlerOperator(bpy.types.Operator):
    bl_idname = "bim.load_project_file_handler"
    bl_label = "Import .ifc file"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    directory: bpy.props.StringProperty(subtype="FILE_PATH", options={"SKIP_SAVE", "HIDDEN"})
    files: bpy.props.CollectionProperty(type=bpy.types.OperatorFileListElement, options={"SKIP_SAVE", "HIDDEN"})

    if TYPE_CHECKING:
        directory: str
        files: list[bpy.types.OperatorFileListElement]

    def invoke(self, context, event):
        # Keeping code in .invoke() as we'll probably add some
        # popup windows later.

        def clean_up_path(path: str) -> str:
            # In Blender 4.5.6 there was a bug producing unncesseary double slash prefix
            # breaking the paths. Issue is not present in 5.0+ and is fixed in 4.5.7.
            # https://projects.blender.org/blender/blender/issues/153822
            if bpy.app.version == (4, 5, 6):
                blender_prefix = "//"
                if path.startswith(blender_prefix):
                    return path.removeprefix(blender_prefix)
            return path

        # `files` contain only .ifc files.
        filepath = Path(self.directory)
        # If user is just drag'n'dropping a single file -> load it as a new project,
        # if they're holding ALT -> link the file/files to the current project.
        if event.alt:
            # Passing self.files directly results in TypeError.
            serialized_files = [{"name": clean_up_path(f.name)} for f in self.files]
            return bpy.ops.bim.link_ifc(directory=self.directory, files=serialized_files)
        else:
            if len(self.files) == 1:
                return bpy.ops.bim.load_project(filepath=(filepath / clean_up_path(self.files[0].name)).as_posix())
            else:
                self.report(
                    {"INFO"},
                    "To link multiple IFC files hold ALT while drag'n'dropping them.",
                )
                return {"FINISHED"}


class BIM_FH_import_ifc(bpy.types.FileHandler):
    bl_label = "IFC File Handler"
    bl_import_operator = IFCFileHandlerOperator.bl_idname
    bl_file_extensions = ".ifc"

    # FileHandler won't work without poll_drop defined.
    @classmethod
    def poll_drop(cls, context):
        return True


class MeasureTool(bpy.types.Operator, PolylineOperator):
    bl_idname = "bim.measure_tool"
    bl_label = "Measure Tool"
    bl_options = {"REGISTER", "UNDO"}

    measure_type: bpy.props.StringProperty()
    measures_on_paper = True  # fork: see _onto_the_paper

    if TYPE_CHECKING:
        measure_type: str

    @classmethod
    def poll(cls, context):
        return context.space_data.type == "VIEW_3D"

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)
        self.input_options = ["D", "A", "X", "Y", "Z"]
        self.input_ui = tool.Polyline.create_input_ui(input_options=self.input_options)

    def modal(self, context, event):
        if self._handle_snap_timer(context, event):
            return {"RUNNING_MODAL"}

        PolylineDecorator.update(event, self.tool_state, self.input_ui, self.snapping_points[0])
        tool.Blender.update_viewport()

        self.handle_lock_axis(context, event)

        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            self.handle_mouse_move(context, event)
            return {"PASS_THROUGH"}

        custom_instructions = {
            "Choose Axis": {"icons": True, "keys": ["EVENT_X", "EVENT_Y", "EVENT_Z"]},
            "Choose Plane": {"icons": True, "keys": ["EVENT_SHIFT", "EVENT_X", "EVENT_Y", "EVENT_Z"]},
        }
        self.handle_instructions(context, custom_instructions)

        self.handle_mouse_move(context, event)

        self.choose_axis(event, z=True)

        self.choose_plane(event)

        self.handle_snap_selection(context, event)

        single_mode = False
        polyline_props = tool.Model.get_polyline_props()
        if (
            self.measure_type == "SINGLE"
            and polyline_props.insertion_polyline
            and len(polyline_props.insertion_polyline[0].polyline_points) >= 2
        ):
            single_mode = True

        if (
            not self.tool_state.is_input_on
            and event.value == "RELEASE"
            and event.type in {"RET", "NUMPAD_ENTER", "RIGHTMOUSE"}
        ) or single_mode:
            self.tool_state.plane_method = None
            tool.Polyline.move_polyline_to_measure(context, self.input_ui)
            MeasureDecorator.install(context)
            self.cleanup(context)
            return {"FINISHED"}

        self.handle_keyboard_input(context, event)

        self.handle_inserting_polyline(context, event)

        # Add measurement type to the insertion polyline
        polyline_data = polyline_props.insertion_polyline
        if not polyline_data:
            pass
        else:
            polyline_data = polyline_props.insertion_polyline[0]
            measurement_type = tool.Project.get_measure_tool_settings().measurement_type
            if not polyline_data.measurement_type:
                polyline_data.measurement_type = measurement_type

        tool.Polyline.calculate_area(context, self.input_ui)

        if event.type == "E":
            polyline_props.measurement_polyline.clear()
            MeasureDecorator.uninstall()
            tool.Blender.update_viewport()

        result = self.handle_cancelation(context, event)
        if result is not None:
            return result

        return {"RUNNING_MODAL"}

    def invoke(self, context, event):
        super().invoke(context, event)
        return {"RUNNING_MODAL"}


class BMeasureTool(bpy.types.Operator, PolylineOperator):
    bl_idname = "bim.b_measure_tool"
    bl_label = "Measure XYZ"
    bl_description = (
        "Click two points to measure X, Y, Z components and total distance. Ctrl turns snapping to "
        "corners and edges on and off. Measurements stay placed until deleted."
    )
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return context.space_data.type == "VIEW_3D"

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)
        self.input_options = ["D", "X", "Y", "Z"]
        self.input_ui = tool.Polyline.create_input_ui(input_options=self.input_options)

    def _run_face_snap(self, context, event):
        try:
            origin, _, direction = tool.Raycast.get_viewport_ray_data(
                context, (event.mouse_region_x, event.mouse_region_y)
            )
        except Exception:
            return
        depsgraph = context.evaluated_depsgraph_get()
        hit, location, normal, face_index, obj, hit_matrix = tool.Raycast.visible_ray_cast(
            context, depsgraph, origin, direction
        )
        if not hit:
            return
        point = Vector(location)
        snap_point = {
            "type": "Face",
            "point": point,
            "object": obj,
            "group": "Object",
            "distance": 9,
            "normal": Vector(normal),
        }
        pipe = tool.Raycast.get_pipe_center_radius(obj, point, Vector(normal), face_index, hit_matrix)
        if pipe:
            snap_point["point"], snap_point["pipe_radius"], snap_point["pipe_axis"] = pipe
            # Pipe + insulation sizes from the element's properties (diana-bonsai-fork, mep_sizes.py).
            snap_point["mep_text"], snap_point["mep_offset"] = mep_sizes.round_info(obj, face_index, pipe[1])
        else:
            duct = tool.Raycast.get_duct_center_dims(obj, point, Vector(normal), face_index, hit_matrix)
            if duct:
                (
                    snap_point["point"],
                    snap_point["duct_width"],
                    snap_point["duct_height"],
                    snap_point["duct_axis"],
                    snap_point["duct_ortho"],
                ) = duct
                snap_point["mep_text"], snap_point["mep_offset"] = mep_sizes.rect_info(
                    obj, face_index, duct[1], duct[2]
                )
        self.snapping_points = [snap_point]

    @staticmethod
    def _pipe_from_snap(snap: dict) -> "tuple[float, Vector] | None":
        if "pipe_radius" not in snap:
            return None
        return snap["pipe_radius"], snap["pipe_axis"], snap.get("mep_text"), snap.get("mep_offset", 0.0)

    @staticmethod
    def _duct_from_snap(snap: dict) -> "tuple[float, float, Vector, Vector] | None":
        if "duct_width" not in snap:
            return None
        return (
            snap["duct_width"],
            snap["duct_height"],
            snap["duct_axis"],
            snap["duct_ortho"],
            snap.get("mep_text"),
            snap.get("mep_offset", 0.0),
        )

    def _do_snap(self, context, event):
        if self._wants_snap(event):
            self._run_scene_ray_snap(context, event)
        else:
            self._run_face_snap(context, event)
        snap = self.snapping_points[0] if self.snapping_points else {}
        BMeasureDecorator.update(
            BMeasureDecorator.point1,
            snap.get("point"),
            BMeasureDecorator.point1_pipe,
            self._pipe_from_snap(snap),
            BMeasureDecorator.point1_duct,
            self._duct_from_snap(snap),
            BMeasureDecorator.point1_normal,
        )

    def _handle_snap_timer(self, context, event):
        if event.type == "INBETWEEN_MOUSEMOVE":  # coalesce, see ForkPolylineSnap._handle_snap_timer
            return True
        if self._switch_keys(context, event):
            return True
        if event.type != "TIMER":
            return False
        if self._wants_snap(event) and not self._is_navigating and self._timer_may_look(context, event):
            self._run_scene_ray_snap(context, event)
            snap_pt = self.snapping_points[0].get("point") if self.snapping_points else None
            # Ctrl-snap (vertex/edge precision) never carries pipe metadata — that's
            # only detected on the plain-hover face-snap path.
            BMeasureDecorator.update(
                BMeasureDecorator.point1,
                snap_pt,
                BMeasureDecorator.point1_pipe,
                None,
                BMeasureDecorator.point1_duct,
                None,
                BMeasureDecorator.point1_normal,
            )
            tool.Blender.update_viewport()
        return True

    def modal(self, context, event):
        if self._handle_snap_timer(context, event):
            return {"RUNNING_MODAL"}

        if event.type in {"ESC", "RIGHTMOUSE"}:
            if event.type == "ESC" and BMeasureDecorator.point1 is not None:
                # First Esc only cancels the in-progress start point, so the
                # tool stays active with a live cursor ready to place again.
                BMeasureDecorator.update(
                    None,
                    BMeasureDecorator.cursor,
                    None,
                    BMeasureDecorator.cursor_pipe,
                    None,
                    BMeasureDecorator.cursor_duct,
                    None,
                )
                tool.Blender.update_viewport()
                return {"RUNNING_MODAL"}
            # Exit without clearing committed widgets — they persist until
            # explicitly deleted (bim.delete_last_bmeasure_widget /
            # bim.all_widgets_off). Only drop the live in-progress state.
            BMeasureDecorator.update(None, None, None, None, None, None, None)
            context.window.cursor_set("DEFAULT")
            self._remove_snap_timer(context)
            tool.Blender.update_viewport()
            return {"CANCELLED"}

        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            return {"PASS_THROUGH"}

        if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
            self.mousemove_count += 1
            if self.mousemove_count > 3:
                self._do_snap(context, event)
                tool.Blender.update_viewport()

        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            snap = self.snapping_points[0] if self.snapping_points else {}
            snap_pt = snap.get("point")
            if snap_pt is None:
                return {"RUNNING_MODAL"}
            snap_pipe = self._pipe_from_snap(snap)
            snap_duct = self._duct_from_snap(snap)
            if BMeasureDecorator.point1 is None:
                # Start a new widget. The normal at this first point (if any)
                # fixes the local X/Y measurement axes for the whole widget -
                # see BMeasureDecorator._local_axes.
                snap_normal = snap.get("normal")
                BMeasureDecorator.update(
                    snap_pt.copy(), snap_pt.copy(), snap_pipe, snap_pipe, snap_duct, snap_duct, snap_normal
                )
            else:
                # Complete it — archive into the persisted list, then start
                # the next one right away from this same click.
                BMeasureDecorator.commit_widget(
                    BMeasureDecorator.point1,
                    snap_pt.copy(),
                    BMeasureDecorator.point1_pipe,
                    snap_pipe,
                    BMeasureDecorator.point1_duct,
                    snap_duct,
                    BMeasureDecorator.point1_normal,
                )
                BMeasureDecorator.update(None, snap_pt.copy(), None, snap_pipe, None, snap_duct, None)
            tool.Blender.update_viewport()

        return {"RUNNING_MODAL"}

    def invoke(self, context, event):
        BMeasureDecorator.install(context)
        AllToolsTextDecorator.install(context)
        tool.Snap.clear_snapping_point()
        self.tool_state.use_default_container = False
        self.tool_state.axis_method = None
        self.tool_state.plane_method = None
        self.tool_state.mode = "Mouse"
        context.window.cursor_set("CROSSHAIR")
        tool.Blender.update_viewport()
        context.window_manager.modal_handler_add(self)
        self._snap_timer = context.window_manager.event_timer_add(0.1, window=context.window)
        return {"RUNNING_MODAL"}


class DIMTool(bpy.types.Operator, PolylineOperator):
    bl_idname = "bim.dim_tool"
    bl_label = "Aligned Dimension"
    bl_description = (
        "Click a face to anchor a dimension line along its normal, then click other faces "
        "to add points where that fixed line crosses their (infinite) plane — or hold CTRL "
        "to snap to a vertex/edge and measure the distance to that point instead, using a "
        "plane parallel to the starting face through the snapped point (perpendicular to "
        "the line). Building a running dimension string. ESC/ENTER keeps what you've built "
        "and starts a new string from a new point; ESC/ENTER again exits. Strings stay "
        "placed until deleted."
    )
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return context.space_data.type == "VIEW_3D"

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)

    def invoke(self, context, event):
        DIMDecorator.install(context)
        AllToolsTextDecorator.install(context)
        tool.Snap.clear_snapping_point()
        self.tool_state.use_default_container = False
        self.tool_state.axis_method = None
        self.tool_state.plane_method = None
        self.tool_state.mode = "Mouse"
        context.window.cursor_set("CROSSHAIR")
        tool.Blender.update_viewport()
        context.window_manager.modal_handler_add(self)
        self._snap_timer = context.window_manager.event_timer_add(0.1, window=context.window)
        return {"RUNNING_MODAL"}

    def _face_hit(self, context, event):
        """Raycast under the mouse (clip-aware); (location, world_normal) or (None, None).

        Deliberately recomputes the normal from the evaluated mesh polygon
        (like LaserTool._update) rather than trusting the normal returned by
        the raycast itself."""
        depsgraph = context.evaluated_depsgraph_get()
        try:
            ray_origin, _, ray_direction = tool.Raycast.get_viewport_ray_data(
                context, (event.mouse_region_x, event.mouse_region_y)
            )
        except Exception:
            return None, None
        hit, location, _, face_index, obj, matrix = tool.Raycast.visible_ray_cast(
            context, depsgraph, ray_origin, ray_direction
        )
        if not hit or obj is None:
            return None, None
        try:
            eval_mesh = obj.evaluated_get(depsgraph).data
            polygon = eval_mesh.polygons[face_index]
        except Exception:
            return None, None
        normal = (matrix.to_3x3() @ polygon.normal).normalized()
        return location, normal

    def _get_plane(self, context, event):
        """(point, plane_no) to intersect the fixed line against.

        Normally the hovered face's own plane (point = raycast hit,
        plane_no = that face's normal). With snapping on, snaps to a
        vertex/edge instead and uses a plane parallel to the *starting*
        plane through that snapped point — i.e. plane_no is the line's own
        fixed direction, which projects the snapped point straight onto the
        line ("distance to this point" measured along the starting
        direction). That plane is always well-defined (never parallel to the
        line, since its normal literally *is* the line's direction).

        `point` alone (regardless of plane_no) also drives the purely-visual
        cursor marker — see DIMDecorator's docstring."""
        if self._wants_snap(event):
            self._run_scene_ray_snap(context, event)
            snap = self.snapping_points[0] if self.snapping_points else {}
            return snap.get("point"), DIMDecorator.direction
        return self._face_hit(context, event)

    def _sane_intersection(self, point):
        """None if `point` is None or absurdly far from the anchor.

        A near-grazing face plane pushes the line/plane intersection an
        enormous but still finite distance away as the angle approaches
        parallel (the maths itself is a single closed-form calculation, not
        an unbounded loop — this isn't a stability fix). Treated the same as
        "no collision found" rather than drawing/labeling a meaningless
        multi-kilometre segment — see DIMDecorator._MAX_SEGMENT_LENGTH."""
        if point is None:
            return None
        if (point - DIMDecorator.anchor).length > DIMDecorator._MAX_SEGMENT_LENGTH:
            return None
        return point

    def _update_preview(self, context, event):
        point, plane_no = self._get_plane(context, event)
        if not DIMDecorator.points:
            DIMDecorator.update(None, None, [], None, point)
            return
        preview_point = None
        if point is not None:
            preview_point = self._sane_intersection(
                intersect_line_plane(DIMDecorator.anchor, DIMDecorator.anchor + DIMDecorator.direction, point, plane_no)
            )
        DIMDecorator.update(DIMDecorator.anchor, DIMDecorator.direction, DIMDecorator.points, preview_point, point)

    def _do_snap(self, context, event):
        self._update_preview(context, event)

    def _handle_snap_timer(self, context, event):
        if event.type == "INBETWEEN_MOUSEMOVE":  # coalesce, see ForkPolylineSnap._handle_snap_timer
            return True
        if self._switch_keys(context, event):
            return True
        if event.type != "TIMER":
            return False
        if self._wants_snap(event) and not self._is_navigating and self._timer_may_look(context, event):
            self._run_scene_ray_snap(context, event)
            snap_pt = self.snapping_points[0].get("point") if self.snapping_points else None
            preview_point = None
            if DIMDecorator.points and snap_pt is not None:
                preview_point = self._sane_intersection(
                    intersect_line_plane(
                        DIMDecorator.anchor,
                        DIMDecorator.anchor + DIMDecorator.direction,
                        snap_pt,
                        DIMDecorator.direction,
                    )
                )
            DIMDecorator.update(
                DIMDecorator.anchor, DIMDecorator.direction, DIMDecorator.points, preview_point, snap_pt
            )
            tool.Blender.update_viewport()
        return True

    def _add_point(self, context, event):
        if not DIMDecorator.points:
            # First click: anchor the line, direction fixed by this face's
            # normal — always a plain face hit, CTRL isn't meaningful yet
            # since there's no starting plane/direction to be parallel to.
            location, normal = self._face_hit(context, event)
            if location is None:
                return
            DIMDecorator.update(location.copy(), normal.copy(), [location.copy()], None, DIMDecorator.cursor)
            return

        point, plane_no = self._get_plane(context, event)
        if point is None:
            return

        intersection = self._sane_intersection(
            intersect_line_plane(DIMDecorator.anchor, DIMDecorator.anchor + DIMDecorator.direction, point, plane_no)
        )
        if intersection is None:
            self.report(
                {"ERROR"}, "No collision point found — that face's plane never crosses the line (or only far away)."
            )
            return

        # Inserted at its position along the line, not appended — a point
        # landing between two existing ones splits that segment in two.
        new_points, _idx = DIMDecorator.sorted_insert(DIMDecorator.points, intersection)
        DIMDecorator.update(DIMDecorator.anchor, DIMDecorator.direction, new_points, None, DIMDecorator.cursor)

    def modal(self, context, event):
        if self._handle_snap_timer(context, event):
            return {"RUNNING_MODAL"}

        if event.type in {"ESC", "RET", "NUMPAD_ENTER"}:
            if DIMDecorator.points:
                # Keep what's built so far (if it has at least one segment)
                # and stay active, ready to start a new string.
                DIMDecorator.commit()
                tool.Blender.update_viewport()
                return {"RUNNING_MODAL"}
            context.window.cursor_set("DEFAULT")
            self._remove_snap_timer(context)
            tool.Blender.update_viewport()
            return {"CANCELLED"}

        if event.type == "RIGHTMOUSE":
            # Hard cancel, matching the other tools' RIGHTMOUSE convention —
            # unlike ESC/ENTER above, this discards any in-progress string
            # outright rather than committing it first.
            DIMDecorator.update(None, None, [], None, None)
            context.window.cursor_set("DEFAULT")
            self._remove_snap_timer(context)
            tool.Blender.update_viewport()
            return {"CANCELLED"}

        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            return {"PASS_THROUGH"}

        if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
            self.mousemove_count += 1
            if self.mousemove_count > 3:
                self._update_preview(context, event)
                tool.Blender.update_viewport()

        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            self._add_point(context, event)
            tool.Blender.update_viewport()

        return {"RUNNING_MODAL"}


class XYZTool(bpy.types.Operator, PolylineOperator):
    bl_idname = "bim.xyz_tool"
    bl_label = "XYZ Point"
    bl_description = (
        "Click to place a point and read its true X, Y, Z coordinates in metres "
        "(false-origin corrected). Ctrl turns snapping to corners and edges on and off. Points stay "
        "placed until cleared."
    )
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return context.space_data.type == "VIEW_3D"

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)

    def _run_face_snap(self, context, event):
        try:
            origin, _, direction = tool.Raycast.get_viewport_ray_data(
                context, (event.mouse_region_x, event.mouse_region_y)
            )
        except Exception:
            return
        depsgraph = context.evaluated_depsgraph_get()
        hit, location, _normal, _face_index, _obj, _matrix = tool.Raycast.visible_ray_cast(
            context, depsgraph, origin, direction
        )
        if not hit:
            self.snapping_points = []
            return
        self.snapping_points = [{"point": Vector(location)}]

    def _do_snap(self, context, event):
        if self._wants_snap(event):
            self._run_scene_ray_snap(context, event)
        else:
            self._run_face_snap(context, event)
        snap = self.snapping_points[0] if self.snapping_points else {}
        XYZDecorator.update(XYZDecorator.points, snap.get("point"))

    def _handle_snap_timer(self, context, event):
        if event.type == "INBETWEEN_MOUSEMOVE":  # coalesce, see ForkPolylineSnap._handle_snap_timer
            return True
        if self._switch_keys(context, event):
            return True
        if event.type != "TIMER":
            return False
        if self._wants_snap(event) and not self._is_navigating and self._timer_may_look(context, event):
            self._run_scene_ray_snap(context, event)
            snap_pt = self.snapping_points[0].get("point") if self.snapping_points else None
            XYZDecorator.update(XYZDecorator.points, snap_pt)
            tool.Blender.update_viewport()
        return True

    def modal(self, context, event):
        if self._handle_snap_timer(context, event):
            return {"RUNNING_MODAL"}

        if event.type in {"ESC", "RIGHTMOUSE"}:
            # Unlike BMeasure, placed points are meant to persist after the tool
            # exits — only drop the live cursor preview, leave the decorator
            # installed so committed points stay visible. Cleared explicitly via
            # bim.clear_xyz_points.
            XYZDecorator.update(XYZDecorator.points, None)
            context.window.cursor_set("DEFAULT")
            self._remove_snap_timer(context)
            tool.Blender.update_viewport()
            return {"CANCELLED"}

        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            return {"PASS_THROUGH"}

        if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
            self.mousemove_count += 1
            if self.mousemove_count > 3:
                self._do_snap(context, event)
                tool.Blender.update_viewport()

        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            snap = self.snapping_points[0] if self.snapping_points else {}
            snap_pt = snap.get("point")
            if snap_pt is None:
                return {"RUNNING_MODAL"}
            XYZDecorator.commit_point(snap_pt.copy())
            XYZDecorator.update(XYZDecorator.points, snap_pt.copy())
            tool.Blender.update_viewport()

        return {"RUNNING_MODAL"}

    def invoke(self, context, event):
        XYZDecorator.install(context)
        AllToolsTextDecorator.install(context)
        tool.Snap.clear_snapping_point()
        self.tool_state.use_default_container = False
        self.tool_state.axis_method = None
        self.tool_state.plane_method = None
        self.tool_state.mode = "Mouse"
        context.window.cursor_set("CROSSHAIR")
        tool.Blender.update_viewport()
        context.window_manager.modal_handler_add(self)
        self._snap_timer = context.window_manager.event_timer_add(0.1, window=context.window)
        return {"RUNNING_MODAL"}


class DeleteLastXYZWidget(bpy.types.Operator):
    bl_idname = "bim.delete_last_xyz_widget"
    bl_label = "Delete Last XYZ Point"
    bl_description = "Delete the most recently placed XYZ point"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if XYZDecorator.points:
            return True
        cls.poll_message_set("No XYZ points to delete.")
        return False

    def execute(self, context):
        XYZDecorator.delete_last()
        tool.Blender.update_viewport()
        return {"FINISHED"}


class ZTool(bpy.types.Operator, PolylineOperator):
    bl_idname = "bim.z_tool"
    bl_label = "Elevation"
    bl_description = (
        "Click to place a point and read its true Z elevation in metres "
        "(false-origin corrected). Ctrl turns snapping to corners and edges on and off. Points stay "
        "placed until cleared."
    )
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return context.space_data.type == "VIEW_3D"

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)

    def _run_face_snap(self, context, event):
        try:
            origin, _, direction = tool.Raycast.get_viewport_ray_data(
                context, (event.mouse_region_x, event.mouse_region_y)
            )
        except Exception:
            return
        depsgraph = context.evaluated_depsgraph_get()
        hit, location, _normal, _face_index, _obj, _matrix = tool.Raycast.visible_ray_cast(
            context, depsgraph, origin, direction
        )
        if not hit:
            self.snapping_points = []
            return
        self.snapping_points = [{"point": Vector(location)}]

    def _do_snap(self, context, event):
        if self._wants_snap(event):
            self._run_scene_ray_snap(context, event)
        else:
            self._run_face_snap(context, event)
        snap = self.snapping_points[0] if self.snapping_points else {}
        ZDecorator.update(ZDecorator.points, snap.get("point"))

    def _handle_snap_timer(self, context, event):
        if event.type == "INBETWEEN_MOUSEMOVE":  # coalesce, see ForkPolylineSnap._handle_snap_timer
            return True
        if self._switch_keys(context, event):
            return True
        if event.type != "TIMER":
            return False
        if self._wants_snap(event) and not self._is_navigating and self._timer_may_look(context, event):
            self._run_scene_ray_snap(context, event)
            snap_pt = self.snapping_points[0].get("point") if self.snapping_points else None
            ZDecorator.update(ZDecorator.points, snap_pt)
            tool.Blender.update_viewport()
        return True

    def modal(self, context, event):
        if self._handle_snap_timer(context, event):
            return {"RUNNING_MODAL"}

        if event.type in {"ESC", "RIGHTMOUSE"}:
            # Placed points persist after the tool exits — only drop the live
            # cursor preview, leave the decorator installed. Cleared explicitly
            # via bim.clear_z_points.
            ZDecorator.update(ZDecorator.points, None)
            context.window.cursor_set("DEFAULT")
            self._remove_snap_timer(context)
            tool.Blender.update_viewport()
            return {"CANCELLED"}

        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            return {"PASS_THROUGH"}

        if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
            self.mousemove_count += 1
            if self.mousemove_count > 3:
                self._do_snap(context, event)
                tool.Blender.update_viewport()

        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            snap = self.snapping_points[0] if self.snapping_points else {}
            snap_pt = snap.get("point")
            if snap_pt is None:
                return {"RUNNING_MODAL"}
            ZDecorator.commit_point(snap_pt.copy())
            ZDecorator.update(ZDecorator.points, snap_pt.copy())
            tool.Blender.update_viewport()

        return {"RUNNING_MODAL"}

    def invoke(self, context, event):
        ZDecorator.install(context)
        AllToolsTextDecorator.install(context)
        tool.Snap.clear_snapping_point()
        self.tool_state.use_default_container = False
        self.tool_state.axis_method = None
        self.tool_state.plane_method = None
        self.tool_state.mode = "Mouse"
        context.window.cursor_set("CROSSHAIR")
        tool.Blender.update_viewport()
        context.window_manager.modal_handler_add(self)
        self._snap_timer = context.window_manager.event_timer_add(0.1, window=context.window)
        return {"RUNNING_MODAL"}


class DeleteLastZWidget(bpy.types.Operator):
    bl_idname = "bim.delete_last_z_widget"
    bl_label = "Delete Last Z Point"
    bl_description = "Delete the most recently placed Z point"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if ZDecorator.points:
            return True
        cls.poll_message_set("No Z points to delete.")
        return False

    def execute(self, context):
        ZDecorator.delete_last()
        tool.Blender.update_viewport()
        return {"FINISHED"}


class DeleteLastLaserWidget(bpy.types.Operator):
    bl_idname = "bim.delete_last_laser_widget"
    bl_label = "Delete Last Laser Reading"
    bl_description = "Delete the most recently placed Laser reading"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if LaserDecorator.widgets:
            return True
        cls.poll_message_set("No Laser readings to delete.")
        return False

    def execute(self, context):
        LaserDecorator.delete_last()
        tool.Blender.update_viewport()
        return {"FINISHED"}


class DeleteLastBMeasureWidget(bpy.types.Operator):
    bl_idname = "bim.delete_last_bmeasure_widget"
    bl_label = "Delete Last Measure XYZ Widget"
    bl_description = "Delete the most recently placed Measure XYZ widget"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if BMeasureDecorator.widgets:
            return True
        cls.poll_message_set("No Measure XYZ widgets to delete.")
        return False

    def execute(self, context):
        BMeasureDecorator.delete_last()
        tool.Blender.update_viewport()
        return {"FINISHED"}


class DeleteLastDimWidget(bpy.types.Operator):
    bl_idname = "bim.delete_last_dim_widget"
    bl_label = "Delete Last Aligned Dimension Widget"
    bl_description = "Delete the most recently placed Aligned Dimension string"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if DIMDecorator.widgets:
            return True
        cls.poll_message_set("No Aligned Dimension widgets to delete.")
        return False

    def execute(self, context):
        DIMDecorator.delete_last()
        tool.Blender.update_viewport()
        return {"FINISHED"}


class AllWidgetsOff(bpy.types.Operator):
    bl_idname = "bim.all_widgets_off"
    bl_label = "ALL OFF"
    bl_description = (
        "Delete every placed Laser, Measure XYZ, Aligned Dimension, XYZ Point and "
        "Elevation widget, and turn off their viewport overlays"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if (
            LaserDecorator.widgets
            or BMeasureDecorator.widgets
            or DIMDecorator.widgets
            or XYZDecorator.points
            or ZDecorator.points
        ):
            return True
        cls.poll_message_set("No widgets to clear.")
        return False

    def execute(self, context):
        for decorator in (LaserDecorator, BMeasureDecorator, DIMDecorator, XYZDecorator, ZDecorator):
            decorator.clear()
            decorator.uninstall()
        AllToolsTextDecorator.uninstall()
        tool.Blender.update_viewport()
        return {"FINISHED"}


class MeasureFaceAreaTool(bpy.types.Operator, PolylineOperator):
    bl_idname = "bim.measure_face_area_tool"
    bl_label = "Measure Face Area Tool"
    bl_options = {"REGISTER", "UNDO"}

    measure_type: bpy.props.StringProperty()

    if TYPE_CHECKING:
        measure_type: str

    @classmethod
    def poll(cls, context):
        return context.space_data.type == "VIEW_3D"

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)
        self.input_options = ["AREA"]
        self.input_ui = tool.Polyline.create_input_ui(input_options=self.input_options)
        self.clicked_faces = []
        self.total_area = 0
        if tool.Ifc.get():
            self.unit_scale = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
        else:
            self.unit_scale = tool.Blender.get_unit_scale()

    def modal(self, context, event):
        if self._handle_snap_timer(context, event):
            return {"RUNNING_MODAL"}

        def select_face(mouse_pos):
            objs_to_raycast = tool.Raycast.filter_objects_to_raycast(context, event, self.objs_2d_bbox)
            obj, _, face_index = tool.Raycast.cast_rays_and_get_best_object(
                context, event, objs_to_raycast, include_wireframes=False
            )
            if face_index is not None:
                return obj, face_index
            return None, None

        PolylineDecorator.update(event, self.tool_state, self.input_ui, self.snapping_points[0])
        tool.Blender.update_viewport()

        custom_instructions = {
            "Select Face": {"icons": True, "keys": ["MOUSE_LMB"]},
            "Deselect Face": {"icons": True, "keys": ["EVENT_SHIFT", "MOUSE_LMB"]},
        }
        custom_info = []
        self.handle_instructions(context, custom_instructions, custom_info, overwrite=True)

        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            self.handle_mouse_move(context, event)
            return {"PASS_THROUGH"}

        self.handle_mouse_move(context, event)
        polyline_props = tool.Model.get_polyline_props()

        if event.value == "PRESS" and event.type == "LEFTMOUSE":
            tool.Blender.update_viewport()
            mouse_pos = event.mouse_region_x, event.mouse_region_y
            obj, face_index = select_face(mouse_pos)
            if face_index is not None:
                if obj.data.polygons[face_index] not in self.clicked_faces:
                    self.clicked_faces.append(obj.data.polygons[face_index])
                    self.total_area += obj.data.polygons[face_index].area
                    self.input_ui.set_value("AREA", self.total_area)
                    polyline_data = polyline_props.insertion_polyline.add()
                    polyline_data.id = obj.name + str(face_index)
                    for v_id in obj.data.polygons[face_index].vertices:
                        vertex = obj.matrix_world @ obj.data.vertices[v_id].co
                        polyline_point = polyline_data.polyline_points.add()
                        polyline_point.x = vertex.x
                        polyline_point.y = vertex.y
                        polyline_point.z = vertex.z
            tool.Blender.update_viewport()

        if event.shift and (event.value == "PRESS" and event.type == "LEFTMOUSE"):
            mouse_pos = event.mouse_region_x, event.mouse_region_y
            obj, face_index = select_face(mouse_pos)
            if face_index:
                if obj.data.polygons[face_index] in self.clicked_faces:
                    self.clicked_faces.remove(obj.data.polygons[face_index])
                    self.total_area -= obj.data.polygons[face_index].area
                    self.input_ui.set_value("AREA", self.total_area)
                    polyline_data = polyline_props.insertion_polyline
                    for i, polyline in enumerate(polyline_data):
                        if polyline.id == obj.name + str(face_index):
                            polyline_data.remove(i)
            tool.Blender.update_viewport()

        if event.value == "RELEASE" and event.type in {"ESC", "RIGHTMOUSE"}:
            self.cleanup(context)
            return {"CANCELLED"}

        return {"RUNNING_MODAL"}

    def invoke(self, context, event):
        super().invoke(context, event)
        PolylineDecorator.uninstall()
        PolylineDecorator.install(context, ui_only=True)
        FaceAreaDecorator.install(context)
        return {"RUNNING_MODAL"}

    def cleanup(self, context):
        FaceAreaDecorator.uninstall()
        super().cleanup(context)


class ClearMeasurement(bpy.types.Operator):
    bl_idname = "bim.clear_measurement"
    bl_label = "Clear measurement from the screen"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        polyline_props = tool.Model.get_polyline_props()
        if len(polyline_props.measurement_polyline) > 0:
            return True
        cls.poll_message_set("No measurement to clear.")
        return False

    def execute(self, context):
        polyline_props = tool.Model.get_polyline_props()
        polyline_props.measurement_polyline.clear()
        MeasureDecorator.uninstall()
        tool.Blender.update_viewport()
        return {"FINISHED"}


class ImageScalingTool(bpy.types.Operator, PolylineOperator):
    bl_idname = "bim.image_scaling_tool"
    bl_label = "Image Scaling Tool"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.space_data.type == "VIEW_3D"

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)
        self.input_options = ["DISTANCE"]
        self.input_ui = tool.Polyline.create_input_ui(input_options=self.input_options)
        self.selected_points = []
        self.target_object = None
        self.current_distance_value = ""
        self.is_typing_distance = False
        self.calculated_distance = 0.0

        if tool.Ifc.get():
            self.unit_scale = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
        else:
            self.unit_scale = tool.Blender.get_unit_scale()

    def modal(self, context, event):
        if self._handle_snap_timer(context, event):
            return {"RUNNING_MODAL"}

        if not self.target_object or not context.active_object or context.active_object != self.target_object:
            self.report({"ERROR"}, "Image annotation was deselected. Tool cancelled.")
            return self.cancel_tool(context)

        PolylineDecorator.update(event, self.tool_state, self.input_ui, self.snapping_points[0])
        tool.Blender.update_viewport()

        self.handle_lock_axis(context, event)

        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            self.handle_mouse_move(context, event)
            return {"PASS_THROUGH"}

        self.handle_custom_instructions(context)
        self.handle_mouse_move(context, event)
        self.choose_axis(event, z=True)
        self.choose_plane(event)
        self.handle_snap_selection(context, event)

        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            if len(self.selected_points) < 2:
                snapped_point = self.snapping_points[0]
                point_3d = snapped_point["point"].copy()
                self.selected_points.append(point_3d)

                if len(self.selected_points) == 2:
                    self.calculate_distance()
                    self.current_distance_value = f"{self.calculated_distance:.3f}"
                    self.is_typing_distance = False
                    self.input_ui.set_value("DISTANCE", self.calculated_distance)

        elif len(self.selected_points) == 2:
            if event.type in {"RET", "NUMPAD_ENTER"} and event.value == "PRESS":
                return self.apply_scaling(context)

            if event.unicode and event.unicode.isprintable() and event.value == "PRESS":
                if event.unicode.isdigit() or event.unicode == ".":
                    if not self.is_typing_distance:
                        self.current_distance_value = event.unicode
                        self.is_typing_distance = True
                    else:
                        self.current_distance_value += event.unicode

                    distance_value = float(self.current_distance_value)
                    self.input_ui.set_value("DISTANCE", distance_value)

            elif event.type in {"BACK_SPACE", "DEL"} and event.value == "PRESS":
                if len(self.current_distance_value) > 0:
                    self.current_distance_value = self.current_distance_value[:-1]
                    distance_value = (
                        float(self.current_distance_value) if self.current_distance_value else self.calculated_distance
                    )
                    self.input_ui.set_value("DISTANCE", distance_value)

        self.handle_keyboard_input(context, event)

        result = self.handle_cancelation(context, event)
        if result is not None:
            return result

        return {"RUNNING_MODAL"}

    def invoke(self, context, event):
        active_obj = context.active_object
        self.target_object = active_obj
        super().invoke(context, event)
        return {"RUNNING_MODAL"}

    def cancel_tool(self, context: bpy.types.Context) -> set["rna_enums.OperatorReturnItems"]:
        if hasattr(self, "tool_state"):
            self.tool_state.plane_method = None
        self.cleanup(context)
        return {"CANCELLED"}

    def handle_custom_instructions(self, context: bpy.types.Context) -> None:
        if len(self.selected_points) == 0:
            instruction_text = "Click First Point on Image"
        elif len(self.selected_points) == 1:
            instruction_text = "Click Second Point on Image"
        elif len(self.selected_points) == 2:
            if self.is_typing_distance:
                instruction_text = f"Distance: {self.current_distance_value} - Press Enter to Apply"
            else:
                instruction_text = f"Measured: {self.calculated_distance:.3f} - Type New Distance or Press Enter"
        else:
            instruction_text = "Image Scaling Tool"

        context.workspace.status_text_set(text=instruction_text)

    def calculate_distance(self) -> None:
        if len(self.selected_points) == 2:
            point1 = self.selected_points[0]
            point2 = self.selected_points[1]
            distance_3d = (point2 - point1).length
            self.calculated_distance = distance_3d / self.unit_scale

    def apply_scaling(self, context: bpy.types.Context) -> set["rna_enums.OperatorReturnItems"]:
        if len(self.selected_points) != 2:
            self.report({"ERROR"}, "Two points must be selected")
            return {"CANCELLED"}

        target_distance = float(self.current_distance_value)

        if target_distance <= 0:
            self.report({"ERROR"}, "Distance must be positive")
            return {"CANCELLED"}

        if self.calculated_distance <= 0:
            self.report({"ERROR"}, "Selected points are too close together")
            return {"CANCELLED"}

        scale_factor = target_distance / self.calculated_distance

        if self.target_object:
            import bmesh

            mesh = self.target_object.data

            bm = bmesh.new()
            bm.from_mesh(mesh)

            bmesh.ops.scale(bm, vec=(scale_factor, scale_factor, 1.0), verts=bm.verts)

            bm.to_mesh(mesh)
            bm.free()
            tool.Loader.load_generated_uv_map(mesh)
            mesh.update()

            element = tool.Ifc.get_entity(self.target_object)
            if element and element.Representation:
                for representation in element.Representation.Representations:
                    for item in representation.Items:
                        if item.is_a("IfcPolygonalFaceSet") and item.Coordinates:
                            new_coords = []
                            for vertex in mesh.vertices:
                                co = self.target_object.matrix_world @ vertex.co
                                new_coords.append([co.x, co.y, co.z])

                            item.Coordinates.CoordList = new_coords

            self.report({"INFO"}, f"Applied scale factor: {scale_factor:.4f}")

        self.tool_state.plane_method = None
        self.cleanup(context)

        return {"FINISHED"}


class LoadBlendMetadataAndIFC(bpy.types.Operator):
    bl_idname = "bim.load_blend_metadata_and_ifc"
    bl_label = "Load Blend Metadata and IFC"
    bl_options = {"REGISTER", "UNDO"}
    filepath: bpy.props.StringProperty(name="IFC File Path", default="")

    if TYPE_CHECKING:
        filepath: str

    def execute(self, context):
        ifc_file = self.filepath
        if not ifc_file:
            props = tool.Blender.get_bim_props()
            ifc_file = getattr(props, "ifc_file", None)

        if not ifc_file:
            self.report({"WARNING"}, "No IFC file path set.")
            return {"CANCELLED"}

        suffix = tool.Blender.get_addon_preferences().metadata_blend_file_suffix
        if ifc_file.lower().endswith(".ifc"):
            metadata_path = ifc_file[:-4] + suffix
        else:
            metadata_path = ifc_file + suffix

        # Define a handler to load the IFC project after the blend file is loaded and context is restored
        @persistent
        def load_handler(*args):
            bpy.app.handlers.load_post.remove(load_handler)
            # After loading metadata, clear blend warning (no geometry loaded yet)
            props = tool.Blender.get_bim_props()
            props.has_blend_warning = False
            # Load the IFC file into the current session (preserve layout)
            bpy.ops.bim.load_project(filepath=ifc_file, should_start_fresh_session=False)
            # Disable editing styles
            bpy.ops.bim.disable_editing_styles()
            self.report({"INFO"}, f"Loaded metadata and IFC: {metadata_path}, {ifc_file}")

        bpy.app.handlers.load_post.append(load_handler)
        bpy.ops.wm.open_mainfile(filepath=metadata_path)
        return {"FINISHED"}


class GenerateUVMap(bpy.types.Operator):
    bl_idname = "bim.generate_uv_map"
    bl_label = "Generate UV Map"
    bl_description = "Generate UV map for selected mesh."
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    def execute(self, context):
        obj = context.active_object
        if not obj or not isinstance(obj.data, bpy.types.Mesh):
            self.report({"ERROR"}, "No valid mesh selected.")
            return {"CANCELLED"}
        tool.Loader.load_generated_uv_map(obj.data)
        self.report({"INFO"}, "Generated UV map for selected mesh.")
        return {"FINISHED"}


class LaserTool(bpy.types.Operator):
    bl_idname = "bim.laser_tool"
    bl_label = "Laser Tool"
    bl_description = (
        "Hover a face to shoot rays along its normal and tangent axes and measure room "
        "dimensions. Click to place a reading — it stays until deleted. CTRL is not used here."
    )
    bl_options = {"REGISTER"}

    # Axis colors: red (X, horizontal in face), green (Y, world-Z-aligned in face), blue (face normal)
    _COLORS = [
        (0.9, 0.25, 0.25),
        (0.9, 0.25, 0.25),
        (0.25, 0.85, 0.25),
        (0.25, 0.85, 0.25),
        (0.25, 0.50, 1.0),
        (0.25, 0.50, 1.0),
    ]

    @classmethod
    def poll(cls, context):
        return context.space_data.type == "VIEW_3D"

    def invoke(self, context, event):
        LaserDecorator.install(context)
        AllToolsTextDecorator.install(context)
        context.window_manager.modal_handler_add(self)
        context.window.cursor_set("CROSSHAIR")
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type in {"ESC", "RIGHTMOUSE"}:
            # Exit without clearing committed widgets — they persist until
            # explicitly deleted (bim.delete_last_laser_widget /
            # bim.all_widgets_off). Only drop the live hover preview.
            LaserDecorator.update(None, [])
            context.window.cursor_set("DEFAULT")
            tool.Blender.update_viewport()
            return {"CANCELLED"}

        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            return {"PASS_THROUGH"}

        if event.type == "MOUSEMOVE":
            self._update(context, event)
            tool.Blender.update_viewport()

        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            LaserDecorator.commit()
            tool.Blender.update_viewport()

        return {"RUNNING_MODAL"}

    def _update(self, context, event):
        depsgraph = context.evaluated_depsgraph_get()

        try:
            ray_origin, _, ray_direction = tool.Raycast.get_viewport_ray_data(
                context, (event.mouse_region_x, event.mouse_region_y)
            )
        except Exception:
            LaserDecorator.update(None, [])
            return

        hit, location, _, face_index, obj, matrix = tool.Raycast.visible_ray_cast(
            context, depsgraph, ray_origin, ray_direction
        )
        if not hit or obj is None:
            LaserDecorator.update(None, [])
            return

        try:
            eval_mesh = obj.evaluated_get(depsgraph).data
            polygon = eval_mesh.polygons[face_index]
            verts = [matrix @ eval_mesh.vertices[vi].co for vi in polygon.vertices]
        except Exception:
            LaserDecorator.update(None, [])
            return

        face_normal = (matrix.to_3x3() @ polygon.normal).normalized()

        world_z = Vector((0, 0, 1))
        y_axis = world_z - world_z.dot(face_normal) * face_normal
        if y_axis.length < 0.01:
            world_x = Vector((1, 0, 0))
            y_axis = world_x - world_x.dot(face_normal) * face_normal
        y_axis = y_axis.normalized()
        x_axis = y_axis.cross(face_normal).normalized()

        # Face bounding box along x/y axes, centred on the hit point (location)
        # so the red/green rulers cross exactly where you clicked — same
        # reference point the blue (normal) ray below already uses. Previously
        # centred on the face centroid instead, which visibly misaligned the
        # red/green lines from the actual measured point whenever the hit
        # wasn't at the face's centroid.
        x_projs = [(v - location).dot(x_axis) for v in verts]
        y_projs = [(v - location).dot(y_axis) for v in verts]
        x_start = location + min(x_projs) * x_axis
        x_end = location + max(x_projs) * x_axis
        y_start = location + min(y_projs) * y_axis
        y_end = location + max(y_projs) * y_axis

        axes = [
            (x_start, x_end, self._COLORS[0]),
            (y_start, y_end, self._COLORS[2]),
        ]

        # Z: ray cast in both normal directions from hit point. Deliberately the
        # plain (non-clip-aware) raycast: the point you're standing on must respect
        # the clip plane, but the measurement itself should still reach whatever the
        # clip plane is hiding — e.g. point at a floor with the ceiling clipped away
        # and still get the floor-to-ceiling distance.
        for direction_vec, color in [(face_normal, self._COLORS[4]), (-face_normal, self._COLORS[5])]:
            ray_start = location + direction_vec * 0.001
            h, loc2, _, _, _, _ = context.scene.ray_cast(depsgraph, ray_start, direction_vec)
            if h:
                axes.append((location, Vector(loc2), color))

        LaserDecorator.update(location, axes)


class BIM_OT_apply_pending_opening_cuts(bpy.types.Operator, tool.Ifc.Operator):
    """Recompute the wall mesh including opening subtractions for every host
    that the load-time ``void_limit`` filter skipped. Clears the deferred
    list on completion so the panel banner disappears."""

    bl_idname = "bim.apply_pending_opening_cuts"
    bl_label = "Apply Pending Opening Cuts"
    bl_description = (
        "Recompute meshes for elements whose openings were skipped at load because they had too many openings"
    )
    bl_options = {"REGISTER", "UNDO"}

    def _execute(self, context: bpy.types.Context) -> set[str]:
        pending = tool.Project.get_project_props().pending_opening_recut
        applied = 0
        skipped = 0
        failed = 0
        for item in pending:
            try:
                element = tool.Ifc.get().by_id(item.ifc_definition_id)
            except RuntimeError:
                skipped += 1
                continue
            obj = tool.Ifc.get_object(element)
            if obj is None:
                skipped += 1
                continue
            body = ifcopenshell.util.representation.get_representation(element, "Model", "Body", "MODEL_VIEW")
            if body is None:
                skipped += 1
                continue
            try:
                tool.Geometry.reimport_element_representations(obj, body, apply_openings=True)
                applied += 1
            except (RuntimeError, OSError, AttributeError) as exc:
                # Programmer errors (TypeError, ValueError, etc.) must surface — don't swallow them.
                failed += 1
                print(f"apply_pending_opening_cuts: failed to recompute {element} ({exc})")

        pending.clear()
        message = f"Applied opening cuts to {applied} element(s)."
        if skipped:
            message += f" {skipped} entry/entries skipped (entity or object no longer available)."
        if failed:
            message += f" {failed} entry/entries failed (see system console)."
            self.report({"WARNING"}, message)
        else:
            self.report({"INFO"}, message)
        return {"FINISHED"}


class BIM_OT_dismiss_pending_opening_cuts(bpy.types.Operator):
    bl_idname = "bim.dismiss_pending_opening_cuts"
    bl_label = "Dismiss Pending Opening Cuts"
    bl_description = "Clear the pending opening-cut list without applying it. Walls stay solid where openings would have been subtracted."
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context: bpy.types.Context) -> set[str]:
        tool.Project.get_project_props().pending_opening_recut.clear()
        return {"FINISHED"}


class BIM_OT_select_pending_opening_cuts(bpy.types.Operator):
    bl_idname = "bim.select_pending_opening_cuts"
    bl_label = "Select Elements With Skipped Opening Cuts"
    bl_description = "Select the Blender objects whose openings were skipped at load. Useful for locating which elements need attention."
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context: bpy.types.Context) -> set[str]:
        ifc_file = tool.Ifc.get()
        if ifc_file is None:
            self.report({"INFO"}, "No IFC file loaded.")
            return {"CANCELLED"}
        objects: list[bpy.types.Object] = []
        for item in tool.Project.get_project_props().pending_opening_recut:
            try:
                element = ifc_file.by_id(item.ifc_definition_id)
            except RuntimeError:
                continue
            obj = tool.Ifc.get_object(element)
            if obj is not None:
                objects.append(obj)
        if not objects:
            self.report({"INFO"}, "No matching Blender objects found for the pending list.")
            return {"CANCELLED"}
        tool.Blender.set_objects_selection(context, active_object=objects[0], selected_objects=objects)
        self.report({"INFO"}, f"Selected {len(objects)} element(s).")
        return {"FINISHED"}


class BIM_OT_select_pending_array_repair(bpy.types.Operator):
    bl_idname = "bim.select_pending_array_repair"
    bl_label = "Select Array Parents With Missing Children"
    bl_description = "Select the Blender objects of array parents whose BBIM_Array.Data references children that don't resolve in the file."
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context: bpy.types.Context) -> set[str]:
        ifc_file = tool.Ifc.get()
        if ifc_file is None:
            self.report({"INFO"}, "No IFC file loaded.")
            return {"CANCELLED"}
        objects: list[bpy.types.Object] = []
        for item in tool.Project.get_project_props().pending_array_repair:
            try:
                element = ifc_file.by_id(item.ifc_definition_id)
            except RuntimeError:
                continue
            obj = tool.Ifc.get_object(element)
            if obj is not None:
                objects.append(obj)
        if not objects:
            self.report({"INFO"}, "No matching Blender objects found for the pending list.")
            return {"CANCELLED"}
        tool.Blender.set_objects_selection(context, active_object=objects[0], selected_objects=objects)
        self.report({"INFO"}, f"Selected {len(objects)} array parent(s).")
        return {"FINISHED"}


class BIM_OT_dismiss_pending_array_repair(bpy.types.Operator):
    bl_idname = "bim.dismiss_pending_array_repair"
    bl_label = "Dismiss Pending Array Repair"
    bl_description = (
        "Clear the pending array-repair list without acting on it. The underlying BBIM_Array.Data stays unchanged."
    )
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context: bpy.types.Context) -> set[str]:
        tool.Project.get_project_props().pending_array_repair.clear()
        return {"FINISHED"}
