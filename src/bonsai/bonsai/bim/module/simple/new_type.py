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

"""Edit and the plus on the row of types: a type in one window - name, mark, layers and property set. The plus makes a wall,
floor or ceiling type; Edit changes a type of any kind, and what has the type follows.

The layers start as those of the type that is chosen, so that a variant takes few clicks. What is typed lives on the
window manager until the type is made: never in the .blend, and not lost if something has to be corrected.

The look belongs to the material in IFC, not to the layer. So it can be chosen for a material that is new or has none;
for the others it is shown, because changing it here would change every element that has the material. A material can also be
copied or renamed in its row. Nothing is written until the window is confirmed."""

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
from bonsai.bim.module.littera import auto
from bonsai.bim.module.littera import logic as marks
from bonsai.bim.module.material import material_styles
from bonsai.bim.module.model import door_hinge, slab, wall

from . import new_opening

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
# what the glass lets through: in a property set of its own, where Daylight and Energy read it
GLAZING = "Pset_DoorWindowGlazingType"
U_VALUE, SUN = "ThermalTransmittance", "SolarHeatGainTransmittance"
PART = "PART"  # the measure of these: a part of the whole, 0 to 1
# lengths, angles and such of the other classes come from their shape
MEASURES = ("IfcLabel", "IfcIdentifier", "IfcText", "IfcBoolean", "IfcThermalTransmittanceMeasure")
NUMBERS = ("IfcThermalTransmittanceMeasure", PART)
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


def _style_of(material):
    name = look_of(material) if material else ""
    return next((s for s in tool.Ifc.get().by_type("IfcSurfaceStyle") if name and s.Name == name), None)


def _shading(style):
    return next((s for s in style.Styles if s.is_a("IfcSurfaceStyleShading")), None) if style else None


def _colour_now(name: str, look: str = "") -> tuple:
    """Of the material, of the look that is chosen for it, or what its name says."""
    style = _style_of(logic.find_material(tool.Ifc.get(), name)) if name else None
    if style is None and look:
        style = next((s for s in tool.Ifc.get().by_type("IfcSurfaceStyle") if s.Name == look), None)
    if shading := _shading(style):
        return tuple(shading.SurfaceColour)[1:]
    return logic.colour(name)


def _show_colour(layer) -> None:
    layer.colour = layer.colour_was = _colour_now(layer.source or layer.material.strip(), layer.look)


def _material_names(self, context, text):
    return sorted({m.Name for m in tool.Ifc.get().by_type("IfcMaterial") if m.Name}, key=str.lower)


def _look_names(self, context, text):
    return sorted({s.Name for s in tool.Ifc.get().by_type("IfcSurfaceStyle") if s.Name}, key=str.lower)


def _material_changed(self, context) -> None:
    material = logic.find_material(tool.Ifc.get(), self.material.strip()) if self.material.strip() else None
    if self.how:
        if material is None or (self.how == "RENAME" and material.Name == self.source):
            _show_colour(self)
            return  # still the name of the copy, or the new name
        self.how = self.source = ""  # another one was chosen instead
    look = look_of(material) if material else ""
    if look or self.look == self.shown:  # what the person chose for a new material stays
        self.look = look
    self.shown = look
    _show_colour(self)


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
        update=lambda self, context: _show_colour(self),
    )
    colour: bpy.props.FloatVectorProperty(
        name="Colour", subtype="COLOR", size=3, min=0, max=1, description="Of the material, wherever it is used"
    )
    colour_was: bpy.props.FloatVectorProperty(size=3)
    shown: bpy.props.StringProperty()
    how: bpy.props.StringProperty()  # COPY or RENAME: the name in the row is a new name for source
    source: bpy.props.StringProperty()
    layer_id: bpy.props.IntProperty()  # the IfcMaterialLayer it was read from
    thickness: bpy.props.FloatProperty(name="Thickness (mm)", min=0, soft_max=1000, precision=1, step=100)


