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
"""The energy calculation as one press (fork, 2026-12-31)."""

from __future__ import annotations

import datetime

import bpy

import bonsai.tool as tool
from bonsai.bim.module.analysis import answer
from bonsai.bim.module.curtain_wall.builder import _set_pset
from bonsai.bim.module.energy import envelope, read, rules, work

STORED = {  # operator property: its name in AS_Energy on the building
    "rules": "Rules",
    "place": "Municipality",
    "category": "BuildingType",
    "heating": "Heating",
    "ventilation": "Ventilation",
    "recovery": "HeatRecovery",
    "tight": "AirTightness",
    "pump": "HeatPumpFactor",
    "bridges": "ThermalBridgeShare",
    "ground": "Ground",
    "circulation": "HotWaterCirculation",
    "plans": "StoreysForTheLimit",
}
LARGE = 400  # m²: a building nobody has described is taken for apartments above this
_lists: dict[str, list] = {}  # Blender forgets the texts of a list that nobody holds


def _rules(self, context):
    return _lists.setdefault("rules", [(r.key, r.name, r.link) for r in rules.every().values()])


def _places(self, context):
    return _lists.setdefault("places", [(p, p, "") for p in rules.get("SE_BFS2026").places()])


def _categories(self, context):
    return _lists.setdefault("categories", [(k, v, "") for k, v in rules.get("SE_BFS2026").categories.items()])


def stored() -> dict:
    """The project's own choices, else a first guess."""
    import ifcopenshell.util.element as ue

    element = read.building()
    found = (ue.get_pset(element, read.PSET) or {}) if element is not None else {}
    out = {k: found[n] for k, n in STORED.items() if found.get(n) not in (None, "")}
    out["guessed"] = found.get("NotChosen")
    if "place" not in out:
        at = read.where()
        if at and 55 < at[0] < 70 and 10 < at[1] < 25:
            out["place"] = rules.get("SE_BFS2026").nearest(*at)
    if "category" not in out and read.flats() > 2:
        out["category"] = "FLATS"
    return out


