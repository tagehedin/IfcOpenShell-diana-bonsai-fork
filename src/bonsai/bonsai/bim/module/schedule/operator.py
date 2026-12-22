import math
import re

import bpy
import ifcopenshell
import ifcopenshell.api.attribute
import ifcopenshell.api.pset
import ifcopenshell.ifcopenshell_wrapper
import ifcopenshell.util.attribute
import ifcopenshell.util.element
import ifcopenshell.util.pset
from bpy.app.handlers import persistent
from bpy.props import EnumProperty, IntProperty, StringProperty

import bonsai.tool as tool

# Module-level cache — enum callbacks must not return garbage-collected lists.
_ifc_class_items_cache: list[tuple[str, str, str]] = []


def _get_ifc_class_items(self, context) -> list[tuple[str, str, str]]:
    global _ifc_class_items_cache
    ifc = tool.Ifc.get()
    if not ifc:
        return [("IfcWall", "IfcWall", "")]
    classes = set()
    for supertype in ("IfcElement", "IfcSpatialElement"):
        try:
            for e in ifc.by_type(supertype):
                classes.add(e.is_a())
        except Exception:
            pass
    _ifc_class_items_cache = [(c, c, "") for c in sorted(classes)] or [("IfcWall", "IfcWall", "")]
    return _ifc_class_items_cache


def get_schedule_props():
    return bpy.context.scene.BIMScheduleProperties


# Shown in a grouped row's cell when the elements of the group have different values. Left as it is,
# nothing is written; a typed value is set on every element of the group.
MIXED_TEXT = "<varies>"


def includes_demolished(template, ifc_file) -> bool:
    """Whether the schedule lists demolished elements: its own choice, else the project's 'Include Demolished' (fork)."""
    if template.include_demolished or template.demolished == "INCLUDE":
        return True
    if template.demolished == "EXCLUDE":
        return False
    from bonsai.bim.module.status import quantities

    return quantities.include_demolished(ifc_file)


def template_signature(template) -> str:
    """What the rows depend on. Rows loaded with other columns no longer line up with the columns."""
    cols = [(c.source, c.attribute_name, c.pset_name, c.prop_name) for c in template.columns]
    return repr((template.name, template.ifc_class, cols, template.include_demolished, template.demolished))


# fork: perf rank 17 - one Refresh Schedule reads the same element's psets for every sort rule, filter rule,
# group key and cell. While a refresh runs, get_psets is memoised per element (the model doesn't change inside it).
_psets_memo: dict | None = None


def _element_psets(element) -> dict:
    if _psets_memo is None:
        return ifcopenshell.util.element.get_psets(element)
    key = element.id()
    psets = _psets_memo.get(key)
    if psets is None:
        psets = _psets_memo[key] = ifcopenshell.util.element.get_psets(element)
    return psets


def _raw_value(element, col):
    if col.source == "ATTRIBUTE":
        return getattr(element, col.attribute_name, None)
    if col.source == "TYPE_ATTRIBUTE":
        element_type = ifcopenshell.util.element.get_type(element)
        return getattr(element_type, col.attribute_name, None) if element_type else None
    if col.source == "PSET":
        return _element_psets(element).get(col.pset_name, {}).get(col.prop_name)
    return None


def _is_readonly_value(value) -> bool:
    return isinstance(value, (ifcopenshell.entity_instance, tuple, list))


def format_value(value) -> str:
    """None is an empty cell. False and 0 are real values and are shown (they used to look empty)."""
    if value is None:
        return ""
    if isinstance(value, ifcopenshell.entity_instance):
        return f"{value.is_a()} #{value.id()}"
    if isinstance(value, (tuple, list)):
        return ", ".join(format_value(v) for v in value)
    return str(value)


def get_cell_value(ifc, element, col) -> str:
    try:
        return format_value(_raw_value(element, col))
    except Exception:
        return ""


def load_cell(ifc, elements, col, cell) -> None:
    """Fill a cell from the model; elements are the row's elements (several for a grouped row)."""
    cell.is_mixed = cell.is_readonly = False
    if col.source == "COUNT":
        cell.value = str(len(elements))
    else:
        values = set()
        for element in elements:
            try:
                raw = _raw_value(element, col)
            except Exception:
                raw = None
            cell.is_readonly = cell.is_readonly or _is_readonly_value(raw)
            values.add(format_value(raw))
        if len(values) > 1:
            cell.value = MIXED_TEXT
            cell.is_mixed = True
        else:
            cell.value = next(iter(values), "")
    cell.original = cell.value


