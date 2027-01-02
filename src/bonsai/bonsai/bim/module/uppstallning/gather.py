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
"""Which doors and windows there are: from the open file and from linked models. No bpy.

The same type in several part files is one figure with the counts added up. Two types that share a littera but differ
in size or class are never added up silently: the most used one is shown and the others are named."""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field

import ifcopenshell.geom
import ifcopenshell.util.element as ue
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np

from bonsai.bim.module.littera import logic as littera_logic
from bonsai.bim.module.model import window_leaves
from bonsai.bim.module.rooms import door_core
from bonsai.bim.module.type_legend import logic as legend
from bonsai.bim.module.uppstallning import layout, looks

CLASSES = {"DOORS": ("IfcDoorType", "IfcDoorStyle"), "WINDOWS": ("IfcWindowType", "IfcWindowStyle")}
LEAST_SILL = 100.0  # mm: a door that stands nearer the floor than this stands on it
SIDE_WORDS = littera_logic.SIDE_WORDS


@dataclass
class Member:
    """One type in one file."""

    file: object
    source: str
    type: object
    occurrences: list
    hands: Counter
    width: float  # mm
    height: float
    sill: float
    signature: tuple = ()
    mirrored: bool = False  # in a link that is placed mirrored
    left: float = 0.0  # m: where the opening starts in the shape's own axes
    _shape: tuple | None = None
    glass: np.ndarray | None = None  # which of the shape's triangles are glass
    colours: np.ndarray | None = None  # each triangle's colour, as on a screen; nan: none
    pieces: np.ndarray | None = None  # which board, pane or handle of the shape each triangle belongs to

    def shape(self) -> tuple[np.ndarray, np.ndarray]:
        """(points in metres, triangles): the type's shape, else that of the first one that has a shape of its own."""
        if self._shape is None:
            self._shape = np.zeros((0, 3)), np.zeros((0, 3), np.int64)
            for source in (_body(self.type), *self.occurrences[:3]):
                if source is None:
                    continue
                try:
                    found = ifcopenshell.geom.create_shape(legend._settings(), source)
                except RuntimeError:
                    continue
                found = getattr(found, "geometry", found)
                if len(found.faces):
                    self._shape = np.array(found.verts, float).reshape(-1, 3), np.array(found.faces).reshape(-1, 3)
                    clear = np.array([_is_glass(x) for x in found.materials] + [False])  # -1: no material
                    self.glass = clear[np.array(found.material_ids, int)]
                    shown = np.array([_colour(self.file, x) for x in found.materials] + [(np.nan,) * 3])
                    self.colours = shown[np.array(found.material_ids, int)]
                    self.pieces = _pieces(self._shape[1], np.array(getattr(found, "item_ids", ()), np.int64))
                    break
        return self._shape

    def measure(self) -> None:
        """What the file doesn't say about the size, from the shape. Other programs may put the origin in the middle."""
        ours = bool(ue.get_pset(self.type, "BBIM_Door") or ue.get_pset(self.type, "BBIM_Window"))
        if ours and self.width and self.height:
            return
        points, _faces = self.shape()
        if not len(points):
            return
        low, high = points.min(0), points.max(0)
        self.width = self.width or float(round((high[0] - low[0]) * 1000))
        self.height = self.height or float(round((high[2] - max(low[2], 0.0)) * 1000))
        if abs(low[0]) > 0.15:
            self.left = float((low[0] + high[0]) / 2) - self.width / 2000.0


@dataclass
class Item:
    """What becomes one figure."""

    littera: str
    name: str
    members: list[Member]
    shown: Member
    notes: list[str] = field(default_factory=list)
    unmarked: int = 0  # the type in the open file that needs a type mark

    @property
    def count(self) -> int:
        return sum(len(m.occurrences) for m in self.members)

    @property
    def hands(self) -> Counter:
        return sum((m.hands for m in self.members), Counter())


