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
"""The button Daylight: works it out, writes it in the IFC and tells the tab Analysis."""

from __future__ import annotations

import os
from dataclasses import replace

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element as ue
import numpy as np

import bonsai.tool as tool
import bonsai.tool.spatial as spatial
from bonsai.bim.module.analysis import answer
from bonsai.bim.module.analysis.answer import Row
from bonsai.bim.module.analysis.report import WORDS
from bonsai.bim.module.apartment import core as apartments
from bonsai.bim.module.rooms import operator as rooms
from bonsai.bim.module.rooms import rooms_core as rc
from bonsai.bim.module.uppstallning import linked

from . import factor, glass, judge, model, rules

PSET = "AS_Daylight"  # on a room, and on a home. Percent, and square metres
SETTINGS = "AS_DaylightSettings"  # on the site
KEPT = {
    "rules": "Rules",
    "glass": "GlassTransmittance",
    "dirt": "MaintenanceFactor",
    "floor": "FloorReflectance",
    "walls": "WallReflectance",
    "ceiling": "CeilingReflectance",
    "facades": "FacadeReflectance",
}
BUILT = "IFCWALL|IFCWALLSTANDARDCASE|IFCSLAB|IFCROOF|IFCSPACE|IFCWINDOW|IFCCURTAINWALL|IFCPLATE|IFCCOLUMN|IFCBUILDINGELEMENTPROXY|IFCSITE"  # fmt: skip


def _site():
    file = tool.Ifc.get()
    return next(iter(file.by_type("IfcSite") or file.by_type("IfcBuilding") or file.by_type("IfcProject")), None)


def _write(file, element, name: str, values: dict) -> None:
    old = ue.get_pset(element, name, should_inherit=False)
    if old and all(old.get(k) == v for k, v in values.items()):
        return
    pset = ifcopenshell.api.pset.add_pset(file, product=element, name=name)
    ifcopenshell.api.pset.edit_pset(file, pset=pset, properties=values)


def _view() -> np.ndarray:
    """The open file's own coordinates (metres) -> the 3D view."""
    zero, *axes = (np.array(rooms.ifc_to_blender(*at)) for at in ((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)))
    out = np.eye(4)
    out[:3, :3] = np.stack([a - zero for a in axes], 1)
    out[:3, 3] = zero
    return out


def _put_down() -> None:
    """What was moved in the 3D view is written to the IFC first."""
    for obj in bpy.data.objects:
        element = tool.Ifc.get_entity(obj)
        if element is not None and element.is_a("IfcProduct") and tool.Ifc.is_moved(obj):
            tool.Geometry.commit_placement_if_moved(obj)


def sources() -> tuple[list[model.Source], list[Row]]:
    """(the files that count, those that could not be read)"""
    here = os.path.basename(tool.Ifc.get_path() or "") or "This file"
    found, faults = [model.Source(here, tool.Ifc.get(), _view(), moves=spatial._GEOM_CACHE_TOKEN)], []
    for place in linked.placements():
        try:
            file = linked.open_file(place.path, BUILT)
            stat = os.stat(place.path)
        except (OSError, RuntimeError) as error:
            faults.append(Row(place.name, "not read", "MISSING", f"The linked file could not be opened: {error}"))
            continue
        if file is not None:
            source = model.Source(place.path, file, linked.to_view(place, file), (stat.st_mtime_ns, stat.st_size))
            source.shown = place.name
            found.append(source)
    return found, faults


def _found(space: model.Space, around, setup, reading, home, by_point: bool) -> judge.Found:
    room, element = space.room, space.element
    deep = factor.deep_points(room, setup.height) if by_point else np.zeros((0, 3))
    result = factor.work_out(room, around, also=deep)
    point = float(result.also[:, 0, 0].min()) if len(deep) else None
    guessed = {e.GlobalId for e in reading.guessed}
    types, lets = {}, {}
    for window in space.glazed:
        of = ue.get_type(window) or window
        types[of.GlobalId] = of.Name or "without a name"
        let = model.light_through(window) or setup.glass
        lets[of.GlobalId] = min(let, lets.get(of.GlobalId, 1.0))
    found = judge.Found(
        element.GlobalId,
        model.name_of(element) or "Room without a number",
        _function(element),
        space.area,
        sum(g.area for g in room.glass),
        result.total,
        result.measured,
        point,
        *_home(space),
        "" if space.source is home else space.source.shown,
        bool(room.beside),
        bool(space.windows & guessed),
        windows=[w.GlobalId for w in space.glazed],
        types=types,
        lets=lets,
        dark="" if room.glass or space.borrowed > 0.05 else "OPENING" if room.beside else "NONE",
        furnished=space.furnished,
        rebuilt=space.rebuilt,
    )
    if setup.lighter:
        found.lighter = result.every[:, 0, 1]
        found.point_lighter = float(result.also[:, 0, 1].min()) if len(deep) else None
    if setup.levels and (room.glass or room.beside):
        found.by_glass = result.every[:, 1:]
        found.point_by_glass = result.also[:, 1:] if len(deep) else None
    return found


