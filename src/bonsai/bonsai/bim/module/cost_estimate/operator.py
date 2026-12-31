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
"""Asking what the house costs (fork, 2026-12-31)."""

from __future__ import annotations

import os
import shutil
import time
from collections import Counter, defaultdict
from pathlib import Path

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element as ue

import bonsai.tool as tool
from bonsai.bim.module.analysis import answer
from bonsai.bim.module.analysis.answer import Answer, Row
from bonsai.bim.module.cost_estimate import estimate as sums
from bonsai.bim.module.cost_estimate import read
from bonsai.bim.module.cost_estimate.prices import SHIPPED, BadPrices, Climate, Index, Prices, statistics
from bonsai.bim.module.curtain_wall.builder import _set_pset
from bonsai.bim.module.frame.operator import kronor

PSET = "AS_Kostnad"  # on each element
PROJECT_PSET = "AS_Kalkyl"  # on the project: settings and sums
SETTINGS = {"site": "Arbetsplats %", "fee": "Entreprenörarvode %", "unforeseen": "Oförutsett %", "vat": "Moms %", "kind": "Hustyp", "region": "Region", "links": "Räkna länkade filer"}  # fmt: skip
KINDS = {"HOUSE": "Småhus", "FLATS": "Flerbostadshus"}
REGIONS = ("Riket", "Stor-Stockholm", "Stor-Göteborg", "Stor-Malmö", "Norra Sverige", "Mellansverige", "Södra Sverige")
_last: sums.Estimate | None = None  # for the Excel file


def swedish(value: float, digits: int = 0) -> str:
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",")


def price_path() -> Path:
    return Path(bpy.utils.user_resource("CONFIG", path="bonsai", create=True)) / "Prislista byggdelar.csv"


def prices() -> Prices:
    own = price_path()
    return Prices(own if own.exists() else SHIPPED)


_looked = (0.0, 0)  # when, and how old the price list was then


def stamp(now: bool = False) -> tuple:
    """What the model and the price list look like now. Quick."""
    from bonsai.tool import spatial

    global _looked
    if now or time.monotonic() - _looked[0] > 2:  # the panel asks for every picture
        own = price_path()
        _looked = time.monotonic(), own.stat().st_mtime_ns if own.exists() else 0
    return spatial._GEOM_CACHE_TOKEN, _looked[1]


def forget() -> None:
    global _last
    _last = None


def _project():
    return tool.Ifc.get().by_type("IfcProject")[0]


# ---------------------------------------------------------------- the answer


def _rows(e: sums.Estimate, building: read.Building, region: str) -> list[Row]:
    out = []
    for part, lines in e.groups():
        cost = sum(l.cost for l in lines)
        amounts = defaultdict(float)
        for line in lines:
            amounts[line.unit] += line.amount
        size = " + ".join(
            f"{swedish(v, 0 if u == 'st' else 1)} {'pcs' if u == 'st' else u}" for u, v in amounts.items()
        )
        unit = f", {kronor(cost / next(iter(amounts.values())))} each" if len(amounts) == 1 else ""
        note = size + (unit.replace(" each", f" per {next(iter(amounts))}") if "st" not in amounts else unit)
        guess = sum(l.guess for l in lines)
        if guess:
            note += ", guessed price" if guess > 0.99 * cost else f", {guess / cost * 100:.0f} % guessed"
        ids = list(dict.fromkeys(l.item.gid for l in lines if l.item.gid))
        out.append(Row(sums.ENGLISH.get(part, part), f"{kronor(cost)}   {cost / e.parts * 100:.0f} %", "FACT", note, ids, "Building parts"))  # fmt: skip
    s = e.settings
    add = lambda name, value, note="", group="Sum", state="FACT": out.append(Row(name, value, state, note, [], group))
    add("Building parts", kronor(e.parts))
    add(f"Building site {s.site:g} %", kronor(e.site), "Site huts, scaffolding, cranes, supervision")
    add(f"Contractor's fee {s.fee:g} %", kronor(e.fee), "On building parts and site")
    add(f"Unforeseen {s.unforeseen:g} %", kronor(e.unforeseen))
    add(f"VAT {s.vat:g} %", kronor(e.vat))
    add("Total with VAT", kronor(e.total), "Without land, design, permits, connections, interest and garden")
    if e.bta > 0:
        add(
            "Per m² BTA",
            kronor(e.total / e.bta),
            e.doubt() or f"BTA {swedish(e.bta, 1)} m², with VAT",
            "Per m²",
            "CLOSE" if e.doubt() else "FACT",
        )
    if e.boa > 0:
        note = "with VAT" if e.boa_is == "BOA" else "with VAT. No apartments are marked, so this is BRA and not BOA"
        add(f"Per m² {e.boa_is}", kronor(e.total / e.boa), f"{e.boa_is} {swedish(e.boa, 1)} m², {note}", "Per m²")
    if c := sums.compared(e, statistics(), Index(), region):
        far = "OK" if 0.7 <= c["ratio"] <= 1.4 else "CLOSE"
        kind = "one-family houses built in groups" if e.kind == "Småhus" else "multi-family houses"
        add(f"SCB {c['year']}, {kind}", f"{kronor(c['now'])} per m²", f"This house is at {c['ratio'] * 100:.0f} % of it. SCB: {kronor(c['published'])} per m² with VAT, without land ({region}, {c['projects']} projects), of which 82 % for the contractor, moved to today with the cost index", "Compared with", far)  # fmt: skip
    if e.co2 > 0 and e.bta > 0:
        have = [l for l in e.lines if l.co2 is not None]
        value = e.co2 / e.bta
        most = sums.limit(e, e.boa)
        add("Climate, at least", f"{value:.0f} kg CO2e per m² BTA", f"Only {len(have)} of {len(e.lines)} parts are in it. Boverket has proposed at most {most} from 2030; it is not decided, and more parts belong in it", "Climate", "BAD" if value > most else "FACT")  # fmt: skip
        for part, lines in e.groups():
            own = [l for l in lines if l.co2 is not None]
            if own:
                add(sums.ENGLISH.get(part, part), f"{swedish(sum(l.co2 for l in own))} kg CO2e", f"{len(own)} of {len(lines)}", "Climate")  # fmt: skip
    return out


