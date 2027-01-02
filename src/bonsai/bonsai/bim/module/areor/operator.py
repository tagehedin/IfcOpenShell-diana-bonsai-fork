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
"""Areor operators: measure the areas per storey (SS 21054, see logic.py for the rules), store them, write the
table, and make area plans (one plan drawing per storey and area type, filled by fills.py in CAD2 export)."""

import json
import os
import time

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element
import ifcopenshell.util.geolocation
import ifcopenshell.util.unit
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.areor import logic
from bonsai.bim.module.rooms.rooms_core import is_outdoor

PSET = "AS_Areor"
PLAN_PSET = "AS_Areaplan"
WALLS = ("IfcWall", "IfcCurtainWall")
OTHERS = ("IfcColumn",)
BASEMENT_WORDS = ("KÄLLARE", "SOUTERRÄNG", "KÄLLARPLAN", "GARAGE U MARK")
CUT = 1.0  # walls and rooms that reach this height above the storey floor belong to the storey
SLAB_SLACK = 0.35


def _offsets():
    props = tool.Georeference.get_georeference_props()
    if not props.has_blender_offset:
        return None
    u = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    return (
        float(props.blender_offset_x) * u,
        float(props.blender_offset_y) * u,
        float(props.blender_offset_z) * u,
        float(props.blender_x_axis_abscissa),
        float(props.blender_x_axis_ordinate),
    )


def to_project(polys, off):
    """Blender world plan polygons -> project coordinates (Bonsai's false origin undone)."""
    if off is None:
        return polys
    from shapely.ops import transform

    def tr(x, y, z=None):
        pts = np.column_stack((x, y, np.zeros(len(x))))
        m = np.eye(4)
        out = []
        for p in pts:
            m[:3, 3] = p
            out.append(ifcopenshell.util.geolocation.local2global(m, *off)[:2, 3])
        out = np.array(out)
        return out[:, 0], out[:, 1]

    return [transform(tr, p) for p in polys]


def to_blender(polys, off):
    if off is None:
        return polys
    from shapely.ops import transform

    def tr(x, y, z=None):
        out = []
        m = np.eye(4)
        for px, py in zip(x, y):
            m[:3, 3] = (px, py, 0.0)
            out.append(ifcopenshell.util.geolocation.global2local(m, *off)[:2, 3])
        out = np.array(out)
        return out[:, 0], out[:, 1]

    return [transform(tr, p) for p in polys]


def _z_range(obj):
    m = np.array(obj.matrix_world)
    bb = np.array([tuple(c) for c in obj.bound_box]) @ m[:3, :3].T + m[:3, 3]
    return float(bb[:, 2].min()), float(bb[:, 2].max())


def _footprint(obj, cache):
    from bonsai.bim.module.dim_chain.logic import footprint_all
    from bonsai.bim.module.room_finish.operator import _world_mesh

    key = obj.name
    if key not in cache:
        shape = _world_mesh(obj)
        poly = footprint_all(shape) if shape is not None else None
        cache[key] = (
            poly
            if poly is not None and not poly.is_empty and poly.is_valid
            else (poly.buffer(0) if poly is not None else None)
        )
    return cache[key]


def _glass_wall(wall) -> tuple:
    """(outline, (lowest, highest)) of a curtain wall: its own shape, or that of its frame and panes."""
    from bonsai.bim.module.room_finish.operator import _world_mesh

    meshes, heights = [], []
    for part in (wall, *(ifcopenshell.util.element.get_parts(wall) or [])):
        obj = tool.Ifc.get_object(part)
        if obj is None or obj.type != "MESH" or part.is_a("IfcRailing"):
            continue
        if (shape := _world_mesh(obj)) is not None and len(shape["verts"]):
            meshes.append((shape["verts"], shape["faces"]))
            heights += [float(shape["verts"][:, 2].min()), float(shape["verts"][:, 2].max())]
    return logic.outline_of_glass(meshes), (min(heights, default=0.0), max(heights, default=0.0))


def storeys(ifc_file) -> list:
    out = [s for s in ifc_file.by_type("IfcBuildingStorey") if tool.Ifc.get_object(s) is not None]
    return sorted(out, key=lambda s: tool.Ifc.get_object(s).matrix_world.translation.z)


