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
"""Reads the building: every element once, as a building part with its size, or in `left_out` with the reason (fork, 2026-12-31).

All files are read the same way, from the IFC itself: the open one first, then the links that are drawn. What is there
already is not measured again: areas come from areor's own rules, frames from their own price."""

from __future__ import annotations

import multiprocessing
import os
import re
from collections import defaultdict
from dataclasses import dataclass, field

import ifcopenshell.geom
import ifcopenshell.util.classification
import ifcopenshell.util.element as ue
import ifcopenshell.util.placement
import ifcopenshell.util.shape
import ifcopenshell.util.unit
import numpy as np
import shapely

import bonsai.tool as tool
from bonsai.bim.module.apartment import core as apartments
from bonsai.bim.module.areor import logic as areor
from bonsai.bim.module.cabinets import builder as cabinets
from bonsai.bim.module.cabinets import logic as cabinet_kinds
from bonsai.bim.module.cost_estimate import measure
from bonsai.bim.module.cost_estimate.estimate import VAT, Item
from bonsai.bim.module.dim_chain.logic import footprint_all
from bonsai.bim.module.frame import builder as frames
from bonsai.bim.module.littera.logic import littera_of
from bonsai.bim.module.status import quantities as status
from bonsai.bim.module.uppstallning import linked

CLASSES = "IFCWALL|IFCWALLSTANDARDCASE|IFCSLAB|IFCROOF|IFCWINDOW|IFCDOOR|IFCCURTAINWALL|IFCSTAIR|IFCSTAIRFLIGHT|IFCRAILING|IFCCOLUMN|IFCBEAM|IFCFOOTING|IFCSPACE|IFCFURNITURE|IFCFURNISHINGELEMENT"  # fmt: skip
CUT = 1.0  # as in areor: what reaches this height above a storey's floor belongs to the storey
STOREY = 3.0  # m, a stair is priced per storey
SURFACE = 0.045  # m: a thinner wall or floor is only a surface
SCREEN = 0.08  # m: a wall of one layer and not thicker than this is a screen
OUTSIDE = re.compile(r"markplatt|gräs|\bjord|asfalt|\bmark\b(?! betong)|terräng|grus|plantering", re.I)
ON_GROUND = re.compile(r"på mark|bottenplatta|grundplatta", re.I)
OUTER = re.compile(r"yttervägg|takkant|\bfasad", re.I)
INNER = re.compile(r"innervägg|mellanvägg|lägenhetsskiljande", re.I)
CEILING = re.compile(r"undertak|innertak|^\s*UT[\dx]", re.I)
ROOF = re.compile(r"tak\b|\btak|taket\b|sedum", re.I)
DECKING = re.compile(r"trall|altan", re.I)
BASE = re.compile(r"bänkskåp|underskåp|högskåp|lådskåp|ugnsskåp|diskbänk", re.I)
HANGING = re.compile(r"väggskåp|överskåp|bänkskiva|köksfläkt|spisfläkt", re.I)
WARDROBE = re.compile(r"garderob", re.I)
TOILET = re.compile(r"^wc(?!.*bås)|\bwc-stol|toalettstol", re.I)
BATH = re.compile(r"badkar|dusch(?!draperi)", re.I)
ROOMS = (("BADRUM", ("Bad", "Dusch"), r"\bbad|dusch|\bwc/?d"), ("WC", ("WC",), r"\bwc|toalett"), ("TVÄTT", ("Tvätt",), r"tvätt"), ("KÖK", ("Kök",), r"kök"))  # fmt: skip


@dataclass
class Building:
    items: list = field(default_factory=list)
    left_out: dict = field(default_factory=lambda: defaultdict(list))  # (what, why) -> GlobalIds
    files: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    bta: float = 0.0
    bra: float = 0.0
    boa: float = 0.0
    apartments: int = 0


@dataclass
class _Part:
    """An element with its shape in the 3D view's coordinates."""

    element: object
    file: str
    verts: np.ndarray
    faces: np.ndarray
    item: Item | None = None

    @property
    def low(self) -> float:
        return float(self.verts[:, 2].min())

    @property
    def high(self) -> float:
        return float(self.verts[:, 2].max())

    def foot(self):
        if not hasattr(self, "_foot"):
            self._foot = footprint_all({"verts": self.verts, "faces": self.faces, "bottom_z": self.low})
        return self._foot


