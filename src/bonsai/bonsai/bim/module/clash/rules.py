# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin / diana-bonsai-fork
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

"""Clash rules (fork bolt-on): which elements take part, which clashes are ignored, and which
overlaps are the same element modelled twice.

The rules are written in Bonsai's own query language, ``ifcopenshell.util.selector`` (the same
text the Search panel, upstream ifcclash and IDS-like filters use), e.g.::

    IfcWall, Pset_WallCommon.LoadBearing=TRUE
    IfcFlowSegment, BIP.Diameter<25
    IfcCovering, PredefinedType=INSULATION
    BIP.SystemName=/LB.*/

Links are not loaded as IFC in Blender, so a query is answered from the link's cache database
(``<file>.ifc.cache.sqlite``, written when the link is loaded): classes, Name, Description,
PredefinedType, GlobalId, type name, materials, storey (location) and every property, with the
type's properties inherited as upstream does. A query that asks for something the cache doesn't hold
(another attribute such as ObjectType or Tag, classification, group, parent, query:) is answered
by opening the IFC file itself with the upstream code - exact, but slow for big files; the run log
says so. Both paths use the upstream grammar and the upstream comparison code, so a query means the
same here as in the Search panel.
"""

from __future__ import annotations

import os
import re
import sqlite3
import time
from collections.abc import Callable, Iterable
from typing import Optional

import ifcopenshell
import ifcopenshell.util.selector as selector

# Facets the cache database can answer. Everything else opens the IFC.
CACHE_FACETS = {"instance", "entity", "attribute", "type", "material", "property", "location"}
CACHE_ATTRIBUTES = {"Name", "Description", "PredefinedType", "GlobalId"}

EXAMPLE = "IfcWall, Pset_WallCommon.LoadBearing=TRUE"


class RuleError(Exception):
    """A rule that can't be used: the message is meant for the user."""


# ----------------------------------------------------------------------------------------------
# Parsing and checking
# ----------------------------------------------------------------------------------------------

_check_cache: dict[str, str] = {}


def parse(query: str):
    try:
        return selector.filter_elements_grammar.parse(query)
    except Exception as e:  # lark errors
        column = getattr(e, "column", None)
        where = f" near character {column}" if column else ""
        raise RuleError(
            f"'{query}' is not a valid query{where}. Write it like the Search panel does, e.g. {EXAMPLE}"
        ) from None


def check_query(query: str) -> str:
    """ "" if the query can be used, else a sentence saying what is wrong. Cached (UI draw calls it)."""
    query = (query or "").strip()
    if not query:
        return ""
    if query not in _check_cache:
        if len(_check_cache) > 500:
            _check_cache.clear()
        try:
            parse(query)
            _check_cache[query] = ""
        except RuleError as e:
            _check_cache[query] = str(e)
    return _check_cache[query]


def needs_ifc(query: str) -> str:
    """Why this query can't be answered from the link cache ("" when it can)."""
    tree = parse(query)
    for sub in tree.iter_subtrees():
        if sub.data == "facet":
            facet = sub.children[0].data
            if facet not in CACHE_FACETS:
                return f"it uses '{facet}'"
        elif sub.data == "attribute":
            name = sub.children[0].children[0].value
            if name not in CACHE_ATTRIBUTES:
                return f"it uses the attribute {name}"
    return ""


# ----------------------------------------------------------------------------------------------
# Answering a query from a link's cache database
# ----------------------------------------------------------------------------------------------


_INT = re.compile(r"^[+-]?\d+$")
_FLOAT = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")


def _typed(value: Optional[str]):
    """The cache stores every property value as text: turn it back into what IfcOpenShell returns
    (bool, int, float or str), so comparisons like Diameter<25 or LoadBearing=TRUE work."""
    if value is None:
        return None
    if value == "True":
        return True
    if value == "False":
        return False
    if _INT.match(value):
        return int(value)
    if _FLOAT.match(value):
        try:
            return float(value)
        except ValueError:
            return value
    return value


def ifc_schema(ifc_path: str) -> str:
    """FILE_SCHEMA from the IFC header (first few KB), IFC4 if it can't be read."""
    try:
        with open(ifc_path, "rb") as f:
            head = f.read(16384).decode("latin-1", "replace")
        if m := re.search(r"FILE_SCHEMA\s*\(\s*\(\s*'([A-Za-z0-9_]+)'", head):
            name = m.group(1).upper()
            for known in ("IFC4X3", "IFC4", "IFC2X3"):
                if name.startswith(known):
                    return known
    except OSError:
        pass
    return "IFC4"


