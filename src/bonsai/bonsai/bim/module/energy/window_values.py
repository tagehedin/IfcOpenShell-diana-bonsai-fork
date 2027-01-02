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
"""U, g and LT of windows, typed once for the whole type: from the window on the card, with what the building needs beside it."""

from __future__ import annotations

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element as ue

import bonsai.tool as tool
from bonsai.bim.module.curtain_wall.builder import _set_pset
from bonsai.bim.module.daylight import model as daylight
from bonsai.bim.module.daylight.rules import kinds_of_glass
from bonsai.bim.module.energy import read

GLAZING = "Pset_DoorWindowGlazingType"
KINDS = ("WINDOW", "DOOR", "CURTAIN")
_items: list = []  # Blender forgets the texts of a list that nobody holds


def _kinds(self, context):
    if not _items:
        _items.append(("OWN", "My own values", "What the manufacturer says about this window"))
        _items.extend((k.key, k.name, f"LT {k.lt:.2f}, g {k.g:.2f}, U {k.ug:.1f} in the middle of the glass. {k.source}") for k in kinds_of_glass())  # fmt: skip
    return _items


def _chosen(self, context) -> None:
    if kind := next((k for k in kinds_of_glass() if k.key == self.kind), None):
        self.g, self.lt = kind.g, kind.lt


def values(element) -> tuple[float | None, float | None, float | None]:
    """(U, g, LT) as the model says them, on the element or its type."""
    g = read.number(ue.get_pset(element, GLAZING, "SolarHeatGainTransmittance"))
    return read.declared(element, read.kind_of(element)), g, daylight.light_through(element)


def words(element) -> str | None:
    """For the card."""
    if element is None or read.kind_of(element) not in KINDS:
        return None
    found = values(element)
    if not any(found):
        return "not given"
    return " / ".join(f"{v:.{n}f}" if v else "?" for v, n in zip(found, (1 if found[0] and round(found[0], 1) == round(found[0], 2) else 2, 2, 2)))  # fmt: skip


def _targets(context) -> list:
    """The types of what is selected; an element without a type stands for itself."""
    found = {}
    for obj in context.selected_objects:
        element = tool.Ifc.get_entity(obj)
        if element is not None and read.kind_of(element) in KINDS:
            target = ue.get_type(element) or element
            found[target.id()] = (target, element)
    return list(found.values())