_inset_edits: list = []  # (element, text) queued by set_cell_value, applied by _apply_inset_edits


def _is_inset_column(col) -> bool:
    from bonsai.bim.module.model import fill_inset

    return col.source == "PSET" and (col.pset_name, col.prop_name) == (fill_inset.PSET, fill_inset.PROP)


def _apply_inset_edits(operator, problems: dict) -> None:
    """Inset is measured from the geometry: an edited Inset cell moves the window/door, it never just
    rewrites the number (that would leave the stored value lying about the real position).

    An Inset the model refuses (it would take the element out of its host, or the element faces no host face so
    its Inset can't be measured) is reported as a value not written, and its cell stays as typed (audit R2)."""
    import ifcopenshell.util.unit

    from bonsai.bim.module.model import fill_autoregen, fill_inset

    edits = _inset_edits[:]
    _inset_edits.clear()
    unit_scale = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    moved, bad, wanted = [], [], []
    for element, text in edits:
        obj = tool.Ifc.get_object(element)
        try:
            value = float(text.replace(",", ".")) * unit_scale
        except ValueError:
            bad.append(text)
            continue
        wanted.append((element, obj, value))
        if obj and obj not in moved and fill_inset.set_inset(obj, value):
            moved.append(obj)
    if moved:
        bpy.context.view_layer.update()
        fill_autoregen.update_fillings(moved, allow_rehost=False)  # fork: an Inset never changes the wall
        bpy.context.view_layer.update()
    refused = problems.setdefault("inset_refused", set())
    for element, obj, value in wanted:
        real = fill_inset.measure_inset(obj) if obj else None
        if real is None:
            reason = "can't be measured (no host loaded, or it faces no face of its host)"
        elif abs(real - value) > 1e-4:  # 0.1 mm: float noise from moving through placements
            reason = f"{_text_mm(value)} would take it out of its host; kept at {_text_mm(real)}"
        else:
            continue
        refused.add(element.id())
        problems["errors"].append(f"{_element_label(element)} / Inset: {reason}")
    if bad:
        operator.report({"WARNING"}, f"Inset must be a number: {', '.join(sorted(set(bad)))}")


def _text_mm(metres: float) -> str:
    return f"{round(metres * 1000, 1):g} mm"


_TRUE_TEXTS = {"true", "yes", "ja", "sant", "1", ".t."}
_FALSE_TEXTS = {"false", "no", "nej", "falskt", "0", ".f."}


def _parse_text(text: str, primitive):
    """The text typed in a cell as the Python value an IFC value of this primitive type needs.
    Empty text clears the value (None). Raises ValueError with a message for the user."""
    t = text.strip()
    if not t:
        return None
    if primitive == "boolean":
        if t.lower() in _TRUE_TEXTS:
            return True
        if t.lower() in _FALSE_TEXTS:
            return False
        raise ValueError(f"'{text}' is not True/False (Yes/No)")
    if primitive in ("float", "integer"):
        try:
            number = float(t.replace(",", "."))
        except ValueError:
            raise ValueError(f"'{text}' is not a number") from None
        if not math.isfinite(number):
            raise ValueError(f"'{text}' is not a number")
        if primitive == "integer":
            if not number.is_integer():
                raise ValueError(f"'{text}' is not a whole number")
            return int(number)
        return number
    return text


def _attribute_primitive(ifc, product, name: str):
    # fork: schema_identifier (IFC4X3_ADD2), core 7b8f129 has no plain IFC4X3
    schema = ifcopenshell.ifcopenshell_wrapper.schema_by_name(ifc.schema_identifier)
    for attribute in schema.declaration_by_name(product.is_a()).as_entity().all_attributes():
        if attribute.name() == name:
            return ifcopenshell.util.attribute.get_primitive_type(attribute), attribute.optional()
    raise ValueError(f"{product.is_a()} has no attribute {name}")


def _edit_attribute(ifc, product, name: str, text: str) -> None:
    primitive, optional = _attribute_primitive(ifc, product, name)
    if primitive not in ("string", "float", "integer", "boolean", "enum"):
        raise ValueError(f"{name} is a reference or a list, not editable in a schedule")
    value = _parse_text(text, primitive)
    if primitive == "enum" and value is not None:
        value = value.strip().upper()  # IFC enumeration items are upper case (NOTDEFINED, USERDEFINED ...)
    if value is None and not optional:
        raise ValueError(f"{name} is required and can't be empty")
    ifcopenshell.api.attribute.edit_attributes(ifc, product=product, attributes={name: value})