class LinkDB:
    """One link's cache database, read only as far as the queries need."""

    def __init__(self, ifc_path: str) -> None:
        self.ifc_path = ifc_path
        self.sqlite_path = ifc_path + ".cache.sqlite"
        self.schema = ifc_schema(ifc_path)
        self._con = sqlite3.connect(f"file:{self.sqlite_path}?mode=ro", uri=True)
        rows = self._con.execute("SELECT id, global_id, ifc_class, predefined_type, name, description FROM elements")
        self.guid: dict[int, str] = {}
        self.ifc_class: dict[int, str] = {}
        self.attrs: dict[int, tuple] = {}  # id -> (Name, Description, PredefinedType)
        self.by_guid: dict[str, int] = {}
        for i, guid, ifc_class, predefined, name, description in rows:
            self.guid[i] = guid or ""
            self.ifc_class[i] = ifc_class or ""
            self.attrs[i] = (name, description, predefined)
            if guid:
                self.by_guid[guid] = i
        self.type_of: dict[int, int] = {
            a: b
            for a, b in self._con.execute("SELECT from_id, to_id FROM relationships WHERE type='IfcRelDefinesByType'")
        }
        self._props: dict[tuple, dict[int, dict[str, dict]]] = {}
        self._subtypes: dict[str, set[str]] = {}
        self._all: Optional[set[int]] = None
        self._types: Optional[set[int]] = None

    def close(self) -> None:
        try:
            self._con.close()
        except Exception:
            pass

    def all_ids(self) -> set[int]:
        """What upstream starts a query from: every product and product type."""
        if self._all is None:
            classes = self.subclasses("IfcProduct") | self.subclasses("IfcTypeProduct")
            self._all = {i for i, c in self.ifc_class.items() if c in classes}
        return self._all

    def element_type(self, i: int):
        """The element's type's id; a type is its own type (as ifcopenshell.util.element.get_type)."""
        if (t := self.type_of.get(i)) is not None:
            return t
        if self._types is None:
            classes = self.subclasses("IfcTypeObject")
            self._types = {j for j, c in self.ifc_class.items() if c in classes}
        return i if i in self._types else None

    def subclasses(self, ifc_class: str) -> set[str]:
        """The classes present in this file that are ifc_class or one of its subtypes."""
        key = ifc_class.lower()
        if key in self._subtypes:
            return self._subtypes[key]
        found = set()
        try:
            schema = ifcopenshell.schema_by_name(self.schema)
        except Exception:
            schema = None
        for present in set(self.ifc_class.values()):
            if present.lower() == key:
                found.add(present)
                continue
            if schema is None:
                continue
            try:
                decl = schema.declaration_by_name(present)
            except Exception:
                continue
            while decl is not None and hasattr(decl, "supertype"):
                decl = decl.supertype()
                if decl is not None and decl.name().lower() == key:
                    found.add(present)
                    break
        self._subtypes[key] = found
        return found

    def props(self, pset, prop) -> dict[int, dict[str, dict]]:
        """{element id: {pset name: {prop name: value}}} for the rows a property facet needs. Plain
        names are looked up by SQL; regular expressions are matched here."""
        key = (
            pset.pattern if isinstance(pset, re.Pattern) else pset,
            prop.pattern if isinstance(prop, re.Pattern) else prop,
        )
        if key in self._props:
            return self._props[key]
        where, args = [], []
        if isinstance(pset, str):
            where.append("set_name = ?")
            args.append(pset)
        if isinstance(prop, str):
            where.append("name = ?")
            args.append(prop)
        sql = "SELECT element_id, set_name, name, value FROM properties"
        if where:
            sql += " WHERE " + " AND ".join(where)
        out: dict[int, dict[str, dict]] = {}
        for element_id, set_name, name, value in self._con.execute(sql, args):
            if isinstance(pset, re.Pattern) and not pset.match(set_name or ""):
                continue
            if isinstance(prop, re.Pattern) and not prop.match(name or ""):
                continue
            out.setdefault(element_id, {}).setdefault(set_name, {})[name] = _typed(value)
        self._props[key] = out
        return out

    def psets(self, element_id: int, pset, prop) -> dict[str, dict]:
        """An element's psets for a facet, its type's inherited underneath (occurrence values win),
        like ifcopenshell.util.element.get_psets."""
        rows = self.props(pset, prop)
        own = rows.get(element_id)
        type_id = self.type_of.get(element_id)
        inherited = rows.get(type_id) if type_id is not None else None
        if not inherited:
            return own or {}
        merged = {name: dict(values) for name, values in inherited.items()}
        for name, values in (own or {}).items():
            merged.setdefault(name, {}).update(values)
        return merged


