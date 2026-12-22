from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    IntProperty,
    StringProperty,
)
from bpy.types import PropertyGroup

import bonsai.tool as tool

# Item lists for the column field pickers (bim.pick_schedule_column_field). They are filled when the
# user clicks a picker, never in the panel's draw(): scanning a large class on every redraw froze the
# Properties editor for seconds on MEP models. Enum item callbacks must return a list that stays
# referenced, hence module-level lists.
_attr_items_cache: list[tuple[str, str, str]] = [("Name", "Name", "")]
_type_attr_items_cache: list[tuple[str, str, str]] = [("Name", "Name", "")]
_pset_items_cache: list[tuple[str, str, str]] = [("", "None", "")]
_prop_items_cache: list[tuple[str, str, str]] = [("", "None", "")]


def _schema_attrs(ifc_class: str) -> list[tuple[str, str, str]]:
    """Attributes a schedule can show and edit: plain values only. Entity references (ObjectPlacement,
    Representation, OwnerHistory ...) and lists can't be typed into a text cell, so they are left out."""
    import ifcopenshell.util.attribute

    ifc = tool.Ifc.get()
    if not ifc:
        return [("Name", "Name", "")]
    try:
        # fork: schema_identifier (IFC4X3_ADD2), core 7b8f129 has no plain IFC4X3
        schema = ifcopenshell.ifcopenshell_wrapper.schema_by_name(ifc.schema_identifier)
        decl = schema.declaration_by_name(ifc_class)
        attrs = []
        for a in decl.all_attributes():
            primitive = ifcopenshell.util.attribute.get_primitive_type(a)
            if primitive in ("string", "float", "integer", "boolean", "enum"):
                attrs.append(a.name())
        return [(a, a, "") for a in attrs] or [("Name", "Name", "")]
    except Exception:
        return [("Name", "Name", "")]


def update_attr_cache(ifc_class: str) -> None:
    global _attr_items_cache
    _attr_items_cache = _schema_attrs(ifc_class)


def _pset_definitions(ifc_class: str) -> list:
    """Every property set and quantity set used by elements of the class, own or from their type.
    Walks the relationships directly instead of calling get_psets per element, which reads every
    property value and took seconds on large MEP classes."""
    ifc = tool.Ifc.get()
    if not ifc:
        return []
    found = {}
    types = {}
    try:
        elements = ifc.by_type(ifc_class)
    except Exception:
        return []
    for element in elements:
        for rel in getattr(element, "IsDefinedBy", None) or ():
            if rel.is_a("IfcRelDefinesByProperties"):
                definition = rel.RelatingPropertyDefinition
                for d in definition if isinstance(definition, tuple) else (definition,):
                    found[d.id()] = d
            elif rel.is_a("IfcRelDefinesByType") and rel.RelatingType:  # IFC2X3
                types[rel.RelatingType.id()] = rel.RelatingType
        for rel in getattr(element, "IsTypedBy", None) or ():  # IFC4+
            if rel.RelatingType:
                types[rel.RelatingType.id()] = rel.RelatingType
    for element_type in types.values():
        for d in getattr(element_type, "HasPropertySets", None) or ():
            found[d.id()] = d
    return list(found.values())


def update_pset_cache(ifc_class: str) -> None:
    global _pset_items_cache
    names = {d.Name for d in _pset_definitions(ifc_class) if getattr(d, "Name", None)}
    _pset_items_cache = [(n, n, "") for n in sorted(names)] or [("", "None", "")]


def update_prop_cache(ifc_class: str, pset_name: str) -> None:
    global _prop_items_cache
    if not pset_name:
        _prop_items_cache = [("", "None", "")]
        return
    names: set[str] = set()
    for d in _pset_definitions(ifc_class):
        if getattr(d, "Name", None) != pset_name:
            continue
        for p in (getattr(d, "HasProperties", None) or ()) + (getattr(d, "Quantities", None) or ()):
            if getattr(p, "Name", None):
                names.add(p.Name)
    _prop_items_cache = [(n, n, "") for n in sorted(names)] or [("", "None", "")]