def _colour(file, material) -> tuple[float, float, float]:
    """Of a surface style as the file gives it: the shape's own "diffuse" may be another colour or nothing."""
    number = re.search(r"-(\d+)$", material.name or "")
    try:
        colour = file.by_id(int(number.group(1))).SurfaceColour if number else None
        linear = [colour.Red, colour.Green, colour.Blue] if colour else list(material.diffuse.components)
    except (RuntimeError, AttributeError):
        return (np.nan,) * 3
    return tuple(12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055 for c in linear)


def _pieces(faces: np.ndarray, items: np.ndarray) -> np.ndarray:
    """A number for each triangle, the same for all that hang together and come from the same part of the shape."""
    label = np.arange(int(faces.max()) + 1)
    while True:
        least = label[faces].min(1)
        before = label.copy()
        np.minimum.at(label, faces.ravel(), np.repeat(least, 3))
        if (label == before).all():
            break
    found = label[faces].min(1)
    return found + items * len(label) if len(items) == len(found) else found


def _is_glass(material) -> bool:
    return material.transparency > 0.3 or bool(re.search(r"glas(s|\b)", (material.name or "").lower()))


_NOT = re.compile(r"\b(ej|inte|icke|utan|inget)\s+(sg|hg|personsäker\w*|härda\w*)|\b(sg|hg)\b(\s+glas)?\s+(ej|inte)\b")
_SAFE, _HARD = r"\bsg\b|personsäker\w*", r"\bhg\b|härda\w*"


def glass_mark(texts: dict[str, list[str]]) -> str:
    """SG, HG or SG/HG from a type's texts, {parameter name: values}. In a parameter about glass the word alone is
    enough; in Övrigt it must be the code, or be about glass."""
    found = set()
    for name, values in texts.items():
        about = "glas" in name.lower()
        if not about and name.lower() not in ("övrigt", "description"):
            continue
        for value in values:
            text = _NOT.sub(" ", value.lower())
            loose = about or re.search(r"glas(?!ull|fiber|list)", text)
            found |= {
                code
                for code, words in (("SG", _SAFE), ("HG", _HARD))
                if re.search(words if loose else rf"\b{code.lower()}\b", text)
            }
    return "/".join(sorted(found, reverse=True))


def mark_of(member: Member) -> str:
    texts: dict[str, list[str]] = {"Description": [member.type.Description or ""]}
    for source in (member.type, *member.occurrences[:1]):
        for pset in ue.get_psets(source).values():
            for name, value in pset.items():
                if isinstance(value, str):
                    texts.setdefault(name, []).append(value)
    return glass_mark(texts)


def _most(values, default=0.0):
    values = [v for v in values if v is not None]
    return Counter(values).most_common(1)[0][0] if values else default


def _sill(occurrence, scale: float) -> float | None:
    storey = ue.get_container(occurrence)
    if storey is None or not occurrence.ObjectPlacement or not getattr(storey, "ObjectPlacement", None):
        return None
    z = [ifcopenshell.util.placement.get_local_placement(e.ObjectPlacement)[2, 3] for e in (occurrence, storey)]
    return float(round((z[0] - z[1]) * scale))


def _body(element_type):
    for m in element_type.RepresentationMaps or ():
        r = m.MappedRepresentation
        if r.ContextOfItems.ContextType == "Model" and r.RepresentationIdentifier == "Body":
            return r
    return None


def text_of(value) -> str:
    if value is None or value is False or value == "":
        return ""
    if value is True:
        return "Ja"
    if isinstance(value, float):
        return f"{value:.3f}".rstrip("0").rstrip(".").replace(".", ",")
    return str(value)


def _by_size(occurrences: list, scale: float) -> list[tuple[list[float], list]]:
    """[([width, height] in mm, the ones of that size)], most first. Other programs may use one type in many sizes.
    One that doesn't say its size has the most common."""

    def size(o):
        return tuple(float(getattr(o, a, None) or 0.0) * scale for a in ("OverallWidth", "OverallHeight"))

    sizes = {o: size(o) for o in occurrences}
    groups: dict[tuple, list] = {}
    votes = Counter(tuple(round(v) for v in s) for s in sizes.values() if all(s))
    common = [s for s, _n in votes.most_common()]
    if not common:
        return [([_most([round(s[i]) for s in sizes.values() if s[i]]) for i in (0, 1)], occurrences)]
    for o, s in sizes.items():
        near = (c for c in common if all(not v or abs(v - w) <= 2.0 for v, w in zip(s, c)))
        groups.setdefault(next(near, common[0]), []).append(o)
    return [(list(s), found) for s, found in sorted(groups.items(), key=lambda g: -len(g[1]))]