class Value(bpy.types.PropertyGroup):
    """One property of the set; its own name is that of the IFC property."""

    measure: bpy.props.StringProperty()
    pset: bpy.props.StringProperty()  # another property set than that of its class
    was: bpy.props.StringProperty()  # as it stands in the type
    text: bpy.props.StringProperty(name="Value", description="Empty: the property is left out")
    choice: bpy.props.EnumProperty(
        name="Value", items=[("NONE", "–", "The property is left out"), ("YES", "Yes", ""), ("NO", "No", "")]
    )

    def wrong(self) -> bool:
        return self.measure in NUMBERS and bool(self.text.strip()) and self.number() is None

    def number(self) -> float | None:
        try:
            value = float(self.text.strip().removesuffix("%").replace(",", "."))
        except ValueError:
            return None
        if self.measure == PART:
            if value >= 5 or "%" in self.text:  # 53 is 53 %, but 1.2 is a slip
                value = round(value / 100, 4)
            return value if 0 < value <= 1 else None
        return value if 0 <= value < 1000 else None

    def shown(self) -> str:
        return self.choice if self.measure == "IfcBoolean" else self.text.strip()

    def read(self, value) -> None:
        if self.measure == "IfcBoolean":
            self.choice = {True: "YES", False: "NO"}.get(value, "NONE")
        elif value is not None:
            self.text = f"{value:g}" if isinstance(value, float) else str(value)
        self.was = self.shown()

    def value(self):
        if self.measure == "IfcBoolean":
            return {"YES": True, "NO": False}.get(self.choice)
        if self.measure in NUMBERS:
            return self.number()
        return self.text.strip() or None


def _kinds(self, context):
    _kind_items[:] = [(k, NAMES[k][0], "") for k in KINDS.get(self.thing, KINDS["WALL"])[0]]
    return _kind_items


def _layers_as_text(self) -> str:
    return self.not_read or logic.as_text((layer.thickness, layer.material.strip()) for layer in self.layers)


def _layers_from_text(self, text: str) -> None:
    """Layers that are the same as before, at the same place, stay as they are: with their look and their id."""
    new, wrong = logic.parse(text)
    self.not_read = text if wrong else ""  # stays in the row to be corrected; the layers are as they were
    if wrong or not new:
        return
    for i, (thickness, material) in enumerate(new):
        layer = self.layers[i] if i < len(self.layers) else self.layers.add()
        if abs(layer.thickness - thickness) > 1e-4:
            layer.thickness = thickness
        if layer.material.strip() != material:
            layer.material = material
    while len(self.layers) > len(new):
        self.layers.remove(len(self.layers) - 1)


class NewTypeProps(bpy.types.PropertyGroup):
    thing: bpy.props.StringProperty()
    kind: bpy.props.EnumProperty(name="Kind", items=_kinds)
    kind_was: bpy.props.StringProperty()  # empty: another kind than those offered, which is left as it is
    name: bpy.props.StringProperty(
        name="Name", description="Name of the type. A new one without: made from the thickness"
    )
    mark: bpy.props.StringProperty(
        name="Type Mark", description="The mark on drawings and in schedules, for example YV01"
    )
    mark_was: bpy.props.StringProperty()
    type_id: bpy.props.IntProperty()  # the type that is edited, 0 for a new one
    layers: bpy.props.CollectionProperty(type=Layer)
    in_one_line: bpy.props.StringProperty(
        name="In One Line",
        description="All layers as text: write them, or copy the line from another type and paste it here. "
        "For example 12.5 Gypsum / 70 Stud / 12.5 Gypsum",
        get=_layers_as_text,
        set=_layers_from_text,
    )
    not_read: bpy.props.StringProperty()  # what was written there, when it could not be read
    values: bpy.props.CollectionProperty(type=Value)
    unfinished: bpy.props.BoolProperty()  # something was wrong: the window opens as it was left


def props() -> NewTypeProps:
    return bpy.context.window_manager.fork_new_type


def edited():
    """The type that is edited, None for a new one."""
    return tool.Ifc.get().by_id(props().type_id) if props().type_id else None


def _kind_of(thing: str, element_type) -> str:
    """The kind it is, empty when it is none of those that are offered."""
    kinds = KINDS[thing][0]
    if not element_type.is_a(logic.KINDS[kinds[0]][0]):
        return ""
    predefined = ifcopenshell.util.element.get_predefined_type(element_type)
    if found := next((k for k in kinds if logic.KINDS[k][1] == predefined), ""):
        return found
    if thing == "WALL":
        return (
            "EXTERIOR"
            if ifcopenshell.util.element.get_pset(element_type, KINDS[thing][1], "IsExternal")
            else "PARTITION"
        )
    return ""


def _layer_set(element_type):
    material = ifcopenshell.util.element.get_material(element_type)
    return material if material is not None and material.is_a("IfcMaterialLayerSet") else None


def _to_mm() -> float:
    return ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get()) * 1000


def _mark_of(element_type) -> str:
    mark = (getattr(element_type, "Tag", None) or "").strip()
    if mark and not mark.isdigit():  # Revit writes its element id there
        return mark
    return marks.littera_of(element_type) if marks.applies_to(element_type) else ""