class _CacheFacetTransformer(selector.FacetTransformer):
    """The upstream selector, with element ids of a LinkDB in place of IFC entities. Grammar,
    comparison operators and value comparison are upstream's; only the look-ups differ."""

    def __init__(self, db: LinkDB) -> None:
        super().__init__(None, None)
        self.db = db

    def add_default_elements(self):
        if self.has_additive_facet_in_current_list:
            return
        self.has_additive_facet_in_current_list = True
        self.elements.update(self.db.all_ids())

    def instance(self, args):
        self.has_additive_facet_in_current_list = True
        if args[0].data == "globalid":
            if (i := self.db.by_guid.get(args[0].children[0].value)) is not None:
                self.elements.add(i)
        else:
            if (i := self.db.by_guid.get(args[1].children[0].value)) is not None:
                self.elements.discard(i)

    def entity(self, args):
        self.has_additive_facet_in_current_list = True
        negate = args[0].data != "ifc_class"
        classes = self.db.subclasses((args[1] if negate else args[0]).children[0].value)
        ids = {i for i, c in self.db.ifc_class.items() if c in classes}
        if negate:
            self.elements -= ids
        else:
            self.elements |= ids

    def attribute(self, args):
        name, comparison, value = args
        name = name.children[0].value
        db = self.db

        def get(i: int):
            if name == "GlobalId":
                return db.guid[i]
            attrs = db.attrs[i]
            if name == "Name":
                return attrs[0]
            if name == "Description":
                return attrs[1]
            return attrs[2]  # PredefinedType (as get_predefined_type: own, else the type's)

        self.add_default_elements()
        self.elements = {i for i in self.elements if self.compare(get(i), comparison, value)}

    def type(self, args):
        comparison, value = args
        db = self.db

        def matches(i: int) -> bool:
            t = db.element_type(i)
            name = db.attrs[t][0] if t is not None else None
            guid = db.guid[t] if t is not None else None
            return self.compare(name, comparison, value) or self.compare(guid, comparison, value)

        self.add_default_elements()
        self.elements = {i for i in self.elements if matches(i)}

    def material(self, args):
        comparison, value = args
        db = self.db
        rows = db.props("IFC Material", re.compile(".*"))

        def names(i: int) -> list:
            data = (rows.get(i) or {}).get("IFC Material")
            if not data and (t := db.type_of.get(i)) is not None:
                data = (rows.get(t) or {}).get("IFC Material")
            if not data:
                return []
            out = []
            if data.get("Class") == "IfcMaterial" and data.get("Name") is not None:
                out.append(data["Name"])
            for key, v in data.items():
                if v is None:
                    continue
                if key.endswith(" Material") or key.endswith(" Category"):
                    out.append(v)
                elif key.startswith("Material ") and key.endswith(" Name"):
                    out.append(v)
            return [str(v) for v in out]

        def matches(i: int) -> bool:
            values = names(i)
            if not values:
                return self.compare(None, comparison, value)
            result = any(
                self.compare(v, "=", value) if comparison in ("=", "!=") else self.compare(v, comparison, value)
                for v in values
            )
            return (not result) if comparison == "!=" else result

        self.add_default_elements()
        self.elements = {i for i in self.elements if matches(i)}

    def property(self, args):
        pset, prop, comparison, value = args
        db = self.db

        def matches(i: int) -> bool:
            psets = db.psets(i, pset, prop)
            if isinstance(pset, str):
                data = psets.get(pset)
                if data:
                    if isinstance(prop, str):
                        if prop in data:
                            return self.compare(data[prop], comparison, value)
                    else:
                        for name, v in data.items():
                            if prop.match(name):
                                return self.compare(v, comparison, value)
            else:
                for set_name, data in psets.items():
                    if not pset.match(set_name):
                        continue
                    if isinstance(prop, str):
                        if data.get(prop) is not None:
                            return self.compare(data[prop], comparison, value)
                    else:
                        for name, v in data.items():
                            if prop.match(name):
                                return self.compare(v, comparison, value)
            return self.compare(None, comparison, value)

        self.add_default_elements()
        self.elements = {i for i in self.elements if matches(i)}

    def location(self, args):
        comparison, value = args
        rows = self.db.props("IFC Spatial Container", "Name")

        def matches(i: int) -> bool:
            name = ((rows.get(i) or {}).get("IFC Spatial Container") or {}).get("Name")
            if name is None:
                return self.compare(None, comparison, value)
            result = self.compare(name, "=", value)
            return result if comparison == "=" else not result

        self.add_default_elements()
        self.elements = {i for i in self.elements if matches(i)}

    def compare(self, element_value, comparison, value) -> bool:
        # A regular expression against a number (e.g. Diameter=/1.*/): match its text, rather than
        # the error upstream would raise.
        if isinstance(value, re.Pattern) and element_value is not None and not isinstance(element_value, str):
            element_value = str(element_value)
        return super().compare(element_value, comparison, value)


