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

"""Clash rules in the clash panel (fork bolt-on): the operators and drawing for group "Where"
queries, ignore rules, the duplicate check and the Clashes / Duplicates list switch. The rule
logic itself is in rules.py (no Blender data there, so it can be tested alone).

None of this changes IFC data: the rules are clash set settings, stored with the clash set like its
group files and clearances, so they are plain Blender operators with undo.

Targets: a rule text field is named by a string, "group:<letter>" for a group's Where query, or
"ignore:<index>:a" / "ignore:<index>:b" for one side of an ignore rule.
"""

from __future__ import annotations

import os
import re
import sqlite3
from typing import TYPE_CHECKING, Union

import bpy

import bonsai.tool as tool
from bonsai.bim.module.clash import history as clash_history
from bonsai.bim.module.clash import rules

if TYPE_CHECKING:
    from bonsai.bim.module.clash.prop import ClashSet


# ----------------------------------------------------------------------------------------------
# Targets
# ----------------------------------------------------------------------------------------------


def _active_set() -> Union[ClashSet, None]:
    return tool.Clash.get_clash_props().active_clash_set


def _target_owner(clash_set: ClashSet, target: str):
    """(property group, property name) of a target's query text, or (None, "")."""
    parts = target.split(":")
    try:
        if parts[0] == "group" and parts[1] in tool.Clash.CLASH_SOURCE_GROUP_LITERALS:
            return clash_set.get_group_rule(parts[1]), "query"
        if parts[0] == "ignore":
            rule = clash_set.ignore_rules[int(parts[1])]
            return rule, "query_a" if parts[2] == "a" else "query_b"
    except (IndexError, ValueError):
        pass
    return None, ""


def _target_files(clash_set: ClashSet, target: str) -> list[str]:
    """The IFC files a target's query is about: the group's, or every file of the set."""
    groups = [target.split(":")[1]] if target.startswith("group:") else tool.Clash.CLASH_SOURCE_GROUP_LITERALS
    paths = []
    for g in groups:
        for source in clash_set.get_clash_sources_group(g):
            if source.name:
                path = os.path.normpath(bpy.path.abspath(source.name))
                if path not in paths:
                    paths.append(path)
    return paths


def _target_label(target: str) -> str:
    parts = target.split(":")
    if parts[0] == "group":
        return f"Group {parts[1].upper()}"
    return f"ignore rule {int(parts[1]) + 1}, side {'1' if parts[-1] == 'a' else '2'}"


# ----------------------------------------------------------------------------------------------
# What the files hold: properties and their values (for picking instead of typing)
# ----------------------------------------------------------------------------------------------

# Pseudo keys besides "Pset.Property"
KEY_CLASS = "@class"
KEY_ATTRIBUTES = {"@Name": "Name", "@Description": "Description", "@PredefinedType": "PredefinedType"}
KEY_TYPE = "@type"
KEY_MATERIAL = "@material"
KEY_LOCATION = "@location"
KEY_LABELS = {
    KEY_CLASS: "IFC Class",
    "@Name": "Name",
    "@Description": "Description",
    "@PredefinedType": "Predefined Type",
    KEY_TYPE: "Type Name",
    KEY_MATERIAL: "Material",
    KEY_LOCATION: "Storey (spatial container)",
}
_SEP = "\x1f"  # between pset and property name in an enum identifier


def _connect(ifc_path: str):
    db = ifc_path + ".cache.sqlite"
    if not os.path.isfile(db):
        return None
    try:
        return sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    except sqlite3.Error:
        return None


class _KeyCache:
    key: tuple = ()
    items: list = []