class Energy(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_energy"
    bl_label = "Energy"
    bl_description = "U-values, the mean U-value of the envelope and an early estimate of the energy of a year, from the walls, windows, floors and roofs of the model and its links"  # fmt: skip
    bl_options = {"REGISTER", "UNDO"}

    rules: bpy.props.EnumProperty(name="Rules", description="One set applies as a whole", items=_rules)
    place: bpy.props.EnumProperty(name="Municipality", description="Gives the climate and the geographic factor", items=_places)  # fmt: skip
    category: bpy.props.EnumProperty(name="Building", items=_categories)
    heating: bpy.props.EnumProperty(name="Heating", items=[(k, v[0], "") for k, v in rules.HEATING.items()], default="DISTRICT")  # fmt: skip
    ventilation: bpy.props.EnumProperty(name="Ventilation", items=[(k, v, "") for k, v in work.VENTILATION.items()], default="BALANCED")  # fmt: skip
    recovery: bpy.props.FloatProperty(name="Heat Recovered", description="Part of the heat in the exhaust air that comes back. See the product", default=work.RECOVERY, min=0.0, max=0.95, subtype="FACTOR")  # fmt: skip
    tight: bpy.props.EnumProperty(name="Air Tightness", items=(("STANDARD", "Nothing planned", "0.6 l/s m² at 50 Pa"), ("TIGHT", "Tight", "0.3 l/s m² at 50 Pa: planned and measured")), default="STANDARD")  # fmt: skip
    pump: bpy.props.FloatProperty(name="Heat Pump Factor", description="kWh of heat for each kWh of electricity over the year. See the product", default=work.PUMP, min=1.0, max=7.0, precision=1)  # fmt: skip
    bridges: bpy.props.FloatProperty(name="Thermal Bridges", description="Part of the other losses through the envelope. 0: worked out by the program", default=0.0, min=0.0, max=1.0, subtype="FACTOR")  # fmt: skip

    ground: bpy.props.EnumProperty(name="Ground", description="What the house stands on. Rock leads the most heat away", items=(("UNKNOWN", "Not known", "Taken as sand or gravel"), ("CLAY", "Clay or silt", ""), ("SAND", "Sand or gravel", ""), ("ROCK", "Rock", "")), default="UNKNOWN")  # fmt: skip
    circulation: bpy.props.EnumProperty(name="Hot Water Circulates", description="A pump keeps the hot water moving through the pipes, so that it is hot at once at every tap. It loses heat all year. Small houses often have none", items=[(k, v, "") for k, v in work.CIRCULATES.items()], default="YES")  # fmt: skip
    plans: bpy.props.EnumProperty(name="Storeys", description="The limit for the mean U-value of a house is stricter for one storey", items=[(k, v, "") for k, v in work.PLANS.items()], default="AUTO")  # fmt: skip

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            cls.poll_message_set("No IFC project.")
            return False
        return True

    def _fill(self) -> list[str]:
        """Properties that nobody has set take the project's own values. What is still a guess: place, category."""
        values = stored()
        guessed = (values.pop("guessed", "") or "").split(", ")
        default = rules.get("SE_BFS2026").default_place
        set_now = [k for k in ("place", "category") if self.properties.is_property_set(k)]
        guesses = [k for k in ("place", "category") if k not in set_now and (k not in values or STORED[k] in guessed)]
        for name, value in {"place": default, **values}.items():
            if not self.properties.is_property_set(name):
                try:
                    setattr(self, name, value)
                except TypeError:  # written by hand, or by a later version
                    pass
        return guesses

    def invoke(self, context, event):
        self._fill()
        return context.window_manager.invoke_props_dialog(self, width=460, title="Energy", confirm_text="Work Out")

    def draw(self, context):
        column = self.layout.column()
        column.use_property_split = True
        for name in ("rules", "place", "category"):
            column.prop(self, name)
        if self.category == "HOUSE":
            column.prop(self, "plans")
        column.prop(self, "ground")
        column.prop(self, "heating")
        if self.heating in rules.PUMPS:
            column.prop(self, "pump")
        if self.heating != "EXHAUST_PUMP":
            column.prop(self, "ventilation")
            if self.ventilation == "BALANCED":
                column.prop(self, "recovery")
        column.prop(self, "circulation")
        column.prop(self, "tight")
        column.prop(self, "bridges", text="Thermal Bridges" if self.bridges else "Thermal Bridges (0 = by itself)")
        self.layout.label(text="An early estimate, not proof for a permit.", icon="INFO")

    def _execute(self, context):
        guesses = self._fill()
        chosen = rules.get(self.rules)
        settings = work.Settings(**{k: getattr(self, k) for k in STORED})
        if settings.category not in chosen.categories:
            settings.category = "HOUSE"
        found = read.model()
        from bonsai.bim.module.areor import logic

        env = envelope.build(found.storeys, found.solids, logic.storey_areas)
        if "category" in guesses and settings.category == "HOUSE" and env.floor > LARGE:
            settings.category = "FLATS"
        north, north_known = read.north()
        warm = [s.z for s in env.storeys if s.heated]
        cold = [s.z for s in env.storeys if not s.heated]
        near = lambda z, some: min((abs(z - o) for o in some), default=99.0)
        rooms = [r for r, z in found.rooms if near(z, warm) < 1.0 and near(z, warm) <= near(z, cold)]
        words = {"place": "the municipality", "category": "the kind of building"}
        try:
            again = lambda things: work.work_out(
                env, things, settings, chosen, north, read.flats(), rooms, read.where()
            )
            out = again(found.things)
            out.windows = work.windows(out, found.things, found.solids, rooms, chosen, north, again)
        except ValueError as error:
            told = answer.Answer("ENERGY", str(error), "MISSING", files=found.files)
        else:
            told = work.tell(out, chosen, [words[k] for k in guesses], found.things)
            if "category" in guesses:
                told.rests_on.insert(1, f"The kind of building is not chosen: {chosen.categories[settings.category].lower()} is used")  # fmt: skip
            if "place" in guesses:
                told.rests_on.insert(1, f"The municipality is not chosen: {settings.place} is used")
            if not north_known:
                told.rests_on.append("True north is not set: up on the plan is taken as north")
            _write(out, chosen, told, guesses)
        told.files = found.files
        told.left_out = left_out(found, env)
        told.stamp = stamp()
        answer.keep(told)
        self.report({"INFO"}, told.headline)
        return {"FINISHED"}


def stamp():
    import bonsai.tool.spatial as spatial

    return spatial._GEOM_CACHE_TOKEN


def left_out(found, env) -> list:
    """What is in the model, but not in the answer."""
    Row, rows = answer.Row, []
    guid = lambda keys: [found.things[k].guid for k in keys if k in found.things]
    if found.demolished:
        rows.append(Row("Demolished", f"{len(found.demolished)}", note="Parts with the status Rivs", ids=found.demolished))  # fmt: skip
    if found.shapeless:
        rows.append(Row("Without a shape", f"{sum(found.shapeless.values())}", "MISSING", "Not loaded, or empty: " + ", ".join(f"{n} {w}" for w, n in found.shapeless.items()), found.shapeless_ids))  # fmt: skip
    outside = [k for k in env.lost if _external(found, k)]
    if outside:
        rows.append(Row("Windows and doors in no outer wall", f"{len(outside)}", "MISSING", "They are said to be external, but lie on no edge of a heated storey", guid(outside)))  # fmt: skip
    if env.inner_leaf:
        rows.append(Row("Walls along the inside of outer walls", f"{len(env.inner_leaf)}", "MISSING", "Their layers are not added to the outer wall: the real U-value is better", guid(sorted(env.inner_leaf))))  # fmt: skip
    for name, area in env.roomless.items():
        rows.append(Row(f"{name}: a part without a room", f"{area:.0f} m²", "MISSING", "Taken for a balcony. If it is heated, draw a room there"))  # fmt: skip
    cold = [s.name for s in env.storeys if not s.heated and s.warm is not None and s.warm.area > 1]
    if cold:
        rows.append(Row("Storeys that are not heated", ", ".join(cold), note="AS_Areor.Uppvarmd on the storey says so"))
    return rows


def _external(found, key: str) -> bool:
    """Only those that say they are external are worth a line: inner doors lie in no outer wall either."""
    import ifcopenshell.util.element as ue

    if not key.startswith("0:"):
        return False
    element = tool.Ifc.get().by_guid(key[2:])
    return ue.get_pset(element, read.common_pset(element, read.kind_of(element)), "IsExternal") is True


def _write(out: work.Outcome, chosen, told, guesses: list[str]) -> None:
    """The answer on the building, and the U-values that were worked out on the types of the open file."""
    import ifcopenshell.util.element as ue

    file = tool.Ifc.get()
    s, limit = out.settings, lambda l: round(l.value, 2) if l else None
    values = {name: getattr(s, key) if isinstance(getattr(s, key), str) else round(getattr(s, key), 3) for key, name in STORED.items()}  # fmt: skip
    values |= {
        "NotChosen": ", ".join(STORED[k] for k in guesses) or None,
        "GeographicFactor": chosen.fgeo(s.place) if s.rules != "NONE" else None,
        "Atemp": round(out.env.floor, 1),
        "EnvelopeArea": round(out.losses.area, 1),
        "MeanUValue": round(out.mean_u, 3),
        "MeanUValueLimit": limit(out.mean_limit),
        "KnownShareOfEnvelope": round(out.known, 3),
        "EnergyNumber": None if out.energy is None else round(out.energy, 1),
        "EnergyNumberLimit": limit(out.energy_limit),
        "ElectricPower": None if out.power is None else round(out.power, 1),
        "ElectricPowerLimit": limit(out.power_limit),
        "WindowUValueAtMost": out.windows.highest if out.windows else None,
        "SunHeatAtMostWithShading": out.windows.coolest if out.windows else None,
        "CalculatedOn": datetime.date.today().isoformat(),
        "Assumptions": file.createIfcText("\n".join(told.rests_on)),
    }
    if (element := read.building()) is not None:
        _set_pset(file, element, read.PSET, values)
    done = set()
    for group in sorted(
        out.groups, key=lambda g: g.buried
    ):  # a type that also stands in the ground keeps its value in the open
        for key in group.keys:
            if not key.startswith("0:"):
                continue
            element = file.by_guid(key[2:])
            target = ue.get_type(element) or element
            if target.id() in done:
                continue
            done.add(target.id())
            known = group.source not in work.UNSURE
            _set_pset(file, target, read.PSET, {"UValue": round(group.u, 3) if known else None, "UValueSource": work.SOURCES[group.source]})  # fmt: skip