def _pset_of(thing: str, element_type):
    """The template of the property set that belongs to it, or None"""
    templates = ifcopenshell.util.pset.get_template(tool.Ifc.get().schema_identifier)
    if thing in KINDS:
        return templates.get_by_name(KINDS[thing][1])
    of_class = element_type.is_a() if element_type else f"Ifc{thing.title()}Type"
    of_class = of_class.removeprefix("Ifc").removesuffix("Type").removesuffix("Style")
    names = (f"Pset_{of_class}Common", f"Pset_{of_class}TypeCommon")
    return next((t for t in map(templates.get_by_name, names) if t), None)


def _start(thing: str, type_id: int = 0) -> None:
    from . import build

    p, ifc_file = props(), tool.Ifc.get()
    p.thing, p.name, p.mark, p.unfinished, p.type_id = thing, "", "", False, type_id
    p.kind_was = p.mark_was = ""
    p.layers.clear()
    chosen = type_id or build.chosen_type()
    element_type = ifc_file.by_id(chosen) if chosen else None
    if thing in KINDS:
        p.kind = KINDS[thing][0][0]
        if element_type is not None and (kind := _kind_of(thing, element_type)):
            p.kind = p.kind_was = kind
        if element_type is not None and (type_id or p.kind_was) and (layer_set := _layer_set(element_type)):
            mm = _to_mm()
            for old in layer_set.MaterialLayers:
                layer = p.layers.add()
                layer.material = (old.Material.Name or "") if old.Material else ""
                layer.thickness = old.LayerThickness * mm
                layer.layer_id = old.id() if type_id else 0
        if not p.layers and not type_id:
            p.layers.add().thickness = 100
    if thing in new_opening.PSETS:
        new_opening.start(thing, element_type, not type_id)
    if type_id:
        p.name, p.mark = element_type.Name or "", _mark_of(element_type)
        p.mark_was = p.mark
    p.values.clear()
    template = _pset_of(thing, element_type)
    found = {t.Name: t for t in template.HasPropertyTemplates} if template else {}
    now = (ifcopenshell.util.element.get_pset(element_type, template.Name) or {}) if type_id and template else {}
    for name in sorted(found, key=lambda n: (FIRST.index(n) if n in FIRST else len(FIRST), n)):
        if found[name].TemplateType != "P_SINGLEVALUE":
            continue
        measure = found[name].PrimaryMeasureType or ""
        if name in LEFT_OUT if thing in KINDS else measure not in MEASURES:
            continue
        value = p.values.add()
        value.name, value.measure = name, measure
        value.read(now.get(name))
    if thing in new_opening.PSETS:
        _start_glass(element_type if type_id else None)


def _light() -> str:
    """What the light through the glass is called: IFC2X3 has only this one."""
    return "Translucency" if tool.Ifc.get_schema() == "IFC2X3" else "VisibleLightTransmittance"


def _start_glass(element_type) -> None:
    from bonsai.bim.module.daylight import model as daylight

    now = (ifcopenshell.util.element.get_pset(element_type, GLAZING) or {}) if element_type else {}
    light = daylight.light_through(element_type) if element_type else None
    for name, number in ((_light(), light), (SUN, now.get(SUN))):
        value = props().values.add()
        value.name, value.measure, value.pset = name, PART, GLAZING
        value.read(number)


def _has_glass(p) -> bool:
    opening = new_opening.props()
    return p.thing == "WINDOW" or not opening.has_size or opening.leaf != "BOARD"


def _changed(every: bool = False) -> dict[str, dict]:
    """{property set, empty for that of its class: what has changed in it}. every: what is filled in, for a new type."""
    p, found = props(), {}
    for v in p.values:
        if v.pset and not _has_glass(p) or v.shown() == v.was or every and v.value() is None:
            continue
        found.setdefault(v.pset, {})[v.name] = v.value()
    return found


def _write_glass(ifc_file, element_type, values: dict) -> None:
    from bonsai.bim.module.energy import window_values

    window_values.put(ifc_file, element_type, GLAZING, values)


def full_name() -> str:
    p = props()
    if p.type_id:
        return p.name.strip()
    if p.thing in new_opening.PSETS:
        return p.name.strip() or f"{p.thing.title()} {new_opening.size_text()}"
    return p.name.strip() or f"{NAMES[p.kind][0]} {sum(layer.thickness for layer in p.layers):g}"


