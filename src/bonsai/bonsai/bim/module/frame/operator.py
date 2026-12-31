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
"""Asking for a frame, looking at it, and what it costs (fork, 2026-12-31)."""

from __future__ import annotations

import shutil
import textwrap
from pathlib import Path

import bpy
import ifcopenshell.util.element

import bonsai.tool as tool
from bonsai.bim.module.curtain_wall.builder import _set_pset
from bonsai.bim.module.frame import builder, read, stability
from bonsai.bim.module.frame.prices import SHIPPED, BadPrices, Prices
from bonsai.bim.module.frame.wall import CannotStand, Site

SITE_PSET = "AS_Laster"
SITE_NAMES = {"safety": "Säkerhetsklass", "snow_zone": "Snözon kN/m²", "vb": "Vind m/s", "terrain": "Terrängtyp"}
WORDS = {"TIMBER": "Timber", "CONCRETE": "Concrete"}
TERRAINS = (
    ("0", "0  Sea", "Open sea or a coast exposed to it"),
    ("I", "I  Lake or flat land", "Lake or flat land without obstacles"),
    ("II", "II  Open land", "Low vegetation and single trees or houses"),
    ("III", "III  Suburb, village, forest", "Covered with trees or houses close to each other"),
    ("IV", "IV  Town", "At least 15 % of the land is covered with houses higher than 15 m"),
)


ENGLISH = {
    "nedböjning slutlig": "sag in the long run",
    "nedböjning direkt": "sag",
    "knäckning + böjning": "buckling and bending",
    "tryck och knäckning": "pressure and buckling",
    "knäckning veka": "buckling the thin way",
    "tryck i betongen": "pressure in the concrete",
    "balk över öppning": "beam over the opening",
    "Karmregel under öppning": "Rail under the opening",
    "tryck mot syll": "pressure on the sill",
    "utböjning vind": "bending out by wind",
    "upplagstryck": "pressure at its support",
    "egenfrekvens": "vibration",
    "impuls": "vibration when stepped on",
    "svikt 1 kN": "springiness",
    "nedböjning": "sag",
    "knäckning": "buckling",
    "tvärkraft": "shear",
    "armering": "reinforcement",
    "böjning": "bending",
    "Betongbjälklag": "Concrete slab",
    "Betongtak": "Concrete roof",
    "Betongvägg": "Concrete wall",
    "Golvbjälke": "Joist",
    "Takbjälke": "Roof joist",
    "Huvudbalk": "Main beam",
    "Överliggare": "Lintel",
    "Stolpe i vägg": "Post in the wall",
    "Väggregel": "Stud",
    "Stolpe": "Post",
    "Balk": "Beam",
}


def english(text: str) -> str:
    """The file says it in Swedish, the window in English."""
    for swedish, word in ENGLISH.items():
        text = text.replace(swedish, word)
    return text


def kronor(value: float) -> str:
    return f"{round(value, -1):,.0f} kr".replace(",", " ")


# ---------------------------------------------------------------- prices and loads


def price_path() -> Path:
    return Path(bpy.utils.user_resource("CONFIG", path="bonsai", create=True)) / "Prislista stomme.csv"


def prices() -> Prices:
    own = price_path()
    return Prices(own if own.exists() else SHIPPED)


def _site_element():
    ifc_file = tool.Ifc.get()
    return next(iter(ifc_file.by_type("IfcSite") or ifc_file.by_type("IfcBuilding")), None)


def site(height: float = 6.0) -> tuple[Site, bool]:
    """(the loads of this project, have they been chosen)"""
    element = _site_element()
    found = ifcopenshell.util.element.get_pset(element, SITE_PSET) if element else None
    values = {k: found[n] for k, n in SITE_NAMES.items() if n in found} if found else {}
    return Site(**{**{k: v for k, v in values.items()}, "height": height}), bool(found)


def open_house(chosen: Site | None = None) -> read.House:
    house = read.House(chosen or site()[0])
    top = max([d.high for d in house.decks] + [w.high for w in house.walls], default=6.0)
    ground = min([d.high for d in house.grounds] + [w.foot for w in house.walls], default=0.0)
    from dataclasses import replace

    house.site = replace(house.site, height=max(round(top - ground, 1), 3.0))
    house.prices = prices()
    house.chosen, house.walls_chosen = {}, {}
    for assembly in builder.all_frames():
        data, host = builder.data_of(assembly), builder.host_of(assembly)
        if host is not None:
            (house.walls_chosen if host.is_a("IfcWall") else house.chosen)[host.id()] = data["made"] if host.is_a("IfcWall") else (data["material"], data["posts"])  # fmt: skip
    return house


