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
from bonsai.bim.module.rooms import door_core
from bonsai.bim.module.type_legend import logic as legend
from bonsai.bim.module.uppstallning import layout

CLASSES = {"DOORS": ("IfcDoorType", "IfcDoorStyle"), "WINDOWS": ("IfcWindowType", "IfcWindowStyle")}
COMMON = {"DOORS": "Pset_DoorCommon", "WINDOWS": "Pset_WindowCommon"}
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


def _members(file, source: str, kind: str, side: str) -> list[Member]:
    scale = ifcopenshell.util.unit.calculate_unit_scale(file) * 1000.0
    out = []
    in_use = legend._in_use(file, CLASSES[kind])
    for t, size, occurrences in ((t, *s) for t, all_ in in_use.items() for s in _by_size(all_, scale)):
        hands = Counter(h for o in occurrences if (h := door_core.door_hand(o, side))) if kind == "DOORS" else Counter()
        sill = _most([_sill(o, scale) for o in occurrences]) if kind == "WINDOWS" else 0.0
        common = ue.get_pset(t, COMMON[kind]) or {}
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
        found[tuple(sorted(round(float(into[1, 3] + into[1, 1] * v) * scale, 4) for v in lines))] += 1
    return list(found.most_common(1)[0][0]) if found else []


# ---------------------------------------------------------------- the table

# heading, width, property names to look for in any property set (the first that has a value)
DOOR_COLUMNS = (
    ("Type", 60.0, ()),
    ("Littera", 17.5, ()),
    ("Antal", 11.0, ()),
    ("H/V", 14.0, ()),
    ("Bredd", 12.0, ()),
    ("Höjd", 11.0, ()),
    ("Brandklass", 22.5, ("Brandklass", "FireRating")),
    ("Ljudklass", 18.5, ("Ljudklass", "AcousticRating")),
    ("Dörrbladstyp", 24.0, ("Dörrbladstyp",)),
    ("Karmdjup", 18.0, ("Karmdjup",)),
    ("Väggtjocklek", 22.0, ("Väggtjocklek",)),
    ("Tröskel", 24.0, ("Tröskel",)),
    ("DA/DS/M", 18.0, ("DA/DS/M",)),
    ("Dörrautomatik", 25.0, ("Dörrautomatik",)),
    ("Dörrstängare", 24.0, ("Dörrstängare", "SelfClosing")),
    ("Frångänglighet", 26.0, ("Frångänglighet", "FireExit")),
    ("Kortläsare", 20.0, ("Kortläsare",)),
    ("Skyddsklass", 22.0, ("Skyddsklass", "SecurityRating")),
    ("Beslagskod", 20.0, ("Beslagskod",)),
    ("Kulör dörrblad", 30.0, ("Kulör dörrblad",)),
    ("Kulör foder", 24.0, ("Kulör foder", "Kulör karm")),
    ("Övrigt", 60.0, ("Övrigt",)),
)
WINDOW_COLUMNS = (
    ("Type", 90.0, ()),
    ("Littera", 20.0, ()),
    ("Antal", 14.0, ()),
    ("Bredd", 16.0, ()),
    ("Höjd", 16.0, ()),
    ("Bröstning", 20.0, ()),
    ("Utförande", 70.0, ("Utförande",)),
    ("Glas", 50.0, ("Glas", "GlazingType")),
    ("U-värde", 18.0, ("U-värde", "ThermalTransmittance")),
    ("Ljudklass", 30.0, ("Ljudklass", "AcousticRating")),
    ("Brandklass", 30.0, ("Brandklass", "FireRating")),
    ("Skyddsklass", 30.0, ("Skyddsklass", "SecurityRating")),
    ("Övrigt", 100.0, ("Övrigt",)),
)


def columns(kind: str) -> list[tuple[str, float]]:
    from bonsai.bim.module.uppstallning import choices

    return [(heading, width) for heading, width, _n in choices.columns(kind)]


def _settings(psets: dict) -> dict:
    """Bonsai's own door and window settings, mm."""
    data = (psets.get("BBIM_Door") or psets.get("BBIM_Window") or {}).get("Data")
    try:
        return json.loads(data).get("lining_properties", {}) if data else {}
    except ValueError:
        return {}


def values(item: Item, kind: str) -> list[str]:
    m = item.shown
    psets = ue.get_psets(m.type)
    lining = _settings(psets)
    known = {
        "Type": item.name,
        "Littera": item.littera,
        "Antal": str(item.count),
        "Bredd": f"{m.width:.0f}",
        "Höjd": f"{m.height:.0f}",
        "Bröstning": f"{m.sill:.0f}",
        "H/V": f"{item.hands[door_core.RIGHT]}h/{item.hands[door_core.LEFT]}v" if item.hands else "",
        "Övrigt": m.type.Description or "",
    }
    if kind == "DOORS":
        faces = wall_faces(m)
        known["Väggtjocklek"] = f"{(faces[-1] - faces[0]) * 1000:.0f}" if faces else ""
        known["Karmdjup"] = f"{lining['lining_depth']:.0f}" if lining.get("lining_depth") else ""
        known["Tröskel"] = f"{lining['threshold_thickness']:.0f} mm" if lining.get("threshold_thickness") else ""
    from bonsai.bim.module.uppstallning import choices

    out = []
    for heading, _w, names in choices.columns(kind):
        found = (text_of(p[n]) for n in names for p in psets.values() if p.get(n) not in (None, ""))
        out.append(next(found, "") or known.get(heading, ""))
    return out
