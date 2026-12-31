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
"""The buttons of the fire check: work it out, and write the demands to the walls. What is worked out is kept in the IFC as AS_Brand."""

from __future__ import annotations

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.analysis import answer
from bonsai.bim.module.fire_check import check, rules
from bonsai.bim.module.fire_check.read import Building, Source

PSET = "AS_Brand"
"""On rooms, walls, doors, windows: the result. On the building: the settings and the building class."""
SETTINGS = {
    "use": "Verksamhetsklass",
    "house": "En- eller tvåbostadshus",
    "above": "Plan ovan mark, angivet",
    "below": "Plan under mark, angivet",
    "persons": "Personantal",
    "sprinkler": "Sprinkler för personskydd",
    "rescue": "Räddningstjänstassisterad utrymning",
    "stair": "Trapphustyp",
}
DEMAND = "Föreslaget brandkrav"
CLASSES = "IFCWALL|IFCWALLSTANDARDCASE|IFCCURTAINWALL|IFCSPACE|IFCDOOR|IFCDOORSTANDARDCASE|IFCWINDOW|IFCWINDOWSTANDARDCASE|IFCSTAIR|IFCSTAIRFLIGHT|IFCGEOGRAPHICELEMENT"  # fmt: skip
STATE_WORDS = {"OK": "Klarar", "CLOSE": "Nära gränsen", "BAD": "Klarar inte", "MISSING": "Uppgift saknas", "FACT": ""}
MOVED = ("IfcWall", "IfcSpace", "IfcDoor", "IfcWindow", "IfcOpeningElement", "IfcStair", "IfcStairFlight", "IfcSlab")

_result: check.Result | None = None


# --- the model


def _open_matrix(ifc_file) -> np.ndarray:
    """The open file's own coordinates (metres) -> Blender's, with the false origin."""
    from bonsai.bim.module.rooms.operator import ifc_to_blender

    zero = np.array(ifc_to_blender(0.0, 0.0, 0.0))
    m = np.eye(4)
    for i, axis in enumerate(np.eye(3)):
        m[:3, i] = np.array(ifc_to_blender(*axis)) - zero
    m[:3, 3] = zero
    return m


def sources() -> tuple[list[Source], list[str]]:
    """(the open file and the linked ones, what could not be read)"""
    from bonsai.bim.module.uppstallning import linked

    ifc_file, faults = tool.Ifc.get(), []
    name = tool.Ifc.get_path().replace("\\", "/").rsplit("/", 1)[-1] or "This file"
    found = [Source(name, ifc_file, _open_matrix(ifc_file), True)]
    for place in linked.placements():
        try:
            file = linked.open_file(place.path, CLASSES)
            if file is not None:
                found.append(Source(place.name, file, linked.to_view(place, file)))
        except (OSError, RuntimeError, ValueError) as error:
            faults.append(f"{place.name}: {error}")
    return found, faults


def _commit_moved(ifc_file) -> None:
    """What has been moved with G is in the IFC first after this, as Rooms does it."""
    for c in MOVED:
        for element in ifc_file.by_type(c):
            obj = tool.Ifc.get_object(element)
            if obj is not None and tool.Ifc.is_moved(obj):
                tool.Geometry.commit_placement_if_moved(obj)


def stamp() -> int:
    import bonsai.tool.spatial as spatial_tool

    return spatial_tool._GEOM_CACHE_TOKEN


def _settings_element(ifc_file):
    return next(iter(ifc_file.by_type("IfcBuilding") or ifc_file.by_type("IfcProject")), None)


def stored(ifc_file) -> dict:
    """The settings of this project, as they were last time."""
    element = _settings_element(ifc_file)
    found = (ifcopenshell.util.element.get_pset(element, PSET, should_inherit=False) or {}) if element else {}
    out = {key: found[name] for key, name in SETTINGS.items() if found.get(name) is not None}
    if out.get("use") not in rules.USES:
        out.pop("use", None)
    out["stair"] = {"Tr1": "Tr1", "Tr2": "Tr2"}.get(out.get("stair"), "NONE")
    return out


# --- writing


def _write(ifc_file, element, properties: dict) -> None:
    """Only what is different is written, so that pressing again changes nothing."""
    found = ifcopenshell.util.element.get_pset(element, PSET, should_inherit=False) or {}
    different = {k: v for k, v in properties.items() if found.get(k) != v}
    if not different:
        return
    pset = ifc_file.by_id(found["id"]) if found else ifcopenshell.api.pset.add_pset(ifc_file, product=element, name=PSET)  # fmt: skip
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=different, should_purge=True)


def _own_psets(ifc_file) -> dict:
    """element id -> element, of everything that has AS_Brand in the file."""
    out = {}
    for pset in ifc_file.by_type("IfcPropertySet"):
        if pset.Name == PSET:
            for element in ifcopenshell.util.element.get_elements_by_pset(pset):
                if not element.is_a("IfcBuilding") and not element.is_a("IfcProject"):
                    out[element.id()] = element
    return out