def hosts(context) -> list:
    """The selected walls, floors and roofs; also when their frame is selected."""
    out = []
    for obj in {*context.selected_objects, *([context.active_object] if context.active_object else [])}:
        element = tool.Ifc.get_entity(obj)
        if element is None or not obj.select_get():
            continue
        if (assembly := builder.frame_of(element)) is not None:
            element = builder.host_of(assembly)
        if element is not None and read.is_host(element) and element not in out:
            out.append(element)
    return out


# ---------------------------------------------------------------- the window


_house: read.House | None = None
_choices: list = [("-1", "The cheapest", "")]
_told: list = []  # [(icon, text)]
_working = False
_ids: list[int] = []  # what was selected when the window opened. Blender calls _work_out with its fields only,
_known = False  # so all else about the window is kept here


def _list_choices(self, context):
    return _choices


def _elements(whole: bool) -> list:
    if whole:
        return [h.element for h in (*sorted(_house.decks, key=lambda d: -d.high), *sorted(_house.walls, key=lambda w: -w.high))]  # fmt: skip
    return [tool.Ifc.get().by_id(i) for i in _ids]


def _sum(self, elements) -> None:
    """What many cost together, in each material. The faults of the one that will be built are told one by one."""
    sums = []
    for material in ("TIMBER", "CONCRETE"):
        total, faults = 0.0, []
        before, _house.chosen = _house.chosen, {d.element.id(): (material, None) for d in _house.decks}
        for element in elements:
            try:
                _what, frames = builder.work_out(_house, element, material)
                total += sum(f.price for f, _p in frames)
            except CannotStand as error:
                faults.append((element, str(error)))
        _house.chosen = before
        sums.append((total + 1e6 * len(faults), material, total, faults))
    cheapest = min(sums, key=lambda s: s[0])[1]
    for _order, material, total, faults in sums:
        _told.append(("INFO", f"{WORDS[material]}: {kronor(total)}" + (f", but {len(faults)} of {len(elements)} cannot be built so" if faults else "")))  # fmt: skip
        if material == (self.material if self.material in WORDS else cheapest):
            _told.extend(("ERROR", f"{builder.label(e)}: {why}") for e, why in faults[:3])
    if self.whole and self.material != "CONCRETE":
        before = _house.chosen, _house.walls_chosen
        _house.chosen, _house.walls_chosen = {d.element.id(): ("TIMBER", None) for d in _house.decks}, {}
        try:
            _told.extend(("CHECKMARK" if v.nails else "ERROR", f"Wind on {v.text}") for v in stability.check(_house))
        except CannotStand:
            pass
        _house.chosen, _house.walls_chosen = before