def problems() -> list[str]:
    """What has to be corrected before the type can be made or saved."""
    from . import build

    p, ifc_file, found, element_type = props(), tool.Ifc.get(), [], edited()
    if element_type is not None:
        of_class = element_type.is_a()
    else:
        of_class = build.class_of(p.thing) if p.thing in new_opening.PSETS else logic.KINDS[p.kind][0]
    others = [t for t in ifc_file.by_type(of_class) if t != element_type]
    if not full_name():
        found.append("The type has no name")
    if (element_type is None or full_name() != element_type.Name) and any(t.Name == full_name() for t in others):
        found.append(f"There is a type named {full_name()} already")
    if (mark := p.mark.strip()) and mark != p.mark_was:
        twins = marks.twins(ifc_file, element_type) if _is_opening(element_type) else ()
        if owner := next((t for t in others if t not in twins and _mark_of(t) == mark), None):
            found.append(f"{mark} is the mark of {owner.Name or 'another type'} already")
        elif (
            _is_opening(element_type)
            and marks._LITTERA.match(mark)
            and (why := marks.problem(ifc_file, element_type, mark))
        ):
            found.append(f"Type Mark: {why}")
    if p.not_read:
        wrong = ", ".join(logic.parse(p.not_read)[1])
        found.append(f"Not a layer: {wrong}. Write a thickness and a material, with / between the layers")
    if not p.layers and element_type is None and p.thing in KINDS:
        found.append("Add at least one layer")
    if any(not layer.material.strip() for layer in p.layers):
        found.append("A layer has no material")
    if any(layer.thickness <= 0 for layer in p.layers):
        found.append("A layer has no thickness")
    renamed: dict[str, str] = {}
    for layer in p.layers:
        if layer.how == "RENAME" and renamed.setdefault(layer.source, layer.material.strip()) != layer.material.strip():
            found.append(f"{layer.source} has two new names")
    looks = set(_look_names(None, None, ""))
    found += [f"There is no surface style named {name}" for name in _chosen_looks().values() if name not in looks]
    found += [
        f"{'LT' if v.name != SUN else 'g'} is a number between 0 and 1, such as 0.53"
        if v.pset
        else f"{_words(v.name)} has to be a number"
        for v in p.values
        if v.wrong() and (not v.pset or _has_glass(p))
    ]
    return found