def update_type_attr_cache(ifc_class: str) -> None:
    global _type_attr_items_cache
    # Try the conventional TypeName (IfcWall → IfcWallType, IfcDoor → IfcDoorType).
    type_class = ifc_class + "Type"
    items = _schema_attrs(type_class)
    if items == [("Name", "Name", "")] and type_class != "IfcWallType":
        # Fallback: use instance class attributes
        items = _schema_attrs(ifc_class)
    _type_attr_items_cache = items


def get_field_items(field: str) -> list[tuple[str, str, str]]:
    return {
        "ATTRIBUTE": _attr_items_cache,
        "TYPE_ATTRIBUTE": _type_attr_items_cache,
        "PSET": _pset_items_cache,
        "PROP": _prop_items_cache,
    }.get(field, _attr_items_cache)


class BIMScheduleColumn(PropertyGroup):
    name: StringProperty(name="Column Name", default="Name")
    source: EnumProperty(
        name="Source",
        items=[
            ("ATTRIBUTE", "Attribute", "Direct IFC attribute e.g. Name, Description"),
            ("TYPE_ATTRIBUTE", "Type Attribute", "Attribute from the element type"),
            ("PSET", "Property Set", "Value from an IfcPropertySet"),
            ("COUNT", "Count", "Number of instances in the group"),
        ],
        default="ATTRIBUTE",
    )
    # The field names are plain strings, chosen with bim.pick_schedule_column_field. (Earlier versions had
    # dynamic EnumProperty dropdowns here, synced inside draw(); Blender forbids that write, so the
    # dropdowns showed whatever item sat at their stored index, e.g. GlobalId for a Name column.)
    attribute_name: StringProperty(name="Attribute", default="Name")
    pset_name: StringProperty(name="PSet", default="")
    prop_name: StringProperty(name="Property", default="")


FILTER_OPERATORS = [
    ("EQ", "=", "Equals"),
    ("NEQ", "≠", "Not equals"),
    ("CONTAINS", "Contains", "Contains text (case-insensitive)"),
    ("NOT_CONTAINS", "Not contains", "Does not contain text"),
    ("STARTS", "Starts with", ""),
    ("ENDS", "Ends with", ""),
    ("GT", ">", "Greater than (numeric)"),
    ("LT", "<", "Less than (numeric)"),
    ("GTE", "≥", "Greater or equal (numeric)"),
    ("LTE", "≤", "Less or equal (numeric)"),
    ("HAS_VALUE", "Has value", "Field is not empty"),
    ("IS_EMPTY", "Is empty", "Field is empty"),
]

# Column name cache for sort/filter rule dropdowns.
_col_items_cache: list[tuple[str, str, str]] = [("0", "Column 1", "")]


def _get_col_items(self, context) -> list[tuple[str, str, str]]:
    return _col_items_cache


def update_col_cache(template) -> None:
    global _col_items_cache
    _col_items_cache = [(str(i), col.name, "") for i, col in enumerate(template.columns)] or [("0", "No columns", "")]


class BIMScheduleSortRule(PropertyGroup):
    column_index_enum: EnumProperty(
        name="Column",
        items=_get_col_items,
    )
    reverse: BoolProperty(name="Descending", default=False)
    group: BoolProperty(name="Group", default=False, description="Show a header row between groups of equal values")


class BIMScheduleFilterRule(PropertyGroup):
    enabled: BoolProperty(name="Enabled", default=True)
    combinator: EnumProperty(
        name="",
        items=[("AND", "And", ""), ("OR", "Or", "")],
        default="AND",
    )
    column_index_enum: EnumProperty(name="Column", items=_get_col_items)
    operator: EnumProperty(name="", items=FILTER_OPERATORS, default="CONTAINS")
    value: StringProperty(name="", default="")