def _work_out(self, context=None) -> None:
    """Fill the window again after a change."""
    global _choices, _told, _working
    if _working or _house is None:
        return
    _told = []
    chosen = Site(int(self.safety), self.snow_zone, self.vb, self.terrain, _house.site.height)
    if chosen != _house.site:
        _house.site, _house._found = chosen, {}
    elements = _elements(self.whole)
    if self.whole or len(elements) != 1:
        _sum(self, elements)
        return
    element, sums, rows = elements[0], [], []
    for material in ("TIMBER", "CONCRETE"):
        try:
            if element.is_a("IfcWall"):
                _what, frames = builder.work_out(_house, element, material)
                made = [(sum(f.price for f, _p in frames), None, "; ".join(dict.fromkeys(f.system for f, _p in frames)) or "Framed together with the wall below", frames)]  # fmt: skip
            else:
                host = _house.deck(element)
                if host is None:
                    raise CannotStand("This one lies on the ground, slopes, or has no walls under it.")
                made = [(f.price, read.count_posts(f), f.system, [(f, None)]) for f in _house.frames(host, material)]
        except CannotStand as error:
            _told.append(("CANCEL", f"{WORDS[material]}: {error}"))
            continue
        sums.append((made[0][0], WORDS[material]))
        if self.material in ("", "CHEAPEST", material):
            rows += [(price, material, posts, words, frames) for price, posts, words, frames in made]
    rows.sort(key=lambda r: r[0])
    _working = True
    _choices = [(f"{material}:{'' if posts is None else posts}", f"{kronor(price)}   {words}", "Build this one") for price, material, posts, words, _f in rows] or [("-1", "Nothing holds", "")]  # fmt: skip
    if self.choice not in {c[0] for c in _choices}:
        self.choice = _choices[0][0]
    _working = False
    if len(sums) == 2:
        _told.insert(0, ("INFO", "   ".join(f"{name}: {kronor(price)}" for price, name in sorted(sums))))
    row = next((r for r in rows if f"{r[1]}:{'' if r[2] is None else r[2]}" == self.choice), None)
    if row:
        frames = [f for f, _p in row[4]]
        if frames:
            name, what, most = max((f.most for f in frames), key=lambda m: m[2])
            _told.append(("CHECKMARK", f"Most used: {english(name)}, {most * 100:.0f} % ({english(what)})"))
            if deep := max(f.deep for f in frames):
                _told.append(("INFO", f"Its beams hang {deep:.0f} mm below the others"))
            if guess := sum(f.guessed for f in frames):
                _told.append(("INFO", f"{kronor(guess)} of it rests on estimated prices"))