def _pset_primitive(ifc, element, col):
    """The type a typed property value must have: the type of the value the element has now (own or
    from its type), else the standard property template (Pset_WallCommon.IsExternal is a boolean),
    else text. Passing the raw text made 'False' a True boolean (any non-empty string is truthy)."""
    current = ifcopenshell.util.element.get_psets(element).get(col.pset_name, {}).get(col.prop_name)
    if isinstance(current, bool):
        return "boolean"
    if isinstance(current, int):
        return "integer"
    if isinstance(current, float):
        return "float"
    if isinstance(current, str):
        return "string"
    if current is not None:
        raise ValueError("list and enumerated values are not editable in a schedule")
    template = ifcopenshell.util.pset.get_template(ifc.schema).get_by_name(col.pset_name)
    for prop_template in getattr(template, "HasPropertyTemplates", None) or ():
        if prop_template.Name == col.prop_name and getattr(prop_template, "PrimaryMeasureType", None):
            # fork: schema_identifier (IFC4X3_ADD2), core 7b8f129 has no plain IFC4X3
            schema = ifcopenshell.ifcopenshell_wrapper.schema_by_name(ifc.schema_identifier)
            declaration = schema.declaration_by_name(prop_template.PrimaryMeasureType).as_type_declaration()
            if declaration:
                return ifcopenshell.util.attribute.get_primitive_type(declaration.declared_type())
    return "string"


def set_cell_value(ifc, element, col, value: str) -> str | None:
    """Write one cell's text to one element. Returns None when written, else the reason it was not."""
    if _is_inset_column(col):
        _inset_edits.append((element, value))
        return None
    try:
        if col.source == "ATTRIBUTE":
            _edit_attribute(ifc, element, col.attribute_name, value)
        elif col.source == "TYPE_ATTRIBUTE":
            element_type = ifcopenshell.util.element.get_type(element)
            if not element_type:
                return "the element has no type"
            _edit_attribute(ifc, element_type, col.attribute_name, value)
        elif col.source == "PSET":
            if not col.pset_name or not col.prop_name:
                return "the column has no property chosen"
            parsed = _parse_text(value, _pset_primitive(ifc, element, col))
            psets = ifcopenshell.util.element.get_psets(element, should_inherit=False)
            if col.pset_name in psets:
                pset = ifc.by_id(psets[col.pset_name]["id"])
            elif parsed is None:
                return None  # nothing to clear: the element has no such property set of its own
            else:
                pset = ifcopenshell.api.pset.add_pset(ifc, product=element, name=col.pset_name)
            ifcopenshell.api.pset.edit_pset(ifc, pset=pset, properties={col.prop_name: parsed})
    except Exception as e:
        return str(e) or type(e).__name__
    return None


def _row_elements(ifc, row) -> tuple[list, int]:
    """The row's elements that still exist, and how many were deleted since Refresh (by_id raises for those)."""
    ids = [int(x) for x in row.all_ifc_ids.split(",") if x.strip()] if row.all_ifc_ids else [row.ifc_id]
    elements, missing = [], 0
    for ifc_id in ids:
        try:
            elements.append(ifc.by_id(ifc_id))
        except RuntimeError:
            missing += 1
    return elements, missing


def _element_label(element) -> str:
    return getattr(element, "Name", None) or f"{element.is_a()} #{element.id()}"


def _new_problems() -> dict:
    return {"errors": [], "stale": [], "missing": 0, "written": 0}


def _write_row(ifc, template, row, problems: dict) -> None:
    """Write back only the cells the user changed since Refresh (cell.value != cell.original).

    Untouched cells are never written: a mixed group cell would wipe the value on every element of the group,
    an inherited type value would become an instance override, an unset property would be created. A changed
    cell whose model value changed after Refresh (another tool, another row sharing the type) is not written
    either: the user typed over a value they no longer see. An unchanged Inset cell may be stale (the window was
    moved after Refresh); applying it would move the window back. Cells that failed stay as typed (highlighted)."""
    changed = [
        (col, cell)
        for col, cell in zip(template.columns, row.cells)
        if col.source != "COUNT" and not cell.is_readonly and cell.value != cell.original
    ]
    if not changed:
        return
    elements, missing = _row_elements(ifc, row)
    problems["missing"] += missing
    if not elements:
        return
    written = []
    for col, cell in changed:
        if not cell.is_mixed and not _is_inset_column(col):
            if any(get_cell_value(ifc, e, col) != cell.original for e in elements):
                problems["stale"].append(f"{_element_label(elements[0])} / {col.name}")
                continue
        failed = False
        for element in elements:
            error = set_cell_value(ifc, element, col, cell.value)
            if error:
                problems["errors"].append(f"{_element_label(element)} / {col.name}: {error}")
                failed = True
        if not failed:
            written.append((col, cell))
            problems["written"] += 1
    problems.setdefault("reload", []).append((row, elements, written))