def write_result(result: check.Result) -> int:
    """Writes to the open file; linked files are not ours to write in. Returns how many results lie in linked files."""
    ifc_file, elsewhere = tool.Ifc.get(), 0
    before = _own_psets(ifc_file)
    wanted: dict[int, tuple] = {}

    def put(item, properties):
        nonlocal elsewhere
        if not item.source.open:
            elsewhere += 1
            return
        wanted.setdefault(item.element.id(), (item.element, {}))[1].update(properties)

    for room, found in result.rooms.items():
        known = found.way.found
        put(
            room,
            {
                "Brandcell": room.cell.name,
                "Verksamhetsklass": room.cell.use,
                "Avstånd för utrymning (m)": round(float(found.way.total), 1) if known else None,
                "Sammanfallande väg (m)": round(float(found.way.shared), 1) if known else None,
                "Bedömning": STATE_WORDS[found.state] or None,
            },
        )
    for room in result.building.rooms:
        if room not in result.rooms:
            put(room, {"Brandcell": room.cell.name, "Verksamhetsklass": room.cell.use})
    for demand in (*result.walls, *result.doors, *result.floors):
        put(demand.item, {DEMAND: demand.text, "Brandcellsgräns": demand.cells, "Bedömning": STATE_WORDS[demand.state]})
    for w in result.windows:
        word = {"SELF": "Ja" if w.sure else "Kanske, mät fri öppning", "RESCUE": "Med räddningstjänstens hjälp"}.get(w.way, "Nej")  # fmt: skip
        put(w.hole, {"Utrymningsfönster": word, "Underkant över mark (m)": round(float(w.above_ground), 2)})
    for key, element in before.items():
        if key not in wanted:  # no longer a part of any boundary
            pset = ifcopenshell.util.element.get_pset(element, PSET, should_inherit=False)
            if pset:
                ifcopenshell.api.pset.remove_pset(ifc_file, product=element, pset=ifc_file.by_id(pset["id"]))
    for element, properties in wanted.values():
        old = ifcopenshell.util.element.get_pset(element, PSET, should_inherit=False) or {}
        gone = {k: None for k in old if k != "id" and k not in properties}
        _write(ifc_file, element, {**gone, **{k: v for k, v in properties.items() if v is not None or k in old}})
    element = _settings_element(ifc_file)
    if element is not None:
        s = result.settings
        values = {name: getattr(s, key) for key, name in SETTINGS.items()}
        values["Trapphustyp"] = s.stair or "Vanligt"
        values |= {"Byggnadsklass": f"Br{result.br}", "Regler": "BFS 2024:7 med ändringar till och med BFS 2025:10"}
        values["Bedömning"] = STATE_WORDS[result.answer.state] or "Klarar"
        _write(ifc_file, element, values)
    return elsewhere


# --- what others ask for


def result() -> check.Result | None:
    """The last one worked out, for whoever draws the ways."""
    return _result


def way_of(guid: str) -> list:
    """The longest way from this room: [(storey or None, [(x, y, z), ...])], from the room towards the exit, in Blender's coordinates."""
    if _result is None:
        return []
    return next((found.line for room, found in _result.rooms.items() if room.guid == guid), [])


@bpy.app.handlers.persistent
def forget(*_args) -> None:
    global _result
    _result = None


def card(element) -> str | None:
    """What the card of one object says. Read from the IFC, quick."""
    found = ifcopenshell.util.element.get_pset(element, PSET, should_inherit=False)
    if element.is_a("IfcSpace"):
        if not found:
            return None
        way, words = found.get("Avstånd för utrymning (m)"), {"Klarar inte": ", too far", "Nära gränsen": ", close to the limit"}  # fmt: skip
        if way is None:
            return "No way out found" if found.get("Bedömning") == "Uppgift saknas" else found.get("Brandcell")
        return f"{way:.0f} m to the way out{words.get(found.get('Bedömning'), '')}"
    if element.is_a("IfcWindow") or element.is_a("IfcDoor") or element.is_a("IfcWall") or element.is_a("IfcSlab"):
        if not found:
            return None
        if found.get(DEMAND):
            return f"{found[DEMAND]} needed{ {'Klarar inte': ', does not manage', 'Uppgift saknas': ', class not known'}.get(found.get('Bedömning'), '') }"  # fmt: skip
        return {"Ja": "Escape window", "Nej": "No escape window", "Med räddningstjänstens hjälp": "Escape with the fire brigade"}.get(found.get("Utrymningsfönster"), "Escape window? Measure")  # fmt: skip
    if element.is_a("IfcBuilding") and found and found.get("Byggnadsklass"):
        return f"{found['Byggnadsklass']}, Vk {found.get('Verksamhetsklass', '')}"
    return None


# --- buttons