def _is_opening(element_type) -> bool:
    return element_type is not None and marks.applies_to(element_type)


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

    what: bpy.props.EnumProperty(items=[(k, k, "") for k in ("ADD", "DUPLICATE", "REMOVE", "UP", "DOWN")])
    index: bpy.props.IntProperty()

    @classmethod
    def description(cls, context, properties):
        return {
            "ADD": "Add a layer below",
            "DUPLICATE": "Duplicate the layer: one more like it, below",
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
            if self.what == "DUPLICATE":
                new = layers.add()
                old = layers[self.index]  # after adding: the rows can have moved in memory
                new.thickness, new.material = old.thickness, old.material
                for name in ("look", "shown", "colour_was", "colour", "how", "source"):  # what choosing a material sets
                    setattr(new, name, getattr(old, name))
                layers.move(len(layers) - 1, self.index + 1)  # without layer_id: in the file it is a layer of its own
            elif self.what == "REMOVE":
                layers.remove(self.index)
            else:
                to = self.index + (1 if self.what == "DOWN" else -1)
                if 0 <= to < len(layers):
                    layers.move(self.index, to)
        return {"FINISHED"}


class LayerMaterial(bpy.types.Operator):
    bl_idname = "bim.fork_simple_layer_material"
    bl_label = "Material"
    bl_description = "Make a new material, or copy or rename this one"
    bl_options = {"INTERNAL"}

    what: bpy.props.EnumProperty(
        items=[
            ("NEW", "New Material", "Write the name of a new material", "ADD", 0),
            ("COPY", "Copy This Material", "A new material with the look and properties of this one", "DUPLICATE", 1),
            ("RENAME", "Rename This Material", "Another name for it everywhere in the project", "GREASEPENCIL", 2),
        ]
    )
    index: bpy.props.IntProperty()

    def execute(self, context):
        layers = props().layers
        if not 0 <= self.index < len(layers):
            return {"CANCELLED"}
        layer, ifc_file = layers[self.index], tool.Ifc.get()
        if self.what == "NEW":
            layer.how = layer.source = layer.material = ""
            return {"FINISHED"}
        name = layer.source or layer.material.strip()
        material = logic.find_material(ifc_file, name) if name else None
        if material is None:
            self.report({"INFO"}, "Choose the material in the row first")
            return {"CANCELLED"}
        layer.how = layer.source = ""
        if self.what == "RENAME":
            layer.material = material.Name  # with its own look in the row
        else:
            taken = {l.material.strip().casefold() for l in layers}
            number = 2
            while (
                logic.find_material(ifc_file, f"{material.Name} {number}")
                or f"{material.Name} {number}".casefold() in taken
            ):
                number += 1
            layer.material = f"{material.Name} {number}"
            layer.look = layer.shown = ""
        layer.how, layer.source = self.what, material.Name
        return {"FINISHED"}


def _copy_material(ifc_file, source, name: str) -> None:
    """With a look of its own, so that changing the one does not change the other."""
    material = ifcopenshell.api.material.copy_material(ifc_file, material=source)
    material.Name = name
    for definition in material.HasRepresentation or ():
        for representation in definition.Representations:
            for item in representation.Items:
                for style in item.Styles if item.is_a("IfcStyledItem") else ():
                    holder = item
                    if style.is_a("IfcPresentationStyleAssignment"):  # IFC2X3
                        holder, style = style, next(iter(style.Styles), None)
                    if style is None or not style.is_a("IfcSurfaceStyle"):
                        continue
                    material_styles.link_style(style)
                    new = tool.Style.duplicate_style(style)
                    new.Name = tool.Ifc.get_object(new).name = name
                    holder.Styles = [new]


def _set_look(ifc_file, material, style) -> None:
    body = ifcopenshell.util.representation.get_context(ifc_file, "Model", "Body", "MODEL_VIEW")
    if body and not look_of(material):
        material_styles.link_style(style)
        ifcopenshell.api.style.assign_material_style(ifc_file, material=material, style=style, context=body)


def _write_materials(ifc_file) -> list[str]:
    """Make, copy and rename what the rows say. Returns the name of each row's material."""
    layers, looks = props().layers, _chosen_looks()
    for layer in layers:
        name = layer.material.strip()
        if layer.how == "COPY" and name not in looks and logic.find_material(ifc_file, name) is None:
            _copy_material(ifc_file, logic.find_material(ifc_file, layer.source), name)
        elif layer.how == "COPY" and logic.find_material(ifc_file, name) is None:  # everything but the look
            material = ifcopenshell.api.material.copy_material(
                ifc_file, material=logic.find_material(ifc_file, layer.source)
            )
            material.Name = name
            for definition in list(material.HasRepresentation or ()):
                ifcopenshell.util.element.remove_deep2(ifc_file, definition)
    names = [layer.material.strip() for layer in layers]
    for new, layer in zip(list(names), layers):
        if layer.how == "RENAME" and new != layer.source:
            material = next((m for m in ifc_file.by_type("IfcMaterial") if m.Name == layer.source), None)
            if material is not None:  # not renamed by another row
                ifcopenshell.api.material.edit_material(ifc_file, material=material, attributes={"Name": new})
            names = [new if name == layer.source else name for name in names]
    for name, look in looks.items():
        material = logic.find_material(ifc_file, name)
        if material is None:
            material = ifcopenshell.api.material.add_material(ifc_file, name=name)
        _set_look(ifc_file, material, next(s for s in ifc_file.by_type("IfcSurfaceStyle") if s.Name == look))
    for name in names:
        material_styles.ensure_style(ifc_file, logic.get_material(ifc_file, name))
    for name, layer in zip(names, layers):
        if any(abs(a - b) > 1e-4 for a, b in zip(layer.colour, layer.colour_was)):
            _set_colour(ifc_file, _style_of(logic.find_material(ifc_file, name)), tuple(layer.colour))
    return names


def _set_colour(ifc_file, style, rgb: tuple) -> None:
    if (shading := _shading(style)) is None:
        return
    value = dict(zip(("Name", "Red", "Green", "Blue"), (None, *rgb)))
    attributes = {"SurfaceColour": value}
    if shading.is_a("IfcSurfaceStyleRendering") and shading.DiffuseColour:
        attributes["DiffuseColour"] = dict(value)
    ifcopenshell.api.style.edit_surface_style(ifc_file, style=shading, attributes=attributes)
    if material := tool.Ifc.get_object(style):
        tool.Style.reload_material_from_ifc(material)


def _write_layers(ifc_file, layer_set, names: list[str]) -> bool:
    """Make the layers as the rows say. What else is known about a layer that stays is kept. True if any changed."""
    mm, before, after = _to_mm(), list(layer_set.MaterialLayers), []
    changed = False
    for row, name in zip(props().layers, names):
        material = logic.find_material(ifc_file, name)
        layer = next((l for l in before if l.id() == row.layer_id), None)
        if layer is None:
            layer = ifcopenshell.api.material.add_layer(ifc_file, layer_set=layer_set, material=material)
            if name.casefold().startswith("luft"):
                layer.IsVentilated = True
            changed = True
        elif layer.Material != material:
            ifcopenshell.api.material.edit_layer(ifc_file, layer=layer, material=material)
            changed = True
        if abs((layer.LayerThickness or 0) * mm - row.thickness) > 0.001:
            thickness = {"LayerThickness": round(round(row.thickness, 3) / mm, 9)}
            ifcopenshell.api.material.edit_layer(ifc_file, layer=layer, attributes=thickness)
            changed = True
        after.append(layer)
    if after != before:
        layer_set.MaterialLayers = after
        for layer in before:
            if layer not in after:
                ifcopenshell.api.material.remove_layer(ifc_file, layer=layer)
        changed = True
    return changed


def _sharing(element_type) -> int:
    """How many other types have the same set of layers."""
    layer_set = _layer_set(element_type)
    if layer_set is None:
        return 0
    rels = [r for r in tool.Ifc.get().get_inverse(layer_set) if r.is_a("IfcRelAssociatesMaterial")]
    return len({o for r in rels for o in r.RelatedObjects if o.is_a("IfcTypeObject")} - {element_type})


def _write_mark(ifc_file, element_type) -> None:
    p = props()
    mark = p.mark.strip()
    if mark == p.mark_was:
        return
    if _is_opening(element_type) and marks._LITTERA.match(mark):  # name, code and the marks of the doors follow
        twins = marks.twins(ifc_file, element_type)
        description = marks.description_of(element_type, marks._LITTERA.match(mark).group(1))
        plain = marks.SIDE_WORDS.sub("", description).strip()
        for twin in twins:
            side = "".join(m.group() for m in marks.SIDE_WORDS.finditer(twin.Name or ""))
            marks.apply(ifc_file, twin, mark, plain + side)
        marks.apply(ifc_file, element_type, mark, description)
    else:
        element_type.Tag = mark or None


class NewType(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_new_type"
    bl_label = "New Type"
    bl_description = "Make a new type: name, layers and properties in one window"
    bl_options = {"UNDO", "INTERNAL"}

    thing: bpy.props.StringProperty(options={"SKIP_SAVE"})
    type_id: bpy.props.IntProperty(options={"SKIP_SAVE"})  # 0: a new one

    @classmethod
    def description(cls, context, properties):
        return "Change this type, and everything that has it" if properties.type_id else cls.bl_description

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def invoke(self, context, event):
        p = props()
        if not (p.unfinished and p.thing == self.thing and p.type_id == self.type_id):
            _start(self.thing, self.type_id)
        from . import build

        name = build.ALL[self.thing][0]
        title, confirm = (f"Edit {name} Type", "Save Type") if self.type_id else (f"New {name} Type", "Create Type")
        return context.window_manager.invoke_props_dialog(self, width=560, title=title, confirm_text=confirm)

    def cancel(self, context):
        props().unfinished = False

    def draw(self, context):
        p, layout, ifc_file = props(), self.layout, tool.Ifc.get()
        element_type = edited()
        layered = p.thing in KINDS and (element_type is None or len(p.layers) > 0)
        if p.thing in KINDS and len(KINDS[p.thing][0]) > 1 and (element_type is None or p.kind_was):
            layout.row().prop(p, "kind", expand=True)
        layout.prop(p, "name", placeholder=full_name())
        layout.prop(p, "mark")
        if element_type is not None:
            twin = new_opening.twin_of(p.thing, element_type)
            count = sum(len(ifcopenshell.util.element.get_types(t)) for t in (element_type, twin) if t)
            text = f"{count} in this file {'has' if count == 1 else 'have'} this type and will change with it"
            layout.label(text=text if count else "Nothing in this file has this type yet", icon="INFO")
        if layered:
            self.draw_layers(layout, p, ifc_file, element_type)
        elif p.thing in KINDS:
            layout.label(text="This type has a shape instead of layers")
        if p.thing in new_opening.PSETS:
            new_opening.draw(layout, p.thing)
            self.draw_glass(layout, p)
        if len(p.values):
            self.draw_values(layout, p)
        # One line that is always there: one that comes and goes moves the field from under the one who types
        wrong = problems()
        more = f"  (and {len(wrong) - 1} more)" if len(wrong) > 1 else ""
        layout.label(text=wrong[0] + more if wrong else "", icon="ERROR" if wrong else "BLANK1")

    @staticmethod
    def draw_layers(layout, p, ifc_file, element_type):
        box = layout.box().column()
        first = NAMES[p.kind][1]
        head = box.row()
        head.label(text=f"Layers, {first.lower()} first")
        right = head.row()
        right.alignment = "RIGHT"
        right.label(text=f"{sum(layer.thickness for layer in p.layers):g} mm in all")
        if element_type is not None and (sharing := _sharing(element_type)):
            box.label(
                text=f"{sharing} more {'type has' if sharing == 1 else 'types have'} these layers and will change too"
            )
        line = box.row()
        line.alert = bool(p.not_read)
        line.prop(p, "in_one_line", text="", icon="TEXT", placeholder="12.5 Gypsum / 70 Stud / 12.5 Gypsum")
        for i, layer in enumerate(p.layers):
            row = box.row(align=True)
            number = row.row(align=True)
            number.ui_units_x = 4
            number.prop(layer, "thickness", text="")
            name = layer.material.strip()
            material = logic.find_material(ifc_file, name) if name else None
            cell = row.row(align=True)
            cell.alert = not name
            icon = {"COPY": "DUPLICATE", "RENAME": "GREASEPENCIL"}.get(layer.how) or ("MATERIAL" if material else "ADD")
            cell.prop(layer, "material", text="", icon=icon, placeholder="Choose or write a name")
            cell = row.row(align=True)
            op = cell.operator_menu_enum(LayerMaterial.bl_idname, "what", text="", icon="DOWNARROW_HLT")
            op.index = i
            cell = row.row(align=True)
            cell.enabled = layer.how != "RENAME" and not (material and look_of(material))
            as_it_is = f"As {layer.source}" if layer.how == "COPY" else "Colour after the name"
            cell.prop(layer, "look", text="", placeholder=as_it_is)
            cell = row.row(align=True)
            cell.ui_units_x = 1.6
            if name:
                cell.prop(layer, "colour", text="")
            else:
                cell.label(text="")
            for what, icon, on in (
                ("UP", "TRIA_UP", i > 0),
                ("DOWN", "TRIA_DOWN", i < len(p.layers) - 1),
                ("ADD", "ADD", True),
                ("DUPLICATE", "DUPLICATE", True),
                ("REMOVE", "X", len(p.layers) > 1),
            ):
                cell = row.row(align=True)
                cell.enabled = on
                op = cell.operator(EditLayers.bl_idname, text="", icon=icon)
                op.what, op.index = what, i
            if layer.how == "COPY":
                box.label(text=f"New material, a copy of {layer.source}. Write its name above")
            elif layer.how == "RENAME":
                box.label(text=f"{layer.source} gets this name everywhere. Write it above")

    @staticmethod
    def draw_glass(layout, p):
        """What the calculations of daylight and energy need. Empty: nothing is written, and they assume something."""
        names = {U_VALUE: "U", _light(): "LT", SUN: "g"}
        box = layout.box().column()
        box.label(text="U-value in W/m²K, and the light (LT) and sun's heat (g) through the glass, 0 to 1")
        row = box.row(align=True)
        for name, text in names.items():
            if (value := p.values.get(name)) is None:
                continue
            part = row.row(align=True)
            part.alert = value.wrong()
            part.enabled = name == U_VALUE or _has_glass(p)
            part.prop(value, "text", text=text)

    @staticmethod
    def draw_values(layout, p):
        box = layout.box().column()
        box.label(text="Properties")
        grid = box.grid_flow(row_major=True, columns=2, even_columns=True, align=False)
        for value in p.values:
            if p.thing in new_opening.PSETS and (value.pset or value.name == U_VALUE):
                continue  # above, with the glass
            split = grid.split(factor=0.5)
            split.alert = value.wrong()
            split.label(text=_words(value.name))
            split.prop(value, "choice" if value.measure == "IfcBoolean" else "text", text="")

    def _execute(self, context):
        p, ifc_file = props(), tool.Ifc.get()
        if wrong := problems():
            p.unfinished = True
            again = "Edit" if p.type_id else "the plus"
            self.report({"ERROR"}, f"{wrong[0].rstrip('.')}. Press {again} again to correct it")
            return {"CANCELLED"}
        p.unfinished = False
        if p.type_id:
            return self.save(ifc_file, edited())
        name = full_name()
        if p.thing in new_opening.PSETS:
            return self.make_opening(context, ifc_file, name)
        layers = [(round(layer.thickness, 3), n) for layer, n in zip(p.layers, _write_materials(ifc_file))]
        element_type = logic.make_type(ifc_file, p.kind, name, layers)
        if p.mark.strip():
            element_type.Tag = p.mark.strip()
        values = {v.name: v.value() for v in p.values if v.value() is not None}
        if values:
            pset_name = KINDS[p.thing][1]
            pset = ifc_file.by_id(ifcopenshell.util.element.get_pset(element_type, pset_name)["id"])
            ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=values)
        obj = bpy.data.objects.new(name, None)
        tool.Ifc.link(element_type, obj)
        tool.Collector.assign(obj)
        tool.Root.set_object_name(obj, element_type)
        self.offer(element_type)
        self.report({"INFO"}, f"{name}: {len(layers)} layers, {sum(t for t, _n in layers):g} mm")
        return {"FINISHED"}

    def make_opening(self, context, ifc_file, name):
        p = props()
        element_type = new_opening.make(p.thing, name, context)
        if p.mark.strip():
            _write_mark(ifc_file, element_type)
        changed = _changed(every=True)
        if values := changed.get(""):
            pset = ifcopenshell.api.pset.add_pset(
                ifc_file, product=element_type, name=_pset_of(p.thing, element_type).Name
            )
            ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=values)
        if glass := changed.get(GLAZING):
            _write_glass(ifc_file, element_type, glass)
        self.offer(element_type)
        self.report({"INFO"}, f"{element_type.Name} is made")
        return {"FINISHED"}

    def write_opening(self, element_type, twin, p) -> None:
        """Size and shape. YDS9-1 made 1000 wide becomes YDS10-1, unless a mark was typed too."""
        follows = auto.is_on(bpy.context) and p.mark.strip() == p.mark_was
        before = {t: auto.module(tool.Ifc.get(), t) for t in (element_type, twin) if t} if follows else {}
        if new_opening.write(p.thing, element_type, bpy.context):
            if twin is not None:
                new_opening.write_twin(p.thing, element_type, twin, bpy.context)
            auto.widths_after(self, before)

    @staticmethod
    def offer(element_type) -> None:
        from . import build

        bonsai.bim.handler.refresh_ui_data()
        build.list_types(element_type.is_a())
        try:  # the tool in hand draws with the new type
            tool.Model.get_model_props().relating_type_id = str(element_type.id())
        except TypeError:
            pass  # another tool was taken meanwhile
        tool.Blender.update_viewport()

    def save(self, ifc_file, element_type):
        p, layer_set, old_name = props(), _layer_set(element_type), element_type.Name
        twin = new_opening.twin_of(p.thing, element_type)  # before anything makes them differ
        element_type.Name = full_name()
        if twin is not None and element_type.Name != old_name:
            twin.Name = door_hinge.twin_name(element_type.Name)
        _write_mark(ifc_file, element_type)
        if layer_set is not None and layer_set.LayerSetName == old_name:
            layer_set.LayerSetName = element_type.Name
        if p.thing in new_opening.PSETS:
            self.write_opening(element_type, twin, p)
        changes = _changed()
        values, glass = changes.get("", {}), changes.get(GLAZING)
        if p.kind_was and p.kind != p.kind_was:
            of_class, predefined, values["IsExternal"] = logic.KINDS[p.kind]
            if not (ifc_file.schema == "IFC2X3" and of_class == "IfcWallType"):
                element_type.PredefinedType = predefined
        for changed in (element_type, twin) if values else ():
            if changed is None:
                continue
            pset_name = _pset_of(p.thing, changed).Name
            found = ifcopenshell.util.element.get_pset(changed, pset_name)
            if found:
                pset = ifc_file.by_id(found["id"])
            else:
                pset = ifcopenshell.api.pset.add_pset(ifc_file, product=changed, name=pset_name)
            ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=dict(values))
        for changed in (element_type, twin) if glass else ():
            if changed is not None:
                _write_glass(ifc_file, changed, glass)
        if len(p.layers) and layer_set is not None and _write_layers(ifc_file, layer_set, _write_materials(ifc_file)):
            slab.DumbSlabPlaner().regenerate_from_layer_set(layer_set)
            wall.DumbWallPlaner().regenerate_from_layer_set(layer_set)
        for changed in (element_type, twin):
            if changed is not None and (obj := tool.Ifc.get_object(changed)):
                tool.Root.set_object_name(obj, changed)
        self.offer(element_type)
        self.report({"INFO"}, f"{element_type.Name} is saved")
        return {"FINISHED"}


def register() -> None:
    bpy.types.WindowManager.fork_new_type = bpy.props.PointerProperty(type=NewTypeProps)


def unregister() -> None:
    del bpy.types.WindowManager.fork_new_type
