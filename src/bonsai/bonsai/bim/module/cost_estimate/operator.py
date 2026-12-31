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
from bonsai.bim.module.apartment import core as apartments
from bonsai.bim.module.cost_estimate import estimate as sums
from bonsai.bim.module.cost_estimate import read, words
from bonsai.bim.module.cost_estimate import rules as rule_sets
from bonsai.bim.module.cost_estimate.prices import HEADER, BadPrices, Climate, Index, Own, Prices, statistics
from bonsai.bim.module.cost_estimate.rules import RuleSet
from bonsai.bim.module.curtain_wall.builder import _set_pset

PSET = "AS_Cost"  # on each element
PROJECT_PSET = "AS_CostEstimate"  # on the project: settings and sums
SETTINGS = {"rules": "Rules", "site": "SitePercent", "fee": "FeePercent", "unforeseen": "UnforeseenPercent", "vat": "VatPercent", "kind": "KindOfHouse", "region": "Region", "links": "CountLinkedFiles"}  # fmt: skip
OF_RULES = ("site", "fee", "unforeseen", "vat")  # what a rule set has a usual value for
EXCEL = "Cost estimate.xlsx"
_last: sums.Estimate | None = None  # for the Excel file
_last_rules: RuleSet | None = None
_told: Answer | None = None  # what this file was told
_lists: dict[tuple, list] = {}  # Blender forgets the texts of a list that nobody holds


def plain(value: float, digits: int = 0) -> str:
    return f"{value:,.{digits}f}".replace(",", " ")


def _project():
    return tool.Ifc.get().by_type("IfcProject")[0]


def current_rules() -> RuleSet:
    """Those the project was worked out with last."""
    stored = ue.get_pset(_project(), PROJECT_PSET, "Rules") if tool.Ifc.get() else None
    return rule_sets.get(stored or "")


# ---------------------------------------------------------------- the price list


def price_path(chosen: RuleSet) -> Path:
    name = chosen.own_prices or f"Building part prices {chosen.key}.csv"
    return Path(bpy.utils.user_resource("CONFIG", path="bonsai", create=True)) / name


def prices(chosen: RuleSet) -> Prices | Own:
    """The user's own list first, ours for the rest."""
    own = price_path(chosen)
    if not own.exists() and chosen.prices is None:
        raise BadPrices(f"There are no prices for {chosen.name}. Press Open Price List and write them")
    ours = Prices(chosen.prices) if chosen.prices is not None else None
    if not own.exists():
        return ours
    return Own(Prices(own), ours, Prices(chosen.prices_before) if chosen.prices_before else None)


def _older(table: Prices | Own) -> str:
    """What to say when a copy of our list holds prices that we have changed since."""
    if not isinstance(table, Own) or not table.old:
        return ""
    names = ", ".join(dict.fromkeys(words.shown(r.part) for r in table.old))
    return f"{len(table.old)} row{'s' * (len(table.old) > 1)} in your copy of the price list still {'have' if len(table.old) > 1 else 'has'} our old price ({names}). Our new one is used. To keep the old price, write your own source beside it"  # fmt: skip


_looked = (0.0, 0)  # when, and how old the price list was then


def stamp(now: bool = False) -> tuple:
    """What the model and the price list look like now. Quick."""
    from bonsai.tool import spatial

    global _looked
    if now or time.monotonic() - _looked[0] > 2:  # the panel asks for every picture
        own = price_path(_last_rules or rule_sets.get())
        _looked = time.monotonic(), own.stat().st_mtime_ns if own.exists() else 0
    return spatial._GEOM_CACHE_TOKEN, _looked[1]


def forget() -> None:
    global _last, _last_rules, _told
    _last = _last_rules = _told = None


def told() -> Answer | None:
    """The answer, when it is about the file that is open."""
    now = answer.current("COST")
    return now if now is not None and now is _told else None


def _keep(e: sums.Estimate | None, chosen: RuleSet, headline: str, state: str, **more) -> None:
    global _last, _last_rules, _told
    _last, _last_rules = e, chosen
    _told = Answer("COST", headline, state, stamp=stamp(True), **more)
    answer.keep(_told)


# ---------------------------------------------------------------- the answer


