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
from collections import Counter

import bpy

import bonsai.tool as tool
from bonsai.bim.module.colour_scheme import core


def active_drawing():
    camera = getattr(bpy.context.scene, "camera", None)
    element = tool.Ifc.get_entity(camera) if camera else None
    if element and element.is_a("IfcAnnotation") and element.ObjectType == "DRAWING":
        return element
    return None


def _poll(cls) -> bool:
    if tool.Ifc.get() is None:
        cls.poll_message_set("Open or start an IFC project first.")
        return False
    if active_drawing() is None:
        cls.poll_message_set("Activate a drawing first.")
        return False
    return True


def _counts(key: str) -> Counter:
    ifc_file = tool.Ifc.get()
    return Counter(v for c in core.CLASSES for e in ifc_file.by_type(c) if (v := core.value_of(e, key)))


def load_into_props(context, drawing) -> None:
    props = context.scene.BIMColourSchemeProperties
    props.drawing_guid = drawing.GlobalId
    props.rows.clear()
    scheme = core.scheme_of(drawing)
    if scheme:
        props.property = scheme["property"]
        props.legend = scheme["legend"]
        counts = _counts(scheme["property"])
        for value, colour in scheme["colours"].items():
            row = props.rows.add()
            row.value = value
            row.colour = [c / 255 for c in core.hex_to_rgb(colour)]
            row.count = counts.get(value, 0)


class ReadScheme(bpy.types.Operator):
    bl_idname = "bim.colour_scheme_read"
    bl_label = "Read Drawing's Colour Scheme"
    bl_description = "Show the active drawing's colour scheme"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        return _poll(cls)

    def execute(self, context):
        load_into_props(context, active_drawing())
        return {"FINISHED"}


class CollectValues(bpy.types.Operator):
    bl_idname = "bim.colour_scheme_values"
    bl_label = "Collect Values"
    bl_description = "List the rooms' values of this property; new values get a colour of their own"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        return _poll(cls)

    def execute(self, context):
        props = context.scene.BIMColourSchemeProperties
        if props.drawing_guid != active_drawing().GlobalId:
            load_into_props(context, active_drawing())
        counts = _counts(props.property.strip())
        if not counts:
            self.report({"WARNING"}, f"No room has a value for '{props.property}'.")
        colours = {r.value: core.rgb_to_hex(r.colour) for r in props.rows}
        colours = core.with_new_values(colours, sorted(counts, key=str.lower))
        props.rows.clear()
        for value, colour in colours.items():
            row = props.rows.add()
            row.value = value
            row.colour = [c / 255 for c in core.hex_to_rgb(colour)]
            row.count = counts.get(value, 0)
        return {"FINISHED"}


class SaveScheme(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.colour_scheme_save"
    bl_label = "Save Colour Scheme"
    bl_description = "Store the colour scheme on the active drawing; it is drawn the next time the drawing is made"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _poll(cls)

    def _execute(self, context):
        props = context.scene.BIMColourSchemeProperties
        drawing = active_drawing()
        if props.drawing_guid != drawing.GlobalId:
            self.report({"ERROR"}, "The list shows another drawing's scheme. Press Collect Values first.")
            return {"CANCELLED"}
        if not props.property.strip():
            self.report({"ERROR"}, "Choose a property to colour by.")
            return {"CANCELLED"}
        data = {
            "property": props.property.strip(),
            "colours": {r.value: core.rgb_to_hex(r.colour) for r in props.rows if r.value},
            "legend": props.legend,
        }
        core.save_scheme(tool.Ifc.get(), drawing, data)
        self.report({"INFO"}, f"Colour scheme saved on {drawing.Name}: {len(data['colours'])} values.")


class RemoveScheme(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.colour_scheme_remove"
    bl_label = "Remove Colour Scheme"
    bl_description = "The active drawing is drawn without room colours again"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not _poll(cls):
            return False
        if core.scheme_of(active_drawing()) is None:
            cls.poll_message_set("The active drawing has no colour scheme.")
            return False
        return True

    def _execute(self, context):
        core.save_scheme(tool.Ifc.get(), active_drawing(), None)
        context.scene.BIMColourSchemeProperties.rows.clear()