def is_door(element_type) -> bool:
    return element_type.is_a() in CLASSES["DOORS"]


def _in_use(file, kind: str) -> dict:
    """{type: its doors or windows}. A balcony door goes with the windows."""
    found = {}
    for t, occurrences in legend._in_use(file, CLASSES["DOORS"] + CLASSES["WINDOWS"]).items():
        balcony = layout.group_of(littera_logic.littera_of(t)) in looks.BALCONY_DOORS
        if ("DOORS" if is_door(t) and not balcony else "WINDOWS") == kind:
            found[t] = occurrences
    return found


def _members(file, source: str, kind: str, side: str) -> list[Member]:
    scale = ifcopenshell.util.unit.calculate_unit_scale(file) * 1000.0
    out = []
    in_use = _in_use(file, kind)
    for t, size, occurrences in ((t, *s) for t, all_ in in_use.items() for s in _by_size(all_, scale)):
        hand = door_core.door_hand if is_door(t) else window_leaves.hand
        hands = Counter(h for o in occurrences if (h := hand(o, side)))
        sill = _most([_sill(o, scale) for o in occurrences])
        if is_door(t) and sill < LEAST_SILL or layout.group_of(littera_logic.littera_of(t)) in looks.ROOF:
            sill = 0.0
        common = ue.get_pset(t, "Pset_DoorCommon" if is_door(t) else "Pset_WindowCommon") or {}
        classes = tuple(text_of(common.get(k)) for k in ("FireRating", "AcousticRating", "SecurityRating"))
        member = Member(file, source, t, occurrences, hands, *size, sill)
        member.measure()
        member.signature = (member.width, member.height, *classes)
        out.append(member)
    return out


def gather(sources: list[tuple[str, object]], kind: str) -> list[Item]:
    """sources: [(name, ifc file, mirrored)], the open file first. A model linked three times is there three times,
    so its doors count three times; in a mirrored one left is right."""
    groups: dict[tuple, list[Member]] = {}
    side = door_core.hand_side(sources[0][1])
    for source, file, *mirrored in sources:
        for member in _members(file, source, kind, side):
            if any(mirrored):
                left, right = door_core.LEFT, door_core.RIGHT
                member.hands = Counter({left: member.hands[right], right: member.hands[left]})
                member.mirrored = True
            code = littera_logic.littera_of(member.type)
            # without a littera, a door and its mirrored twin are still one
            name = SIDE_WORDS.sub("", member.type.Name or "").strip()
            groups.setdefault((code, "" if code else name), []).append(member)
    items = []
    for (code, name), members in groups.items():
        votes = Counter()
        for m in members:
            votes[m.signature] += len(m.occurrences)
        signature = votes.most_common(1)[0][0]
        same = [m for m in members if m.signature == signature]
        # drawn left-hung unless every one is right-hung
        shown = max(same, key=lambda m: (bool(m.hands.get(door_core.LEFT)), not m.mirrored, len(m.occurrences)))
        item = Item(code, SIDE_WORDS.sub("", shown.type.Name or "").strip() or "-", same, shown)
        for m in members:
            if m.signature != signature:
                differs = _difference(signature, m.signature)
                item.notes.append(
                    f"{code or name}: {len(m.occurrences)} in {m.source} left out, same mark but {differs}"
                )
        if not code:
            here = next((m.type for m in members if m.file == sources[0][1]), None)
            if here is not None:
                item.unmarked = here.id()
            else:
                item.notes.append(f"{name} in {shown.source}: no type mark (littera)")
        items.append(item)
    return sorted(items, key=lambda i: (layout.natural_key(i.littera or "~"), i.name))


