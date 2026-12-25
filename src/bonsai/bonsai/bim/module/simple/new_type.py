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

"""The plus beside All Types: a new wall, floor or ceiling type in one window - name, layers and property set.

The layers start as those of the type that is chosen, so that a variant takes few clicks. What is typed lives on the
window manager until the type is made: never in the .blend, and not lost if something has to be corrected.

The look belongs to the material in IFC, not to the layer. So it can be chosen for a material that is new or has none;
for the others it is shown, because changing it here would change every element that has the material."""

import bpy
import ifcopenshell.api.material
import ifcopenshell.api.pset
import ifcopenshell.api.style
import ifcopenshell.util.element
import ifcopenshell.util.pset
import ifcopenshell.util.representation
import ifcopenshell.util.unit

import bonsai.bim.handler
import bonsai.tool as tool
from bonsai.bim.module.layered_type import logic
from bonsai.bim.module.material import material_styles

# thing on the bar: (kinds of logic.KINDS, property set)
KINDS = {
    "WALL": (("EXTERIOR", "PARTITION"), "Pset_WallCommon"),
    "FLOOR": (("FLOOR", "GROUND", "ROOF"), "Pset_SlabCommon"),
    "CEILING": (("CEILING",), "Pset_CoveringCommon"),
}
NAMES = {
    "EXTERIOR": ("Exterior Wall", "Outside"),
    "PARTITION": ("Partition", "One side"),
    "FLOOR": ("Floor", "Top"),
    "GROUND": ("Floor on Ground", "Top"),
    "ROOF": ("Roof Slab", "Top"),
    "CEILING": ("Ceiling", "Bottom"),
}
FIRST = ("FireRating", "AcousticRating", "LoadBearing", "ThermalTransmittance")
# the kind of type says whether it is external, the status belongs to each element, and the slope to the roof
LEFT_OUT = ("IsExternal", "Status", "PitchAngle")
_kind_items: list = []  # Blender needs the texts of a list that is made on the spot to stay alive


def look_of(material) -> str:
    """The name of the material's surface style, or empty."""
    for definition in material.HasRepresentation or ():
        for representation in definition.Representations:
            for item in representation.Items:
                for style in item.Styles if item.is_a("IfcStyledItem") else ():
                    if style.is_a("IfcPresentationStyleAssignment"):  # IFC2X3
                        style = next(iter(style.Styles), None)
                    if style and style.is_a("IfcSurfaceStyle"):
                        return style.Name or "Unnamed"
    return ""


def _material_names(self, context, text):
    return sorted({m.Name for m in tool.Ifc.get().by_type("IfcMaterial") if m.Name}, key=str.lower)


def _look_names(self, context, text):
    return sorted({s.Name for s in tool.Ifc.get().by_type("IfcSurfaceStyle") if s.Name}, key=str.lower)


def _material_changed(self, context) -> None:
    material = logic.find_material(tool.Ifc.get(), self.material.strip()) if self.material.strip() else None
    look = look_of(material) if material else ""
    if look or self.look == self.shown:  # what the person chose for a new material stays
        self.look = look
    self.shown = look


class Layer(bpy.types.PropertyGroup):
    material: bpy.props.StringProperty(
        name="Material",
        description="Choose one of the project's materials, or write a new name",
        search=_material_names,
        search_options={"SUGGESTION"},
        update=_material_changed,
    )
    look: bpy.props.StringProperty(
        name="Surface Style",
        description="How the material looks. A new material without one gets a colour after its name. "
        "It belongs to the material: one that has a look already is changed under Materials, for all its elements",
        search=_look_names,
        search_options={"SUGGESTION"},
    )
    shown: bpy.props.StringProperty()
    thickness: bpy.props.FloatProperty(name="Thickness (mm)", min=0, soft_max=1000, precision=1, step=100)


class Value(bpy.types.PropertyGroup):
    """One property of the set; its own name is that of the IFC property."""

    measure: bpy.props.StringProperty()
    text: bpy.props.StringProperty(name="Value", description="Empty: the property is left out")
    choice: bpy.props.EnumProperty(
        name="Value", items=[("NONE", "–", "The property is left out"), ("YES", "Yes", ""), ("NO", "No", "")]
    )

    def wrong(self) -> bool:
        return self.measure == "IfcThermalTransmittanceMeasure" and bool(self.text.strip()) and self.number() is None

    def number(self) -> float | None:
        try:
            value = float(self.text.strip().replace(",", "."))
        except ValueError:
            return None
        return value if 0 <= value < 1000 else None

    def value(self):
        if self.measure == "IfcBoolean":
            return {"YES": True, "NO": False}.get(self.choice)
        if self.measure == "IfcThermalTransmittanceMeasure":
            return self.number()
        return self.text.strip() or None


def _kinds(self, context):
    _kind_items[:] = [(k, NAMES[k][0], "") for k in KINDS[self.thing or "WALL"][0]]
    return _kind_items