class BIMScheduleCell(PropertyGroup):
    value: StringProperty(name="", default="")
    # Grouped row whose elements have different values here: shown as operator.MIXED_TEXT. Left as it
    # is, nothing is written; a typed value is set on every element of the group.
    is_mixed: BoolProperty(default=False)
    # A value that can't be edited as text (a list value, an entity reference): drawn as a label.
    is_readonly: BoolProperty(default=False)
    # The value shown when the rows were loaded: Update writes back only cells the user changed, so a mixed
    # (blank) group cell or a stale snapshot never overwrites the model (audit DW-02/DW-03, 2026-12-15).
    original: StringProperty(default="")


class BIMScheduleRow(PropertyGroup):
    ifc_id: IntProperty()
    all_ifc_ids: StringProperty(default="")  # comma-separated, used for grouped rows
    count: IntProperty(default=1)
    cells: CollectionProperty(type=BIMScheduleCell)
    has_originals: BoolProperty(default=False)  # False: rows loaded by an older version, Refresh first


class BIMScheduleTemplate(PropertyGroup):
    name: StringProperty(name="Schedule Name", default="Wall Schedule")
    ifc_class: StringProperty(name="IFC Class", default="IfcWall")
    columns: CollectionProperty(type=BIMScheduleColumn)
    active_column_index: IntProperty()
    sort_rules: CollectionProperty(type=BIMScheduleSortRule)
    active_sort_index: IntProperty()
    filter_rules: CollectionProperty(type=BIMScheduleFilterRule)
    active_filter_index: IntProperty()
    orientation: EnumProperty(
        name="Orientation",
        items=[
            ("HORIZONTAL", "Horizontal", "Rows = elements, columns = properties"),
            ("VERTICAL", "Vertical", "Rows = properties, columns = elements"),
        ],
        default="HORIZONTAL",
    )
    itemize_all: BoolProperty(
        name="Itemize Every Instance",
        description="Show every element as its own row. When off, elements with matching group-column values are collapsed into one row.",
        default=True,
    )
    # diana-bonsai-fork 2026-12-15 (renovation status, bim/module/status): demolished elements are never counted
    # unless asked for here.
    include_demolished: BoolProperty(
        name="Include Demolished",
        description=(
            "List elements with the status Demolished too. Off: they are left out and not counted, "
            "and the schedule says how many were left out"
        ),
        default=False,
    )
    # diana-bonsai-fork larger items 2026-12-22 (Claude's default, open question from batch 6): the schedule follows
    # the project's "Ta med Rivs" unless set otherwise. include_demolished above stays for templates saved before
    # (ticked there = INCLUDE); choosing a value here clears it.
    demolished: EnumProperty(
        name="Demolished",
        items=[
            ("PROJECT", "As Project", "Follow the project's 'Include Demolished' (Status panel)"),
            ("INCLUDE", "Include", "Always list and count demolished elements in this schedule"),
            ("EXCLUDE", "Leave Out", "Never list demolished elements in this schedule"),
        ],
        default="PROJECT",
        update=lambda self, context: setattr(self, "include_demolished", False) if self.include_demolished else None,
    )


class BIMScheduleProperties(PropertyGroup):
    templates: CollectionProperty(type=BIMScheduleTemplate)
    active_template_index: IntProperty()
    rows: CollectionProperty(type=BIMScheduleRow)
    page: IntProperty(default=0, min=0)
    rows_per_page: IntProperty(name="Rows per page", default=20, min=5, max=200)
    cols_per_page: IntProperty(name="Elements per page (vertical)", default=5, min=1, max=20)
    is_loaded: BoolProperty(default=False)
    # Template + column definition the rows were loaded with (see operator.template_signature). If the
    # columns change after Refresh, the rows no longer line up with them and must not be written back.
    loaded_signature: StringProperty(default="")
    n_demolished_left_out: IntProperty(default=0)  # diana-bonsai-fork: shown under the schedule