# ----------------------------------------------------------------------------------------------
# A run's query cache
# ----------------------------------------------------------------------------------------------


class QueryCache:
    """Answers queries for the files of one clash run, each file's database or IFC opened once.
    `notes` collects what the user should know (an IFC had to be opened, a file has no cache)."""

    def __init__(self, log: Optional[Callable[[str], None]] = None) -> None:
        self._dbs: dict[str, Optional[LinkDB]] = {}
        self._ifcs: dict[str, ifcopenshell.file] = {}
        self._results: dict[tuple[str, str], set[str]] = {}
        self.notes: list[str] = []
        self.seconds = 0.0
        self._log = log or (lambda msg: None)

    def close(self) -> None:
        for db in self._dbs.values():
            if db is not None:
                db.close()
        self._dbs.clear()
        self._ifcs.clear()  # big files: let the memory go as soon as the run is done

    def _db(self, ifc_path: str) -> Optional[LinkDB]:
        if ifc_path not in self._dbs:
            db = None
            if os.path.isfile(ifc_path + ".cache.sqlite"):
                try:
                    db = LinkDB(ifc_path)
                except sqlite3.Error as e:
                    self._log(f"  Rules: can't read {os.path.basename(ifc_path)}.cache.sqlite ({e})")
            self._dbs[ifc_path] = db
        return self._dbs[ifc_path]

    def _ifc(self, ifc_path: str) -> ifcopenshell.file:
        if ifc_path not in self._ifcs:
            t = time.perf_counter()
            self._ifcs[ifc_path] = ifcopenshell.open(ifc_path)
            self._log(f"  Rules: opened {os.path.basename(ifc_path)} in {time.perf_counter() - t:.1f} s")
        return self._ifcs[ifc_path]

    def matching(self, ifc_path: str, query: str) -> set[str]:
        """GlobalIds of the elements of one file that match a query. Raises RuleError."""
        query = query.strip()
        key = (ifc_path, query)
        if key in self._results:
            return self._results[key]
        t = time.perf_counter()
        tree = parse(query)
        reason = needs_ifc(query)
        db = None if reason else self._db(ifc_path)
        if db is not None:
            transformer = _CacheFacetTransformer(db)
            transformer.transform(tree)
            guids = {db.guid[i] for i in transformer.get_results() if db.guid.get(i)}
        else:
            if not os.path.isfile(ifc_path):
                raise RuleError(f"The rule '{query}' can't be checked: {os.path.basename(ifc_path)} is not found.")
            why = reason or "the link has no cache database"
            note = (
                f"'{query}' was checked by opening {os.path.basename(ifc_path)} ({why}), which is slow for big files."
            )
            if note not in self.notes:
                self.notes.append(note)
            ifc = self._ifc(ifc_path)
            guids = {getattr(e, "GlobalId", None) for e in selector.filter_elements(ifc, query)} - {None}
        self.seconds += time.perf_counter() - t
        self._results[key] = guids
        return guids


def count_matching(ifc_paths: Iterable[str], query: str) -> tuple[int, int, list[str]]:
    """(matching, total elements, notes) over some files - for the panel's Check button."""
    cache = QueryCache()
    try:
        matched = total = 0
        for path in ifc_paths:
            guids = cache.matching(path, query)
            db = cache._db(path)
            if db is None:
                matched += len(guids)
                continue
            # Count what a clash can be about: physical elements, not storeys, types or openings
            classes = db.subclasses("IfcElement") - db.subclasses("IfcFeatureElement")
            elements = {db.guid[i] for i, c in db.ifc_class.items() if c in classes}
            matched += len(guids & elements)
            total += len(elements)
        return matched, total, cache.notes
    finally:
        cache.close()


# ----------------------------------------------------------------------------------------------
# Duplicates: the same element modelled twice (architect and structural engineer)
# ----------------------------------------------------------------------------------------------

