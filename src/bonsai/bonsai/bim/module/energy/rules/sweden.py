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
"""Sweden: BFS 2026:9, and the old BBR chapter 9 with BEN. One of them applies as a whole, never a mix (fork, 2026-12-31).

BFS 2026:9 is in force since 1 October 2026 and repealed BBR (its point 2). Its points 3 and 4: BBR may still be used, all of it,
when the application for a permit reaches the municipality before 1 October 2027. Every number here was read in the regulations on
2026-12-31, by the paragraph or table that stands beside it."""

from __future__ import annotations

import csv
import functools
import math
from pathlib import Path

from . import Climate, Limit, RuleSet, Summer, Use

HERE = Path(__file__).parent
BFS = "https://rinfo.boverket.se/BFS2026-9/pdf/BFS2026-9.pdf"
BBR = "https://rinfo.boverket.se/BFS2011-6/pdf/BFS2020-4.pdf"
BEN = "https://rinfo.boverket.se/BFS2016-12/pdf/BFS2017-6.pdf"
DWELLINGS = ("HOUSE", "FLATS")
# W/m² on an upright window on a sunny day from March to September, anywhere in the country, and what a room can take: Brons and
# Silver in Miljöbyggnad 4.0, indicator 2 (the same in 3.1). A voluntary system: the building rules have no number of their own
SUMMER = {True: (800.0, 560.0, 38.0, 29.0), False: (800.0, 560.0, 40.0, 32.0)}
SUMMER_SOURCE = (
    "Miljöbyggnad 4.0, indicator 2, Brons (Silver is good), https://www.sgbc.se/app/uploads/2022/12/Manual_MB_4.0_1.pdf"
)
SUMMER_LAW = (
    "The building rules ask for a comfortable temperature (BFS 2024:8, 6 kap. 1 §) but give no number for the sun"
)


def _number(text: str) -> float:
    return float(text.replace(",", "."))


@functools.lru_cache(maxsize=1)
def _places() -> dict[str, dict]:
    """fgeo_2026: BFS 2026:9 appendix 3. fgeo_bbr: BFS 2020:4 table 9:2c. t1..t12: SMHI normals 1991-2020, CC BY 4.0, rounded to
    0.1 °C. d1..d4: Boverket's DVUT 1991-2020 for 1 to 4 days. The station is the nearest one, its distance in km beside it.
    The stations themselves, all 708 with their heights, are in sweden_stations.csv."""
    with open(HERE / "sweden_places.csv", encoding="utf-8", newline="") as f:
        return {r["municipality"]: r for r in csv.DictReader(f, delimiter=";")}


@functools.lru_cache(maxsize=1)
def _sun() -> dict[str, tuple]:
    """SMHI normals 1991-2020 of global radiation, kWh/m² a month, CC BY 4.0."""
    with open(HERE / "sweden_sun.csv", encoding="utf-8", newline="") as f:
        return {r["station"]: (_number(r["lat"]), *(_number(r[f"h{i}"]) for i in range(1, 13))) for r in csv.DictReader(f, delimiter=";")}  # fmt: skip


@functools.lru_cache(maxsize=1)
def _stations() -> list[tuple]:
    """[(name, latitude, longitude, height in m, twelve temperatures)] of all SMHI stations with normals 1991-2020, CC BY 4.0."""
    with open(HERE / "sweden_stations.csv", encoding="utf-8", newline="") as f:
        return [(r["station"], _number(r["lat"]), _number(r["lon"]), int(r["height"]), tuple(_number(r[f"t{i}"]) for i in range(1, 13))) for r in csv.DictReader(f, delimiter=";")]  # fmt: skip


def _km(a, b) -> float:
    return math.hypot(a[0] - b[0], (a[1] - b[1]) * math.cos(math.radians(a[0]))) * 111.2


