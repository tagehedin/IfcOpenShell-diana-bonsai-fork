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

import bpy

import bonsai.bim.handler
import bonsai.tool as tool
from bonsai.bim.module.layered_type import logic

KIND_ITEMS = [
    ("EXTERIOR", "Exterior Wall", "Layers from the outside in"),
    ("PARTITION", "Partition", "Layers from one side to the other"),
    ("FLOOR", "Floor", "Layers from the top down"),
    ("GROUND", "Floor on Ground", "Layers from the top down"),
    ("ROOF", "Roof Slab", "Layers from the top down"),
]
ORDER = {
    "EXTERIOR": "Outside first",
    "PARTITION": "One side first",
    "FLOOR": "Top first",
    "GROUND": "Top first",
    "ROOF": "Top first",
}


class LayeredType(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_layered_type"
    bl_label = "New Layered Type"
    bl_description = (
        "Make a wall or floor type by writing its layers on one line, such as "
        "18 Panel, 18 Luft, 105 Regel, 12 Plywood. Materials the project does not have are made too"
    )
    bl_options = {"REGISTER", "UNDO"}

    ifc_class: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    kind: bpy.props.EnumProperty(name="Type", items=KIND_ITEMS)
    name: bpy.props.StringProperty(name="Name", description="Name of the new type", options={"SKIP_SAVE"})
    layers: bpy.props.StringProperty(name="Layers", description="Thickness in mm and material, with commas between")

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            cls.poll_message_set("Open an IFC project first.")
            return False
        return True

    def invoke(self, context, event):
        if self.ifc_class and logic.KINDS[self.kind][0] != self.ifc_class:
            self.kind = "EXTERIOR" if self.ifc_class == "IfcWallType" else "FLOOR"
        return context.window_manager.invoke_props_dialog(self, width=420, confirm_text="Create Type")

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "kind")
        layout.prop(self, "name")
        layout.prop(self, "layers")
        ifc_file = tool.Ifc.get()
        layers, wrong = logic.parse(self.layers)
        box = layout.box().column(align=True)
        if not layers and not wrong:
            box.label(text="18 Panel, 18 Luft, 105 Regel, 12 Plywood", icon="INFO")
            box.label(text=ORDER[self.kind], icon="BLANK1")
            return
        for index, (thickness, name) in enumerate(layers):
            row = box.row()
            material = logic.find_material(ifc_file, name)
            row.label(text=f"{thickness:g}  {material.Name if material else name}", icon="MATERIAL")
            note = row.row()
            note.alignment = "RIGHT"
            words = [ORDER[self.kind]] if index == 0 else []
            if material is None:
                words.append("new material")
            note.label(text=", ".join(words))
        for part in wrong:
            row = box.row()
            row.alert = True
            row.label(text=f"'{part}' has no thickness", icon="ERROR")
        box.label(text=f"{sum(t for t, _ in layers):g} mm in all", icon="BLANK1")

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        layers, wrong = logic.parse(self.layers)
        if not layers or wrong:
            self.report({"ERROR"}, f"No thickness for: {', '.join(wrong)}" if wrong else "Write at least one layer")
            return {"CANCELLED"}
        total = sum(thickness for thickness, _ in layers)
        name = self.name.strip() or f"{dict((k, n) for k, n, _ in KIND_ITEMS)[self.kind]} {total:g}"
        ifc_class = logic.KINDS[self.kind][0]
        if any(t.Name == name for t in ifc_file.by_type(ifc_class)):
            self.report({"ERROR"}, f"There is a type named {name} already")
            return {"CANCELLED"}
        element_type = logic.make_type(ifc_file, self.kind, name, layers)
        from bonsai.bim.module.material import material_styles

        for _, material_name in layers:
            material_styles.ensure_style(ifc_file, logic.find_material(ifc_file, material_name))
        obj = bpy.data.objects.new(name, None)
        tool.Ifc.link(element_type, obj)
        tool.Collector.assign(obj)
        tool.Root.set_object_name(obj, element_type)
        bonsai.bim.handler.refresh_ui_data()
        props = tool.Model.get_model_props()
        try:  # the tool at hand draws with the new type
            props.relating_type_id = str(element_type.id())
        except TypeError:
            pass  # another tool is in use
        self.report({"INFO"}, f"{name}: {len(layers)} layers, {total:g} mm")
        return {"FINISHED"}