class WindowValues(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_window_values"
    bl_label = "U, g and LT"
    bl_description = "What the window lets through: heat (U), the sun's heat (g) and light (LT). Written on its type, for all windows of that type"  # fmt: skip
    bl_options = {"REGISTER", "UNDO"}

    kind: bpy.props.EnumProperty(name="Glass", description="An example from a manufacturer's table. It fills in g and LT", items=_kinds, update=_chosen)  # fmt: skip
    u: bpy.props.FloatProperty(name="U, Heat (W/m²K)", description="Of the whole window with its frame, from the manufacturer. 0: not known", default=0.0, min=0.0, max=7.0, precision=2, step=5)  # fmt: skip
    g: bpy.props.FloatProperty(name="g, Sun's Heat", description="The part of the sun's heat that comes through the glass. 0: not known", default=0.0, min=0.0, max=1.0, precision=2, step=1)  # fmt: skip
    lt: bpy.props.FloatProperty(name="LT, Light", description="The part of the light that comes through the glass. 0: not known", default=0.0, min=0.0, max=1.0, precision=2, step=1)  # fmt: skip
    differs: bpy.props.StringProperty(
        options={"HIDDEN", "SKIP_SAVE"}
    )  # which of the three are not alike in what is selected
    every: bpy.props.BoolProperty(name="All Windows in This File", description="Every type of window and glass wall gets the same values. Doors keep theirs", default=False)  # fmt: skip

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not _targets(context):
            cls.poll_message_set("Select a window, a door or a glass wall.")
            return False
        return True

    def invoke(self, context, event):
        self.kind, self.every = "OWN", False
        found = [values(element) for _target, element in _targets(context)]
        alike = [len({round(v or 0.0, 3) for v in column}) == 1 for column in zip(*found)]
        self.u, self.g, self.lt = (v or 0.0 if same else 0.0 for v, same in zip(found[0], alike))
        self.differs = " ".join(name for name, same in zip(("U", "g", "LT"), alike) if not same)
        return context.window_manager.invoke_props_dialog(self, width=380, title="U, g and LT", confirm_text="Use")

    def draw(self, context):
        layout, found = self.layout, _targets(context)
        names = ", ".join(t.Name or "without a name" for t, _e in found[:3]) + (f" and {len(found) - 3} more" if len(found) > 3 else "")  # fmt: skip
        layout.label(text="Every type in this file" if self.every else names, icon="MESH_PLANE")
        column = layout.column()
        column.use_property_split = True
        for name in ("kind", "u", "g", "lt", "every"):
            column.prop(self, name)
        if self.differs:
            layout.label(
                text=f"{self.differs.replace(' ', ', ')} differ now. What is left at 0 stays as it is", icon="INFO"
            )
        for text in needs([t for t, _e in found]):
            layout.label(text=text, icon="INFO")

    def _execute(self, context):
        file, found = tool.Ifc.get(), {t.id(): (t, e) for t, e in _targets(context)}
        if self.every:
            for name in ("IfcWindow", "IfcCurtainWall"):
                for element in file.by_type(name):
                    target = ue.get_type(element) or element
                    found.setdefault(target.id(), (target, element))
        light = "Translucency" if file.schema == "IFC2X3" else "VisibleLightTransmittance"
        for target, element in found.values():
            kind = read.kind_of(element)
            common = read.common_pset(element, kind)
            heat, sun = {"ThermalTransmittance": round(self.u, 3) or None}, {"SolarHeatGainTransmittance": round(self.g, 3) or None, light: round(self.lt, 3) or None}  # fmt: skip
            kept = self.differs.split()
            heat = {k: v for k, v in heat.items() if v is not None or "U" not in kept}
            sun = {
                k: v for k, v in sun.items() if v is not None or ("g" if k.startswith("Solar") else "LT") not in kept
            }
            _put(file, target, common, heat)
            _put(file, target, GLAZING, sun)
            for one in ue.get_types(target) if target.is_a("IfcTypeObject") else ():
                _put(file, one, common, heat, only_own=True)
                _put(file, one, GLAZING, sun, only_own=True)
        many = f"{len(found)} types" if len(found) > 1 else next(iter(found.values()))[0].Name or "the window"
        self.report({"INFO"}, f"Written on {many}. Work out Energy and Daylight again to see what it means")
        return {"FINISHED"}


def _put(file, element, name: str, new: dict, only_own: bool = False) -> None:
    """only_own: a window that has a value of its own would keep it, whatever its type says. So it gets the new one too."""
    own = ue.get_pset(element, name, should_inherit=False) or {}
    if only_own:
        new = {k: v for k, v in new.items() if k in own}
    if new and (own or any(v is not None for v in new.values())):  # a property set may not be empty
        _set_pset(file, element, name, new)
        found = ue.get_pset(element, name, should_inherit=False)
        if found and len(found) == 1:  # only its id is left
            ifcopenshell.api.pset.remove_pset(file, product=element, pset=file.by_id(found["id"]))


def needs(types: list) -> list[str]:
    """What the calculations have found, as lines for the window."""
    out = []
    building = read.building()
    kept = (ue.get_pset(building, read.PSET) or {}) if building is not None else {}
    if u := kept.get("WindowUValueAtMost"):
        out.append(f"Energy: U at most {u:.2f}")
    if g := kept.get("SunHeatAtMostWithShading"):
        out.append(f"Summer: g at most {g:.2f}, with shading")
    light = [v for t in types if (v := read.number(ue.get_pset(t, "AS_Daylight", "RequiredLightTransmittance")))]
    if light:
        out.append(f"Daylight: LT at least {max(light):.2f}")
    return out or ["Work out Energy and Daylight, and what is needed stands here"]
