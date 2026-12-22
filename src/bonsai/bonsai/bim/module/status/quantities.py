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

# This file was generated with the assistance of an AI coding tool.
"""Rivs (to be demolished) left out of quantity totals and cost schedules (diana-bonsai-fork, batch 6).

Martin 2026-12-16: "Yes but optional". Elements whose effective status is Rivs (status.py: own status, or the Rivs
wall a door sits in) are not summed into cost items or the Simple Quantity Calculator, unless the project option
"Ta med Rivs i mängder och kalkyl" is on. Their own quantities (Qto_*BaseQuantities) are still computed: they are
data about the element, only the totals leave them out.

Setting: stored in the IFC, on the IfcProject (EPset_Renovation.IncludeDemolishedInQuantities, beside the status
module's DefaultStatus), so it travels with the project. Absent = off = Rivs left out.

Cost items, the IFC way: a cost item's total is the sum of its CostQuantities, which are the very quantity entities
of the elements' Qto psets (upstream's parametric link, ifcopenshell.api.cost.assign_cost_item_quantity). So a Rivs
element's quantities are taken out of CostQuantities and every reader of the file (Bonsai's cost panel, the
CSV/ODS/PDF export, other programs) gets the right total. The element stays assigned to the cost item
(IfcRelAssignsToControl): it is still listed there with quantity 0, and its quantity comes back by itself when the
option is turned on or its status changes from Rivs. A cost item that counts its elements (a single IfcQuantityCount,
upstream's rule) counts them without the Rivs ones. When every parametric quantity of a cost item had to go, the
quantity name is kept in the cost item's EPset_Renovation.DemolishedQuantityName, so it can be brought back.

When this runs (ifcopenshell API post-listeners, so it is inside the operator that made the change and one Ctrl+Z
undoes both): after cost.assign_cost_item_quantity / cost.unassign_cost_item_quantity (the cost item in question),
after pset.edit_pset of a Status property and pset.remove_pset of a status pset (cost items of the elements whose
status changed, their doors/windows and aggregate parts), and for the whole file when the option is switched.
"Uppdatera" in the cost panel re-checks the whole file (a status that reached an element some other way).
"""

from __future__ import annotations

import weakref
from contextlib import contextmanager

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.api.pset
import ifcopenshell.util.element

from bonsai.bim.module.status import status as st

PSET_NAME = "EPset_Renovation"
OPTION = "IncludeDemolishedInQuantities"
STORED_NAME = "DemolishedQuantityName"  # on an IfcCostItem whose every parametric quantity was Rivs
_NAME = "Bonsai.Fork.RenovationQuantities"

_cache: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # file -> option value
_busy = False
_removing: list = []  # products whose status pset is being removed (pre -> post listener)
_deferred: list[dict] | None = None  # elements collected while statuses of many elements are set (one sync at the end)
last_report: dict = {}  # of the latest sync, for the cost panel


# --- the option ---------------------------------------------------------------------------------------------------


def _project(ifc_file):
    projects = ifc_file.by_type("IfcProject")
    return projects[0] if projects else None


def include_demolished(ifc_file: ifcopenshell.file | None) -> bool:
    """True when Rivs elements are counted in totals (the project option is on)."""
    if ifc_file is None:
        return False
    if ifc_file not in _cache:
        project = _project(ifc_file)
        value = ifcopenshell.util.element.get_pset(project, PSET_NAME, OPTION) if project else None
        _cache[ifc_file] = value is True
    return _cache[ifc_file]


def has_cost_quantities(ifc_file) -> bool:
    """False in IFC2X3, whose IfcCostItem has no CostQuantities (review 2026-12-17: sync crashed there). Only the
    quantity calculator follows the option in such a file."""
    try:
        return ifc_file.schema != "IFC2X3"
    except Exception:
        return False


def forget() -> None:
    _cache.clear()
    summary_cache.clear()


def set_include_demolished(ifc_file: ifcopenshell.file, include: bool) -> dict:
    """Write the option on the IfcProject and bring every cost item in line. Returns the sync report."""
    project = _project(ifc_file)
    if project is None:
        raise RuntimeError("The IFC file has no IfcProject")
    pset = ifcopenshell.util.element.get_pset(project, PSET_NAME)
    if include:
        pset_entity = (
            ifc_file.by_id(pset["id"])
            if pset
            else ifcopenshell.api.pset.add_pset(ifc_file, product=project, name=PSET_NAME)
        )
        ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset_entity, properties={OPTION: True})
    elif pset and OPTION in pset:
        pset_entity = ifc_file.by_id(pset["id"])
        if len(pset_entity.HasProperties or ()) <= 1:
            ifcopenshell.api.pset.remove_pset(ifc_file, product=project, pset=pset_entity)  # never an empty pset
        else:
            ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset_entity, properties={OPTION: None})
    forget()
    # turning it on brings back the quantities of every Rivs element; turning it off takes them out
    return sync(ifc_file, readd_all_demolished=include)