def _property_keys(paths: list[str]) -> list[tuple[str, str, int]]:
    """(identifier, label, element count) of every property found in the files, most used first,
    after the attribute keys. Cached per files and their cache dates."""
    stamp = tuple(
        (p, os.path.getmtime(p + ".cache.sqlite") if os.path.isfile(p + ".cache.sqlite") else 0) for p in paths
    )
    if _KeyCache.key == stamp:
        return _KeyCache.items
    counts: dict[tuple[str, str], int] = {}
    for path in paths:
        if (con := _connect(path)) is None:
            continue
        try:
            for set_name, name, n in con.execute(
                "SELECT set_name, name, COUNT(*) FROM properties GROUP BY set_name, name"
            ):
                if set_name in ("IFC Material", "IFC Spatial Container"):
                    continue  # offered as Material / Storey instead
                counts[(set_name, name)] = counts.get((set_name, name), 0) + n
        finally:
            con.close()
    items = [(k, label, 0) for k, label in KEY_LABELS.items()]
    for (set_name, name), n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        items.append((f"{set_name}{_SEP}{name}", f"{set_name}.{name}", n))
    _KeyCache.key, _KeyCache.items = stamp, items
    return items


def _values(paths: list[str], key: str, limit: int = 300) -> list[tuple[str, int]]:
    """(value, element count) found in the files for a key, most used first."""
    counts: dict[str, int] = {}
    for path in paths:
        if (con := _connect(path)) is None:
            continue
        try:
            if key == KEY_CLASS:
                sql, args = "SELECT ifc_class, COUNT(*) FROM elements GROUP BY ifc_class", ()
            elif key in KEY_ATTRIBUTES:
                column = {"Name": "name", "Description": "description", "PredefinedType": "predefined_type"}[
                    KEY_ATTRIBUTES[key]
                ]
                sql, args = f"SELECT {column}, COUNT(*) FROM elements GROUP BY {column}", ()
            elif key == KEY_TYPE:
                sql = (
                    "SELECT t.name, COUNT(*) FROM relationships r JOIN elements t ON t.id = r.to_id "
                    "WHERE r.type = 'IfcRelDefinesByType' GROUP BY t.name"
                )
                args = ()
            elif key == KEY_MATERIAL:
                sql = (
                    "SELECT value, COUNT(*) FROM properties WHERE set_name = 'IFC Material' AND "
                    "(name LIKE '% Material' OR (name LIKE 'Material % Name') OR name = 'Name') GROUP BY value"
                )
                args = ()
            elif key == KEY_LOCATION:
                sql = (
                    "SELECT value, COUNT(*) FROM properties WHERE set_name = 'IFC Spatial Container' "
                    "AND name = 'Name' GROUP BY value"
                )
                args = ()
            else:
                set_name, _, name = key.partition(_SEP)
                sql = "SELECT value, COUNT(*) FROM properties WHERE set_name = ? AND name = ? GROUP BY value"
                args = (set_name, name)
            for value, n in con.execute(sql, args):
                if value is None or value == "":
                    continue
                if key == KEY_CLASS and (value.endswith(("Type", "Style")) or value in _NOT_ELEMENTS):
                    continue
                counts[str(value)] = counts.get(str(value), 0) + n
        except sqlite3.Error:
            pass
        finally:
            con.close()
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]


_NOT_ELEMENTS = {"IfcProject", "IfcSite", "IfcBuilding", "IfcBuildingStorey", "IfcGroup", "IfcSystem", "IfcZone"}


# ----------------------------------------------------------------------------------------------
# Writing a condition in the query language
# ----------------------------------------------------------------------------------------------

_UNQUOTED = re.compile(r"^[^,.=><*!\s\"/+()]+$")
_DECIMAL = re.compile(r"^[+-]?(\d+\.\d+|\.\d+)$")


def _quote(text: str) -> str:
    if _UNQUOTED.match(text):
        return text
    return '"' + text.replace('"', '\\"') + '"'


def format_value(value: str) -> str:
    if value in ("True", "False"):
        return value.upper()
    if _DECIMAL.match(value):
        return value
    return _quote(value)