def _function(element) -> str:
    return str(ue.get_pset(element, rc.PSET_ROOM, "Rumsfunktion") or "")


def _home(space: model.Space) -> tuple[str, str]:
    """(key, name) of the home a room is in: its apartment. In a file without apartments the whole building is one."""
    zone, where = apartments.apartment_of(space.element), id(space.source)
    if zone is not None:
        return f"{where} {zone.id()}", f"Apartment {zone.Name or ''}".strip()
    if apartments.apartments(space.source.file):
        return "", ""
    building = rc.get_storey(space.element)
    while building is not None and not building.is_a("IfcBuilding"):
        building = ue.get_aggregate(building)
    name = f"The house in {space.source.shown}" if space.source.shown else "The house"
    return f"{where} {building.id() if building else 0}", name


def _not_counted(reading: model.Reading, faults: list[Row]) -> list[Row]:
    def row(name: str, elements: list, note: str, state: str = "MISSING") -> list[Row]:
        return [Row(name, str(len(elements)), state, note, [e.GlobalId for e in elements])] if elements else []

    out = list(faults)
    out += row("Windows without glass", reading.guessed, f"No part of them is of glass, so a frame of {model.FRAME * 1000:.0f} mm all round is taken off (a guess). Give the window type a glass material")  # fmt: skip
    out += row("Windows without a shape", reading.no_shape, "They let no light in here")
    out += row("Windows with no room behind", reading.no_room, "Place a room there, if there is one", "FACT")
    out += row("Doors that may have glass", reading.no_glass_doors, "The name says glass, but no part is of glass. They are counted as closed")  # fmt: skip
    out += row("Rooms without a shape", reading.roomless, "Place them again under Spaces")
    out += row("Parts whose shape could not be read", reading.broken, "They shade nothing here")
    if reading.spaces and not reading.neighbours:
        out.append(Row("Neighbouring buildings", "none found", "MISSING", f"There are none within {model.NEIGHBOUR:.0f} m in this file or the linked ones. If there are any, the rooms get less light than this says: link them"))  # fmt: skip
    if reading.spaces:
        out.append(Row("Buildings that are planned", "", "FACT", "Is anything allowed to be built next to it that does not stand there yet (detaljplan)? It takes light too: draw it as a plain volume"))  # fmt: skip
    if reading.demolished:
        out.append(Row("Demolished parts", str(reading.demolished), "FACT", "They shade nothing, and their windows give no light"))  # fmt: skip
    if reading.skipped:
        out.append(Row("Plants and small unnamed objects", str(reading.skipped), "FACT", "They shade nothing here"))
    out.append(Row("Direct sunlight and the view out", "", "FACT", "Not worked out. Look at them on the plan"))
    return out


RULE_ITEMS = [(r.key, r.name, r.about) for r in rules.every()]
USUAL = {name: getattr(factor.Setup, name) for name in ("floor", "walls", "ceiling")}
"""While these are untouched nobody has chosen any colours, and the rules' lighter set is tried as well."""