def _rests_on(e: sums.Estimate, building: read.Building, index: Index) -> list[str]:
    share = e.guessed / e.parts * 100 if e.parts else 0
    own = price_path().exists()
    out = ([e.doubt()] if e.doubt() else []) + [
        f"{share:.0f} % of the building parts rests on guessed prices. Put your own in the price list",
        "The price list is your own copy" if own else "The price list is the one that came with the program",
        f"The other prices are published guide prices. Prices are moved to {index.last} with SCB's cost index",
        "Site, fee and unforeseen are the percentages you see; the first ones are guesses",
        "Heating, water, ventilation and electricity are a guess per m² BTA: the model does not hold them",
        "BTA is measured from the outlines of the storeys. Courtyards count, and low rooms under a sloping roof too",
    ]
    doubts = Counter(l.item.uncertain for l in e.lines if l.item.uncertain)
    out += [f"{n} part{'s' * (n > 1)}: {why}" for why, n in doubts.items()]
    if e.no_climate:
        names = ", ".join(n for n, _c in Counter(e.no_climate).most_common(6))
        out.append(f"Climate: Boverket's database 02.07.000, conservative values, A1 to A3, transport and waste. Not in it: {names}")  # fmt: skip
    return out + building.notes


def _left_out(e: sums.Estimate, building: read.Building) -> list[Row]:
    out = [Row(what, str(len(ids)), "FACT", why, list(ids)) for (what, why), ids in building.left_out.items()]
    found = defaultdict(list)
    for item in e.unpriced:
        found[item.part].append(item.gid)
    return [Row(sums.ENGLISH.get(p, p), str(len(ids)), "MISSING", "The price list has no row for them. Add one", ids) for p, ids in found.items()] + out  # fmt: skip


def _write(e: sums.Estimate) -> int:
    """What each element of the open file costs, on the element. Old values elsewhere are taken away."""
    ifc_file = tool.Ifc.get()
    values: dict[str, dict] = {}
    for line in e.lines:
        gid = line.item.gid
        if not gid:
            continue
        if line.item.part == "STOMME" and gid in values:
            values[gid]["Kostnad kr"] = round(values[gid]["Kostnad kr"] + line.cost, 0)
            values[gid]["Varav stomme kr"] = round(line.cost, 0)
            continue
        values[gid] = {"Byggdel": line.item.part.capitalize(), "Benämning": line.name, "Mängd": round(line.amount, 3), "Enhet": line.unit, "À-pris kr": round(line.each, 2), "Kostnad kr": round(line.cost, 0), "Varav stomme kr": None, "Uppskattat": line.guess > 0, "Klimat kg CO2e": None if line.co2 is None else round(line.co2, 1)}  # fmt: skip
    wrote = 0
    for pset in [p for p in ifc_file.by_type("IfcPropertySet") if p.Name == PSET]:
        for element in ue.get_elements_by_pset(pset):
            if element.GlobalId not in values:
                ifcopenshell.api.pset.remove_pset(ifc_file, product=element, pset=pset)
    for gid, value in values.items():
        try:
            element = ifc_file.by_guid(gid)
        except RuntimeError:
            continue  # in a linked file: that file is not ours to write in
        before = ue.get_pset(element, PSET, should_inherit=False) or {}
        if {k: v for k, v in before.items() if k != "id"} != {k: v for k, v in value.items() if v is not None}:
            _set_pset(ifc_file, element, PSET, value)
        wrote += 1
    return wrote