# --- which elements count -----------------------------------------------------------------------------------------


def split_counted(ifc_file: ifcopenshell.file, elements) -> tuple[list, list]:
    """(counted, left out) of IFC elements: left out are the Rivs ones, unless the option is on."""
    elements = list(elements)
    if include_demolished(ifc_file) or not elements:
        return elements, []
    statuses = st.effective_statuses(ifc_file, [e for e in elements if e.is_a("IfcElement")])
    counted, left_out = [], []
    for element in elements:
        (left_out if statuses.get(element.id()) == "DEMOLISH" else counted).append(element)
    return counted, left_out


def counted_objects(objects) -> tuple[list, int]:
    """Blender objects for a quantity total: (kept objects, number of Rivs objects left out). Objects that are not
    IFC elements are always kept."""
    import bonsai.tool as tool

    ifc_file = tool.Ifc.get()
    objects = list(objects)
    if ifc_file is None or include_demolished(ifc_file):
        return objects, 0
    by_element = {}
    for obj in objects:
        element = tool.Ifc.get_entity(obj)
        if element is not None:
            by_element[element.id()] = element
    _, left_out = split_counted(ifc_file, by_element.values())
    gone = {e.id() for e in left_out}
    kept = [o for o in objects if not ((e := tool.Ifc.get_entity(o)) is not None and e.id() in gone)]
    return kept, len(objects) - len(kept)


# --- cost items ---------------------------------------------------------------------------------------------------


def cost_items_of(element: ifcopenshell.entity_instance) -> list:
    out = []
    for rel in getattr(element, "HasAssignments", None) or ():
        if rel.is_a("IfcRelAssignsToControl") and rel.RelatingControl.is_a("IfcCostItem"):
            out.append(rel.RelatingControl)
    return out


def controlled_products(cost_item: ifcopenshell.entity_instance) -> list:
    out = []
    for rel in cost_item.Controls or ():
        for obj in rel.RelatedObjects or ():
            if obj.is_a("IfcProduct"):
                out.append(obj)
    return out


def _product_quantities(product) -> list:
    """The physical quantities of an occurrence's own Qto psets (the ones upstream links to cost items)."""
    out = []
    for rel in getattr(product, "IsDefinedBy", None) or ():
        if rel.is_a("IfcRelDefinesByProperties"):
            definition = rel.RelatingPropertyDefinition
            if definition.is_a("IfcElementQuantity"):
                out.extend(q for q in definition.Quantities or () if q.is_a("IfcPhysicalSimpleQuantity"))
    return out


def _stored_name(cost_item) -> str | None:
    value = ifcopenshell.util.element.get_pset(cost_item, PSET_NAME, STORED_NAME)
    return value if isinstance(value, str) and value else None


def _store_name(ifc_file, cost_item, name: str | None) -> None:
    pset = ifcopenshell.util.element.get_pset(cost_item, PSET_NAME)
    if name is None:
        if pset and STORED_NAME in pset:
            entity = ifc_file.by_id(pset["id"])
            if len(entity.HasProperties or ()) <= 1:
                ifcopenshell.api.pset.remove_pset(ifc_file, product=cost_item, pset=entity)
            else:
                ifcopenshell.api.pset.edit_pset(ifc_file, pset=entity, properties={STORED_NAME: None})
        return
    if pset and pset.get(STORED_NAME) == name:
        return
    entity = (
        ifc_file.by_id(pset["id"])
        if pset
        else ifcopenshell.api.pset.add_pset(ifc_file, product=cost_item, name=PSET_NAME)
    )
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=entity, properties={STORED_NAME: name})