def _headline(e: sums.Estimate, chosen: RuleSet) -> str:
    """ "3.8 to 4.7 million kr with VAT, about 4.2. 25 300 kr per m² BTA" """
    if e.total >= 1e6:
        n = 1 if e.total < 1e8 else 0
        low, high, about = (plain(v / 1e6, n) for v in (e.low, e.high, e.total))
        unit = f"million {chosen.currency}".strip()
    else:
        low, high, about = (plain(round(v, -3 if e.total >= 1e4 else 0)) for v in (e.low, e.high, e.total))
        unit = chosen.currency
    out = f"{low} to {high} {unit} {_with_vat(e.settings, chosen)}, about {about}"
    return out + (f". {chosen.money(e.total / e.gross)} per m² {chosen.gross[0]}" if e.gross > 0 else "")


def _with_vat(s: sums.Settings, chosen: RuleSet) -> str:
    return f"with {chosen.vat_name}" if s.vat else f"without {chosen.vat_name}"


def _meaning(area: tuple) -> str:
    """ "BTA (gross floor area)" where it is said the first time."""
    return f"{area[0]} ({area[1]})" if area[1] else area[0]


def _named(area: tuple) -> str:
    """As a property: BTA, or GrossFloorArea where the area has no name of its own."""
    return area[0] if area[1] else area[0].title().replace(" ", "")


def _unit(unit: str, chosen: RuleSet) -> str:
    return f"m² {chosen.gross[0]}" if unit == "m² floor" else unit


def _rows(e: sums.Estimate, chosen: RuleSet, index: Index, region: str) -> list[Row]:
    out, money, taxed = [], chosen.money, _with_vat(e.settings, chosen)
    sure = "How sure it is"
    why = f"Our own judgement: a price with a source may be {sums.SURE * 100:.0f} % off, a guessed one {sums.UNSURE * 100:.0f} %"  # fmt: skip
    out.append(Row("Lowest", money(e.low), "FACT", f"{why}. The sum is {taxed}", [], sure))  # fmt: skip
    out.append(Row("Highest", money(e.high), "FACT", why, [], sure))
    share = e.guessed / e.parts
    out.append(Row("Rests on guessed prices", f"{share * 100:.0f} %", "CLOSE" if share > 0.2 else "FACT", "Write your own prices in the price list. One row is enough, and ours are used for the rest", [], sure))  # fmt: skip
    for _part, name, cost, lines in e.ask_for():
        amount = sum(l.amount for l in lines)
        note = f"{plain(amount, 0 if lines[0].unit == 'pcs' else 1)} {_unit(lines[0].unit, chosen)}, guessed at {money(cost / amount)} " + ("each" if lines[0].unit == "pcs" else f"per {_unit(lines[0].unit, chosen)}") + ". Ask a builder what it costs, finished"  # fmt: skip
        out.append(Row(name, money(cost), "FACT", note, list(dict.fromkeys(l.item.gid for l in lines if l.item.gid)), "Ask a builder for these prices first"))  # fmt: skip
    out.append(Row("Paid for beside the contract", "", "FACT", "Land, design, permits, connections, interest, garden, and ground works beyond the slab, such as piling", [], "Not in the sum"))  # fmt: skip
    for part, lines in e.groups():
        cost = sum(l.cost for l in lines)
        amounts = defaultdict(float)
        for line in lines:
            amounts[line.unit] += line.amount
        note = " + ".join(f"{plain(v, 0 if u == 'pcs' else 1)} {_unit(u, chosen)}" for u, v in amounts.items())
        if len(amounts) == 1:
            unit, amount = next(iter(amounts.items()))
            note += f", {money(cost / amount)} " + ("each" if unit == "pcs" else f"per {_unit(unit, chosen)}")
        guess = sum(l.guess for l in lines)
        if guess:
            note += ", guessed price" if guess > 0.99 * cost else f", {guess / cost * 100:.0f} % guessed"
        if part == "INSTALLATIONS":
            note += ". Heating, water, drains, ventilation and electricity"
        ids = list(dict.fromkeys(l.item.gid for l in lines if l.item.gid))
        out.append(Row(words.shown(part), f"{money(cost)}   {cost / e.parts * 100:.0f} %", "FACT", note, ids, "Building parts"))  # fmt: skip
    s = e.settings
    add = lambda name, value, note="", group="Sum", state="FACT": out.append(Row(name, value, state, note, [], group))
    add("Building parts", money(e.parts))
    add(f"Building site {s.site:g} %", money(e.site), "Site huts, scaffolding, cranes, supervision")
    add(f"Contractor's fee {s.fee:g} %", money(e.fee), "On building parts and site")
    add(f"Unforeseen {s.unforeseen:g} %", money(e.unforeseen))
    add(f"{chosen.vat_name} {s.vat:g} %", money(e.vat))
    add(f"Total {taxed}", money(e.total), "Without land, design, permits, connections, interest and garden")
    if e.gross > 0:
        note = e.doubt() or f"{plain(e.gross, 1)} m² {chosen.gross[0]}, {taxed}"
        add(
            f"Per m² {_meaning(chosen.gross)}",
            money(e.total / e.gross),
            note,
            "Per m²",
            "CLOSE" if e.doubt() else "FACT",
        )
    if e.homes > 0:
        area = chosen.homes if e.homes_marked else chosen.inner
        note = f"{plain(e.homes, 1)} m², {taxed}"
        if not e.homes_marked:
            note += f". No apartments are marked, so this is {area[0]} and not {_meaning(chosen.homes)}"
        add(f"Per m² {_meaning(area)}", money(e.total / e.homes), note, "Per m²")
    if c := sums.compared(
        e, statistics(chosen.statistics), index, region, contractor := chosen.usual("contractor", e.kind)
    ):
        far = "OK" if 0.7 <= c["ratio"] <= 1.4 else "CLOSE"
        parts = f", of which {contractor * 100:.1f} % for the contractor" if contractor < 1 else ""
        moved = f", moved to {index.last} with the cost index" if index.last else ""
        add(f"{chosen.statistics_name} {c['year']}, {chosen.kinds[e.kind]}", f"{money(c['now'])} per m²", f"This house is at {c['ratio'] * 100:.0f} % of it. {chosen.statistics_name}: {money(c['published'])} per m² {chosen.statistics_means} ({region}, {c['projects']} projects){parts}{moved}", "Compared with", far)  # fmt: skip
    if e.co2 > 0 and e.gross > 0:
        have = [l for l in e.lines if l.co2 is not None]
        value, most = e.co2 / e.gross, chosen.limit(e.kind, e.heated)
        note = f"Only {len(have)} of {len(e.lines)} parts are in it"
        per = f"kg CO2e per m² {chosen.gross[0]}"
        add("Climate, at least", f"{value:.0f} {per}", note, "Climate")
        if usual := chosen.climate_usual.get(e.kind):
            add("What others declare", f"{usual:g} {per}", chosen.climate_usual_says, "Climate")
        if most is not None:  # nothing is broken by going over a proposal, so there is no verdict
            add("Proposed limit from 2030", f"{most:g} {per}", chosen.climate_says, "Climate")
        for part, lines in e.groups():
            own = [l for l in lines if l.co2 is not None]
            if own:
                add(words.shown(part), f"{plain(sum(l.co2 for l in own))} kg CO2e", f"{len(own)} of {len(lines)}", "Climate")  # fmt: skip
    return out