class _Sweden(RuleSet):
    default_place = "Uppsala"
    categories = {
        "HOUSE": "One- or two-family house",
        "FLATS": "Apartment building",
        "OFFICE": "Office",
        "SCHOOL": "Education",
        "HOSPITAL": "Hospital",
        "LODGING": "Lodging and restaurant",
        "SPORTS": "Sports",
        "RETAIL": "Retail and culture",
        "OTHER": "Other",
    }
    fgeo_column = "fgeo_2026"

    def places(self) -> list[str]:
        return list(_places())

    def nearest(self, latitude: float, longitude: float) -> str:
        wide = math.cos(math.radians(latitude))
        return min(_places().values(), key=lambda r: math.hypot(_number(r["lat"]) - latitude, (_number(r["lon"]) - longitude) * wide))["municipality"]  # fmt: skip

    def summer(self, category: str) -> Summer | None:
        return Summer(*SUMMER[category in DWELLINGS], SUMMER_SOURCE, SUMMER_LAW)

    def row(self, place: str) -> dict:
        return _places().get(place) or _places()[self.default_place]

    def fgeo(self, place: str) -> float:
        return _number(self.row(place)[self.fgeo_column])

    def climate(self, place: str, at: tuple | None = None) -> Climate:
        r = self.row(place)
        light = _sun()[r["sun_station"]]
        middle = (_number(r["lat"]), _number(r["lon"]))
        warm, station, km = tuple(_number(r[f"t{i}"]) for i in range(1, 13)), r["temp_station"], int(r["temp_km"])
        own = [s for s in _stations() if s[0] == station]
        height = min(own, key=lambda s: _km(middle, s[1:3]))[3] if own else None
        # a site with coordinates in (or near) that municipality has a nearer thermometer. Those on mountains are left alone
        if at is not None and _km(at, middle) < 60:
            s = min((s for s in _stations() if s[3] < 600), key=lambda s: _km(at, s[1:3]))
            station, height, warm, km = s[0], s[3], s[4], round(_km(at, s[1:3]))
        high = f" at {height} m above the sea" if height is not None else ""
        said = [
            f"Temperatures of {station}{high}, {km} km away (SMHI, mean of 1991-2020). Every 100 m higher up is about 0.6 °C colder (rule of thumb)",
            f"Sun of {r['sun_station']}, {r['sun_km']} km away (SMHI, mean of 1991-2020)",
        ]
        coldest = tuple(_number(r[f"d{i}"]) for i in range(1, 5))
        return Climate(r["municipality"], _number(r["lat"]), warm, light[1:], coldest, said)  # fmt: skip


