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
"""The buttons of the fire check: work it out, and write the demands to the walls. What is worked out is kept in the IFC as AS_Fire."""

from __future__ import annotations

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.analysis import answer
from bonsai.bim.module.fire_check import arithmetic, check, compartments, fire_class, rules
from bonsai.bim.module.fire_check.read import Building, Source, rooms_only

PSET = "AS_Fire"
"""On rooms, walls, doors, windows: the result. On the building: the settings and the building class."""
SETTINGS = {
    "rules": "Rules",
    "use": "OccupancyClass",
    "house": "IsOneOrTwoFamilyHouse",
    "above": "StoreysAboveGroundTyped",
    "below": "StoreysBelowGroundTyped",
    "persons": "Persons",
    "sprinkler": "Sprinklers",
    "load": "FireLoad",
    "timber": "FrameBurns",
    "ground": "GroundIsLevelAndOpen",
    "rescue": "FireBrigadeHelpsThroughWindows",
    "stair": "StairwellType",
}
DEMAND = "RequiredFireClass"
ORDINARY = "Ordinary"
NO_SPRINKLERS = "NONE"
SPRINKLERS = (
    (NO_SPRINKLERS, "None", "No sprinklers"),
    (arithmetic.RESIDENTIAL, "Residential", "Residential sprinklers (boendesprinkler): longer ways out, but no lower fire classes. Choose this when the kind is not known"),
    (arithmetic.FULL, "Full", "Automatic water sprinklers in the whole building: also lower classes for walls, doors and structure where the rules allow it"),
)  # fmt: skip
CLASSES = "IFCWALL|IFCWALLSTANDARDCASE|IFCCURTAINWALL|IFCSPACE|IFCDOOR|IFCDOORSTANDARDCASE|IFCWINDOW|IFCWINDOWSTANDARDCASE|IFCSTAIR|IFCSTAIRFLIGHT|IFCGEOGRAPHICELEMENT"  # fmt: skip
STATE_WORDS = {"OK": "Holds", "CLOSE": "Close to the limit", "BAD": "Does not hold", "MISSING": "Not known", "FACT": ""}
WINDOW_WORDS = {"SELF": "Yes", "RESCUE": "With the help of the fire brigade", "": "No"}
MEASURE = "Perhaps: measure the clear opening"
ASK = "Perhaps: check the ground and the room"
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
    known = rules.every()
    if out.get("rules") not in known:  # another file, or another tool: begin again
        out.pop("rules", None)
        out.pop("use", None)
    chosen = rules.get(out.get("rules", rules.DEFAULT))
    if out.get("use") not in chosen.uses:
        out.pop("use", None)
    if "sprinkler" not in out and found.get("HasSprinklers"):  # as it was written before there were two kinds
        out["sprinkler"] = arithmetic.RESIDENTIAL
    if out.get("sprinkler", NO_SPRINKLERS) not in (k for k, *_x in SPRINKLERS):
        out.pop("sprinkler")
    if "load" in out and out["load"] not in (x.key for x in chosen.loads):
        out.pop("load")
    if "stair" in out and out["stair"] not in (s.key for s in chosen.stairwells):
        out["stair"] = ORDINARY
    return out