def _sync_cost_item(ifc_file, cost_item, include: bool, statuses: dict, readd: set | None, report: dict) -> None:
    if cost_item.CostQuantities is not None and not cost_item.CostQuantities:
        # an empty list is invalid IFC (CostQuantities is OPTIONAL LIST [1:?]); upstream's assign/unassign can leave
        # one behind when every quantity is taken off
        cost_item.CostQuantities = None
        report["changed"].add(cost_item.id())
    products = controlled_products(cost_item)
    if not products:
        return
    demolished = set() if include else {p.id() for p in products if statuses.get(p.id()) == "DEMOLISH"}
    owners: dict[int, set[int]] = {}
    product_quantities: dict[int, list] = {}
    for product in products:
        quantities = _product_quantities(product)
        product_quantities[product.id()] = quantities
        for quantity in quantities:
            owners.setdefault(quantity.id(), set()).add(product.id())

    current = list(cost_item.CostQuantities or ())
    owned = [q for q in current if q.id() in owners]
    names = {(q.Name or "").lower(): q.Name for q in owned if q.Name}
    stored = _stored_name(cost_item)
    if not names and stored:
        names = {stored.lower(): stored}

    # a quantity goes when every element it belongs to (among this item's) is Rivs
    new = [q for q in current if not (q.id() in owners and owners[q.id()] <= demolished)]
    present = {q.id() for q in new}
    if names:
        for product in products:
            pid = product.id()
            if pid in demolished or not (readd is None or pid in readd):
                continue
            for quantity in product_quantities[pid]:
                if (quantity.Name or "").lower() in names and quantity.id() not in present:
                    new.append(quantity)
                    present.add(quantity.id())
    if [q.id() for q in new] != [q.id() for q in current]:
        cost_item.CostQuantities = new or None  # never an empty list (invalid IFC)
        report["changed"].add(cost_item.id())

    # the name, so a Rivs element's quantity can come back when no other element keeps it on the item
    if names and demolished and not any(q.id() in owners for q in new):
        _store_name(ifc_file, cost_item, next(iter(names.values())))
    elif stored and any(q.id() in owners for q in new):
        _store_name(ifc_file, cost_item, None)

    # upstream's counting rule: a cost item with one IfcQuantityCount counts the objects it controls
    if len(new) == 1 and new[0].is_a("IfcQuantityCount") and new[0].id() not in owners:
        count = 0
        for rel in cost_item.Controls or ():
            count += sum(1 for o in rel.RelatedObjects or () if not o.is_a("IfcConstructionResource"))
        count -= len(demolished)
        if new[0].CountValue != count:
            new[0].CountValue = count
            report["changed"].add(cost_item.id())
    report["left_out"].update(demolished)


def sync(
    ifc_file: ifcopenshell.file,
    cost_items=None,
    readd_ids: set | None = None,
    readd_all_demolished: bool = False,
) -> dict:
    """Bring cost items in line with the option and the statuses of their elements.

    cost_items: those to check (default: every cost item of the file). Quantities are only ever brought back for
    elements in readd_ids (whose status just changed), or for every Rivs element when readd_all_demolished (the
    option was just turned on): an element whose quantity the user took off a cost item by hand is not touched.
    Returns {"changed": cost item ids, "left_out": ids of Rivs elements not counted}."""
    global _busy
    report = {"changed": set(), "left_out": set()}
    if not has_cost_quantities(ifc_file):
        return report  # IFC2X3: a cost item has no CostQuantities, so there is nothing to bring in line
    if cost_items is None:
        cost_items = ifc_file.by_type("IfcCostItem")
    cost_items = [c for c in cost_items if c is not None]
    if not cost_items:
        return report
    include = include_demolished(ifc_file)
    products = {}
    for cost_item in cost_items:
        for product in controlled_products(cost_item):
            products[product.id()] = product
    statuses = st.effective_statuses(ifc_file, [p for p in products.values() if p.is_a("IfcElement")])
    if readd_all_demolished:
        readd = {pid for pid, status in statuses.items() if status == "DEMOLISH"} | set(readd_ids or ())
    else:
        readd = set(readd_ids or ())
    _busy = True
    try:
        for cost_item in cost_items:
            _sync_cost_item(ifc_file, cost_item, include, statuses, readd, report)
    finally:
        _busy = False
    summary_cache.clear()
    last_report.clear()
    last_report.update(report)
    if report["changed"]:
        _refresh_cost_ui_later()
    return report


# --- the cost panel's line ----------------------------------------------------------------------------------------

summary_cache: dict = {}  # (id of file, cost schedule id) -> number of Rivs elements not counted in it


def schedule_left_out(ifc_file, cost_schedule) -> int:
    """How many Rivs elements assigned to the schedule's cost items are not counted (0 when the option is on)."""
    key = (id(ifc_file), cost_schedule.id())
    if key not in summary_cache:
        import ifcopenshell.util.cost

        products = {}
        if not include_demolished(ifc_file):
            for cost_item in ifcopenshell.util.cost.get_schedule_cost_items(cost_schedule):
                for product in controlled_products(cost_item):
                    products[product.id()] = product
        _, left_out = split_counted(ifc_file, products.values())
        summary_cache[key] = len(left_out)
    return summary_cache[key]


def _refresh_cost_ui_later() -> None:
    """Bonsai's cost panel keeps totals in Blender properties: reload them after the operator has finished."""
    try:
        import bpy
    except ImportError:
        return

    def refresh():
        try:
            import bonsai.tool as tool
            from bonsai.bim.module.cost import data as cost_data

            cost_data.refresh()
            props = tool.Cost.get_cost_props()
            if tool.Ifc.get() is not None and props.active_cost_schedule_id:
                tool.Cost.load_cost_schedule_tree()
        except Exception as e:  # a UI refresh must never break anything
            print(f"[Status] cost panel refresh: {e}")
        return None

    if not bpy.app.timers.is_registered(refresh):
        bpy.app.timers.register(refresh, first_interval=0.0)