def _reload_written_cells(ifc, problems: dict) -> None:
    """Show what the model now holds in the cells just written (after Inset edits were applied): the
    typed text may be normalised ('0,30' -> 0.3, 'yes' -> True)."""
    refused = problems.get("inset_refused", set())
    for row, elements, written in problems.get("reload", []):
        for col, cell in written:
            if _is_inset_column(col) and any(e.id() in refused for e in elements):
                continue  # refused Inset: stays as typed, like any value not written
            load_cell(ifc, elements, col, cell)


def _report_problems(operator, problems: dict) -> None:
    messages = []
    if problems["errors"]:
        for line in problems["errors"]:
            print(f"Schedule: could not write {line}")
        messages.append(f"{len(problems['errors'])} value(s) not written ({problems['errors'][0]})")
    if problems["stale"]:
        messages.append(
            f"{len(problems['stale'])} cell(s) changed in the model after Refresh, not written "
            f"({', '.join(problems['stale'][:3])})"
        )
    if problems["missing"]:
        messages.append(f"{problems['missing']} element(s) of the schedule were deleted")
    if messages:
        operator.report({"WARNING"}, "; ".join(messages) + ". Press Refresh to see the model's values.")
    elif not problems["written"]:
        operator.report({"INFO"}, "Nothing to update: no cell was changed")


def _rows_are_current(operator, rows) -> bool:
    props = get_schedule_props()
    template = props.templates[props.active_template_index]
    if not props.is_loaded:
        # Rows are not kept when a file is opened (see _on_load_post): say so, not "columns changed".
        # (Only is_loaded: a Refresh that found no elements is loaded with 0 rows, and Refresh would not help.)
        operator.report(
            {"WARNING"}, "No schedule rows are loaded (they are read again after opening a file): press Refresh first"
        )
        return False
    if props.loaded_signature != template_signature(template):
        operator.report({"WARNING"}, "The schedule's columns changed after Refresh: press Refresh first")
        return False
    if all(row.has_originals and len(row.cells) == len(template.columns) for row in rows):
        return True
    operator.report({"WARNING"}, "The schedule rows were loaded by an older version: press Refresh first")
    return False


@persistent
def _on_load_post(*args) -> None:
    """Rows are a snapshot of the model, saved in the .blend. After reopening, the IFC may have changed
    (edited elsewhere, ids renumbered), so the old rows are dropped and Refresh reads the model again."""
    for scene in bpy.data.scenes:
        props = getattr(scene, "BIMScheduleProperties", None)
        if props is not None and (props.rows or props.is_loaded):
            props.rows.clear()
            props.is_loaded = False


def _matches_filter(cell_value: str, operator: str, filter_value: str) -> bool:
    cv = cell_value.strip().lower()
    fv = filter_value.strip().lower()
    if operator == "HAS_VALUE":
        return bool(cv)
    if operator == "IS_EMPTY":
        return not bool(cv)
    if operator == "EQ":
        return cv == fv
    if operator == "NEQ":
        return cv != fv
    if operator == "CONTAINS":
        return fv in cv
    if operator == "NOT_CONTAINS":
        return fv not in cv
    if operator == "STARTS":
        return cv.startswith(fv)
    if operator == "ENDS":
        return cv.endswith(fv)
    # Numeric comparisons: an empty or non-numeric value never matches (it used to always match, so
    # "U > 0.3" listed exactly the elements that have no U value). A decimal comma is accepted.
    cv_n, fv_n = _to_number(cell_value), _to_number(filter_value)
    if cv_n is None or fv_n is None:
        return False
    if operator == "GT":
        return cv_n > fv_n
    if operator == "LT":
        return cv_n < fv_n
    if operator == "GTE":
        return cv_n >= fv_n
    if operator == "LTE":
        return cv_n <= fv_n
    return True


def _to_number(text: str) -> float | None:
    try:
        number = float(text.strip().replace(",", "."))
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _sort_key(text: str):
    """Numbers in numeric order (2 < 10 < 100), then text in natural order (D2 < D10), case-insensitive."""
    number = _to_number(text)
    if number is not None:
        return (0, number, [])
    # re.split with a capture group alternates text, digits, text ...: same types at the same positions.
    parts = re.split(r"(\d+)", text.strip().lower())
    return (1, 0.0, [int(p) if i % 2 else p for i, p in enumerate(parts)])


