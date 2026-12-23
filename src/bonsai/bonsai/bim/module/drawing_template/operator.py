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
import bpy

import bonsai.tool as tool
from bonsai.bim.module.drawing_template import core


def _active_drawing():
    camera = getattr(bpy.context.scene, "camera", None)
    element = tool.Ifc.get_entity(camera) if camera else None
    if element and element.is_a("IfcAnnotation") and element.ObjectType == "DRAWING":
        return element
    return None


def _refresh_active(drawings) -> None:
    """Bonsai reads a drawing's settings into the camera when it is activated; the active one is read again now."""
    active = _active_drawing()
    if active is not None and active in drawings and (obj := tool.Ifc.get_object(active)):
        tool.Drawing.import_camera_props(active, obj.data)
        from bonsai.bim.module.cad2 import drawing_view

        drawing_view.request_refresh()  # fork: what the template shows or hides, on the screen too


def _template_items(self, context):
    ifc_file = tool.Ifc.get()
    if ifc_file is None:
        return [("", "-", "")]
    items = [(n, n, "") for n in core.templates(ifc_file)]
    return items or [("", "-", "")]


class _Base:
    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            cls.poll_message_set("Open or start an IFC project first.")
            return False
        return True


class CreateTemplate(_Base, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.drawing_template_create"
    bl_label = "New View Template from Active Drawing…"
    bl_description = "Save the active drawing's scale, styles, content, phase and window trim as a view template; the drawing follows it"
    bl_options = {"REGISTER", "UNDO"}

    name: bpy.props.StringProperty(name="Name")
    # fork review 12-22: colour schemes are often set per drawing, so a new template leaves them alone unless asked
    colours: bpy.props.BoolProperty(
        name="Control Colour Scheme",
        description="The template also sets the colour scheme of the drawings that follow it",
        default=False,
    )

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        if _active_drawing() is None:
            cls.poll_message_set("Activate a drawing first.")
            return False
        return True

    def invoke(self, context, event):
        drawing = _active_drawing()
        self.name = f"{core.capture(drawing)['scale'].get('HumanScale', '')} {drawing.Name or ''}".strip()
        return context.window_manager.invoke_props_dialog(self)

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        name = self.name.strip()
        if not name:
            self.report({"ERROR"}, "Give the template a name.")
            return {"CANCELLED"}
        if name == "id":  # fork review 12-22: "id" is the property set's own key, not a template
            self.report({"ERROR"}, "'id' cannot be a template name; choose another.")
            return {"CANCELLED"}
        if name in core.templates(ifc_file):
            self.report({"ERROR"}, f"There is already a template called '{name}'.")
            return {"CANCELLED"}
        drawing = _active_drawing()
        controls = [g for g in core.GROUPS if g != "exclude" and (g != "colours" or self.colours)]
        data = {"controls": controls, "values": core.capture(drawing)}
        core.save_template(ifc_file, name, data)
        core.apply(ifc_file, drawing, name, data)
        self.report({"INFO"}, f"Template '{name}' saved; {drawing.Name} follows it.")


class ApplyTemplate(_Base, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.drawing_template_apply"
    bl_label = "Apply View Template…"
    bl_description = "Make the ticked drawings follow this template (its controlled settings are written onto them)"
    bl_options = {"REGISTER", "UNDO"}

    template: bpy.props.StringProperty()

    def invoke(self, context, event):
        props = context.scene.BIMDrawingTemplateProperties
        props.choices.clear()
        active = _active_drawing()
        for d in sorted(core.drawings(tool.Ifc.get()), key=lambda d: d.Name or ""):
            item = props.choices.add()
            item.drawing_id = d.id()
            current = core.template_of(d)
            item.label = f"{d.Name or ''}" + (f"  ({current})" if current else "")
            item.chosen = current == self.template or d == active
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, context):
        self.layout.label(text=f"View template: {self.template}")
        col = self.layout.column(align=True)
        for item in context.scene.BIMDrawingTemplateProperties.choices:
            col.prop(item, "chosen", text=item.label)

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        data = core.templates(ifc_file).get(self.template)
        if data is None:
            self.report({"ERROR"}, "That template no longer exists.")
            return {"CANCELLED"}
        chosen, notes = [], []
        for item in context.scene.BIMDrawingTemplateProperties.choices:
            drawing = ifc_file.by_id(item.drawing_id)
            if item.chosen:
                notes += core.apply(ifc_file, drawing, self.template, data)
                chosen.append(drawing)
            elif core.template_of(drawing) == self.template:
                core.detach(ifc_file, drawing)
        _refresh_active(chosen)
        for note in notes:
            self.report({"WARNING"}, note)
        self.report({"INFO"}, f"{len(chosen)} drawings follow '{self.template}'.")


class EditTemplate(_Base, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.drawing_template_edit"
    bl_label = "Edit View Template"
    bl_description = "Choose which settings the template controls; every drawing that follows it is updated"
    bl_options = {"REGISTER", "UNDO"}

    template: bpy.props.StringProperty()
    from_active: bpy.props.BoolProperty(
        name="Take values from the active drawing",
        description="Read the controlled settings again from the active drawing (it must follow this template)",
        default=False,
    )
    scale: bpy.props.BoolProperty(name=core.GROUP_LABELS["scale"])
    styles: bpy.props.BoolProperty(name=core.GROUP_LABELS["styles"])
    content: bpy.props.BoolProperty(name=core.GROUP_LABELS["content"])
    phase: bpy.props.BoolProperty(name=core.GROUP_LABELS["phase"])
    trim: bpy.props.BoolProperty(name=core.GROUP_LABELS["trim"])
    patterns: bpy.props.BoolProperty(name=core.GROUP_LABELS["patterns"])
    colours: bpy.props.BoolProperty(name=core.GROUP_LABELS["colours"])
    exclude: bpy.props.BoolProperty(name=core.GROUP_LABELS["exclude"])
    exclude_part: bpy.props.StringProperty(
        name="Exclude",
        description="An Exclude filter the template adds to its drawings, e.g. IfcFurniture (other Exclude parts stay)",
    )

    def invoke(self, context, event):
        data = core.templates(tool.Ifc.get()).get(self.template)
        if data is None:
            return {"CANCELLED"}
        for group in core.GROUPS:
            setattr(self, group, group in data["controls"])
        self.exclude_part = data["values"].get("exclude", {}).get("Part", "")
        self.from_active = False
        return context.window_manager.invoke_props_dialog(self, width=380)

    def draw(self, context):
        layout = self.layout
        layout.label(text=f"View template: {self.template}. Controls:")
        col = layout.column(align=True)
        for group in core.GROUPS:
            col.prop(self, group)
        row = layout.row()
        row.enabled = self.exclude
        row.prop(self, "exclude_part")
        active = _active_drawing()
        row = layout.row()
        row.enabled = active is not None and core.template_of(active) == self.template
        row.prop(self, "from_active")

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        data = core.templates(ifc_file).get(self.template)
        if data is None:
            return {"CANCELLED"}
        data["controls"] = [g for g in core.GROUPS if getattr(self, g)]
        if self.from_active:
            active = _active_drawing()
            if active is None or core.template_of(active) != self.template:
                self.report({"ERROR"}, "The active drawing does not follow this template.")
                return {"CANCELLED"}
            captured = core.capture(active)
            captured.pop("exclude", None)
            data["values"].update(captured)
        data["values"]["exclude"] = {"Part": self.exclude_part.strip()}
        core.save_template(ifc_file, self.template, data)
        n, notes = core.reapply_all(ifc_file, self.template)
        _refresh_active(core.drawings_using(ifc_file, self.template))
        for note in notes:
            self.report({"WARNING"}, note)
        self.report({"INFO"}, f"Template '{self.template}' saved; {n} drawings updated.")


class RemoveTemplate(_Base, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.drawing_template_remove"
    bl_label = "Remove View Template"
    bl_description = "Remove the template; its drawings keep their current settings"
    bl_options = {"REGISTER", "UNDO"}

    template: bpy.props.StringProperty()

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def _execute(self, context):
        n = core.delete_template(tool.Ifc.get(), self.template)
        self.report({"INFO"}, f"Template removed; {n} drawings keep their settings.")


class DetachDrawing(_Base, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.drawing_template_detach"
    bl_label = "Stop Following View Template"
    bl_description = "The active drawing stops following its template; its settings stay as they are"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        drawing = _active_drawing()
        if drawing is None or not core.template_of(drawing):
            cls.poll_message_set("The active drawing follows no template.")
            return False
        return True

    def _execute(self, context):
        core.detach(tool.Ifc.get(), _active_drawing())