class NewTypeProps(bpy.types.PropertyGroup):
    thing: bpy.props.StringProperty()
    kind: bpy.props.EnumProperty(name="Kind", items=_kinds)
    name: bpy.props.StringProperty(name="Name", description="Name of the new type. Empty: made from the thickness")
    layers: bpy.props.CollectionProperty(type=Layer)
    values: bpy.props.CollectionProperty(type=Value)
    unfinished: bpy.props.BoolProperty()  # something was wrong: the window opens as it was left


def props() -> NewTypeProps:
    return bpy.context.window_manager.fork_new_type


def _start(thing: str) -> None:
    from . import build

    p, ifc_file = props(), tool.Ifc.get()
    p.thing, p.name, p.unfinished = thing, "", False
    kinds, pset_name = KINDS[thing]
    p.kind = kinds[0]
    p.layers.clear()
    chosen = build.chosen_type()
    element_type = ifc_file.by_id(chosen) if chosen else None
    if element_type is not None and element_type.is_a(logic.KINDS[kinds[0]][0]):
        predefined = ifcopenshell.util.element.get_predefined_type(element_type)
        p.kind = next((k for k in kinds if logic.KINDS[k][1] == predefined), kinds[0])
        material = ifcopenshell.util.element.get_material(element_type)
        mm = ifcopenshell.util.unit.calculate_unit_scale(ifc_file) * 1000
        if material is not None and material.is_a("IfcMaterialLayerSet"):
            for old in material.MaterialLayers:
                layer = p.layers.add()
                layer.material = (old.Material.Name or "") if old.Material else ""
                layer.thickness = old.LayerThickness * mm
    if not p.layers:
        p.layers.add().thickness = 100
    p.values.clear()
    template = ifcopenshell.util.pset.get_template(ifc_file.schema_identifier).get_by_name(pset_name)
    found = {t.Name: t for t in template.HasPropertyTemplates} if template else {}
    for name in sorted(found, key=lambda n: (FIRST.index(n) if n in FIRST else len(FIRST), n)):
        if name not in LEFT_OUT and found[name].TemplateType == "P_SINGLEVALUE":
            value = p.values.add()
            value.name, value.measure = name, found[name].PrimaryMeasureType or ""


def full_name() -> str:
    p = props()
    return p.name.strip() or f"{NAMES[p.kind][0]} {sum(layer.thickness for layer in p.layers):g}"


def problems() -> list[str]:
    """What has to be corrected before the type can be made."""
    p, ifc_file, found = props(), tool.Ifc.get(), []
    if any(t.Name == full_name() for t in ifc_file.by_type(logic.KINDS[p.kind][0])):
        found.append(f"There is a type named {full_name()} already")
    if not p.layers:
        found.append("Add at least one layer")
    if any(not layer.material.strip() for layer in p.layers):
        found.append("A layer has no material")
    if any(layer.thickness <= 0 for layer in p.layers):
        found.append("A layer has no thickness")
    looks = set(_look_names(None, None, ""))
    found += [f"There is no surface style named {name}" for name in _chosen_looks().values() if name not in looks]
    found += [f"{_words(v.name)} has to be a number" for v in p.values if v.wrong()]
    return found


def _chosen_looks() -> dict[str, str]:
    """{material: surface style} for the materials that get the look that was chosen here"""
    return {
        layer.material.strip(): layer.look.strip()
        for layer in props().layers
        if layer.look.strip() and layer.look != layer.shown and layer.material.strip()
    }


def _words(name: str) -> str:
    return "".join(f" {c}" if c.isupper() and i else c for i, c in enumerate(name))


class EditLayers(bpy.types.Operator):
    bl_idname = "bim.fork_simple_edit_layers"
    bl_label = "Edit Layers"
    bl_options = {"INTERNAL"}

    what: bpy.props.EnumProperty(items=[(k, k, "") for k in ("ADD", "REMOVE", "UP", "DOWN")])
    index: bpy.props.IntProperty()

    @classmethod
    def description(cls, context, properties):
        return {
            "ADD": "Add a layer below",
            "REMOVE": "Remove the layer",
            "UP": "Move the layer up",
            "DOWN": "Move the layer down",
        }[properties.what]

    def execute(self, context):
        layers = props().layers
        if self.what == "ADD":
            layers.add().thickness = 10
            layers.move(len(layers) - 1, min(self.index + 1, len(layers) - 1))
        elif 0 <= self.index < len(layers):
            if self.what == "REMOVE":
                layers.remove(self.index)
            else:
                to = self.index + (1 if self.what == "DOWN" else -1)
                if 0 <= to < len(layers):
                    layers.move(self.index, to)
        return {"FINISHED"}