class Daylight(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_daylight"
    bl_label = "Daylight"
    bl_description = "Work out how much daylight every room gets, and whether it is enough"
    bl_options = {"REGISTER", "UNDO"}

    rules: bpy.props.EnumProperty(name="Rules", items=RULE_ITEMS)
    scope: bpy.props.EnumProperty(
        name="Rooms",
        items=(("ALL", "Whole Building", "Every room, also in linked files"), ("STOREY", "This Storey", "Only the rooms of the storey that is worked on: quicker in a big project")),
        options={"SKIP_SAVE"},
    )  # fmt: skip
    glass: bpy.props.FloatProperty(name="Light through the Glass", description="Of the light straight on, where the window type does not say it (LT value). The supplier's data sheet has it", default=0.70, min=0.05, max=1.0, precision=2)  # fmt: skip
    dirt: bpy.props.FloatProperty(name="Clean Glass", description="1.00 is clean, 0.90 is dirt that takes a tenth", default=1.0, min=0.3, max=1.0, precision=2)  # fmt: skip
    floor: bpy.props.FloatProperty(name="Floor", description="Light that the floor throws back. Oak 0.3, dark carpet 0.1", default=0.30, min=0.0, max=0.95, precision=2)  # fmt: skip
    walls: bpy.props.FloatProperty(name="Walls", description="Light that the walls throw back. White paint 0.8, with doors and pictures 0.7", default=0.70, min=0.0, max=0.95, precision=2)  # fmt: skip
    ceiling: bpy.props.FloatProperty(name="Ceiling", description="Light that the ceiling throws back", default=0.80, min=0.0, max=0.95, precision=2)  # fmt: skip
    facades: bpy.props.FloatProperty(name="Outside", description="Light that neighbours and balconies throw back. 0.3 to 0.5 is usual", default=0.30, min=0.0, max=0.95, precision=2)  # fmt: skip

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def invoke(self, context, event):
        element = _site()
        kept = (ue.get_pset(element, SETTINGS, should_inherit=False) or {}) if element else {}
        for key, name in KEPT.items():
            if name in kept:
                try:
                    setattr(self, key, kept[name])
                except TypeError:  # rules that are no longer there
                    pass
        return context.window_manager.invoke_props_dialog(self, width=420, title="Daylight", confirm_text="Work Out")

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, "rules")
        layout.row().prop(self, "scope", expand=True)
        layout.prop(self, "glass")
        layout.prop(self, "dirt")
        column = layout.column(align=True, heading="Light Thrown Back")
        for name in ("floor", "walls", "ceiling", "facades"):
            column.prop(self, name)
        if all(abs(getattr(self, k) - v) < 1e-4 for k, v in USUAL.items()):
            layout.label(text="With floor, walls and ceiling untouched, lighter ones are tried as well", icon="INFO")
        layout.label(text="An early estimate. It takes about half a second for each room.", icon="INFO")

    def _execute(self, context):
        file, chosen = tool.Ifc.get(), rules.by_key(self.rules)
        _put_down()
        given = {k: round(getattr(self, k), 3) for k in KEPT if k != "rules"}
        setup = factor.Setup(**{**given, **chosen.setup})
        if all(abs(given[k] - v) < 1e-4 for k, v in USUAL.items()):
            setup.lighter = chosen.lighter
        if chosen.limits:
            setup.levels = glass.LEVELS
        if (element := _site()) is not None:
            _write(file, element, SETTINGS, {KEPT["rules"]: chosen.key, **{KEPT[k]: v for k, v in given.items()}})
        files, faults = sources()
        reading = model.read(files, margin=setup.margin)
        around = model.surroundings(reading, setup)
        spaces, note = reading.spaces, []
        if self.scope == "STOREY" and (storey := rooms.current_storey(context)) is not None:
            spaces = [s for s in spaces if s.source is files[0] and rc.get_storey(s.element) == storey]
            if chosen.by_home:  # a home is judged as a whole, also when it has two storeys
                here = {_home(s)[0] for s in spaces if _function(s.element) in ("", *chosen.rooms)} - {""}
                spaces += [s for s in reading.spaces if s not in spaces and _home(s)[0] in here]
            if others := len(reading.spaces) - len(spaces):
                name = f"Rooms that are not on {storey.Name or 'this storey'}"
                note = [Row(name, str(others), "FACT", "Settings, Whole Building counts them too")]
        found, own, window = [], {}, context.window_manager
        by_point = any(limit.measure == "POINT" for limit in chosen.limits) or not chosen.limits
        old = _before(files, reading, setup) if chosen.no_worse else None
        window.progress_begin(0, max(len(spaces), 1))
        try:
            for i, space in enumerate(spaces):
                window.progress_update(i)
                room = judge.Found(
                    space.element.GlobalId, model.name_of(space.element), _function(space.element), space.area
                )
                if judge.needs(room, chosen):  # quickly past bathrooms and halls
                    room = _found(space, around, setup, reading, files[0], by_point)
                    if old:
                        room.before = old(space)
                    if space.source is files[0]:
                        own[id(room)] = space.element
                elif space.source is files[0]:
                    _forget(file, space.element)
                found.append(room)
        finally:
            window.progress_end()
        done, homes = judge.judge_all(found, chosen)
        for room, verdict in done:
            if id(room) in own:
                _write(file, own[id(room)], PSET, _values(room, verdict, chosen))
        _write_homes(file, homes, own, chosen, whole=self.scope == "ALL")
        if self.scope == "ALL":
            needs = [h.need for h in homes if h.need] if chosen.by_home else judge.needs_of_rooms(done, chosen)
            _write_types(file, needs, chosen)
        names = [files[0].name, *dict.fromkeys(s.shown for s in files[1:])]
        now = judge.answer(found, chosen, setup, names, [*note, *_not_counted(reading, faults)])
        answer.keep(now)
        self.report({"INFO"}, now.headline)