def shapes(ifc_file, elements) -> dict:
    """{id: (points in metres in the file's own coordinates, triangles)}, holes cut out."""
    elements = [e for e in elements if getattr(e, "Representation", None)]
    out: dict = {}
    if not elements:
        return out
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    iterator = ifcopenshell.geom.iterator(settings, ifc_file, multiprocessing.cpu_count(), include=elements)
    if not iterator.initialize():
        return out
    while True:
        shape = iterator.get()
        verts = ifcopenshell.util.shape.get_vertices(shape.geometry)
        faces = ifcopenshell.util.shape.get_faces(shape.geometry)
        if len(verts) and len(faces):
            out[shape.id] = np.array(verts, float), np.array(faces)
        if not iterator.next():
            return out


def sources(with_links: bool) -> tuple[list, list[str]]:
    """([(name, file, matrix to the 3D view)], what could not be read)"""
    own = tool.Ifc.get()
    name = os.path.basename(tool.Ifc.get_path() or "") or "This file"
    out, notes = [(name, own, linked.to_view(linked.Placement(name, "", "", np.eye(4)), own))], []
    for place in linked.placements() if with_links else ():
        try:
            file = linked.open_file(place.path, CLASSES)
        except (OSError, RuntimeError) as error:
            notes.append(f"{place.name} could not be read: {error}")
            continue
        if file is not None:
            out.append((place.name, file, linked.to_view(place, file)))
    return out, notes


# ---------------------------------------------------------------- what an element is


def _kind(element) -> str:
    return (ue.get_predefined_type(element) or getattr(element, "ShapeType", None) or "").upper()


def _name(element, element_type) -> str:
    return " ".join(n for n in (getattr(element_type, "Name", None), element.Name, getattr(element, "ObjectType", None)) if n)  # fmt: skip


def _layers(element, scale: float) -> tuple:
    material = ue.get_material(element, should_skip_usage=True)
    if material is None or not material.is_a("IfcMaterialLayerSet"):
        return ()
    return tuple(((l.Material.Name if l.Material else None) or getattr(l, "Name", None) or "-", float(l.LayerThickness or 0) * scale * 1000) for l in material.MaterialLayers if l.LayerThickness)  # fmt: skip


def _materials(element) -> tuple:
    return tuple(m.Name for m in ue.get_materials(element) if getattr(m, "Name", None))


def _external(element) -> bool | None:
    for pset in ue.get_psets(element, psets_only=True).values():
        if "IsExternal" in pset:
            return pset["IsExternal"]
    return None


def _codes(element, element_type) -> tuple:
    found = set(ifcopenshell.util.classification.get_references(element))
    if element_type is not None:
        found |= set(ifcopenshell.util.classification.get_references(element_type))
    codes = (getattr(r, "Identification", None) or getattr(r, "ItemReference", None) for r in found)
    return tuple(sorted(c for c in codes if c))


def _wall_part(name: str, littera: str, element, thick: float, layers) -> tuple[str, str]:
    """(building part or "" when only its place can tell, why it is left out)"""
    if "ytskikt" in name.lower() or 0 < thick < SURFACE:
        return "", "A surface of a wall. It is in the price of the wall"
    if thick <= SCREEN and len(layers) == 1:
        return "BEKLÄDNAD", ""
    if INNER.search(name) or littera.startswith("IV"):
        return "INNERVÄGG", ""
    if OUTER.search(name) or littera.startswith("YV"):
        return "YTTERVÄGG", ""
    external = _external(element)
    if external is None and _kind(element) == "PARTITIONING":
        external = False
    return "" if external is None else "YTTERVÄGG" if external else "INNERVÄGG", ""


def _slab_part(name: str, element, thick: float) -> tuple[str, str]:
    kind = _kind(element)
    if CEILING.search(name):
        return "", "A ceiling. It is in the price of the floor above"
    if OUTSIDE.search(name) and not ON_GROUND.search(name):
        return "", "Ground outside the house"
    if DECKING.search(name):
        return "ALTAN", ""
    if element.is_a("IfcRoof") or kind == "ROOF" or (ROOF.search(name) and "bjälklag" not in name.lower()):
        return "TAK", ""
    if kind == "BASESLAB" or ON_GROUND.search(name):
        return "PLATTA PÅ MARK", ""
    if thick < SURFACE:
        return "", "A surface of a floor. It is in the price of the floor"
    return "BJÄLKLAG", ""