def format_condition(key: str, comparison: str, value: str, is_pattern: bool = False) -> str:
    """One condition, e.g. Pset_WallCommon.LoadBearing=TRUE, "IFC Material".Name="Betong C30", IfcWall.
    `is_pattern`: the value is a /regular expression/, written as it is."""
    if key == KEY_CLASS:
        return ("!" if comparison == "!=" else "") + value
    if not is_pattern:
        value = format_value(value)
    if key in KEY_ATTRIBUTES:
        return f"{KEY_ATTRIBUTES[key]}{comparison}{value}"
    if key == KEY_TYPE:
        return f"type{comparison}{value}"
    if key == KEY_MATERIAL:
        return f"material{comparison}{value}"
    if key == KEY_LOCATION:
        return f"location{comparison}{value}"
    set_name, _, name = key.partition(_SEP)
    return f"{_quote(set_name)}.{_quote(name)}{comparison}{value}"


def append_condition(query: str, condition: str) -> str:
    query = (query or "").strip()
    return f"{query}, {condition}" if query else condition


# ----------------------------------------------------------------------------------------------
# Operators
# ----------------------------------------------------------------------------------------------

_key_items: list = []
_value_items: list = []


def _key_enum(self, context):
    _key_items.clear()
    clash_set = _active_set()
    if clash_set:
        for identifier, label, n in _property_keys(_target_files(clash_set, self.target)):
            _key_items.append((identifier, f"{label}  ({n})" if n else label, ""))
    if not _key_items:
        _key_items.append(("NONE", "Nothing found - add loaded link files first", ""))
    return _key_items


class PickClashRuleProperty(bpy.types.Operator):
    bl_idname = "bim.pick_clash_rule_property"
    bl_label = "Add Condition"
    bl_description = (
        "Add a condition to this query, picked from the properties and values found in the files "
        "(e.g. a property set's value, the name, the type, the material or the storey)"
    )
    bl_property = "key"
    target: bpy.props.StringProperty(options={"HIDDEN"})
    key: bpy.props.EnumProperty(items=_key_enum)

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {"FINISHED"}

    def execute(self, context):
        if self.key == "NONE":
            return {"CANCELLED"}
        bpy.ops.bim.add_clash_rule_condition("INVOKE_DEFAULT", target=self.target, key=self.key)
        return {"FINISHED"}


def _value_enum(self, context):
    _value_items.clear()
    _value_items.append(("__none__", "(type a value below)", "", 0))
    clash_set = _active_set()
    if clash_set and self.key:
        for i, (value, n) in enumerate(_values(_target_files(clash_set, self.target), self.key)):
            # The identifier is the value itself (shown in the field); the index keeps it unique.
            _value_items.append((value, f"{value}  ({n})", "", i + 1))
    return _value_items


COMPARISON_ITEMS = [
    ("=", "is", "Equal to the value"),
    ("!=", "is not", "Anything but the value (also elements without it)"),
    ("*=", "contains", "Text containing the value"),
    ("<", "less than", "A number smaller than the value"),
    (">", "more than", "A number larger than the value"),
    ("<=", "at most", "A number no larger than the value"),
    (">=", "at least", "A number no smaller than the value"),
]