class RefreshSchedule(bpy.types.Operator):
    bl_idname = "bim.refresh_schedule"
    bl_label = "Refresh Schedule"
    bl_description = "Reload all rows from the current IFC model"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        global _psets_memo
        _psets_memo = {}
        try:
            return self._refresh(context)
        finally:
            _psets_memo = None

    def _refresh(self, context):
        props = get_schedule_props()
        ifc = tool.Ifc.get()
        if not ifc:
            self.report({"WARNING"}, "No IFC file loaded.")
            return {"CANCELLED"}
        if not props.templates:
            self.report({"WARNING"}, "No schedule template. Add one first.")
            return {"CANCELLED"}

        template = props.templates[props.active_template_index]
        if not template.columns:
            self.report({"WARNING"}, "Add at least one column to the template.")
            return {"CANCELLED"}

        try:
            elements = list(ifc.by_type(template.ifc_class))
        except Exception as e:
            self.report({"WARNING"}, f"Could not query {template.ifc_class}: {e}")
            return {"CANCELLED"}

        n_cols = len(template.columns)

        # diana-bonsai-fork 2026-12-15: elements with the status Rivs (effective: also a door in a demolished
        # wall) are left out and not counted unless the template asks for them (bim/module/status).
        props.n_demolished_left_out = 0
        if not includes_demolished(template, ifc):
            from bonsai.bim.module.status import status as renovation_status

            statuses = renovation_status.effective_statuses(ifc, elements)
            kept = [e for e in elements if statuses.get(e.id()) != "DEMOLISH"]
            props.n_demolished_left_out = len(elements) - len(kept)
            elements = kept

        # --- Multi-key sort (apply rules in reverse for stable sort) ---
        for rule in reversed(list(template.sort_rules)):
            idx = int(rule.column_index_enum) if rule.column_index_enum else 0
            if 0 <= idx < n_cols:
                col = template.columns[idx]
                elements.sort(
                    key=lambda e, c=col: _sort_key(get_cell_value(ifc, e, c)),
                    reverse=rule.reverse,
                )

        # --- Filter rules ---
        active_rules = [r for r in template.filter_rules if r.enabled]
        if active_rules:

            def row_passes(element):
                result = None
                for rule in active_rules:
                    idx = int(rule.column_index_enum) if rule.column_index_enum else 0
                    if 0 <= idx < n_cols:
                        cell_val = get_cell_value(ifc, element, template.columns[idx])
                    else:
                        cell_val = ""
                    match = _matches_filter(cell_val, rule.operator, rule.value)
                    if result is None:
                        result = match
                    elif rule.combinator == "AND":
                        result = result and match
                    else:
                        result = result or match
                return bool(result)

            elements = [e for e in elements if row_passes(e)]

        props.rows.clear()

        if template.itemize_all:
            for element in elements:
                row = props.rows.add()
                row.ifc_id = element.id()
                row.all_ifc_ids = str(element.id())
                row.count = 1
                for col in template.columns:
                    load_cell(ifc, [element], col, row.cells.add())
                row.has_originals = True
        else:
            # Group by columns marked group=True in sort rules; fall back to all columns.
            from collections import OrderedDict

            group_col_indices = [
                int(r.column_index_enum)
                for r in template.sort_rules
                if r.group and r.column_index_enum and int(r.column_index_enum) < n_cols
            ]
            if not group_col_indices:
                group_col_indices = list(range(n_cols))

            groups: OrderedDict = OrderedDict()
            for element in elements:
                key = tuple(get_cell_value(ifc, element, template.columns[i]) for i in group_col_indices)
                if key not in groups:
                    groups[key] = []
                groups[key].append(element)

            for group_elements in groups.values():
                row = props.rows.add()
                row.ifc_id = group_elements[0].id()
                row.all_ifc_ids = ",".join(str(e.id()) for e in group_elements)
                row.count = len(group_elements)
                for col in template.columns:
                    load_cell(ifc, group_elements, col, row.cells.add())
                row.has_originals = True

        props.page = 0
        props.is_loaded = True
        props.loaded_signature = template_signature(template)
        return {"FINISHED"}


class AddSortRule(bpy.types.Operator):
    bl_idname = "bim.add_schedule_sort_rule"
    bl_label = "Add Sort Rule"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = get_schedule_props()
        if not props.templates:
            return {"CANCELLED"}
        template = props.templates[props.active_template_index]
        template.sort_rules.add()
        template.active_sort_index = len(template.sort_rules) - 1
        return {"FINISHED"}