class Bfs2026(_Sweden):
    key, name = "SE_BFS2026", "Sweden: BFS 2026:9 (since 1 October 2026)"
    link = BFS
    energy_name, power_name = "Energy performance number (Etal)", "Electric power (Pel)"
    # Appendix 1 table 1. Fossil fuel may not be burnt on site (2 kap. 2 §), so it is no choice here
    weights = {"ELECTRICITY": 1.8, "DISTRICT": 0.7, "BIO": 0.6}
    # Appendix 1 tables 2 to 10: °C when heated, l/s m², W/m², kWh/m² of hot water. Then the electricity of Boverket's reference
    # buildings, kWh/m²: fans, pumps and common light, and cooling (impact assessment of BFS 2026:9, annex 1 tables 1 to 9, base
    # case). Cooling is counted also where none is planned: Boverket's page on the calculation, step 5
    uses = {
        "HOUSE": Use(21, 0.35, 3.7, 20, 6),
        "FLATS": Use(21, 0.35, 3.7, 25, 12),
        "OFFICE": Use(21, 0.43, 4.6, 4, 12, 2),
        "SCHOOL": Use(21, 0.84, 5.4, 7, 19, 3),
        "HOSPITAL": Use(22, 1.8, 7.3, 17, 32, 4),
        "LODGING": Use(22, 1.4, 7.0, 24, 27, 4),
        "SPORTS": Use(20, 0.88, 7.1, 17, 17),
        "RETAIL": Use(20, 1.1, 7.9, 10, 23, 5),
        "OTHER": Use(15, 0.10, 2.1, 5, 7),
    }
    # Appendix 2 table 1: a + b x Fgeo
    energies = {"FLATS": (40, 35), "OFFICE": (29, 46), "SCHOOL": (38, 44), "HOSPITAL": (78, 45), "LODGING": (72, 30), "SPORTS": (42, 48), "RETAIL": (58, 41), "OTHER": (16, 28)}  # fmt: skip
    # Appendix 2 table 5: a + b x Fgeo
    powers = {"HOUSE": (11, 18), "FLATS": (13, 10), "OFFICE": (1, 12), "SCHOOL": (4, 17), "HOSPITAL": (9, 13), "LODGING": (13, 10), "SPORTS": (9, 15), "RETAIL": (5, 14), "OTHER": (3, 7)}  # fmt: skip
    # Appendix 2 table 6, for parts that are altered: they answer to the Um of 2 kap. 4 § only, never to Etal (3 kap. 1 §, second
    # and third paragraphs). For a new building only a guide
    parts = {"ROOF": 0.13, "WALL": 0.18, "FLOOR": 0.15, "WINDOW": 1.1, "DOOR": 1.1}
    left_out_uses = "worship, industry or workshop, farming or forestry (BFS 2026:9 1 kap. 7 and 15 §§)"

    def applies(self, area):
        return "BFS 2026:9 does not apply to buildings under 50 m² (1 kap. 3 §). An extension is judged as an alteration of the whole house, not as a small building" if area < 50 else ""  # fmt: skip

    def close(
        self, category
    ):  # blocks of flats came out 3 to 9 % too low against Boverket's own (notes/energy_check.md)
        return 0.15 if category == "FLATS" else 0.10

    def use(self, category, area, flats):
        u = self.uses[category]
        return u, [f"Use: {u.inside:g} °C, {u.air:g} l/s m² of air, {u.inner:g} W/m² from people and appliances, {u.hot_water:g} kWh/m² of hot water (BFS 2026:9 appendix 1)"]  # fmt: skip

    def mean_u(self, category, area, storeys):
        value = (0.30 if storeys <= 1 else 0.40) if category == "HOUSE" else 0.40 if category == "FLATS" else 0.50
        return Limit(value, "BFS 2026:9 2 kap. 4 §, appendix 2 table 4", "W/m²K")

    def part_u(self, kind):
        return Limit(self.parts[kind], "BFS 2026:9 appendix 2 table 6, asked of parts that are altered", "W/m²K")

    def energy(self, need, place):  # 1 kap. 7-8 §§
        heat, water = self.weights[need.heating_carrier], self.weights[need.water_carrier]
        return need.heating / need.heating_factor * heat + (need.hot_water + need.circulation) / need.water_factor * water + (need.running + need.cooling) * self.weights["ELECTRICITY"]  # fmt: skip

    def energy_limit(self, category, area, place):
        if category == "HOUSE":
            a, b = (20, 80) if area < 90 else (19, 76) if area < 130 else (18, 72)
        else:
            a, b = self.energies[category]
        return Limit(a + b * self.fgeo(place), "BFS 2026:9 2 kap. 3 §, appendix 2 table 1", self.energy_unit)

    def power_limit(self, category, area, place):
        a, b = self.powers[category]
        if category == "HOUSE" and area < 130:
            b *= 130 / area
        return Limit(a + b * self.fgeo(place), "BFS 2026:9 2 kap. 5 §, appendix 2 table 5", self.power_unit)