class AddClashRuleCondition(bpy.types.Operator):
    bl_idname = "bim.add_clash_rule_condition"
    bl_label = "Add Condition"
    bl_description = "Add a condition to the rule's query"
    bl_options = {"REGISTER", "UNDO"}
    target: bpy.props.StringProperty(options={"HIDDEN"})
    key: bpy.props.StringProperty(options={"HIDDEN"})
    comparison: bpy.props.EnumProperty(name="Comparison", items=COMPARISON_ITEMS)
    value_pick: bpy.props.EnumProperty(name="Value", items=_value_enum)
    value_text: bpy.props.StringProperty(
        name="Value", description="A value of your own (used instead of the picked one), e.g. 25 or /LB.*/"
    )

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, context):
        layout = self.layout
        label = KEY_LABELS.get(self.key) or self.key.replace(_SEP, ".")
        layout.label(text=f"{label} - adds to {_target_label(self.target)}:")
        if self.key == KEY_CLASS:
            row = layout.row()
            row.prop(self, "comparison", text="")
        else:
            layout.prop(self, "comparison", text="")
        layout.prop(self, "value_pick", text="Found")
        layout.prop(self, "value_text", text="Or type")
        if self.value_text.startswith("/") and self.value_text.endswith("/"):
            layout.label(text="A value between slashes is a pattern: /LB.*/ means starting with LB.", icon="INFO")

    def execute(self, context):
        clash_set = _active_set()
        owner, attr = _target_owner(clash_set, self.target) if clash_set else (None, "")
        if owner is None:
            return {"CANCELLED"}
        value = self.value_text.strip() or ("" if self.value_pick == "__none__" else self.value_pick)
        if not value:
            self.report({"ERROR"}, "Pick a value or type one: the condition needs a value.")
            return {"CANCELLED"}
        comparison = self.comparison
        if self.key == KEY_CLASS:
            if comparison not in ("=", "!="):
                comparison = "="
            if not re.match(r"^Ifc\w+$", value):
                self.report({"ERROR"}, f"'{value}' is not an IFC class name (e.g. IfcWall).")
                return {"CANCELLED"}
        is_pattern = value.startswith("/") and value.endswith("/") and len(value) > 2
        condition = format_condition(self.key, comparison, value, is_pattern)
        new_query = append_condition(getattr(owner, attr), condition)
        if problem := rules.check_query(new_query):
            self.report({"ERROR"}, problem)
            return {"CANCELLED"}
        setattr(owner, attr, new_query)
        if self.target.startswith("group:") and owner.filter_mode == "ALL":
            owner.filter_mode = "INCLUDE"  # a condition on "All Elements" would do nothing
        return {"FINISHED"}


class CheckClashRule(bpy.types.Operator):
    bl_idname = "bim.check_clash_rule"
    bl_label = "Check Query"
    bl_description = "Count how many elements of the files match this query, before running the clash"
    target: bpy.props.StringProperty(options={"HIDDEN"})

    def execute(self, context):
        clash_set = _active_set()
        owner, attr = _target_owner(clash_set, self.target) if clash_set else (None, "")
        if owner is None:
            return {"CANCELLED"}
        query = getattr(owner, attr).strip()
        if not query:
            self.report({"INFO"}, "The query is empty: it matches any element.")
            return {"FINISHED"}
        paths = _target_files(clash_set, self.target)
        try:
            matched, total, notes = rules.count_matching(paths, query)
        except rules.RuleError as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        for note in notes:
            self.report({"WARNING"}, note)
        names = ", ".join(os.path.basename(p) for p in paths[:3]) + (" ..." if len(paths) > 3 else "")
        text = f"{_target_label(self.target)}: {matched} of {total} elements in {names} match '{query}'."
        if not matched:
            text += " Nothing matches: check the spelling (property names are case sensitive)."
        self.report({"WARNING"} if not matched else {"INFO"}, text)
        return {"FINISHED"}


class ClearClashRule(bpy.types.Operator):
    bl_idname = "bim.clear_clash_rule"
    bl_label = "Clear Query"
    bl_description = "Remove this query: the rule then matches by IFC class only (or any element)"
    bl_options = {"REGISTER", "UNDO"}
    target: bpy.props.StringProperty(options={"HIDDEN"})

    def execute(self, context):
        clash_set = _active_set()
        owner, attr = _target_owner(clash_set, self.target) if clash_set else (None, "")
        if owner is None:
            return {"CANCELLED"}
        setattr(owner, attr, "")
        return {"FINISHED"}


PRESET_ITEMS = [
    (k, v[0], f"Side 1: {v[1] or 'any element'}. Side 2: {v[2] or 'any element'}")
    for k, v in rules.IGNORE_PRESETS.items()
]