class CostEstimate(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_cost_estimate"
    bl_label = "Cost Estimate"
    bl_description = "An early estimate of what the house costs: building parts, mark-ups, total and per m², from the model and the price list"  # fmt: skip
    bl_options = {"REGISTER", "UNDO"}

    site: bpy.props.FloatProperty(name="Building Site %", description="Site huts, scaffolding, cranes and supervision", default=12, min=0, max=60, precision=1)  # fmt: skip
    fee: bpy.props.FloatProperty(name="Contractor's Fee %", description="The contractor's office and profit", default=10, min=0, max=60, precision=1)  # fmt: skip
    unforeseen: bpy.props.FloatProperty(name="Unforeseen %", description="More early on, less when the drawings are done", default=10, min=0, max=60, precision=1)  # fmt: skip
    vat: bpy.props.FloatProperty(name="VAT %", default=sums.VAT, min=0, max=50, precision=1)
    kind: bpy.props.EnumProperty(
        name="Kind of House",
        description="Which statistics and which cost index it is held against",
        items=(
            ("AUTO", "From the Model", "More than two apartments is a multi-family house"),
            ("HOUSE", "One-Family House", ""),
            ("FLATS", "Multi-Family House", ""),
        ),
    )
    region: bpy.props.EnumProperty(name="Region", description="For the comparison with SCB only. Your prices stay as they are", items=[(r, r if r != "Riket" else "All of Sweden", "") for r in REGIONS])  # fmt: skip
    links: bpy.props.BoolProperty(name="Count Linked Files", description="Walls and windows may lie in other files. What is drawn in two files is counted once", default=True)  # fmt: skip

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def invoke(self, context, event):
        stored = ue.get_pset(_project(), PROJECT_PSET) or {}
        for key, name in SETTINGS.items():
            if name in stored:
                try:
                    setattr(self, key, stored[name])
                except TypeError:  # a region or kind that is not there any more
                    pass
        return context.window_manager.invoke_props_dialog(self, width=420, title="Cost Estimate", confirm_text="Work Out")  # fmt: skip

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        for key in ("site", "fee", "unforeseen", "vat"):
            layout.prop(self, key)
        layout.separator()
        for key in ("kind", "region", "links"):
            layout.prop(self, key)
        layout.separator()
        layout.operator("bim.fork_cost_estimate_prices", icon="FILE_TEXT")
        layout.label(text="An early estimate, not a tender.", icon="INFO")

    def _execute(self, context):
        global _last
        try:
            table = prices()
        except BadPrices as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        building = read.building(self.links)
        kind = KINDS.get(self.kind) or KINDS["FLATS" if building.apartments > 2 else "HOUSE"]
        index = Index()
        boa, boa_is = (building.boa, "BOA") if building.boa > 0 else (building.bra, "BRA")
        settings = sums.Settings(self.site, self.fee, self.unforeseen, self.vat)
        e = sums.estimate(building.items, table, index, Climate(), settings, building.bta, boa, boa_is, kind)
        stored = {name: getattr(self, key) for key, name in SETTINGS.items()}
        if not e.lines:
            answer.keep(Answer("COST", "Nothing to put a price on", "MISSING", left_out=_left_out(e, building), files=building.files, stamp=stamp(True)))  # fmt: skip
            self.report({"WARNING"}, "There is nothing in the model to put a price on")
            return {"FINISHED"}
        _write(e)
        amounts = {"Byggdelar kr": e.parts, "Entreprenadkostnad kr": e.before_vat, "Totalt inkl. moms kr": e.total, "Varav uppskattade priser kr": e.guessed, "BTA m²": e.bta, f"{boa_is} m²": e.boa}  # fmt: skip
        _set_pset(tool.Ifc.get(), _project(), PROJECT_PSET, {**stored, **{k: round(v, 1) for k, v in amounts.items()}, "Prisnivå": index.last, "Räknat som": kind})  # fmt: skip
        share = e.guessed / e.parts
        headline = f"About {swedish(round(e.total / 1e6, 1), 1)} million kr with VAT" + (f", {kronor(e.total / e.bta)} per m² BTA" if e.bta else "")  # fmt: skip
        _last = e
        answer.keep(Answer("COST", headline, "CLOSE" if share > 0.2 or e.unpriced else "FACT", _rows(e, building, self.region), _rests_on(e, building, index), _left_out(e, building), building.files, stamp=stamp(True)))  # fmt: skip
        self.report({"INFO"}, f"{headline}. {share * 100:.0f} % of the prices are guesses")
        return {"FINISHED"}


class OpenPrices(bpy.types.Operator):
    bl_idname = "bim.fork_cost_estimate_prices"
    bl_label = "Open Price List"
    bl_description = "Open the prices of building parts in Excel. Change them there, save, and work out the estimate again"  # fmt: skip

    def execute(self, context):
        path = price_path()
        if not path.exists():
            shutil.copyfile(SHIPPED, path)
        bpy.ops.wm.path_open(filepath=str(path))
        self.report({"INFO"}, f"Change the prices and save: {path}")
        return {"FINISHED"}


def table(e: sums.Estimate) -> tuple[list[str], list[list[str]]]:
    """The estimate as an architect hands it on: one row per kind of part, in Swedish."""
    climate = e.co2 > 0
    headers = ["Byggdel", "Benämning", "Typ", "Mängd", "Enhet", "À-pris kr", "Kostnad kr", "Andel %", "Uppskattat pris"] + (["Klimat kg CO2e"] if climate else []) + ["Källa"]  # fmt: skip
    rows: list[list[str]] = []
    n = lambda v, d=0: f"{v:.{d}f}".replace(".", ",")
    for part, lines in e.groups():
        kinds = defaultdict(list)
        for line in lines:
            kinds[line.name, (line.item.names or ("",))[0] if part not in ("BADRUM", "WC", "TVÄTT") else "", line.unit, round(line.each, 2), line.source].append(line)  # fmt: skip
        for (name, type_name, unit, each, source), same in kinds.items():
            cost = sum(l.cost for l in same)
            co2 = [l.co2 for l in same if l.co2 is not None]
            rows.append([part.capitalize(), name, type_name, n(sum(l.amount for l in same), 2), unit, n(each, 2), n(cost), n(cost / e.parts * 100, 1), "ja" if any(l.guess for l in same) else ""] + ([n(sum(co2)) if co2 else ""] if climate else []) + [source])  # fmt: skip
    blank = [""] * (len(headers) - 7)

    def total(name, cost, what=""):
        rows.append([name, what, "", "", "", "", n(cost), *blank])

    s = e.settings
    total("Summa byggdelar", e.parts)
    total("Arbetsplats", e.site, f"{s.site:g} %".replace(".", ","))
    total("Entreprenörarvode", e.fee, f"{s.fee:g} %".replace(".", ","))
    total("Oförutsett", e.unforeseen, f"{s.unforeseen:g} %".replace(".", ","))
    total("Moms", e.vat, f"{s.vat:g} %".replace(".", ","))
    total("Totalt inkl. moms", e.total, "utan mark, projektering, avgifter och ränta")
    if e.bta:
        total("Per m² BTA", e.total / e.bta, f"BTA {n(e.bta, 1)} m²")
    if e.boa:
        total(f"Per m² {e.boa_is}", e.total / e.boa, f"{e.boa_is} {n(e.boa, 1)} m²")
    return headers, rows


class ExportEstimate(bpy.types.Operator):
    bl_idname = "bim.fork_cost_estimate_excel"
    bl_label = "Estimate to Excel"
    bl_description = "Write the estimate that was worked out last to schedules/Kostnadskalkyl.xlsx beside the IFC"

    @classmethod
    def poll(cls, context):
        if _last is None or not tool.Ifc.get_path():
            cls.poll_message_set("Save the project and work out the estimate first.")
            return False
        return True

    def execute(self, context):
        from bonsai.bim.module.schedule.export import write_xlsx

        folder = os.path.join(os.path.dirname(tool.Ifc.get_path()), "schedules")
        path, draft = os.path.join(folder, "Kostnadskalkyl.xlsx"), os.path.join(folder, "Kostnadskalkyl.tmp.xlsx")
        try:
            os.makedirs(folder, exist_ok=True)
            write_xlsx(draft, f"Kostnadskalkyl, tidigt skede, prisnivå {Index().last}", *table(_last))
            os.replace(draft, path)
        except OSError as error:
            if os.path.exists(draft):
                os.remove(draft)
            busy = isinstance(error, PermissionError)
            self.report({"ERROR"}, "Kostnadskalkyl.xlsx is open in another program. Close it and try again" if busy else str(error))  # fmt: skip
            return {"CANCELLED"}
        old = answer.current("COST") is None or answer.stale("COST", stamp(True))
        self.report({"WARNING" if old else "INFO"}, f"Written: {path}" + (". The model has changed since it was worked out" if old else ""))  # fmt: skip
        return {"FINISHED"}


def card(element) -> str | None:
    """What the card of one object says: "36 100 kr". From the IFC, quick."""
    found = ue.get_pset(element, PSET, should_inherit=False) if element is not None else None
    if not found or "Kostnad kr" not in found:
        return None
    return kronor(found["Kostnad kr"]) + (" (guessed price)" if found.get("Uppskattat") else "")


classes = (CostEstimate, OpenPrices, ExportEstimate)