def _rests_on(e: sums.Estimate, building: read.Building, index: Index, chosen: RuleSet, table: Prices | Own, assumed: bool) -> list[str]:  # fmt: skip
    out = []
    if e.doubt():
        out.append(e.doubt())
    out.append(f"{e.guessed / e.parts * 100:.0f} % of the building parts rests on guessed prices or sizes")
    out.append(f"The lowest and the highest sum: {sums.SURE * 100:.0f} % off for prices with a source and {sums.UNSURE * 100:.0f} % for guessed ones, all in the same direction. That is our own judgement")  # fmt: skip
    ours = "The price list is the one that came with the program. What is not a guess in it has its source there"
    if isinstance(table, Own) and table.mine:
        used = {l.name for l in e.lines if l.own}
        idle = [r.name or words.shown(r.part) for r in table.mine if r.name not in used]
        out.append(f"Your own price list goes first: {len(table.mine) - len(idle)} of its {len(table.mine)} own rows are used, and our prices for the rest")  # fmt: skip
        if idle:
            out.append(f"Nothing in the model took these rows of yours: {', '.join(idle[:6])}")
    else:
        out.append(ours)
    if older := _older(table):
        out.append(older)
    if assumed and e.kind == "HOUSE" and (e.gross > 400 or any(l.item.part == "LIFT" for l in e.lines)):
        out.append("Counted as a one-family house, because no more than two apartments are marked. If it is a multi-family house, say so in the settings: other prices are used then")  # fmt: skip
    if index.last:
        out.append(f"Prices are moved to {index.last} with {chosen.index_name}")
    s, site = e.settings, chosen.usual("site", e.kind)
    usual = [
        (s.site, chosen.site if site == chosen.site else 0, "site"),
        (s.fee, chosen.fee, "fee"),
        (s.unforeseen, chosen.unforeseen, "unforeseen"),
    ]
    if guessed := [name for value, usually, name in usual if value and abs(value - usually) < 1e-4]:
        out.append(
            f"The percentages for {' and '.join(guessed)} are the program's guesses. Change them in the settings"
        )
    if abs(s.site - site) > 1e-4 and any(abs(s.site - chosen.usual("site", k)) < 1e-4 for k in chosen.kinds):
        out.append(f"The building site is counted at {s.site:g} %, but {site:g} % is usual for {chosen.kinds[e.kind]}. Change it in the settings")  # fmt: skip
    if e.kind == "FLATS" and e.gross and not any(l.item.part == "LIFT" for l in e.lines):
        out.append("No lift is drawn, so none is in the sum")
    if any(l.item.part == "INSTALLATIONS" for l in e.lines):
        out.append(f"Installations are a price per m² {chosen.gross[0]}: the model does not hold them")
    out.append(f"{chosen.gross[0][0].upper()}{chosen.gross[0][1:]} is measured from the outlines of the storeys. Courtyards count, and low rooms under a sloping roof too")  # fmt: skip
    doubts = Counter(l.item.uncertain for l in e.lines if l.item.uncertain)
    out += [f"{n} part{'s' * (n > 1)}: {why}" for why, n in doubts.items()]
    if chosen.climate:
        names = ", ".join(n for n, _c in Counter(e.no_climate).most_common(6))
        out.append(f"Climate: {chosen.climate_name}" + (f". Not in it: {names}" if names else ""))
    return out + building.notes