class RemoveSortRule(bpy.types.Operator):
    bl_idname = "bim.remove_schedule_sort_rule"
    bl_label = "Remove Sort Rule"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = get_schedule_props()
        if not props.templates:
            return {"CANCELLED"}
        template = props.templates[props.active_template_index]
        if not template.sort_rules:
            return {"CANCELLED"}
        template.sort_rules.remove(template.active_sort_index)
        template.active_sort_index = max(0, template.active_sort_index - 1)
        return {"FINISHED"}


class AddFilterRule(bpy.types.Operator):
    bl_idname = "bim.add_schedule_filter_rule"
    bl_label = "Add Filter Rule"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = get_schedule_props()
        if not props.templates:
            return {"CANCELLED"}
        template = props.templates[props.active_template_index]
        template.filter_rules.add()
        template.active_filter_index = len(template.filter_rules) - 1
        return {"FINISHED"}


class RemoveFilterRule(bpy.types.Operator):
    bl_idname = "bim.remove_schedule_filter_rule"
    bl_label = "Remove Filter Rule"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = get_schedule_props()
        if not props.templates:
            return {"CANCELLED"}
        template = props.templates[props.active_template_index]
        if not template.filter_rules:
            return {"CANCELLED"}
        template.filter_rules.remove(template.active_filter_index)
        template.active_filter_index = max(0, template.active_filter_index - 1)
        return {"FINISHED"}