class Bbr(_Sweden):
    key, name = "SE_BBR", "Sweden: old BBR (application before 1 October 2027)"
    link = BBR
    fgeo_column = "fgeo_bbr"
    energy_name, power_name = "Primary energy number (EPpet)", "Installed electric power for heating"
    power_unit = "kW"
    weights = {"ELECTRICITY": 1.8, "DISTRICT": 0.7, "BIO": 0.6}  # BBR table 9:2b
    parts = {"ROOF": 0.13, "WALL": 0.18, "FLOOR": 0.15, "WINDOW": 1.2, "DOOR": 1.2}  # BBR table 9:92
    # BEN table 2:3: people in a home of 1, 2, 3, 4 and 5 or more rooms with a kitchen
    people = (1.42, 1.63, 2.18, 2.79, 3.51)
    power_note = "Worked out for the coldest day with BBR's 0.5 kW of hot water for each home"
    inner_heats = False  # what can be drawn at the most: BBR 9:12, installerad eleffekt
    garage_counts = False  # BBR 9:12, Atemp: its floor is left out, its energy is not

    close = Bfs2026.close

    def use(self, category, area, flats):
        if category not in DWELLINGS:
            return None, ["For premises the old rules (BEN) ask for a calculation hour by hour, which is not done here"]
        homes = max(flats, 1) if category == "HOUSE" or flats else max(round(area / 80), 1)
        each = area / homes
        # which home has how many rooms is our own guess from its size
        rooms = sum(each > size for size in (45, 70, 90, 130))
        inner = 30 * 0.70 / 8.76 + self.people[rooms] * 80 * 14 / 24 / each  # BEN tables 2:1 and 2:2
        water = 20.0 if category == "HOUSE" else 25.0
        said = [f"Use: 21 °C, {water:g} kWh/m² of hot water, 30 kWh/m² of household electricity of which 70 % warms the house, {self.people[rooms]:g} people in each home (BEN tables 2:1 to 2:3; {homes} homes, their number of rooms guessed from the size)", "0.35 l/s m² of air"]  # fmt: skip
        return Use(21, 0.35, inner, water, Bfs2026.uses[category].running), said

    def mean_u(self, category, area, storeys):  # table 9:2a
        value = 0.33 if area <= 50 and category != "FLATS" else {"HOUSE": 0.30, "FLATS": 0.40}.get(category, 0.50)
        return Limit(value, "BBR 9:2, table 9:2a", "W/m²K")

    def part_u(self, kind):
        return Limit(self.parts[kind], "BBR table 9:92, asked of parts that are altered", "W/m²K")

    def energy(
        self, need, place
    ):  # BBR 9:12: only the heating is divided by Fgeo. Circulation is part of it (BEN 3 kap. 3 §)
        heat, water = self.weights[need.heating_carrier], self.weights[need.water_carrier]
        return (need.heating + need.circulation) / need.heating_factor / self.fgeo(place) * heat + need.hot_water / need.water_factor * water + need.running * self.weights["ELECTRICITY"]  # fmt: skip

    def energy_limit(self, category, area, place):
        if category == "HOUSE" or category not in DWELLINGS:
            if area <= 50:
                return None
        value = (100 if area <= 90 else 95 if area <= 130 else 90) if category == "HOUSE" else 75 if category == "FLATS" else 70  # fmt: skip
        return Limit(value, "BBR 9:2, table 9:2a", self.energy_unit)

    def power(self, category, area, flats, room, water, circulation, factor):
        homes = max(flats, 1) if category == "HOUSE" or flats else max(round(area / 80), 1)
        return (room * area / 1000 + 0.5 * homes) / factor

    def power_limit(self, category, area, place):
        if area <= 50 and category != "FLATS":
            return None
        f = max(self.fgeo(place), 1.0)
        return Limit(4.5 + 1.7 * (f - 1) + max(area - 130, 0) * (0.025 + 0.02 * (f - 1)), "BBR 9:2, table 9:2a", "kW")


class NoRules(_Sweden):
    """The climate of a Swedish place, but no weights and no limits: bought energy as it is."""

    key, name = "NONE", "No rules: figures only"
    link = ""
    summer = RuleSet.summer
    energy_name, power_name = "Bought energy", "Electric power"
    categories = {"HOUSE": "One- or two-family house", "FLATS": "Apartment building", "OFFICE": "Office"}

    def use(self, category, area, flats):
        category = category if category in Bfs2026.uses else "HOUSE"
        u = Bfs2026.uses[category]
        return u, [f"Use: {u.inside:g} °C, {u.air:g} l/s m² of air, {u.inner:g} W/m² from people and appliances, {u.hot_water:g} kWh/m² of hot water (figures borrowed from BFS 2026:9)"]  # fmt: skip