def _in_whole(element):
    """The whole that is priced instead of this part of it."""
    whole = ue.get_aggregate(element)
    while whole is not None and not whole.is_a("IfcElement"):
        whole = None
    if whole is None or element.is_a("IfcRailing"):
        return None  # railings have their own price, also those of a stair
    if whole.is_a("IfcElementAssembly") and not frames.data_of(whole):
        return None  # its parts are counted one by one
    if whole.is_a("IfcRoof") and not whole.Representation:
        return None
    return whole


# ---------------------------------------------------------------- one file


class _Reader:
    def __init__(self, out: Building, name: str, file, matrix, alone: bool):
        self.out, self.name, self.file, self.matrix = out, name, file, matrix
        self.alone = alone  # with several files every shape is needed, to see what is drawn twice
        self._sanitary: list[tuple] = []
        self.scale = ifcopenshell.util.unit.calculate_unit_scale(file)
        self.parts: list[_Part] = []
        self.rooms: list[tuple] = []  # (space, _Part or None)
        self.wet: list[tuple] = []  # (is it a bath, where, GlobalId)
        self.cabinets: list[_Part] = []
        self.frame_of: dict[str, tuple] = {}

    def leave(self, what: str, why: str, element) -> None:
        self.out.left_out[what, why].append(element.GlobalId)

    def read(self) -> None:
        every = [e for e in self.file.by_type("IfcElement") if not e.is_a("IfcFeatureElement") and not e.is_a("IfcVirtualElement")]  # fmt: skip
        counted, gone = status.split_counted(self.file, every)
        for e in gone:
            self.leave("Demolished parts", "They are taken down (Rivs)", e)
        for e in counted:
            if e.is_a("IfcElementAssembly") and (data := frames.data_of(e)):
                self.frame_of[data["host"]] = data["price"] / (1 + VAT / 100), data["guessed"] / (1 + VAT / 100)
        wanted, rest = [], []
        for e in counted:
            if (whole := _in_whole(e)) is not None:
                self.leave("Parts of a whole", f"The {_word(whole)} they belong to is counted instead", e)
            elif not self._other(e):
                wanted.append(e)
        inside = {w.id(): self._with_shape(w) for w in wanted if w.is_a("IfcCurtainWall") or w.is_a("IfcStair")}
        rest = [e for w in wanted for e in inside.get(w.id(), [w])]
        if self.alone:  # shapes take time, and these say their size themselves
            rest = [e for e in rest if not self._told(e)]
        spaces = self.file.by_type("IfcSpace")
        found = shapes(self.file, [*rest, *spaces])
        for w in wanted:
            self._measure(w, [found[e.id()] for e in inside.get(w.id(), [w]) if e.id() in found])
        for s in spaces:
            self.rooms.append((s, self._part(s, [found[s.id()]]) if s.id() in found else None))
        for e, bath in self._sanitary:
            if e.ObjectPlacement:
                at = ifcopenshell.util.placement.get_local_placement(e.ObjectPlacement)[:3, 3] * self.scale
                self.wet.append((bath, self.matrix[:3, :3] @ at + self.matrix[:3, 3], e.GlobalId))

    @staticmethod
    def _with_shape(whole) -> list:
        if whole.Representation:
            return [whole]
        return [p for p in ue.get_decomposition(whole) if getattr(p, "Representation", None) and not p.is_a("IfcRailing") and not p.is_a("IfcFeatureElement")]  # fmt: skip

    def _told(self, e) -> dict:
        """Sizes that need no shape: doors and windows, wardrobes, and cabinets with their width in the name."""
        t = ue.get_type(e)
        if e.is_a("IfcWindow") or e.is_a("IfcDoor"):
            w, h = (float(getattr(e, a) or getattr(t, a, None) or 0) * self.scale for a in ("OverallWidth", "OverallHeight"))  # fmt: skip
            return {"st": 1, "m²": w * h} if w and h else {}
        if e.is_a("IfcFurnishingElement") or e.is_a("IfcBuildingElementProxy"):
            data, name = cabinets.data_of(t) or cabinets.data_of(e), _name(e, t)
            if cabinet_kinds.KINDS[data["kind"]][0] == "WARDROBE" if data else WARDROBE.search(name):
                return {"st": 1}
            if data:
                return {"m": data["width"] / 1000}
            if width := re.search(r"(?<![\dDdHh])([2-9]00|1[0-2]00)(?!\d)", name):
                return {"m": int(width[1]) / 1000}
        return {}

    def _other(self, e) -> bool:
        """What is not a building part of its own: say why."""
        t = ue.get_type(e)
        name = _name(e, t)
        if any(e.is_a(c) for c in ("IfcWall", "IfcSlab", "IfcRoof", "IfcWindow", "IfcDoor", "IfcCurtainWall", "IfcStair", "IfcStairFlight", "IfcRailing", "IfcColumn", "IfcBeam", "IfcFooting", "IfcRamp")):  # fmt: skip
            return False
        if e.is_a("IfcElementAssembly"):
            if frames.data_of(e) is None:
                self.leave("Assemblies", "Their parts are counted one by one", e)
            return True  # a frame is counted with its wall or floor
        if e.is_a("IfcFurnishingElement") or e.is_a("IfcBuildingElementProxy"):
            data = cabinets.data_of(ue.get_type(e)) or cabinets.data_of(e)
            run = cabinet_kinds.KINDS[data["kind"]][0] if data else ""
            if run in ("BASE", "TALL", "WARDROBE") or (not data and (BASE.search(name) or WARDROBE.search(name)) and not HANGING.search(name) and not name.lower().startswith("betjäningsarea")):  # fmt: skip
                return False
            if run == "WALL" or HANGING.search(name):
                self.leave("Wall cupboards and worktops", "They are in the price per metre of the kitchen", e)
                return True
        toilet, bath = TOILET.search(name), BATH.search(name)
        kind = _kind(e) or _kind(t) if t is not None else _kind(e)
        if e.is_a("IfcFlowTerminal") or e.is_a("IfcBuildingElementProxy") or e.is_a("IfcFurnishingElement"):
            if kind in ("WCSEAT", "TOILETPAN", "BATH", "SHOWER") or ((toilet or bath) and not name.lower().startswith("betjäningsarea")):  # fmt: skip
                self._sanitary.append((e, kind in ("BATH", "SHOWER") or bool(bath)))
        if e.is_a("IfcCovering"):
            self.leave("Coverings", "Surfaces, ceilings and trim are in the price of the wall, floor, window or bathroom", e)  # fmt: skip
        elif e.is_a("IfcDistributionElement"):
            self.leave("Sanitary ware, appliances and installations", "They are in the price of bathrooms, kitchens and installations", e)  # fmt: skip
        elif e.is_a("IfcFurnishingElement"):
            self.leave("Furniture", "Loose furniture is not building cost", e)
        elif e.is_a("IfcBuildingElementProxy"):
            self.leave("Objects without a class", "The model does not say what they are. Give them a class to have them counted", e)  # fmt: skip
        elif e.is_a("IfcGeographicElement") if self.file.schema != "IFC2X3" else False:
            self.leave("Trees and ground", "Not part of the building", e)
        else:
            self.leave(_word(e).capitalize() + "s", "There is no building part for them in the price list", e)
        return True

    def _part(self, element, meshes) -> _Part:
        verts, faces, n = [], [], 0
        for v, f in meshes:
            verts.append(v)
            faces.append(f + n)
            n += len(v)
        v = np.concatenate(verts)
        v = v @ self.matrix[:3, :3].T + self.matrix[:3, 3]
        f = np.concatenate(faces)
        if np.linalg.det(self.matrix[:3, :3]) < 0:  # mirrored: the triangles would look inwards
            f = f[:, ::-1]
        return _Part(element, self.name, v, f)

    def _measure(self, e, meshes) -> None:
        told = self._told(e)
        if not meshes and not told:
            why = "Its parts are counted one by one" if e.is_a("IfcRoof") and e.IsDecomposedBy else "It has no shape that can be measured"  # fmt: skip
            self.leave(_word(e).capitalize() + "s", why, e)
            return
        p = self._part(e, meshes) if meshes else _Part(e, self.name, np.zeros((1, 3)), np.zeros((0, 3), int))
        t = ue.get_type(e)
        name = _name(e, t)
        littera = littera_of(t) if t is not None else ""
        layers = _layers(e, self.scale)
        thick = sum(mm for _n, mm in layers) / 1000
        long, wide, high = measure.box(p.verts)
        part, sizes, why, unsure, more = "", {}, "", "", ()
        if e.is_a("IfcWall"):
            part, why = _wall_part(
                name, (littera or (getattr(t, "Name", None) or "")).upper(), e, thick or wide, layers
            )
            area, sure = measure.wall_area(p.verts, p.faces, thick)
            sizes, unsure = {"m²": area}, "" if sure else "a bent wall without layers"
            part = part or ("" if why else "?")
        elif e.is_a("IfcSlab") or e.is_a("IfcRoof"):
            part, why = _slab_part(name, e, thick or measure.volume(p.verts, p.faces) / max(measure.top_area(p.verts, p.faces), 1e-6))  # fmt: skip
            sizes = {"m²": measure.top_area(p.verts, p.faces)}
        elif e.is_a("IfcWindow") or e.is_a("IfcDoor"):
            sizes = told or {"st": 1, "m²": long * high}
            outer = _external(e)
            if outer is None:
                outer = bool(re.match(r"(yd|yg|fd|fö)", (littera or name).lower())) or "ytterdörr" in name.lower()
                if not outer and (wall := _host(e)) is not None:
                    outer = _wall_part(_name(wall, ue.get_type(wall)), (getattr(ue.get_type(wall), "Name", None) or "").upper(), wall, 0.3, ())[0] == "YTTERVÄGG"  # fmt: skip
            part = "FÖNSTER" if e.is_a("IfcWindow") else "YTTERDÖRR" if outer else "INNERDÖRR"
        elif e.is_a("IfcCurtainWall"):
            part, sizes = "FASADPARTI", {"m²": long * high}
        elif e.is_a("IfcStair") or e.is_a("IfcStairFlight"):
            kind = _kind(e)
            more = ("rak",) if kind.startswith("STRAIGHT") else ()
            part, sizes = "TRAPPA", {"st": max(1, round(high / STOREY))}
        elif e.is_a("IfcRamp"):
            part, sizes = "RAMP", {"m²": measure.top_area(p.verts, p.faces)}
        elif e.is_a("IfcRailing"):
            own = ue.get_pset(e, "Qto_RailingBaseQuantities", "Length") if ue.get_pset(e, "AS_RäckeLinje") else None
            part, sizes = "RÄCKE", {"m": own * self.scale if own else measure.run(p.verts, p.faces)}
        elif e.is_a("IfcColumn") or e.is_a("IfcBeam"):
            part = "PELARE" if e.is_a("IfcColumn") else "BALK"
            sizes = {"m": max(long, high), "m³": measure.volume(p.verts, p.faces)}
        elif e.is_a("IfcFooting"):
            part, sizes = "GRUND", {"m³": measure.volume(p.verts, p.faces), "m": long}
        else:  # a cabinet
            sizes = told or {"m": long}
            part = "GARDEROB" if "st" in sizes else "KÖK"
        if why:
            self.leave("Surfaces, ceilings and ground", why, e)
            return
        if not any(v > 0 for v in sizes.values()):
            self.leave(_word(e).capitalize() + "s", "Its size could not be measured", e)
            return
        type_name = getattr(t, "Name", None) or e.Name or ""
        frame = self.frame_of.get(e.GlobalId)
        p.item = Item(e.GlobalId, part, sizes, (type_name, littera, *more), _codes(e, t), layers, () if layers else _materials(e), self.name, frame[0] if frame else None, frame[1] if frame else 0.0, unsure)  # fmt: skip
        self.parts.append(p)