def left_out(sources: list[tuple[str, object]], kind: str) -> list[str]:
    """Doors and windows no figure stands for: without a type."""
    found = Counter()
    ifc_class, name = ("IfcDoor", "Doors") if kind == "DOORS" else ("IfcWindow", "Windows")
    for source, file, *_mirrored in sources:
        found[source] += sum(ue.get_type(e) is None for e in file.by_type(ifc_class))
    return [f"{name} without a type in {source}, not shown: {n}" for source, n in found.items() if n]


def _difference(shown: tuple, other: tuple) -> str:
    if shown[:2] != other[:2]:
        return f"{other[0]:.0f} x {other[1]:.0f} instead of {shown[0]:.0f} x {shown[1]:.0f} mm"
    names = ("fire rating", "sound rating", "security rating")
    return ", ".join(f"{n} {b or '-'} instead of {a or '-'}" for n, a, b in zip(names, shown[2:], other[2:]) if a != b)


# ---------------------------------------------------------------- the wall around it


def wall_of(occurrence):
    for rel in getattr(occurrence, "FillsVoids", None) or ():
        for voids in getattr(rel.RelatingOpeningElement, "VoidsElements", None) or ():
            return voids.RelatingBuildingElement
    return None


def wall_faces(member: Member) -> list[float]:
    """Where the most common wall's faces and layer lines run across the opening: y in the type's own axes, metres."""
    return sorted(wall_lines(member))


def outside_ahead(member: Member) -> bool | None:
    """Whether outside is towards the type's own +y, the way a door opens: an outer wall's first layer is its outside.
    None: no wall tells."""
    lines = wall_lines(member)
    return lines[0] > lines[-1] if lines else None


def wall_lines(member: Member) -> list[float]:
    """The same from the wall's first layer to its last."""
    scale = ifcopenshell.util.unit.calculate_unit_scale(member.file)
    found = Counter()
    for o in member.occurrences[:50]:
        wall = wall_of(o)
        usage = ue.get_material(wall, should_skip_usage=False) if wall is not None else None
        if usage is None or not usage.is_a("IfcMaterialLayerSetUsage") or usage.LayerSetDirection != "AXIS2":
            continue
        y = usage.OffsetFromReferenceLine or 0.0
        sign = -1.0 if usage.DirectionSense == "NEGATIVE" else 1.0
        lines = [y]
        for layer in usage.ForLayerSet.MaterialLayers:
            lines.append(lines[-1] + sign * layer.LayerThickness)
        place = [ifcopenshell.util.placement.get_local_placement(e.ObjectPlacement) for e in (o, wall)]
        into = np.linalg.inv(place[0]) @ place[1]
        if abs(into[1, 1]) < 0.99:  # an oblique or curved wall
            continue
        found[tuple(round(float(into[1, 3] + into[1, 1] * v) * scale, 4) for v in lines)] += 1
    return list(found.most_common(1)[0][0]) if found else []


# ---------------------------------------------------------------- the table


def columns(table: str) -> list[tuple[str, float]]:
    from bonsai.bim.module.uppstallning import choices

    return [(heading, width) for heading, width, _n in choices.columns(table)]


def _settings(psets: dict) -> dict:
    """Bonsai's own door and window settings, mm."""
    data = (psets.get("BBIM_Door") or psets.get("BBIM_Window") or {}).get("Data")
    try:
        return json.loads(data).get("lining_properties", {}) if data else {}
    except ValueError:
        return {}


def frame_depth(m: Member) -> float:
    """Of one of our own doors, metres; 0 when it isn't known."""
    return (_settings(ue.get_psets(m.type)).get("lining_depth") or 0.0) / 1000.0


LIGHTS = ("", "en", "två", "tre")
OPENS = {"TOP": "Överkantshängt", "BOTTOM": "Underkantshängt", "TILT_LEFT": "Dreh-kipp", "TILT_RIGHT": "Dreh-kipp"}