def _default_above(ifc_file, all_storeys) -> dict:
    """First guess of the storeys above ground: from the entrance storey when the project has one (Lägenheter),
    else storeys from elevation ±0 (or the lowest storey when elevations are absolute heights) not called KÄLLARE."""
    from bonsai.bim.module.apartment import core as apartment_core

    entry = apartment_core.entry_storey(ifc_file, all_storeys)
    if entry is not None:
        z_entry = tool.Ifc.get_object(entry).matrix_world.translation.z
        return {s.id(): tool.Ifc.get_object(s).matrix_world.translation.z >= z_entry - 0.01 for s in all_storeys}
    u = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
    elev = {s.id(): (s.Elevation or 0.0) * u for s in all_storeys}
    base = 0.0 if any(abs(e) < 1.0 for e in elev.values()) or not elev else min(elev.values())
    out = {}
    for s in all_storeys:
        name = (s.Name or "").upper()
        out[s.id()] = elev[s.id()] >= base - 0.3 and not any(w in name for w in BASEMENT_WORDS)
    return out


def _set_pset(ifc_file, element, props: dict) -> None:
    pset = ifcopenshell.util.element.get_pset(element, PSET)
    pset = ifc_file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(ifc_file, product=element, name=PSET)
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=props)


def stored(element, prop="Polygoner") -> dict:
    raw = ifcopenshell.util.element.get_pset(element, PSET, prop)
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        return {}


def _measure(ifc_file) -> dict:
    """{storey id: {type: [Polygon]}} in Blender world metres."""
    from bonsai.bim.module.apartment import core as apartment_core
    from bonsai.bim.module.status import status as status_core

    all_storeys = storeys(ifc_file)
    elements = []
    for cls in WALLS + OTHERS + ("IfcSpace", "IfcSlab"):
        elements.extend(ifc_file.by_type(cls))
    statuses = status_core.effective_statuses(ifc_file, elements)
    items = []
    for e in elements:
        if statuses.get(e.id()) == "DEMOLISH":
            continue
        obj = tool.Ifc.get_object(e)
        if e.is_a("IfcCurtainWall"):
            if logic.lets_air_through(e):
                continue
            outline, (z0, z1) = _glass_wall(e)
            if outline is not None:
                items.append((e, outline, (z0, z1)))
            continue
        if obj is None or obj.type != "MESH":
            continue
        if e.is_a("IfcSlab") and ifcopenshell.util.element.get_predefined_type(e) not in (
            None,
            "FLOOR",
            "BASESLAB",
            "LANDING",
            "NOTDEFINED",
            "USERDEFINED",
        ):
            continue
        items.append((e, obj, _z_range(obj)))
    apartments = {}
    for zone in apartment_core.apartments(ifc_file):
        if apartment_core.is_premises(zone):  # LOKAL: not housing, so not BOA
            continue
        for space in apartment_core.rooms_of(zone):
            apartments[space.id()] = zone.id()
    cache = {}
    out = {}
    below: list = []  # BRA of the storeys under this one
    for storey in all_storeys:  # from the lowest
        z = tool.Ifc.get_object(storey).matrix_world.translation.z
        cut = z + CUT
        walls, others, rooms, slabs = [], [], [], []
        flats: dict = {}
        for e, obj, (z0, z1) in items:
            if e.is_a("IfcSlab"):
                if z - SLAB_SLACK <= z1 <= z + SLAB_SLACK:
                    slabs.append(_footprint(obj, cache))
                continue
            if not (z0 <= cut <= z1):
                continue
            poly = _footprint(obj, cache) if hasattr(obj, "matrix_world") else obj
            if poly is None:
                continue
            if e.is_a("IfcSpace"):
                if is_outdoor(e):
                    continue
                rooms.append(poly)
                if e.id() in apartments:
                    flats.setdefault(apartments[e.id()], []).append(poly)
            elif any(e.is_a(c) for c in WALLS):
                walls.append(poly)
            else:
                others.append(poly)
        slabs = [s for s in slabs if s is not None]
        areas = logic.storey_areas(walls, others, rooms, list(flats.values()), slabs)
        out[storey.id()] = logic.without(areas, logic.open_air(areas["BRA"], below, slabs))
        below += areas["BRA"] + slabs
    return out