def _word(element) -> str:
    """IfcBuildingElementProxy -> building element proxy"""
    return re.sub(r"(?<!^)([A-Z])", r" \1", element.is_a()[3:].replace("StandardCase", "")).lower()


def _host(element):
    for fills in element.FillsVoids or ():
        for voids in fills.RelatingOpeningElement.VoidsElements or ():
            return voids.RelatingBuildingElement
    return None


# ---------------------------------------------------------------- the whole building


def building(with_links: bool = True) -> Building:
    out = Building()
    found, out.notes = sources(with_links)
    readers = []
    for name, file, matrix in found:
        reader = _Reader(out, name, file, matrix, len(found) == 1)
        reader.read()
        readers.append(reader)
        out.files.append(name)
    levels = _areas(out, readers)
    known = measure.Overlaps()
    for reader in readers:
        for p in reader.parts:
            if p.item.part == "?":
                p.item.part = "YTTERVÄGG" if _on_edge(p, levels) else "INNERVÄGG"
                p.item.uncertain = "the model does not say if the wall is an outer wall"
            shape = None
            if len(readers) > 1:
                shape = measure.plan(p.verts, p.faces)
                if (twin := known.twin(p.item.part, _model(reader), shape, p.low, p.high)) is not None:
                    where = twin.split("|")[0]
                    reader.leave("Drawn in two files", f"The same part is counted from {where}", p.element)
                    continue
                known.add(p.item.part, _model(reader), shape, p.low, p.high)
            out.items.append(p.item)
    _rooms(out, readers)
    return out