class UpdateScheduleRow(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.update_schedule_row"
    bl_label = "Update Row"
    bl_description = "Write this row's values back to the IFC model"
    bl_options = {"REGISTER", "UNDO"}
    row_index: IntProperty()

    def _execute(self, context):
        props = get_schedule_props()
        ifc = tool.Ifc.get()
        if not ifc or not props.templates:
            return {"CANCELLED"}
        template = props.templates[props.active_template_index]
        if self.row_index >= len(props.rows):
            return {"CANCELLED"}
        row = props.rows[self.row_index]
        if not _rows_are_current(self, [row]):
            return {"CANCELLED"}
        problems = _new_problems()
        _write_row(ifc, template, row, problems)
        _apply_inset_edits(self, problems)
        _reload_written_cells(ifc, problems)
        _report_problems(self, problems)
        return {"FINISHED"}


class UpdateAllScheduleRows(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.update_all_schedule_rows"
    bl_label = "Update All"
    bl_description = "Write all visible rows back to the IFC model"
    bl_options = {"REGISTER", "UNDO"}

    def _execute(self, context):
        props = get_schedule_props()
        ifc = tool.Ifc.get()
        if not ifc or not props.templates:
            return {"CANCELLED"}
        template = props.templates[props.active_template_index]
        if not _rows_are_current(self, props.rows):
            return {"CANCELLED"}
        problems = _new_problems()
        for row in props.rows:
            _write_row(ifc, template, row, problems)
        _apply_inset_edits(self, problems)
        _reload_written_cells(ifc, problems)
        _report_problems(self, problems)
        return {"FINISHED"}


class AddScheduleTemplate(bpy.types.Operator):
    bl_idname = "bim.add_schedule_template"
    bl_label = "New Schedule"
    bl_options = {"REGISTER", "UNDO"}

    schedule_name: StringProperty(name="Name", default="IFC Schedule")
    ifc_class: EnumProperty(
        name="Class",
        items=_get_ifc_class_items,
        update=lambda self, ctx: setattr(self, "schedule_name", f"{self.ifc_class} Schedule"),
    )

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=300)

    def draw(self, context):
        self.layout.prop(self, "schedule_name")
        self.layout.prop(self, "ifc_class")

    def execute(self, context):
        props = get_schedule_props()
        t = props.templates.add()
        t.name = self.schedule_name
        t.ifc_class = self.ifc_class
        col = t.columns.add()
        col.name = "Name"
        col.source = "ATTRIBUTE"
        col.attribute_name = "Name"
        props.active_template_index = len(props.templates) - 1
        props.is_loaded = False
        return {"FINISHED"}


class RemoveScheduleTemplate(bpy.types.Operator):
    bl_idname = "bim.remove_schedule_template"
    bl_label = "Remove Schedule"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = get_schedule_props()
        if not props.templates:
            return {"CANCELLED"}
        props.templates.remove(props.active_template_index)
        props.active_template_index = max(0, props.active_template_index - 1)
        props.rows.clear()
        props.is_loaded = False
        return {"FINISHED"}


def _copy_enum(src, dst, name: str) -> None:
    try:
        setattr(dst, name, getattr(src, name))
    except (TypeError, ValueError):
        pass  # the column list of the copy isn't known to the dynamic enum yet


class DuplicateScheduleTemplate(bpy.types.Operator):
    bl_idname = "bim.duplicate_schedule_template"
    bl_label = "Duplicate Schedule"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = get_schedule_props()
        if not props.templates:
            return {"CANCELLED"}
        src = props.templates[props.active_template_index]
        dst = props.templates.add()
        dst.name = src.name + " (Copy)"
        dst.ifc_class = src.ifc_class
        dst.orientation = src.orientation
        dst.itemize_all = src.itemize_all
        dst.include_demolished = src.include_demolished
        dst.demolished = src.demolished
        dst.include_demolished = src.include_demolished  # the enum's update cleared it
        for src_col in src.columns:
            dst_col = dst.columns.add()
            dst_col.name = src_col.name
            dst_col.source = src_col.source
            dst_col.attribute_name = src_col.attribute_name
            dst_col.pset_name = src_col.pset_name
            dst_col.prop_name = src_col.prop_name
        # sort_by_index/sort_reverse/filter_text were replaced by these rule lists (audit DW-12, 2026-12-15)
        for src_rule in src.sort_rules:
            dst_rule = dst.sort_rules.add()
            dst_rule.reverse = src_rule.reverse
            dst_rule.group = src_rule.group
            _copy_enum(src_rule, dst_rule, "column_index_enum")
        for src_rule in src.filter_rules:
            dst_rule = dst.filter_rules.add()
            dst_rule.enabled = src_rule.enabled
            dst_rule.combinator = src_rule.combinator
            dst_rule.operator = src_rule.operator
            dst_rule.value = src_rule.value
            _copy_enum(src_rule, dst_rule, "column_index_enum")
        props.active_template_index = len(props.templates) - 1
        props.is_loaded = False
        return {"FINISHED"}


class AddScheduleColumn(bpy.types.Operator):
    bl_idname = "bim.add_schedule_column"
    bl_label = "Add Column"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = get_schedule_props()
        if not props.templates:
            return {"CANCELLED"}
        template = props.templates[props.active_template_index]
        col = template.columns.add()
        col.name = "Column"
        col.source = "ATTRIBUTE"
        col.attribute_name = "Name"
        template.active_column_index = len(template.columns) - 1
        props.is_loaded = False
        return {"FINISHED"}


class RemoveScheduleColumn(bpy.types.Operator):
    bl_idname = "bim.remove_schedule_column"
    bl_label = "Remove Column"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = get_schedule_props()
        if not props.templates:
            return {"CANCELLED"}
        template = props.templates[props.active_template_index]
        if not template.columns:
            return {"CANCELLED"}
        template.columns.remove(template.active_column_index)
        template.active_column_index = max(0, template.active_column_index - 1)
        props.is_loaded = False
        return {"FINISHED"}


class MoveScheduleColumn(bpy.types.Operator):
    bl_idname = "bim.move_schedule_column"
    bl_label = "Move Column"
    bl_options = {"REGISTER", "UNDO"}
    direction: bpy.props.EnumProperty(items=[("UP", "Up", ""), ("DOWN", "Down", "")])

    def execute(self, context):
        props = get_schedule_props()
        if not props.templates:
            return {"CANCELLED"}
        template = props.templates[props.active_template_index]
        idx = template.active_column_index
        if self.direction == "UP" and idx > 0:
            template.columns.move(idx, idx - 1)
            template.active_column_index -= 1
        elif self.direction == "DOWN" and idx < len(template.columns) - 1:
            template.columns.move(idx, idx + 1)
            template.active_column_index += 1
        props.is_loaded = False
        return {"FINISHED"}


class ScheduleNextPage(bpy.types.Operator):
    bl_idname = "bim.schedule_next_page"
    bl_label = "Next Page"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = get_schedule_props()
        # Vertical schedules show cols_per_page elements per page (as the panel does).
        vertical = props.templates and props.templates[props.active_template_index].orientation == "VERTICAL"
        per_page = props.cols_per_page if vertical else props.rows_per_page
        max_page = max(0, (len(props.rows) - 1) // per_page)
        if props.page < max_page:
            props.page += 1
        return {"FINISHED"}


class SchedulePrevPage(bpy.types.Operator):
    bl_idname = "bim.schedule_prev_page"
    bl_label = "Previous Page"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = get_schedule_props()
        if props.page > 0:
            props.page -= 1
        return {"FINISHED"}


class SortScheduleByColumn(bpy.types.Operator):
    bl_idname = "bim.sort_schedule_by_column"
    bl_label = "Sort by Column"
    bl_options = {"REGISTER", "UNDO"}
    column_index: IntProperty()

    def execute(self, context):
        props = get_schedule_props()
        if not props.templates:
            return {"CANCELLED"}
        template = props.templates[props.active_template_index]
        # The old single sort_by_index/sort_reverse fields were replaced by sort_rules: sort by this column first.
        if self.column_index >= len(template.columns):
            return {"CANCELLED"}
        key = str(self.column_index)
        rules = template.sort_rules
        if rules and rules[0].column_index_enum == key:
            rules[0].reverse = not rules[0].reverse
        else:
            rule = rules.add()
            try:
                rule.column_index_enum = key
            except (TypeError, ValueError):
                rules.remove(len(rules) - 1)
                return {"CANCELLED"}
            rules.move(len(rules) - 1, 0)
        bpy.ops.bim.refresh_schedule()
        return {"FINISHED"}


_FIELD_LABELS = {
    "ATTRIBUTE": "Attribute",
    "TYPE_ATTRIBUTE": "Type Attribute",
    "PSET": "Property Set",
    "PROP": "Property",
}
_field_items_keys: dict[str, tuple] = {}


def _active_column():
    props = get_schedule_props()
    if not props.templates or not (0 <= props.active_template_index < len(props.templates)):
        return None, None
    template = props.templates[props.active_template_index]
    if not (0 <= template.active_column_index < len(template.columns)):
        return template, None
    return template, template.columns[template.active_column_index]


def _fill_field_items(field: str, force: bool = False) -> None:
    """Fill the picker's item list for the active column. Runs when the picker opens (force) and from the
    item callback, never from the panel's draw()."""
    from bonsai.bim.module.schedule import prop as schedule_prop

    template, col = _active_column()
    if not template:
        return
    from bonsai.bim.file_token import file_token  # not id(): a new file can reuse a freed file's address

    key = (file_token(tool.Ifc.get()), template.ifc_class, col.pset_name if (col and field == "PROP") else "")
    if not force and _field_items_keys.get(field) == key:
        return
    _field_items_keys[field] = key
    if field == "ATTRIBUTE":
        schedule_prop.update_attr_cache(template.ifc_class)
    elif field == "TYPE_ATTRIBUTE":
        schedule_prop.update_type_attr_cache(template.ifc_class)
    elif field == "PSET":
        schedule_prop.update_pset_cache(template.ifc_class)
    elif field == "PROP":
        schedule_prop.update_prop_cache(template.ifc_class, col.pset_name if col else "")


def _get_field_items(self, context) -> list[tuple[str, str, str]]:
    from bonsai.bim.module.schedule import prop as schedule_prop

    _fill_field_items(self.field)
    return schedule_prop.get_field_items(self.field)


class PickScheduleColumnField(bpy.types.Operator):
    """Choose what the active column shows. A searchable list that opens on click: it replaces the
    dropdowns that rescanned the model on every panel redraw and could show the wrong attribute."""

    bl_idname = "bim.pick_schedule_column_field"
    bl_label = "Choose Column Field"
    bl_description = "Choose the attribute, property set or property this column shows"
    bl_options = {"REGISTER", "UNDO"}
    bl_property = "value"

    field: EnumProperty(items=[(k, v, "") for k, v in _FIELD_LABELS.items()])
    value: EnumProperty(name="Value", items=_get_field_items)

    @classmethod
    def poll(cls, context):
        return bool(tool.Ifc.get()) and _active_column()[1] is not None

    def invoke(self, context, event):
        _fill_field_items(self.field, force=True)
        context.window_manager.invoke_search_popup(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        from bonsai.bim.module.schedule import prop as schedule_prop

        template, col = _active_column()
        if col is None:
            return {"CANCELLED"}
        value = self.value
        if self.field in ("ATTRIBUTE", "TYPE_ATTRIBUTE"):
            previous = col.attribute_name
            col.attribute_name = value
        elif self.field == "PSET":
            previous = col.prop_name
            col.pset_name = value
            # Keep the property if the new set has one with that name, else let the user choose again.
            schedule_prop.update_prop_cache(template.ifc_class, value)
            _field_items_keys.pop("PROP", None)
            if col.prop_name not in {item[0] for item in schedule_prop.get_field_items("PROP")}:
                col.prop_name = ""
        else:
            previous = col.prop_name
            col.prop_name = value
        # A column still carrying the default or the previous field's name is renamed after the new field.
        if self.field != "PSET" and value and col.name in ("Column", "", previous):
            col.name = value
        return {"FINISHED"}