class AddClashIgnoreRule(bpy.types.Operator):
    bl_idname = "bim.add_clash_ignore_rule"
    bl_label = "Add Ignore Rule"
    bl_description = "Don't report clashes between two kinds of elements (they are still counted)"
    bl_options = {"REGISTER", "UNDO"}
    preset: bpy.props.EnumProperty(name="Rule", items=PRESET_ITEMS)

    def execute(self, context):
        clash_set = _active_set()
        if not clash_set:
            return {"CANCELLED"}
        name, side_1, side_2 = rules.IGNORE_PRESETS[self.preset]
        item = clash_set.ignore_rules.add()
        item.name = name
        item.query_a = side_1
        item.query_b = side_2
        return {"FINISHED"}


class RemoveClashIgnoreRule(bpy.types.Operator):
    bl_idname = "bim.remove_clash_ignore_rule"
    bl_label = "Remove Ignore Rule"
    bl_description = "Remove this ignore rule: its clashes are reported again from the next run"
    bl_options = {"REGISTER", "UNDO"}
    index: bpy.props.IntProperty(options={"HIDDEN"})

    def execute(self, context):
        clash_set = _active_set()
        if not clash_set or not 0 <= self.index < len(clash_set.ignore_rules):
            return {"CANCELLED"}
        clash_set.ignore_rules.remove(self.index)
        return {"FINISHED"}


# ----------------------------------------------------------------------------------------------
# The Clashes / Duplicates switch of the clash list
# ----------------------------------------------------------------------------------------------

KIND_ITEMS = [
    ("CLASHES", "Clashes", "The clashes, without the duplicates"),
    ("DUPLICATES", "Duplicates", "Only the duplicates: the same element modelled twice"),
]


class _DupCache:
    key: tuple = ()
    flags: list[bool] = []
    count: int = 0


def duplicate_flags(clash_set: ClashSet) -> list[bool]:
    """Per row: is it a duplicate? Cached: draw() runs for every redraw and lists can be long. The
    history's generation changes with every run and every load of results."""
    key = (clash_set.name, len(clash_set.clashes), clash_history._Cache.generation)
    if _DupCache.key != key:
        _DupCache.flags = [c.clash_type == "duplicate" for c in clash_set.clashes]
        _DupCache.count = sum(_DupCache.flags)
        _DupCache.key = key
    return _DupCache.flags


def duplicate_count(clash_set: ClashSet) -> int:
    duplicate_flags(clash_set)
    return _DupCache.count


def kind_filter(clash_set: ClashSet) -> str:
    """ "" when the list has no duplicates (nothing to switch), else CLASHES or DUPLICATES."""
    if not duplicate_count(clash_set):
        return ""
    wm = bpy.context.window_manager
    return getattr(wm, "BIMClashKindFilter", "CLASHES") if wm else "CLASHES"


# ----------------------------------------------------------------------------------------------
# Drawing
# ----------------------------------------------------------------------------------------------


def _query_row(layout: bpy.types.UILayout, owner, attr: str, target: str, label: str) -> None:
    row = layout.row(align=True)
    row.label(text=label)
    sub = row.row(align=True)
    problem = rules.check_query(getattr(owner, attr))
    sub.alert = bool(problem)
    sub.prop(owner, attr, text="", placeholder="e.g. " + rules.EXAMPLE)
    row.operator("bim.pick_clash_rule_property", text="", icon="EYEDROPPER").target = target
    row.operator("bim.check_clash_rule", text="", icon="VIEWZOOM").target = target
    if getattr(owner, attr):
        row.operator("bim.clear_clash_rule", text="", icon="X").target = target
    if problem:
        _wrapped(layout, problem, icon="ERROR", alert=True)


def draw_group_where(layout: bpy.types.UILayout, group: str, rule) -> None:
    """The group's Where query, under its class list (only when the group filters)."""
    if rule.filter_mode == "ALL":
        return
    _query_row(layout, rule, "query", f"group:{group}", "Where:")