def _model(reader) -> str:
    return f"{reader.name}|{id(reader)}"


def _areas(out: Building, readers) -> list:
    """BTA, BRA and BOA over all files, with areor's own rules. Returns [(height of the cut, edge of the storey)]."""
    heights = []
    for r in readers:
        if not r.parts and not r.rooms:
            continue
        for storey in r.file.by_type("IfcBuildingStorey"):
            local = ifcopenshell.util.placement.get_local_placement(storey.ObjectPlacement)[:3, 3] * r.scale if storey.ObjectPlacement else (0, 0, (storey.Elevation or 0) * r.scale)  # fmt: skip
            heights.append(float((r.matrix @ np.array([*local, 1.0]))[2]))
    levels: list[float] = []
    for z in sorted(heights):
        if not levels or z - levels[-1] > 0.5:  # the same storey in two files
            levels.append(z)
    walls = [p for r in readers for p in r.parts if p.element.is_a("IfcWall") or p.element.is_a("IfcCurtainWall")]
    columns = [p for r in readers for p in r.parts if p.element.is_a("IfcColumn")]
    rooms = [(s, p) for r in readers for s, p in r.rooms if p is not None]
    flat_of = {}
    for r in readers:
        zones = [z for z in apartments.apartments(r.file) if not apartments.is_premises(z)]
        out.apartments += len(zones)
        for zone in zones:
            for s in apartments.rooms_of(zone):
                flat_of[s.GlobalId] = zone.GlobalId
    edges = []
    for z in levels:
        cut = z + CUT
        here = lambda parts: [f for p in parts if p.low <= cut <= p.high and (f := p.foot()) is not None]
        flats = defaultdict(list)
        for s, p in rooms:
            if s.GlobalId in flat_of and p.low <= cut <= p.high and p.foot() is not None:
                flats[flat_of[s.GlobalId]].append(p.foot())
        areas = areor.storey_areas(here(walls), here(columns), here([p for _s, p in rooms]), list(flats.values()), [])
        out.bta += areor.area(areas["BTA"])
        out.bra += areor.area(areas["BRA"])
        out.boa += areor.area(areas["BOA"])
        if areas["BTA"]:
            edges.append((cut, shapely.union_all(areas["BTA"]).boundary.buffer(areor.TOUCH)))
    return edges