# Classes that may be the same physical thing under another name in another discipline's model.
_DUPLICATE_FAMILIES = (
    {"IfcWall", "IfcWallStandardCase", "IfcWallElementedCase", "IfcCurtainWall"},
    {"IfcSlab", "IfcSlabStandardCase", "IfcSlabElementedCase", "IfcRoof"},
    {"IfcBeam", "IfcBeamStandardCase", "IfcMember", "IfcMemberStandardCase"},
    {"IfcColumn", "IfcColumnStandardCase"},
    {"IfcStair", "IfcStairFlight"},
    {"IfcRamp", "IfcRampFlight"},
    {"IfcFooting", "IfcPile"},
    {"IfcPlate", "IfcPlateStandardCase"},
    {"IfcDoor", "IfcDoorStandardCase"},
    {"IfcWindow", "IfcWindowStandardCase"},
)
_FAMILY_OF = {c: i for i, family in enumerate(_DUPLICATE_FAMILIES) for c in family}
# A structural or generic export often has walls and slabs as proxies: a proxy can be a copy of anything.
_ANY = {"IfcBuildingElementProxy"}
DEFAULT_MIN_OVERLAP = 0.9


def compatible_classes(class_a: str, class_b: str) -> bool:
    """Could these two be the same element modelled twice? Same class, the same family (IfcWall /
    IfcWallStandardCase, IfcBeam / IfcMember), or a proxy against anything. Unknown classes: no."""
    if not class_a or not class_b or "Unknown" in (class_a, class_b):
        return False
    if class_a == class_b or class_a in _ANY or class_b in _ANY:
        return True
    fa, fb = _FAMILY_OF.get(class_a), _FAMILY_OF.get(class_b)
    return fa is not None and fa == fb


def box_iou(min_a, max_a, min_b, max_b) -> float:
    """Overlap of two bounding boxes: shared volume / combined volume (1 = the same box)."""
    inter = vol_a = vol_b = 1.0
    for i in range(3):
        overlap = min(max_a[i], max_b[i]) - max(min_a[i], min_b[i])
        if overlap <= 0.0:
            return 0.0
        # Flat boxes (a face, a 2D element) get a millimetre of thickness instead of none
        inter *= max(overlap, 1e-3)
        vol_a *= max(max_a[i] - min_a[i], 1e-3)
        vol_b *= max(max_b[i] - min_b[i], 1e-3)
    return inter / (vol_a + vol_b - inter)


# ----------------------------------------------------------------------------------------------
# Presets for ignore rules
# ----------------------------------------------------------------------------------------------

IGNORE_PRESETS = {
    "SMALL_PIPES_WALLS": (
        "Small pipes (under 25 mm) through walls",
        "IfcFlowSegment, IfcPipeSegment, IfcFlowFitting, IfcPipeFitting, /.*/.Diameter<25",
        "IfcWall",
    ),
    "INSULATION": (
        "Pipe and duct insulation against anything",
        "IfcCovering, PredefinedType=INSULATION",
        "",
    ),
    "CUSTOM": ("New rule", "", ""),
}


def ignore_rule_problem(query_1: str, query_2: str) -> str:
    """Why an ignore rule can't be used ("" when it can)."""
    if not (query_1 or "").strip() and not (query_2 or "").strip():
        return "Both sides are empty: the rule would ignore every clash. Fill in at least one side."
    return check_query(query_1) or check_query(query_2)


def ruled_out_predicate(dropped: dict[str, set[str]], ignored_pairs: set[frozenset]) -> Callable[[dict], bool]:
    """For the clash history: was this earlier clash left out of the run by a rule (so it is neither
    resolved nor still open, just not checked)? `dropped`: per group, GlobalIds its filter removed.
    `ignored_pairs`: element pairs an ignore rule skipped."""

    def ruled_out(entry: dict) -> bool:
        a, b = entry.get("a_global_id"), entry.get("b_global_id")
        if frozenset((a, b)) in ignored_pairs:
            return True
        groups = (entry.get("pair") or "")[:2]
        for g in groups:
            if a in dropped.get(g, ()) or b in dropped.get(g, ()):
                return True
        return False

    return ruled_out


def matching_union(cache: QueryCache, paths: Iterable[str], query: str) -> Optional[set[str]]:
    """GlobalIds matching a query in any of the files, None for an empty query (= any element)."""
    query = (query or "").strip()
    if not query:
        return None
    out: set[str] = set()
    for path in paths:
        out |= cache.matching(path, query)
    return out


def describe(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"
