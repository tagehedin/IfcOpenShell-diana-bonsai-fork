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

"""What Simple shows while no project is open: make one, or open one."""

import bpy

import bonsai.tool as tool

from . import storey_edit

RECENT = 5
NEW = "fork_simple_new_project"  # on the scene: begun here, so the first save makes a .blend beside the IFC too


def recent() -> list[str]:
    return [str(p) for p in tool.Project.get_recent_ifc_projects() if p.exists()][:RECENT]


def is_new(scene) -> bool:
    return bool(scene.get(NEW))


def file_name() -> str:
    """What a new project is called when it is saved for the first time."""
    name = tool.Ifc.get().by_type("IfcProject")[0].Name or "Untitled"
    return "".join("-" if c in '<>:"/\\|?*' or not c.isprintable() else c for c in name).strip(" .") + ".ifc"


class NewProject(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_new_project"
    bl_label = "New Project"
    bl_description = "Start an empty project in millimetres, with a site, a building and one storey"
    bl_options = {"REGISTER", "UNDO"}

    name: bpy.props.StringProperty(name="Name", default="New Project", description="Of the project and the building")
    storey: bpy.props.StringProperty(
        name="First Storey", default="Plan 1", description="It is at +0. More are added in the ladder on the left"
    )

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is None

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=320, confirm_text="Create")

    def draw(self, context):
        self.layout.use_property_split = True
        self.layout.prop(self, "name")
        self.layout.prop(self, "storey")

    def _execute(self, context):
        units, props = context.scene.unit_settings, tool.Blender.get_bim_props()
        units.system, units.length_unit = "METRIC", "MILLIMETERS"
        props.area_unit, props.volume_unit = "SQUARE_METRE", "CUBIC_METRE"
        project = tool.Project.get_project_props()
        project.export_schema, project.template_file = "IFC4", "0"
        bpy.ops.bim.create_project()
        if (ifc_file := tool.Ifc.get()) is None:
            return {"CANCELLED"}
        context.scene[NEW] = True
        name = self.name.strip() or "New Project"
        names = {
            "IfcProject": name,
            "IfcSite": "Site",
            "IfcBuilding": name,
            "IfcBuildingStorey": self.storey.strip() or "Plan 1",
        }
        for of_class, called in names.items():
            for element in ifc_file.by_type(of_class):
                tool.Ifc.run("attribute.edit_attributes", product=element, attributes={"Name": called})
                if obj := tool.Ifc.get_object(element):
                    tool.Root.set_object_name(obj, element)
                    tool.Collector.assign(obj)
        for storey in ifc_file.by_type("IfcBuildingStorey"):
            storey_edit.write_elevation(storey)
        tool.Spatial.import_spatial_decomposition()  # its list still has the names from before
        return {"FINISHED"}


class ProjectName(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_project_name"
    bl_label = "Project Name"
    bl_description = "Change the name of the project, and of the building when it has the same"
    bl_options = {"REGISTER", "UNDO"}

    name: bpy.props.StringProperty(name="Name")

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def invoke(self, context, event):
        self.name = tool.Ifc.get().by_type("IfcProject")[0].Name or ""
        return context.window_manager.invoke_props_dialog(self, width=320, confirm_text="Change")

    def draw(self, context):
        self.layout.use_property_split = True
        self.layout.prop(self, "name")

    def _execute(self, context):
        if not (name := self.name.strip()):
            self.report({"ERROR"}, "A project needs a name")
            return {"CANCELLED"}
        ifc_file = tool.Ifc.get()
        project = ifc_file.by_type("IfcProject")[0]
        for element in (project, *(b for b in ifc_file.by_type("IfcBuilding") if b.Name == project.Name)):
            tool.Ifc.run("attribute.edit_attributes", product=element, attributes={"Name": name})
            if obj := tool.Ifc.get_object(element):
                tool.Root.set_object_name(obj, element)
                tool.Collector.assign(obj)
        tool.Spatial.import_spatial_decomposition()
        return {"FINISHED"}