class NewType(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_new_type"
    bl_label = "New Type"
    bl_description = "Make a new type: name, layers and properties in one window"
    bl_options = {"UNDO", "INTERNAL"}

    thing: bpy.props.StringProperty(options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def invoke(self, context, event):
        p = props()
        if not (p.unfinished and p.thing == self.thing):
            _start(self.thing)
        title = {"WALL": "New Wall Type", "FLOOR": "New Floor Type", "CEILING": "New Ceiling Type"}[self.thing]
        return context.window_manager.invoke_props_dialog(self, width=560, title=title, confirm_text="Create Type")

    def cancel(self, context):
        props().unfinished = False

    def draw(self, context):
        p, layout, ifc_file = props(), self.layout, tool.Ifc.get()
        if len(KINDS[p.thing][0]) > 1:
            layout.row().prop(p, "kind", expand=True)
        layout.prop(p, "name", placeholder=full_name())

        box = layout.box().column()
        first = NAMES[p.kind][1]
        head = box.row()
        head.label(text=f"Layers, {first.lower()} first")
        right = head.row()
        right.alignment = "RIGHT"
        right.label(text=f"{sum(layer.thickness for layer in p.layers):g} mm in all")
        for i, layer in enumerate(p.layers):
            row = box.row(align=True)
            number = row.row(align=True)
            number.ui_units_x = 4
            number.prop(layer, "thickness", text="")
            name = layer.material.strip()
            material = logic.find_material(ifc_file, name) if name else None
            cell = row.row(align=True)
            cell.alert = not name
            cell.prop(layer, "material", text="", icon="MATERIAL" if material or not name else "ADD")
            cell = row.row(align=True)
            cell.enabled = not (material and look_of(material))
            cell.prop(layer, "look", text="", icon="SHADING_RENDERED", placeholder="Colour after the name")
            for what, icon, on in (
                ("UP", "TRIA_UP", i > 0),
                ("DOWN", "TRIA_DOWN", i < len(p.layers) - 1),
                ("ADD", "ADD", True),
                ("REMOVE", "X", len(p.layers) > 1),
            ):
                cell = row.row(align=True)
                cell.enabled = on
                op = cell.operator(EditLayers.bl_idname, text="", icon=icon)
                op.what, op.index = what, i

        box = layout.box().column()
        box.label(text="Properties")
        grid = box.grid_flow(row_major=True, columns=2, even_columns=True, align=False)
        for value in p.values:
            split = grid.split(factor=0.5)
            split.alert = value.wrong()
            split.label(text=_words(value.name))
            split.prop(value, "choice" if value.measure == "IfcBoolean" else "text", text="")
        for text in problems():
            layout.label(text=text, icon="ERROR")

    def _execute(self, context):
        from . import build

        p, ifc_file = props(), tool.Ifc.get()
        if wrong := problems():
            p.unfinished = True
            self.report({"ERROR"}, f"{wrong[0]}. Press the plus again to correct it")
            return {"CANCELLED"}
        p.unfinished = False
        name, looks = full_name(), _chosen_looks()
        body = ifcopenshell.util.representation.get_context(ifc_file, "Model", "Body", "MODEL_VIEW")
        for material_name, look in looks.items():
            material = logic.find_material(ifc_file, material_name)
            if material is None:
                material = ifcopenshell.api.material.add_material(ifc_file, name=material_name)
            style = next(s for s in ifc_file.by_type("IfcSurfaceStyle") if s.Name == look)
            if body and not look_of(material):
                material_styles.link_style(style)
                ifcopenshell.api.style.assign_material_style(ifc_file, material=material, style=style, context=body)
        layers = [(layer.thickness, layer.material.strip()) for layer in p.layers]
        element_type = logic.make_type(ifc_file, p.kind, name, layers)
        for _thickness, material_name in layers:
            material_styles.ensure_style(ifc_file, logic.find_material(ifc_file, material_name))
        values = {v.name: v.value() for v in p.values if v.value() is not None}
        if values:
            pset_name = KINDS[p.thing][1]
            pset = ifc_file.by_id(ifcopenshell.util.element.get_pset(element_type, pset_name)["id"])
            ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=values)
        obj = bpy.data.objects.new(name, None)
        tool.Ifc.link(element_type, obj)
        tool.Collector.assign(obj)
        tool.Root.set_object_name(obj, element_type)
        bonsai.bim.handler.refresh_ui_data()
        build.list_types(element_type.is_a())
        try:  # the tool in hand draws with the new type
            tool.Model.get_model_props().relating_type_id = str(element_type.id())
        except TypeError:
            pass  # another tool was taken meanwhile
        tool.Blender.update_viewport()
        self.report({"INFO"}, f"{name}: {len(layers)} layers, {sum(t for t, _n in layers):g} mm")
        return {"FINISHED"}


def register() -> None:
    bpy.types.WindowManager.fork_new_type = bpy.props.PointerProperty(type=NewTypeProps)


def unregister() -> None:
    del bpy.types.WindowManager.fork_new_type