def _forget(file, element) -> None:
    """A number from before, on what is not worked out now."""
    if old := ue.get_pset(element, PSET, should_inherit=False):
        ifcopenshell.api.pset.remove_pset(file, product=element, pset=file.by_id(old["id"]))


def _values(room: judge.Found, verdict: judge.Verdict, chosen: rules.Rules) -> dict:
    return {
        "DaylightFactorMedian": round(room.median * 100, 4),
        "DaylightFactorPoint": None if room.point is None else round(room.point * 100, 4),
        "DaylightFactorMedianLight": None if room.lighter is None else round(float(np.median(room.lighter)) * 100, 4),
        "AssessedArea": round(room.measured, 2),
        "FixedFurnishingArea": round(room.furnished, 2),
        "GlassArea": round(room.glass, 2),
        "GlassToFloor": round(room.glass / room.floor * 100, 1),
        "DecidedBy": verdict.measure.capitalize(),
        "Verdict": WORDS[verdict.state] or "Not judged by itself",
        "Rules": chosen.name,
    }


def _write_homes(file, homes: list[judge.Home], own: dict, chosen: rules.Rules, whole: bool) -> None:
    """On the apartment, or on the building when it is one home."""
    written = set()
    for home in homes:
        element = next((own[id(r)] for r in home.rooms if id(r) in own), None)
        if element is None:  # in a linked file
            continue
        target = apartments.apartment_of(element) or next(iter(file.by_type("IfcBuilding")), None)
        if target is None:
            continue
        written.add(target)
        _write(file, target, PSET, {
            "ShareOfFloor": round(home.verdict.value * 100, 1),
            "AtDaylightFactor": round(chosen.deciding.least * 100, 2),
            "Verdict": WORDS[home.verdict.state],
            "RequiredLightTransmittance": home.need.lt if home.need else None,
            "Rules": chosen.name,
        })  # fmt: skip
    if whole:
        for element in (*file.by_type("IfcZone"), *file.by_type("IfcBuilding")):
            if element not in written:
                _forget(file, element)


def _write_types(file, needs: list[glass.Need], chosen: rules.Rules) -> None:
    """What each window type needs, beside its own value, which is never touched."""
    needed = glass.by_type(needs)
    for of in (e for name in ("IfcTypeProduct", "IfcWindow", "IfcDoor") for e in file.by_type(name)):
        lt = needed.get(of.GlobalId, ("", None))[1]
        if lt is not None:
            _write(file, of, PSET, {"RequiredLightTransmittance": lt, "Rules": chosen.name})
        else:
            _forget(file, of)


def _before(files, reading, setup):
    """What gives a room's points as they were before the alteration; None when nothing is marked."""
    if not reading.changed:
        return None
    was = model.read(files, before=True, margin=setup.margin)
    around = model.surroundings(was, replace(setup, lighter=None, levels=()))
    places = {(id(s.source), s.element.id()): s for s in was.spaces}

    def points(space):
        same = places.get((id(space.source), space.element.id()))
        return None if same is None or space.rebuilt else factor.work_out(same.room, around).total

    return points


def card(element) -> str | None:
    """What the card of a room says: "DF 1.3 %"."""
    if not element.is_a("IfcSpace"):
        return None
    kept = ue.get_pset(element, PSET, should_inherit=False)
    if not kept or "DaylightFactorMedian" not in kept:
        return None
    value = kept.get("DaylightFactorPoint") if kept.get("DecidedBy") == "Point" else None
    return f"DF {kept['DaylightFactorMedian'] if value is None else value:.1f} %"


classes = (Daylight,)