class FireCheck(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_fire_check"
    bl_label = "Fire Check"
    bl_description = (
        "Hold the drawing against the simple fire rules (BFS 2024:7): fire compartments, ways out, escape windows. "
        "A check, never an approval"
    )
    bl_options = {"REGISTER", "UNDO"}

    use: bpy.props.EnumProperty(name="Use", description="Verksamhetsklass", items=[(k, f"{k}  {name}", about) for k, (name, about) in rules.USES.items()], default="3A")  # fmt: skip
    house: bpy.props.BoolProperty(name="One- or Two-Family House", description="Also a terraced house. Without it the dwellings are taken as flats", default=False)  # fmt: skip
    above: bpy.props.IntProperty(name="Storeys Above Ground", description="0: counted in the model", default=0, min=0, max=60)  # fmt: skip
    below: bpy.props.IntProperty(name="Storeys Below Ground", description="-1: counted in the model", default=-1, min=-1, max=10)  # fmt: skip
    persons: bpy.props.IntProperty(name="Persons", description="In the largest shop, office or hall. 0: not known", default=0, min=0, soft_max=2000)  # fmt: skip
    sprinkler: bpy.props.BoolProperty(name="Sprinklers", description="Sprinklers for people's safety: longer ways are allowed", default=False)  # fmt: skip
    rescue: bpy.props.BoolProperty(name="Fire Brigade Helps Through Windows", description="Tick this when the fire brigade has said that it can. For buildings in Br 1", default=False)  # fmt: skip
    stair: bpy.props.EnumProperty(name="Stairwell", items=(("NONE", "Ordinary", "Two ways out are needed"), ("Tr2", "Tr2", "May be the only way out from flats in up to 16 storeys"), ("Tr1", "Tr1", "Safer still, with overpressure")), default="NONE")  # fmt: skip

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def invoke(self, context, event):
        for key, value in stored(tool.Ifc.get()).items():
            try:
                setattr(self, key, value)
            except TypeError:  # another tool has written something else there
                pass
        return context.window_manager.invoke_props_dialog(self, width=420, title="Fire Check", confirm_text="Check")

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "use")
        if self.use[0] == "3":
            layout.prop(self, "house")
        else:
            layout.prop(self, "persons")
        row = layout.row(align=True)
        row.prop(self, "above")
        row.prop(self, "below")
        if not (self.house and self.use[0] == "3"):
            layout.prop(self, "stair")
            layout.prop(self, "rescue")
        layout.prop(self, "sprinkler")
        layout.label(text="A check of the drawing. A fire engineer decides.", icon="INFO")

    def _execute(self, context):
        global _result
        ifc_file = tool.Ifc.get()
        _commit_moved(ifc_file)
        chosen = check.Settings(self.use, self.house and self.use[0] == "3", self.above, self.below, self.persons, self.sprinkler, self.rescue, "" if self.stair == "NONE" else self.stair)  # fmt: skip
        found, faults = sources()
        _result = check.run(Building(found, chosen.use, chosen.house), chosen)
        elsewhere = write_result(_result)
        kept = _result.answer
        if elsewhere:
            kept.rests_on.append(f"{elsewhere} rooms, walls, doors and windows lie in linked files: their results are shown here but not written there")  # fmt: skip
        kept.left_out[:0] = [answer.Row("A linked file could not be read", "", "MISSING", text) for text in faults]
        kept.stamp = stamp()
        answer.keep(kept)
        self.report({"INFO"}, kept.headline)
        return {"FINISHED"}


class WriteFireDemands(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_fire_walls"
    bl_label = "Write Fire Demands to Walls"
    bl_description = (
        "Write the fire class each wall needs (from the last Fire Check) to the walls between compartments. Plan drawings "
        "then show the compartment lines. A wall that already asks for more keeps it"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def _execute(self, context):
        ifc_file, written, kept = tool.Ifc.get(), 0, 0
        for wall in ifc_file.by_type("IfcWall"):
            wanted = ifcopenshell.util.element.get_pset(wall, PSET, DEMAND, should_inherit=False)
            if not wanted:
                continue
            own = ifcopenshell.util.element.get_pset(wall, "Pset_WallCommon", should_inherit=False) or {}
            if rules.manages(own.get("FireRating"), rules.parse_class(wanted)[1]):
                kept += 1
                continue
            pset = ifc_file.by_id(own["id"]) if own else ifcopenshell.api.pset.add_pset(ifc_file, product=wall, name="Pset_WallCommon")  # fmt: skip
            ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={"FireRating": wanted})
            written += 1
        if not written and not kept:
            self.report({"WARNING"}, "No wall has a demand yet: run Fire Check first")
            return {"FINISHED"}
        self.report({"INFO"}, f"Written on {written} walls" + (f", {kept} had it already" if kept else "") + ". Run Fire Check again to see what is left")  # fmt: skip
        return {"FINISHED"}


classes = (FireCheck, WriteFireDemands)