class ComputeAreas(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_areor_compute"
    bl_label = "Compute Areas"
    bl_description = (
        "Measure BTA, BRA, BOA, BIA, OPA, BYA and A_temp per storey after SS 21054 from walls, rooms and slabs, store "
        "them on the storeys and the building (pset AS_Areor) and write schedules/Areor.xlsx. Storeys above ground and "
        "heated storeys: AS_Areor.OvanMark / Uppvarmd on each storey (set the first time, then yours to change)"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            cls.poll_message_set("No IFC project.")
            return False
        return True

    def _execute(self, context):
        t = time.time()
        ifc_file = tool.Ifc.get()
        measured = _measure(ifc_file)
        all_storeys = storeys(ifc_file)
        defaults = _default_above(ifc_file, all_storeys)
        off = _offsets()
        rows = []
        totals = {k: 0.0 for k in ("BTA", "BTA_ovan", "BRA", "BOA", "BIA", "OPA", "Atemp")}
        above_outlines = []
        for storey in all_storeys:
            areas = measured[storey.id()]
            own = ifcopenshell.util.element.get_pset(storey, PSET) or {}
            above = bool(own.get("OvanMark", defaults[storey.id()]))
            heated = bool(own.get("Uppvarmd", True))
            sums = {k: logic.area(v) for k, v in areas.items()}
            atemp = sums["BRA"] if heated else 0.0
            polys = {k: logic.to_json(to_project(v, off)) for k, v in areas.items() if v}
            _set_pset(
                ifc_file,
                storey,
                {
                    "BTA": round(sums["BTA"], 2),
                    "BRA": round(sums["BRA"], 2),
                    "BOA": round(sums["BOA"], 2),
                    "BIA": round(sums["BIA"], 2),
                    "OPA": round(sums["OPA"], 2),
                    "Atemp": round(atemp, 2),
                    "OvanMark": above,
                    "Uppvarmd": heated,
                    "Polygoner": ifc_file.createIfcText(json.dumps(polys, separators=(",", ":"))),
                },
            )
            if not sums["BTA"]:
                continue
            totals["BTA"] += sums["BTA"]
            totals["BTA_ovan"] += sums["BTA"] if above else 0.0
            for k in ("BRA", "BOA", "BIA", "OPA"):
                totals[k] += sums[k]
            totals["Atemp"] += atemp
            if above:
                above_outlines.append(areas["BTA"])
            rows.append(
                [storey.Name or "", "ja" if above else "nej", "ja" if heated else "nej"]
                + [logic.fmt(sums[k]) for k in ("BTA", "BRA", "BOA", "BIA", "OPA")]
                + [logic.fmt(atemp)]
            )
        bya = logic.bya(above_outlines)
        bya_m2 = logic.area(bya)
        for building in ifc_file.by_type("IfcBuilding")[:1]:
            _set_pset(
                ifc_file,
                building,
                {
                    "BTA_ovan_mark": round(totals["BTA_ovan"], 2),
                    "BTA_totalt": round(totals["BTA"], 2),
                    "BRA": round(totals["BRA"], 2),
                    "BOA": round(totals["BOA"], 2),
                    "BIA": round(totals["BIA"], 2),
                    "OPA": round(totals["OPA"], 2),
                    "BYA": round(bya_m2, 2),
                    "Atemp": round(totals["Atemp"], 2),
                    "Polygoner": ifc_file.createIfcText(
                        json.dumps({"BYA": logic.to_json(to_project(bya, off))}, separators=(",", ":"))
                    ),
                },
            )
        rows.append(
            ["Totalt", "", ""]
            + [logic.fmt(totals[k]) for k in ("BTA", "BRA", "BOA", "BIA", "OPA")]
            + [logic.fmt(totals["Atemp"])]
        )
        rows.append(["BTA ovan mark", "", "", logic.fmt(totals["BTA_ovan"]), "", "", "", "", ""])
        rows.append(["BYA", "", "", logic.fmt(bya_m2), "", "", "", "", ""])
        path = None
        if tool.Ifc.get_path():
            from bonsai.bim.module.schedule.export import write_xlsx

            folder = os.path.join(os.path.dirname(tool.Ifc.get_path()), "schedules")
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, "Areor.xlsx")
            tmp = os.path.join(folder, "Areor.tmp.xlsx")
            try:  # fork review 12-22: temp file + replace; Excel holding the file open is a warning, not a traceback
                write_xlsx(
                    tmp,
                    "Areor (SS 21054)",
                    ["Plan", "Ovan mark", "Uppvärmd", "BTA", "BRA", "BOA", "BIA", "OPA", "A_temp"],
                    rows,
                )
                os.replace(tmp, path)
            except OSError as e:
                if os.path.exists(tmp):
                    os.remove(tmp)
                if isinstance(e, PermissionError):
                    msg = f"{os.path.basename(path)} is open in another program; close it and run again."
                else:
                    msg = f"Could not write {os.path.basename(path)}: {e.strerror or e}"
                self.report({"WARNING"}, msg)
                path = None
        self.report(
            {"INFO"},
            f"BTA {logic.fmt(totals['BTA'])}, BRA {logic.fmt(totals['BRA'])}, BOA {logic.fmt(totals['BOA'])}, "
            f"BYA {logic.fmt(bya_m2)}, A_temp {logic.fmt(totals['Atemp'])} ({time.time() - t:.1f} s)"
            + (f"; {os.path.basename(path)}" if path else ""),
        )


def area_plans(ifc_file) -> dict:
    """{(storey GlobalId or 'BYGGNAD', type): drawing}."""
    out = {}
    for d in ifc_file.by_type("IfcAnnotation"):
        if d.ObjectType != "DRAWING":
            continue
        ps = ifcopenshell.util.element.get_pset(d, PLAN_PSET)
        if ps and ps.get("Typ"):
            level = ifcopenshell.util.element.get_pset(d, "EPset_Drawing", "AssociatedLevel") or "BYGGNAD"
            out[(level, ps["Typ"])] = d
    return out


def _frame(ifc_file, plan, polys, margin=3.0) -> None:
    """Centre the plan's camera on the polygons, sized to them + margin (the drawing keeps its scale)."""
    from shapely.ops import unary_union

    import bonsai.core.geometry

    obj = tool.Ifc.get_object(plan)
    if obj is None:
        return
    x0, y0, x1, y1 = unary_union(polys).bounds
    obj.location.x, obj.location.y = (x0 + x1) / 2, (y0 + y1) / 2
    bpy.context.view_layer.update()
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    width, height = x1 - x0 + 2 * margin, y1 - y0 + 2 * margin
    props = tool.Drawing.get_camera_props(obj.data)
    props.width, props.height = width, height
    pset = ifcopenshell.util.element.get_pset(plan, "EPset_Drawing")
    ifcopenshell.api.pset.edit_pset(
        ifc_file,
        pset=ifc_file.by_id(pset["id"]),
        properties={"Width": width, "Height": height, "GlobalReferencing": False},
    )


class MakeAreaPlans(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_areor_plans"
    bl_label = "Area Plans"
    bl_description = (
        "One plan drawing per storey for the chosen area type, filled and labelled with the measured areas when the "
        "drawing is made (CAD2). Run 'Compute Areas' first; existing area plans are kept and only refreshed"
    )
    bl_options = {"REGISTER", "UNDO"}
    area_type: bpy.props.EnumProperty(
        name="Area Type",
        items=[(t, t, "") for t in ("BTA", "BRA", "BOA", "BIA", "OPA", "BYA")] + [("BOA_BIA", "BOA + BIA", "")],
        default="BTA",
    )

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not tool.Ifc.get_path():
            cls.poll_message_set("Save the IFC project first.")
            return False
        return True

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def _execute(self, context):
        from bonsai.bim.module.rumsuppstallning.operator import _model_plan, _new_drawing, _rename, duplicate_model_plan

        ifc_file = tool.Ifc.get()
        existing = area_plans(ifc_file)
        made = 0
        targets = []
        if self.area_type == "BYA":
            ground = next(
                (s for s in storeys(ifc_file) if (ifcopenshell.util.element.get_pset(s, PSET) or {}).get("OvanMark")),
                None,
            )
            if ground is not None:
                targets.append(ground)
        else:
            targets = [s for s in storeys(ifc_file) if stored(s)]
        if not targets:
            self.report({"WARNING"}, "No measured areas: run 'Compute Areas' first.")
            return
        for storey in targets:
            if (storey.GlobalId, self.area_type) in existing:
                continue
            model = _model_plan(ifc_file, storey)
            if model is not None:
                plan = duplicate_model_plan(ifc_file, model)  # fork review 12-22: without the source's fork psets
            else:
                plan = _new_drawing(ifc_file, "PLAN_VIEW", storey.id())
            label = self.area_type.replace("_", " + ")
            _rename(plan, tool.Drawing.ensure_unique_drawing_name(f"AREAPLAN {label} {(storey.Name or '').upper()}"))
            ps = ifcopenshell.api.pset.add_pset(ifc_file, product=plan, name=PLAN_PSET)
            ifcopenshell.api.pset.edit_pset(ifc_file, pset=ps, properties={"Typ": self.area_type})
            made += 1
        # frame every area plan of this type on its outline (also refreshes plans made before)
        building = (ifc_file.by_type("IfcBuilding") or [None])[0]
        off = _offsets()
        for (level, kind), plan in area_plans(ifc_file).items():
            if kind != self.area_type:
                continue
            if kind == "BYA":
                polys = logic.from_json(stored(building).get("BYA")) if building is not None else []
            else:
                storey = next((s for s in ifc_file.by_type("IfcBuildingStorey") if s.GlobalId == level), None)
                polys = logic.from_json(stored(storey).get("BTA")) if storey is not None else []
            if polys:
                _frame(ifc_file, plan, to_blender(polys, off))
        bpy.ops.bim.load_drawings()
        self.report({"INFO"}, f"{made} area plan(s) made; they are filled when you create the drawing.")