def sort_of(m: Member) -> str:
    """What sort it is in words, when nobody has written it: from how a window opens, else from the BIP code."""
    from bonsai.bim.module.health.littera_bip import BIP_OPENING_CODES

    mark = littera_logic.littera_of(m.type)
    code = BIP_OPENING_CODES.get(layout.group_of(mark), "")
    if is_door(m.type):
        return code
    opening = window_leaves.opening_of(m.type)
    if opening is None:  # its name without the mark and the size in modules, which have their own columns
        name = SIDE_WORDS.sub("", m.type.Name or "").replace(mark, "", 1)
        parts = getattr(m.type, "PartitioningType", None) or getattr(m.type, "OperationType", None) or ""
        many = next((n for n, word in enumerate(("SINGLE", "DOUBLE", "TRIPLE"), 1) if parts.startswith(word)), 0)
        if many and re.search(r"\bfast\b", name, re.IGNORECASE):
            return f"Fast {LIGHTS[many]}luftsfönster"
        return re.sub(r"\b\d+\s?x\s?\d+\b", "", name).strip(" ,-") or code
    opened = [light for light in opening.lights if light != "FIXED"]
    way = f"{OPENS.get(opened[0], 'Sidhängt')} {'utåt' if opening.outwards else 'inåt'}gående" if opened else "Fast"
    return f"{way} {LIGHTS[min(3, len(opening.lights))]}luftsfönster"


PAINT = re.compile(r"\bRAL\s?\d{4}\b|\bNCS\s(?:S\s)?\d{4}-[A-Z0-9]+\b")


def paint_of(m: Member) -> str:
    """The colour codes in the names of its materials and their styles: RAL 8028 / NCS S 8010-Y30R."""
    names = []
    for material in ue.get_materials(m.type) or [x for o in m.occurrences[:1] for x in ue.get_materials(o)]:
        names.append(material.Name or "")
        names += [style.Name or "" for style in ue.get_styles(material)]
    return " / ".join(dict.fromkeys(code for name in names for code in PAINT.findall(name)))


def codes_of(m: Member) -> list[str]:
    """DA, DS, M or PS for a door that opens or closes by itself: what is written, else what IFC says of it."""
    for pset in ue.get_psets(m.type).values():
        if text := text_of(pset.get("DA/DS/M")):
            return [text]
    common = ue.get_pset(m.type, "Pset_DoorCommon") or {}
    return ["DA"] if common.get("HasDrive") is True else ["DS"] if common.get("SelfClosing") is True else []


def fire_of(m: Member) -> str:
    psets = ue.get_psets(m.type).values()
    return next((t for n in looks.FIRE for p in psets if (t := text_of(p.get(n)))), "")


def _said(m: Member, names: tuple):
    """The first of these properties that has a value, on the type."""
    psets = ue.get_psets(m.type).values()
    return next((p[n] for n in names for p in psets if p.get(n) not in (None, "")), None)