def guess_house() -> bool:
    """The first time in a project: does it look like a one- or two-family house? Reads the names of the rooms, also in links."""
    return compartments.looks_like_a_house(rooms_only(sources()[0]))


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
    """element id -> element, of everything that has AS_Fire in the file."""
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
    judged = result.kind is not None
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
                "FireCompartment": room.cell.name,
                "OccupancyClass": room.cell.use,
                "WayOut": round(float(found.way.total), 1) if known else None,
                "WayOutShared": round(float(found.way.shared), 1) if known else None,
                "Assessment": STATE_WORDS[found.state] or None,
                "Reason": found.fault or None,
            },
        )
    for room in result.building.rooms:
        if room not in result.rooms:
            put(room, {"FireCompartment": room.cell.name, "OccupancyClass": room.cell.use})
    for demand in (*result.walls, *result.doors, *result.floors):
        put(
            demand.item, {DEMAND: demand.text, "BoundaryBetween": demand.cells, "Assessment": STATE_WORDS[demand.state]}
        )
    for w in result.windows:
        word = WINDOW_WORDS[w.way] if w.sure or w.way != "SELF" else MEASURE if w.measure else ASK
        put(w.hole, {"SillAboveGround": round(float(w.above_ground), 2)} | ({"EscapeWindow": word} if judged else {}))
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
        values = {name: getattr(s, key) for key, name in SETTINGS.items() if key != "rules"}
        values["Rules"] = result.rules.key
        values["StairwellType"] = s.stair or ORDINARY
        values["Sprinklers"], values["HasSprinklers"] = s.sprinkler or NO_SPRINKLERS, None
        values["FireLoad"] = next((x.key for x in result.rules.loads if x.value == s.load), None)
        values["BuildingClass"] = result.br or None
        values["Assessment"] = STATE_WORDS[result.answer.state] or None
        if not result.building.rooms:  # nobody has seen yet whether it is a house: guess again when there are rooms
            values["IsOneOrTwoFamilyHouse"] = None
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
    if not found:
        return None
    said = found.get("Assessment")
    if element.is_a("IfcSpace"):
        way, words = found.get("WayOut"), {STATE_WORDS["BAD"]: ", too far", STATE_WORDS["CLOSE"]: ", close to the limit"}  # fmt: skip
        if way is None:
            return "No way out found" if said == STATE_WORDS["MISSING"] else found.get("FireCompartment")
        return f"{way:.0f} m to the way out{', but ' + found['Reason'] if found.get('Reason') else words.get(said, '')}"
    if element.is_a("IfcWindow") or element.is_a("IfcDoor") or element.is_a("IfcWall") or element.is_a("IfcSlab"):
        if found.get(DEMAND):
            return f"{found[DEMAND]} needed" + {STATE_WORDS["BAD"]: ", does not manage", STATE_WORDS["MISSING"]: ", class not known"}.get(said, "")  # fmt: skip
        words = {WINDOW_WORDS["SELF"]: "Escape window", WINDOW_WORDS[""]: "No escape window", WINDOW_WORDS["RESCUE"]: "Escape with the fire brigade", MEASURE: "Escape window? Measure", ASK: "Escape window? Check the ground and the room"}  # fmt: skip
        return words.get(found.get("EscapeWindow"))
    if element.is_a("IfcBuilding") and found.get("BuildingClass"):
        chosen = rules.get(found.get("Rules"))
        return f"{found['BuildingClass']}, {chosen.use_prefix}{found.get('OccupancyClass', '')}"
    return None


# --- buttons


_lists: dict[str, list] = {}  # Blender keeps no copy of what an items function returns


def _rule_items(self, context):
    _lists["rules"] = [(r.key, r.name, r.law or "Distances and compartments, but nothing is judged", i) for i, r in enumerate(rules.every().values())]  # fmt: skip
    return _lists["rules"]


def _use_items(self, context):
    key, chosen = f"uses {self.rules}", rules.get(self.rules)
    _lists[key] = [(k, f"{chosen.use_prefix}{k}  {u.name}" if chosen.use_prefix else u.name, u.about, i) for i, (k, u) in enumerate(chosen.uses.items())]  # fmt: skip
    return _lists[key]


def _stair_items(self, context):
    key, chosen = f"stairs {self.rules}", rules.get(self.rules)
    kinds = [(s.key, s.key, s.about, i + 1) for i, s in enumerate(reversed(chosen.stairwells))]
    _lists[key] = [(ORDINARY, "Ordinary", "Two ways out are needed", 0), *kinds]
    return _lists[key]


def _load_items(self, context):
    key, chosen = f"loads {self.rules}", rules.get(self.rules)
    _lists[key] = [(x.key, x.name, x.about, i) for i, x in enumerate(chosen.loads)] or [("LOW", "Ordinary", "", 0)]
    return _lists[key]


def _rules_changed(self, context):
    """What was chosen from the other rules' lists means nothing here."""
    self.use, self.stair, self.load = next(iter(rules.get(self.rules).uses)), ORDINARY, _load_items(self, context)[0][0]


def _counted_changed(self, context) -> None:
    if self.counted:
        self.above, self.below = 0, -1
    else:
        self.above, self.below = max(self.above, 1), max(self.below, 0)