def _on_edge(p: _Part, levels) -> bool:
    foot = p.foot()
    return foot is not None and any(p.low <= cut <= p.high and foot.intersects(edge) for cut, edge in levels)


def _rooms(out: Building, readers) -> None:
    """Bathrooms, toilets, laundries and, when no cabinets are drawn, kitchens. One for each room."""
    drawn = any(i.part == "KÖK" for i in out.items)
    rooms = [(r, s, p) for r in readers for s, p in r.rooms]
    wet = [(bath, at, gid, r) for r in readers for bath, at, gid in r.wet]
    used: set = set()
    within = defaultdict(list)
    for i, (_bath, at, _gid, _r) in enumerate(wet):  # the origin of a toilet often lies in the face of the wall
        near = [(p.foot().distance(shapely.Point(at[:2])), s.GlobalId) for _x, s, p in rooms if p is not None and p.foot() is not None and p.low - 0.3 < at[2] < p.high]  # fmt: skip
        if near and min(near)[0] < 0.15:
            within[min(near)[1]].append(i)
    for r, space, p in rooms:
        function = apartments.room_function(space)
        text = f"{space.Name or ''} {getattr(space, 'LongName', None) or ''}"
        part = next((k for k, functions, _w in ROOMS if function in functions), "")
        if not part and not function:
            part = next((k for k, _f, words in ROOMS if re.search(words, text, re.I)), "")
        inside = within.get(space.GlobalId, [])
        used |= set(inside)
        if inside and part in ("", "WC"):
            part = "BADRUM" if any(wet[i][0] for i in inside) else "WC"
        if not part or (part == "KÖK" and drawn):
            continue
        out.items.append(Item(space.GlobalId, part, {"st": 1}, (text.strip(), function), file=r.name))
    loose = [w for i, w in enumerate(wet) if i not in used]
    baths = [w for w in loose if w[0]]
    for _bath, at, gid, r in (w for w in loose if not w[0]):  # no room is drawn around them
        near = any(np.linalg.norm(b[1] - at) < 2.5 for b in baths)
        out.items.append(Item(gid, "BADRUM" if near else "WC", {"st": 1}, file=r.name, uncertain="no room is drawn around it"))  # fmt: skip