def _left_out(e: sums.Estimate, building: read.Building) -> list[Row]:
    out = [Row(what, str(len(ids)), "FACT", why, list(ids)) for (what, why), ids in building.left_out.items()]
    found = defaultdict(list)
    for item in e.unpriced:
        found[item.part].append(item.gid)
    return [Row(words.shown(p), str(len(ids)), "MISSING", "The price list has no row for them. Add one", ids) for p, ids in found.items()] + out  # fmt: skip


# ---------------------------------------------------------------- what is stored


def _write(e: sums.Estimate, chosen: RuleSet) -> None:
    """What each element of the open file costs, on the element. Old values elsewhere are taken away."""
    ifc_file = tool.Ifc.get()
    cost, of_frame = chosen.named("Cost"), chosen.named("OfWhichFrame")
    values: dict[str, dict] = {}
    for line in e.lines:
        gid = line.item.gid
        if not gid:
            continue
        if line.item.part == "FRAME" and gid in values:
            values[gid][cost] = round(values[gid][cost] + line.cost, 0)
            values[gid][of_frame] = round(line.cost, 0)
            values[gid]["IsEstimated"] |= line.guess > 0
            continue
        values[gid] = {"BuildingPart": words.PARTS[line.item.part][1], "Description": line.name, "Quantity": round(line.amount, 3), "Unit": line.unit, "UnitPrice": round(line.each, 2), cost: round(line.cost, 0), "IsEstimated": line.guess > 0}  # fmt: skip
        if line.co2 is not None:
            values[gid]["ClimateKgCO2e"] = round(line.co2, 1)
    for pset in [p for p in ifc_file.by_type("IfcPropertySet") if p.Name == PSET]:
        for element in ue.get_elements_by_pset(pset):
            if element.GlobalId not in values:
                ifcopenshell.api.pset.remove_pset(ifc_file, product=element, pset=pset)
    for gid, value in values.items():
        try:
            element = ifc_file.by_guid(gid)
        except RuntimeError:
            continue  # in a linked file: that file is not ours to write in
        _put(element, PSET, value)


def _put(element, name: str, values: dict) -> None:
    """The set holds these and nothing older."""
    before = {k: v for k, v in (ue.get_pset(element, name, should_inherit=False) or {}).items() if k != "id"}
    if before != values:
        _set_pset(tool.Ifc.get(), element, name, {**dict.fromkeys(before), **values})