class FireCheck(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_fire_check"
    bl_label = "Fire Check"
    bl_description = (
        "Hold the drawing against the simple fire rules: fire compartments, ways out, escape windows. "
        "A check, never an approval"
    )
    bl_options = {"REGISTER", "UNDO"}

    rules: bpy.props.EnumProperty(name="Rules", description="Which country's rules. Without rules: distances and compartments, but nothing is judged", items=_rule_items, update=_rules_changed)  # fmt: skip
    use: bpy.props.EnumProperty(
        name="Use", description="Occupancy class: how people use the building", items=_use_items
    )
    house: bpy.props.BoolProperty(name="One- or Two-Family House", description="Also a terraced house. Without it the dwellings are taken as flats", default=False)  # fmt: skip
    counted: bpy.props.BoolProperty(name="Count the Storeys in the Model", description="Untick it to type how many there are, when the model shows only a part of the building", default=True, update=_counted_changed, options={"SKIP_SAVE"})  # fmt: skip
    above: bpy.props.IntProperty(name="Storeys Above Ground", description="0: counted in the model", default=0, min=0, max=60)  # fmt: skip
    below: bpy.props.IntProperty(name="Storeys Below Ground", description="-1: counted in the model", default=-1, min=-1, max=10)  # fmt: skip
    persons: bpy.props.IntProperty(name="Persons", description="In the largest shop, office or hall. 0: not known", default=0, min=0, soft_max=2000)  # fmt: skip
    sprinkler: bpy.props.EnumProperty(name="Sprinklers", description="Which kind", items=SPRINKLERS, default=NO_SPRINKLERS)  # fmt: skip
    load: bpy.props.EnumProperty(name="Fire Load", description="How much there is to burn on each m² of floor", items=_load_items)  # fmt: skip
    timber: bpy.props.BoolProperty(name="Timber Frame", description="The load-bearing frame burns and nothing covers it. It counts in buildings over four storeys", default=False)  # fmt: skip
    ground: bpy.props.BoolProperty(name="Level, Open Ground All Round", description="The ground lies level with the entrance storey round the whole building, and one can walk from it to the street. Not needed where the terrain is modelled", default=False)  # fmt: skip
    rescue: bpy.props.BoolProperty(name="Fire Brigade Helps Through Windows", description="Tick this when the fire brigade has said that it can. For high buildings (Br1 in Sweden)", default=False)  # fmt: skip
    stair: bpy.props.EnumProperty(name="Stairwell", description="How well the stairwells are kept free from smoke", items=_stair_items)  # fmt: skip

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def invoke(self, context, event):
        found = stored(tool.Ifc.get())
        if "house" not in found:
            found["house"] = guess_house()
        for key, value in found.items():  # the rules first: the lists of the others follow them
            try:
                setattr(self, key, value)
            except TypeError:  # another tool has written something else there
                pass
        self.counted = self.above == 0 and self.below == -1
        return context.window_manager.invoke_props_dialog(self, width=420, title="Fire Check", confirm_text="Check")

    def draw(self, context):
        layout, home, chosen = self.layout, self._is_home(), rules.get(self.rules)
        layout.prop(self, "rules")
        layout.prop(self, "use")
        if home:
            layout.prop(self, "house")
        else:
            layout.prop(self, "persons")
        layout.prop(self, "counted")
        if not self.counted:
            row = layout.row(align=True)
            row.prop(self, "above")
            row.prop(self, "below")
        if not (self.house and home):
            if chosen.stairwells:
                layout.prop(self, "stair")
            if any(k.rescue for k in chosen.classes.values()):
                layout.prop(self, "rescue")
            if chosen.loads:
                layout.prop(self, "load")
            if chosen.n("timber_storeys"):
                layout.prop(self, "timber")
        layout.prop(self, "ground")
        layout.prop(self, "sprinkler")
        layout.label(text="A check of the drawing. A fire engineer decides.", icon="INFO")

    def _is_home(self) -> bool:
        return rules.get(self.rules).uses[self.use].home

    def _execute(self, context):
        global _result
        ifc_file = tool.Ifc.get()
        _commit_moved(ifc_file)
        house = self.house and self._is_home()
        load = next((x.value for x in rules.get(self.rules).loads if x.key == self.load), 800.0)
        chosen = check.Settings(
            use=self.use,
            house=house,
            above=self.above,
            below=self.below,
            persons=self.persons,
            sprinkler="" if self.sprinkler == NO_SPRINKLERS else self.sprinkler,
            load=load,
            timber=self.timber and not house,
            ground=self.ground,
            rescue=self.rescue,
            stair="" if self.stair == ORDINARY else self.stair,
        )
        found, faults = sources()
        _result = check.run(Building(found, rules.get(self.rules), chosen.use, chosen.house), chosen)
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
            if fire_class.manages(own.get("FireRating"), fire_class.parse_class(wanted)[1]):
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