class MakeFrame(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_frame"
    bl_label = "Frame"
    bl_description = (
        "Work out the frame of the selected walls, floors and roofs: the cheapest that holds, with sizes and price"
    )
    bl_options = {"REGISTER", "UNDO"}

    whole: bpy.props.BoolProperty(name="Whole Building", description="Every wall, floor and roof in this file", options={"SKIP_SAVE"}, update=_work_out)  # fmt: skip
    material: bpy.props.EnumProperty(
        name="Material",
        items=(
            ("CHEAPEST", "Cheapest", "Timber or concrete, whichever costs less"),
            ("TIMBER", "Timber", "Studs, joists and glulam from the price list"),
            ("CONCRETE", "Concrete", "Cast walls and slabs, C25/30"),
        ),
        update=_work_out,
    )
    choice: bpy.props.EnumProperty(name="Frame", items=_list_choices, update=_work_out)
    safety: bpy.props.EnumProperty(name="Safety Class", items=(("1", "1  Low", "Hardly anyone can be hurt"), ("2", "2  Normal", "Houses of up to two storeys"), ("3", "3  High", "Taller houses and long spans")), default="2", update=_work_out)  # fmt: skip
    snow_zone: bpy.props.FloatProperty(name="Snow", description="kN/m² on the ground, from the map in BFS 2024:6. Stockholm 1.5, Uppsala 2.0", default=2.0, min=1.0, max=5.5, step=50, precision=1, update=_work_out)  # fmt: skip
    vb: bpy.props.FloatProperty(name="Wind", description="m/s, from the map in BFS 2024:6. Uppsala 22, Stockholm 23 to 24", default=24.0, min=21, max=26, step=100, precision=0, update=_work_out)  # fmt: skip
    terrain: bpy.props.EnumProperty(name="Terrain", items=TERRAINS, default="II", update=_work_out)
    asked: bpy.props.BoolProperty(options={"SKIP_SAVE", "HIDDEN"})  # the window was open

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def invoke(self, context, event):
        global _house, _working, _ids, _known
        _ids = [e.id() for e in hosts(context)]
        self.asked = True
        try:
            _house = open_house()
        except BadPrices as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        if not _ids:
            self.whole = True
        now, _known = site()
        _working = True
        self.safety, self.snow_zone, self.vb, self.terrain = str(now.safety), now.snow_zone, now.vb, now.terrain
        if len(_ids) == 1 and (old := builder.frame_of(tool.Ifc.get().by_id(_ids[0]))):
            data = builder.data_of(old)
            self.material = data["material"] or "CHEAPEST"
        _working = False
        _work_out(self)
        if len(_ids) == 1 and old and data["posts"] is not None:
            wanted = f"{data['made']}:{data['posts']}"
            if wanted in {c[0] for c in _choices}:
                self.choice = wanted
        return context.window_manager.invoke_props_dialog(self, width=620, title="Frame", confirm_text="Build Frame")

    def draw(self, context):
        layout = self.layout
        if _ids:
            layout.prop(self, "whole")
        layout.row(align=True).prop(self, "material", expand=True)
        if not self.whole and len(_ids) == 1:
            layout.column(align=True).prop(self, "choice", expand=True)
        for icon, text in _told[:12]:
            for i, line in enumerate(textwrap.wrap(text, 100)):
                layout.label(text=line, icon=icon if i == 0 else "BLANK1")
        box = layout.box().column()
        box.label(text="Loads" if _known else "Loads: choose them for the place of the house", icon="BLANK1" if _known else "ERROR")  # fmt: skip
        row = box.row(align=True)
        row.prop(self, "snow_zone")
        row.prop(self, "vb")
        row = box.row(align=True)
        row.prop(self, "terrain", text="")
        row.prop(self, "safety", text="")
        row = layout.row()
        row.operator("bim.fork_frame_prices", icon="FILE_TEXT")
        layout.label(text="A draft. A structural engineer has to check it before anything is built.", icon="ERROR")

    def _execute(self, context):
        global _house, _working
        house = open_house()
        if not self.asked:  # without the window: the loads of the project, not the usual ones
            _working = True
            for key in SITE_NAMES:
                if not self.properties.is_property_set(key):
                    setattr(self, key, str(house.site.safety) if key == "safety" else getattr(house.site, key))
            _working = False
        chosen = Site(int(self.safety), self.snow_zone, self.vb, self.terrain, house.site.height)
        house.site = chosen
        element = _site_element()
        if element is not None:
            values = {name: getattr(chosen, key) for key, name in SITE_NAMES.items()}
            _set_pset(tool.Ifc.get(), element, SITE_PSET, values)
        ids = _ids if self.asked else [e.id() for e in hosts(context)]
        many = self.whole or not ids
        elements = [h.element for h in (*sorted(house.decks, key=lambda d: -d.high), *house.walls)] if many else [tool.Ifc.get().by_id(i) for i in ids]  # fmt: skip
        material, posts = "" if self.material == "CHEAPEST" else self.material, None
        if len(elements) == 1 and not many and ":" in (self.choice or ""):
            made, count = self.choice.split(":")
            if made in WORDS and (not material or material == made):
                material, posts = made, int(count) if count else None
        elif many and not material:  # floors and walls of one kind, or nobody can build it
            material = _cheapest_for_all(house, elements)
        if many or len(elements) > 1:
            house.chosen = {**house.chosen, **{e.id(): (material, None) for e in elements if not e.is_a("IfcWall")}}
        total, faults = 0.0, []
        for element in elements:
            try:
                _assembly, data = builder.make(house, element, material, posts)
                total += data["price"]
            except CannotStand as error:
                faults.append(f"{builder.label(element)}: {error}")
        from bonsai.bim.module.frame import follow

        follow.note()
        for text in faults[:3]:
            self.report({"WARNING"}, text)
        if len(faults) < len(elements):
            self.report({"INFO"}, f"Frame of {len(elements) - len(faults)} for {kronor(total)}. It lies inside the walls and floors: Show Frames")  # fmt: skip
        from bonsai.bim.module.frame import tell

        tell.keep()
        _house = None
        return {"FINISHED"}


def _cheapest_for_all(house, elements) -> str:
    sums = {}
    for material in WORDS:
        before, house.chosen = house.chosen, {d.element.id(): (material, None) for d in house.decks}
        price = 0.0
        for element in elements:
            try:
                price += sum(f.price for f, _p in builder.work_out(house, element, material)[1])
            except CannotStand:
                price += 1e6
        sums[material] = price
        house.chosen = before
    return min(sums, key=sums.get)


# ---------------------------------------------------------------- looking at it


class ShowFrames(bpy.types.Operator):
    bl_idname = "bim.fork_frame_show"
    bl_label = "Show Frames"
    bl_description = "Hide everything but the frames, or show the building again"
    bl_options = {"REGISTER", "UNDO"}

    use: bpy.props.BoolProperty(name="Colour by Use", description="Red parts are nearly fully used, blue ones have room", options={"SKIP_SAVE"})  # fmt: skip

    @classmethod
    def poll(cls, context):
        return bool(builder.all_frames())

    def execute(self, context):
        window = context.window_manager
        on = not window.fork_frame_alone
        spaces = [a.spaces.active for w in window.windows for a in w.screen.areas if a.type == "VIEW_3D"]
        for obj in context.view_layer.objects:
            element = tool.Ifc.get_entity(obj)
            if element is None or not element.is_a("IfcElement"):
                continue
            ours = builder.is_part(element)
            if on and not ours and not obj.hide_get():
                obj.hide_set(True)
                obj["fork_frame_hid"] = True
            elif not on and obj.get("fork_frame_hid"):
                obj.hide_set(False)
                del obj["fork_frame_hid"]
            if ours and self.use:
                most = ifcopenshell.util.element.get_pset(element, builder.PART_PSET, "Utnyttjande %")
                obj.color = _heat(most)
        for space in spaces:
            if self.use and on:
                space.shading.color_type = "OBJECT"
            elif not on and space.shading.color_type == "OBJECT":
                space.shading.color_type = "MATERIAL"
        window.fork_frame_alone = on
        return {"FINISHED"}


def alone(context) -> bool:
    """Whether only the frames are seen."""
    return context.window_manager.fork_frame_alone and bool(builder.all_frames())


def why_not_seen(target, context):
    """For Why Can't I See It?"""
    from bonsai.bim.module.project import visibility_why as why

    if target.obj is not None and target.obj.get("fork_frame_hid") and target.obj.hide_get():
        return why.Reason("Only the frames are shown. Show Building, under Do Anything, brings the rest back.")
    return None


def _heat(most: float | None) -> tuple:
    if most is None:
        return (0.7, 0.68, 0.64, 1)
    t = min(max((most - 30) / 70, 0), 1)
    return (0.15 + 0.75 * t, 0.5 - 0.38 * t, 0.75 - 0.65 * t, 1)


class RemoveFrames(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_frame_remove"
    bl_label = "Remove Frame"
    bl_description = "Take away the frames of the selected walls and floors. The walls and floors stay"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(builder.all_frames())

    def _execute(self, context):
        found = [a for e in hosts(context) if (a := builder.frame_of(e))]
        if not found:
            self.report({"INFO"}, "Select walls or floors that have a frame")
            return {"CANCELLED"}
        for assembly in found:
            builder.remove(assembly)
        from bonsai.bim.module.frame import tell

        tell.again()
        self.report({"INFO"}, f"{len(found)} frame{'s' * (len(found) > 1)} removed")


class OpenPrices(bpy.types.Operator):
    bl_idname = "bim.fork_frame_prices"
    bl_label = "Open Price List"
    bl_description = (
        "Open the list of timber, concrete and fittings in Excel. Change prices there, save, and open Frame again"
    )

    def execute(self, context):
        path = price_path()
        if not path.exists():
            shutil.copyfile(SHIPPED, path)
        bpy.ops.wm.path_open(filepath=str(path))
        self.report({"INFO"}, f"Change the prices and save: {path}")
        return {"FINISHED"}


# ---------------------------------------------------------------- for the card


def words(element) -> str | None:
    """What the card says about the frame of a wall or a floor."""
    if not read.is_host(element):
        return None
    assembly = builder.frame_of(element)
    if assembly is None:
        return "None"
    data = builder.data_of(assembly)
    return f"{WORDS.get(data['made'], data['made'])}, {kronor(data['price'])}" if data["price"] else "With wall below"


def has_frame(element) -> bool | None:
    return True if builder.frame_of(element) is not None else None


def use_words(element) -> str | None:
    """How much of a part is used, and by what."""
    if not builder.is_part(element):
        return None
    values = ifcopenshell.util.element.get_pset(element, builder.PART_PSET) or {}
    most = values.get("Utnyttjande %")
    return "No load of its own" if most is None else f"{most:.0f} %, {english(values.get('Avgörande kontroll', ''))}"


def part_price(element) -> str | None:
    if not builder.is_part(element):
        return None
    price = ifcopenshell.util.element.get_pset(element, builder.PART_PSET, "Pris kr")
    return f"{price:.0f} kr" if price is not None else None


classes = (MakeFrame, ShowFrames, RemoveFrames, OpenPrices)