# ---------------------------------------------------------------- the presses


def _rules(self, context):
    items = [(r.key, r.name, "") for r in rule_sets.every().values()]
    return _lists.setdefault(tuple(items), items)


def _kind_now(self) -> str:
    """HOUSE or FLATS, before the model is read. Quick: only the open file is asked."""
    if self.kind != "AUTO":
        return self.kind
    ifc_file = tool.Ifc.get()
    homes = [z for z in apartments.apartments(ifc_file) if not apartments.is_premises(z)] if ifc_file else ()
    return "FLATS" if len(homes) > 2 else "HOUSE"


def _new_kind(self, context):
    """The percentage of the other kind of house becomes that of this one. One that somebody has typed stays."""
    chosen = rule_sets.get(self.rules)
    if any(abs(self.site - chosen.usual("site", k)) < 1e-4 for k in chosen.kinds):
        self.site = chosen.usual("site", _kind_now(self))


def _regions(self, context, edit_text):
    return list(rule_sets.get(self.rules).regions)


def _new_rules(self, context):
    chosen = rule_sets.get(self.rules)
    for key in OF_RULES:
        setattr(self, key, chosen.usual(key, _kind_now(self)))
    self.region = next(iter(chosen.regions), "")


class CostEstimate(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_cost_estimate"
    bl_label = "Cost Estimate"
    bl_description = "An early estimate of what the house costs: building parts, mark-ups, total and per m², from the model and the price list"  # fmt: skip
    bl_options = {"REGISTER", "UNDO"}

    rules: bpy.props.EnumProperty(name="Rules", description="The country: its prices, VAT, cost index and statistics", items=_rules, update=_new_rules)  # fmt: skip
    site: bpy.props.FloatProperty(name="Building Site %", description="Site huts, scaffolding, cranes and supervision", min=0, max=60, precision=1)  # fmt: skip
    fee: bpy.props.FloatProperty(name="Contractor's Fee %", description="The contractor's office and profit", min=0, max=60, precision=1)  # fmt: skip
    unforeseen: bpy.props.FloatProperty(name="Unforeseen %", description="More early on, less when the drawings are done", min=0, max=60, precision=1)  # fmt: skip
    vat: bpy.props.FloatProperty(name="VAT %", min=0, max=50, precision=1)
    kind: bpy.props.EnumProperty(
        name="Kind of House",
        description="Prices, cost index and statistics are not the same for them",
        items=(
            ("AUTO", "From the Model", "More than two apartments is a multi-family house"),
            ("HOUSE", "One-Family House", ""),
            ("FLATS", "Multi-Family House", ""),
        ),
        update=_new_kind,
    )
    region: bpy.props.StringProperty(name="Region", description="For the comparison with statistics only. Your prices stay as they are", search=_regions, search_options=set())  # fmt: skip
    links: bpy.props.BoolProperty(name="Count Linked Files", description="Walls and windows may lie in other files. What is drawn in two files is counted once", default=True)  # fmt: skip

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def _fill(self, stored: dict) -> None:
        """What nobody has set takes the project's own value, else the usual one of the rules."""
        given = {key: getattr(self, key) for key in SETTINGS if self.properties.is_property_set(key)}
        try:
            self.rules = given.get("rules") or stored.get("Rules") or rule_sets.get().key
        except TypeError:  # rules that are not there any more
            self.rules = rule_sets.get().key
        same = stored.get("Rules") == self.rules  # percentages of another country say nothing here
        _new_rules(self, None)
        for key, name in sorted(SETTINGS.items(), key=lambda s: s[0] != "kind"):  # it changes the usual percentages
            value = given.get(key, stored.get(name) if same or key in ("kind", "links") else None)
            if key != "rules" and value is not None:
                try:
                    setattr(self, key, value)
                except TypeError:  # written by hand, or by a later version
                    pass
        regions = rule_sets.get(self.rules).regions
        if self.region not in regions:
            self.region = next(iter(regions), "")

    def invoke(self, context, event):
        self._fill(ue.get_pset(_project(), PROJECT_PSET) or {})
        return context.window_manager.invoke_props_dialog(self, width=420, title="Cost Estimate", confirm_text="Work Out")  # fmt: skip

    def draw(self, context):
        chosen = rule_sets.get(self.rules)
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, "rules")
        layout.separator()
        for key in ("site", "fee", "unforeseen"):
            layout.prop(self, key)
        layout.prop(self, "vat", text=f"{chosen.vat_name} %")
        layout.separator()
        layout.prop(self, "kind")
        if chosen.regions:
            layout.prop(self, "region")
        layout.prop(self, "links")
        layout.separator()
        layout.operator("bim.fork_cost_estimate_prices", icon="FILE_TEXT").rules = self.rules
        layout.label(text="An early estimate, not a tender.", icon="INFO")

    def _execute(self, context):
        site_given = self.properties.is_property_set("site")
        self._fill({})
        # to set an operator's property marks the active object as changed. Let that pass now, or the answer looks old at once
        context.view_layer.update()
        chosen = rule_sets.get(self.rules)
        try:
            table = prices(chosen)
        except BadPrices as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        building = read.building(self.links, chosen.frame_vat)
        kind = self.kind if self.kind != "AUTO" else "FLATS" if building.apartments > 2 else "HOUSE"
        if not site_given:  # a linked file may hold the apartments
            self.site = chosen.usual("site", kind)
        index = Index(chosen.index)
        climate = Climate(chosen.climate) if chosen.climate else None
        homes, marked = (building.homes, True) if building.homes > 0 else (building.inner, False)
        settings = sums.Settings(self.site, self.fee, self.unforeseen, self.vat)
        e = sums.estimate(building.items, table, index, climate, settings, building.gross, homes, marked, kind)
        e.heated = building.heated
        _write(e, chosen)
        amounts = {"LowestTotalWithVat": e.low, "HighestTotalWithVat": e.high, "BuildingParts": e.parts, "TotalWithoutVat": e.before_vat, "TotalWithVat": e.total, "GuessedPrices": e.guessed}  # fmt: skip
        areas = {_named(chosen.gross): e.gross, _named(chosen.homes if marked else chosen.inner): e.homes}
        _put(_project(), PROJECT_PSET, {
            **{name: getattr(self, key) for key, name in SETTINGS.items()},
            **{chosen.named(name): round(value, 1) for name, value in amounts.items()},
            **{name: round(value, 1) for name, value in areas.items()},
            **({"PriceLevel": index.last} if index.last else {}),
            "CountedAs": kind,
        })  # fmt: skip
        if not e.lines:
            _keep(None, chosen, "Nothing to put a price on", "MISSING", left_out=_left_out(e, building), files=building.files)  # fmt: skip
            self.report({"WARNING"}, "There is nothing in the model to put a price on")
            return {"FINISHED"}
        headline = _headline(e, chosen)
        share = e.guessed / e.parts
        state = "CLOSE" if share > 0.2 or e.unpriced or e.doubt() else "FACT"
        _keep(e, chosen, headline, state, rows=_rows(e, chosen, index, self.region), rests_on=_rests_on(e, building, index, chosen, table, self.kind == "AUTO"), left_out=_left_out(e, building), files=building.files)  # fmt: skip
        self.report({"INFO"}, f"{headline}. {share * 100:.0f} % of it rests on guesses")
        return {"FINISHED"}