def draw_set_rules(layout: bpy.types.UILayout, clash_set: ClashSet) -> None:
    """Duplicate check and ignore rules, above Execute Blender Clash."""
    row = layout.row(align=True)
    row.prop(clash_set, "find_duplicates")
    sub = row.row(align=True)
    sub.active = clash_set.find_duplicates
    sub.prop(clash_set, "duplicate_overlap")

    row = layout.row(align=True)
    row.label(text="Ignore Rules:", icon="FILTER")
    row.operator_menu_enum("bim.add_clash_ignore_rule", "preset", text="Add", icon="ADD")
    for index, item in enumerate(clash_set.ignore_rules):
        box = layout.box()
        row = box.row(align=True)
        row.prop(item, "enabled", text="")
        row.prop(item, "name", text="")
        row.operator("bim.remove_clash_ignore_rule", text="", icon="X").index = index
        col = box.column(align=True)
        col.active = item.enabled
        _query_row(col, item, "query_a", f"ignore:{index}:a", "Side 1:")
        _query_row(col, item, "query_b", f"ignore:{index}:b", "Side 2:")
        if not item.query_a.strip() and not item.query_b.strip():
            _wrapped(box, "Both sides are empty: this rule would ignore every clash. Fill in a side.", "ERROR", True)
        elif not item.query_a.strip() or not item.query_b.strip():
            box.label(text="An empty side means any element.", icon="INFO")


def draw_kind_filter(layout: bpy.types.UILayout, clash_set: ClashSet) -> None:
    """Clashes / Duplicates switch above the list, only when this run found duplicates."""
    n = duplicate_count(clash_set)
    if not n:
        return
    box = layout.box()
    _wrapped(
        box,
        f"{n} duplicate(s): the same element modelled twice, e.g. a slab in both models. They are listed "
        "apart from the clashes: agree with the other discipline which model keeps the element.",
        icon="DUPLICATE",
    )
    row = box.row(align=True)
    row.prop(bpy.context.window_manager, "BIMClashKindFilter", expand=True)


def draw_run_report(layout: bpy.types.UILayout, clash_set: ClashSet) -> None:
    """What the rules did in the last run (from the clash history), so nothing disappears unseen."""
    data = clash_history.load(clash_set.name)
    if not data["runs"]:
        return
    report = data["runs"][-1].get("rules") or {}
    lines = []
    for item in report.get("ignored") or []:
        if item.get("count"):
            lines.append(f"Ignored by '{item.get('name', '')}': {item['count']} clash(es)")
    for g, kept in sorted((report.get("groups") or {}).items()):
        if kept.get("kept") != kept.get("total"):
            lines.append(f"Group {g.upper()}: its rule keeps {kept.get('kept')} of {kept.get('total')} elements")
    ruled_out = clash_history.counts(clash_set.name).get("ruled_out", 0)
    if ruled_out:
        lines.append(f"{ruled_out} earlier clash(es) are left out by the rules (not resolved, not checked)")
    if not lines:
        return
    col = layout.column(align=True)
    col.enabled = False
    for line in lines:
        col.label(text=line, icon="FILTER")


def _wrapped(layout: bpy.types.UILayout, text: str, icon: str = "NONE", alert: bool = False, width: int = 70) -> None:
    col = layout.column(align=True)
    col.alert = alert
    words, line, first = text.split(), "", True
    for word in words:
        if line and len(line) + len(word) + 1 > width:
            col.label(text=line, icon=icon if first else "BLANK1")
            line, first = word, False
        else:
            line = f"{line} {word}" if line else word
    if line:
        col.label(text=line, icon=icon if first else "BLANK1")


classes = (
    PickClashRuleProperty,
    AddClashRuleCondition,
    CheckClashRule,
    ClearClashRule,
    AddClashIgnoreRule,
    RemoveClashIgnoreRule,
)


def register() -> None:
    bpy.types.WindowManager.BIMClashKindFilter = bpy.props.EnumProperty(
        name="List", description="Clashes or duplicates in the list", items=KIND_ITEMS, default="CLASHES"
    )


def unregister() -> None:
    del bpy.types.WindowManager.BIMClashKindFilter