# --- listeners ----------------------------------------------------------------------------------------------------


def _affected(ifc_file, elements) -> dict:
    """Elements whose effective status may have changed: the elements, occurrences of a type, their doors and
    windows and their aggregate parts."""
    out = {}
    todo = list(elements)
    for element in list(todo):
        if element.is_a("IfcTypeObject"):
            todo.extend(ifcopenshell.util.element.get_types(element) or ())
    for element in todo:
        if not element.is_a("IfcProduct"):
            continue
        out[element.id()] = element
        for filling in st.fillings_of(element):
            out[filling.id()] = filling
        for part in ifcopenshell.util.element.get_parts(element) or ():
            out[part.id()] = part
    return out


@contextmanager
def deferred(ifc_file):
    """Collect status changes and bring cost items in line once at the end (setting the status of 500 walls is
    one check, not 500)."""
    global _deferred
    if _deferred is not None:  # nested: the outer one syncs
        yield
        return
    _deferred = []
    try:
        yield
    finally:
        collected, _deferred = _deferred, None
    if collected:
        elements = {}
        for chunk in collected:
            elements.update(chunk)
        _sync_affected(ifc_file, elements)


def _sync_for_elements(ifc_file, elements) -> None:
    elements = {e.id(): e for e in elements}
    if _deferred is not None:
        _deferred.append(elements)
        return
    _sync_affected(ifc_file, elements)


def _sync_affected(ifc_file, elements: dict) -> None:
    elements = [e for e in elements.values() if _alive(e)]
    affected = _affected(ifc_file, elements)
    cost_items = {}
    for element in affected.values():
        for cost_item in cost_items_of(element):
            cost_items[cost_item.id()] = cost_item
    if cost_items:
        sync(ifc_file, list(cost_items.values()), readd_ids=set(affected))


def _alive(element) -> bool:
    try:
        element.id()
        element.is_a()
        return True
    except Exception:
        return False


def _users_of_pset(pset) -> list:
    users = []
    for rel in getattr(pset, "DefinesOccurrence", None) or getattr(pset, "PropertyDefinitionOf", None) or ():
        users.extend(rel.RelatedObjects or ())
    users.extend(getattr(pset, "DefinesType", None) or ())
    return users


def _has_status(pset) -> bool:
    return pset.is_a("IfcPropertySet") and any(p.Name == "Status" for p in pset.HasProperties or ())


def _guarded(func):
    def listener(usecase_path, ifc_file, settings):
        if _busy:
            return
        try:
            func(usecase_path, ifc_file or settings.get("file"), settings)
        except Exception as e:  # never break the operation that triggered it
            print(f"[Status] demolished quantities after {usecase_path}: {e}")

    return listener


@_guarded
def _after_cost_assignment(usecase_path, ifc_file, settings) -> None:
    cost_item = settings.get("cost_item")
    if ifc_file is not None and cost_item is not None:
        sync(ifc_file, [cost_item])


@_guarded
def _after_edit_pset(usecase_path, ifc_file, settings) -> None:
    if ifc_file is None or "Status" not in (settings.get("properties") or {}):
        return
    pset = settings.get("pset")
    if pset is None or not st._is_status_pset_name(pset.Name or ""):
        return
    _sync_for_elements(ifc_file, _users_of_pset(pset))


@_guarded
def _before_remove_pset(usecase_path, ifc_file, settings) -> None:
    pset, product = settings.get("pset"), settings.get("product")
    if pset is not None and product is not None and _has_status(pset) and st._is_status_pset_name(pset.Name or ""):
        _removing.append(product)


@_guarded
def _after_remove_pset(usecase_path, ifc_file, settings) -> None:
    if not _removing or ifc_file is None:
        return
    products = list(_removing)
    _removing.clear()
    _sync_for_elements(ifc_file, products)


_LISTENERS = (
    ("post", "cost.assign_cost_item_quantity", _after_cost_assignment),
    ("post", "cost.unassign_cost_item_quantity", _after_cost_assignment),
    ("post", "pset.edit_pset", _after_edit_pset),
    ("pre", "pset.remove_pset", _before_remove_pset),
    ("post", "pset.remove_pset", _after_remove_pset),
)


def install() -> None:
    for kind, path, callback in _LISTENERS:
        add = ifcopenshell.api.add_post_listener if kind == "post" else ifcopenshell.api.add_pre_listener
        add(path, _NAME, callback)


def uninstall() -> None:
    for kind, path, callback in _LISTENERS:
        remove = ifcopenshell.api.remove_post_listener if kind == "post" else ifcopenshell.api.remove_pre_listener
        remove(path, _NAME, callback)
    _removing.clear()
    forget()