class OpenPrices(bpy.types.Operator):
    bl_idname = "bim.fork_cost_estimate_prices"
    bl_label = "Open Price List"
    bl_description = "Open the prices of building parts in Excel. Change them there, save, and work out the estimate again"  # fmt: skip

    rules: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        chosen = rule_sets.get(self.rules) if self.rules else current_rules()
        path = price_path(chosen)
        if not path.exists() and chosen.prices is not None:
            shutil.copyfile(chosen.prices, path)
        elif not path.exists():
            path.write_text(";".join(HEADER) + "\n", encoding="utf-8-sig")
        if not bpy.app.background:
            bpy.ops.wm.path_open(filepath=str(path))
        try:
            older = _older(prices(chosen))
        except BadPrices as error:
            older = str(error)
        self.report({"WARNING" if older else "INFO"}, f"Change the prices and save: {path}" + (f". {older}" if older else ""))  # fmt: skip
        return {"FINISHED"}


def table(e: sums.Estimate, chosen: RuleSet) -> tuple[list[str], list[list[str]]]:
    """The estimate as an architect hands it on: one row per kind of part."""
    climate = e.co2 > 0
    money = f" {chosen.currency}".rstrip()
    headers = ["Building part", "Description", "Type", "Quantity", "Unit", f"Unit price{money}", f"Cost{money}", "Share %", "Guess"] + (["Climate kg CO2e"] if climate else []) + ["Source"]  # fmt: skip
    rows: list[list[str]] = []
    n = lambda v, d=0: f"{v:.{d}f}"
    for part, lines in e.groups():
        kinds = defaultdict(list)
        for line in lines:
            type_name = "" if part in ("BATHROOM", "TOILET", "LAUNDRY") else (line.item.names or ("",))[0]
            kinds[line.name, type_name, line.unit, round(line.each, 2), line.source].append(line)
        for (name, type_name, unit, each, source), same in kinds.items():
            cost = sum(l.cost for l in same)
            co2 = [l.co2 for l in same if l.co2 is not None]
            rows.append([words.PARTS[part][1], name, type_name, n(sum(l.amount for l in same), 2), _unit(unit, chosen), n(each, 2), n(cost), n(cost / e.parts * 100, 1), "yes" if any(l.guess for l in same) else ""] + ([n(sum(co2)) if co2 else ""] if climate else []) + [source])  # fmt: skip
    blank = [""] * (len(headers) - 7)

    def total(name, cost, what=""):
        rows.append([name, what, "", "", "", "", n(cost), *blank])

    s = e.settings
    total("Sum of building parts", e.parts)
    total("Building site", e.site, f"{s.site:g} %")
    total("Contractor's fee", e.fee, f"{s.fee:g} %")
    total("Unforeseen", e.unforeseen, f"{s.unforeseen:g} %")
    total(chosen.vat_name, e.vat, f"{s.vat:g} %")
    total(f"Total {_with_vat(s, chosen)}", e.total, "without land, design, permits, connections, interest and garden")
    total("Lowest", e.low, "our own judgement")
    total("Highest", e.high, "our own judgement")
    if e.gross:
        total(f"Per m² {_meaning(chosen.gross)}", e.total / e.gross, f"{n(e.gross, 1)} m²")
    if e.homes:
        total(f"Per m² {_meaning(chosen.homes if e.homes_marked else chosen.inner)}", e.total / e.homes, f"{n(e.homes, 1)} m²")  # fmt: skip
    return headers, rows