def _numbers(value) -> list[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return [float(value)]
    return [float(n.replace(",", ".")) for n in re.findall(r"\d+(?:[.,]\d+)?", str(value))]


def gap_of(m: Member) -> tuple[float, float]:
    """(at each side, over the frame) in mm: the room for fitting it in the opening. 0 when nobody has said."""
    found = [n for n in _numbers(_said(m, looks.GAP)) if n < 100.0]
    return (found[0], found[-1]) if found else (0.0, 0.0)


def cover_of(m: Member) -> float:
    """The metal plate over the frame of one of our own doors, mm. It is part of the shape but not of the opening."""
    data = (ue.get_pset(m.type, "BBIM_Door") or {}).get("Data")
    try:
        return float(json.loads(data).get("cover_above") or 0.0) if data else 0.0
    except ValueError:
        return 0.0


def opening_height(m: Member) -> float:
    """mm, without the plate over the frame."""
    cover = cover_of(m)
    return m.height - cover + gap_of(m)[1] if cover else m.height


def hung_of(m: Member) -> str:
    """BOTTOM or TOP for a hatch that is said to have its hinges there, else "" """
    text = str(_said(m, looks.HUNG) or "").lower()
    return "BOTTOM" if "underkant" in text else "TOP" if "överkant" in text else ""


KICK_HEIGHT = 250.0  # mm over the floor, when it only says that there is one
_NO_KICK = re.compile(r"\b(ej|inte|icke|utan|ingen)\s+sparkplåt", re.IGNORECASE)


def kick_plate_of(m: Member) -> float:
    """The upper edge of the kick plate over the floor in mm, 0 without one: what the type says, else what its remarks
    say."""
    said = _said(m, looks.KICK)
    if said is not None:
        if isinstance(said, bool) or str(said).strip().lower() in ("ja", "nej", "yes", "no"):
            return KICK_HEIGHT if said is True or str(said).strip().lower() in ("ja", "yes") else 0.0
        found = _numbers(said)
        return found[0] if found else KICK_HEIGHT
    remarks = str(_said(m, looks.REMARK) or "")
    return KICK_HEIGHT if "sparkplåt" in _NO_KICK.sub("", remarks).lower() else 0.0


def lock_of(m: Member) -> str:
    """CYLINDER (over the handle), TURN (a toilet's, under it) or "" when nothing is said."""
    text = str(_said(m, looks.LOCK) or "").lower()
    return "CYLINDER" if "cylinder" in text else "TURN" if re.search(r"\bwc\b|vred", text) else ""


def description_of(item: Item) -> str:
    """What stands in italics under a door, and in the table: the type's own words, else its name."""
    psets = ue.get_psets(item.shown.type).values()
    return next((t for n in looks.TELL for p in psets if (t := text_of(p.get(n)))), "") or item.name


def _decimals(value, least: int) -> str:
    """1,0 and 0,69: a zero at the end is part of what the figure says."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return text_of(value)
    text = f"{value:.3f}".rstrip("0")
    whole, _, rest = text.partition(".")
    return f"{whole},{rest.ljust(least, '0')}"


SAID = {"Dörrautomatik": "DÖRRAUTOMATIK", "Dörrstängare": "DÖRRSTÄNGARE"}  # for "yes"
DECIMALS = {"U-värde": 1, "Lt-värde": 2, "G-värde": 2}


def values(item: Item, table: str) -> list[str]:
    m = item.shown
    psets = ue.get_psets(m.type)
    lining = _settings(psets)
    hands = Counter() if hung_of(m) else item.hands
    by_hand = f"{hands[door_core.RIGHT]}H/{hands[door_core.LEFT]}V" if hands else ""
    known = {
        "Type": item.name,
        "Sort/typ": m.type.Description or sort_of(m),
        "Beskrivning": item.name,
        "Littera": item.littera,
        "Antal": str(item.count),
        "Antal H/V": by_hand if sum(hands.values()) == item.count else str(item.count),
        "Bredd": f"{m.width:.0f}",
        "Höjd": f"{opening_height(m):.0f}",
        "Bröstning": "" if layout.group_of(item.littera) in looks.ROOF else f"{m.sill:.0f}",
        "H/V": by_hand,
        "Kulör": (paint := paint_of(m)),
        "Utvändig kulör": paint,
        "DA/DS/M": " ".join(codes_of(m)),
    }
    if is_door(m.type):
        faces = wall_faces(m)
        known["Väggtjocklek"] = f"{abs(faces[-1] - faces[0]) * 1000:.0f}" if faces else ""
        known["Karmdjup"] = f"{lining['lining_depth']:.0f}" if lining.get("lining_depth") else ""
        known["Tröskel"] = f"{lining['threshold_thickness']:.0f} mm" if lining.get("threshold_thickness") else ""
    from bonsai.bim.module.uppstallning import choices

    out = []
    for heading, _w, names in choices.columns(table):
        found = next((p[n] for n in names for p in psets.values() if p.get(n) not in (None, "")), None)
        if found is True and heading in SAID:
            text = SAID[heading]
        else:
            text = _decimals(found, DECIMALS[heading]) if heading in DECIMALS else text_of(found)
        out.append(text or known.get(heading, ""))
    return out