class ExportEstimate(bpy.types.Operator):
    bl_idname = "bim.fork_cost_estimate_excel"
    bl_label = "Estimate to Excel"
    bl_description = f"Write the estimate that was worked out last to schedules/{EXCEL} beside the IFC"

    @classmethod
    def poll(cls, context):
        if _last is None or not tool.Ifc.get_path():
            cls.poll_message_set("Save the project and work out the estimate first.")
            return False
        return True

    def execute(self, context):
        from bonsai.bim.module.schedule.export import write_xlsx

        folder = os.path.join(os.path.dirname(tool.Ifc.get_path()), "schedules")
        path, draft = os.path.join(folder, EXCEL), os.path.join(folder, EXCEL.replace(".xlsx", ".tmp.xlsx"))
        level = Index(_last_rules.index).last
        try:
            os.makedirs(folder, exist_ok=True)
            write_xlsx(draft, "Cost estimate, early stage" + (f", prices of {level}" if level else ""), *table(_last, _last_rules))  # fmt: skip
            os.replace(draft, path)
        except OSError as error:
            if os.path.exists(draft):
                os.remove(draft)
            busy = isinstance(error, PermissionError)
            self.report({"ERROR"}, f"{EXCEL} is open in another program. Close it and try again" if busy else str(error))  # fmt: skip
            return {"CANCELLED"}
        old = told() is None or answer.stale("COST", stamp(True))
        self.report({"WARNING" if old else "INFO"}, f"Written: {path}" + (". The model has changed since it was worked out" if old else ""))  # fmt: skip
        return {"FINISHED"}


def card(element) -> str | None:
    """What the card of one object says: "36 100 kr". From the IFC, quick."""
    found = ue.get_pset(element, PSET, should_inherit=False) if element is not None else None
    if not found:
        return None
    chosen = current_rules()
    if (cost := found.get(chosen.named("Cost"))) is None:
        return None
    return chosen.money(cost) + (" (guessed price)" if found.get("IsEstimated") else "")


classes = (CostEstimate, OpenPrices, ExportEstimate)
