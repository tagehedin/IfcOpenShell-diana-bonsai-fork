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
"""What a country asks for: limits, classes, climate and use as data. The arithmetic (thermal.py) knows none of it.

To add a country: a file beside sweden.py with one or more RuleSet, and a line in _files(). No Blender here."""

from __future__ import annotations

from dataclasses import dataclass, field

HEATING = {  # what the architect chooses: (name, carrier for heating, carrier for hot water)
    "DISTRICT": ("District heating", "DISTRICT", "DISTRICT"),
    "GROUND_PUMP": ("Ground source heat pump", "ELECTRICITY", "ELECTRICITY"),
    "AIR_PUMP": ("Air-to-water heat pump", "ELECTRICITY", "ELECTRICITY"),
    "EXHAUST_PUMP": ("Exhaust air heat pump", "ELECTRICITY", "ELECTRICITY"),
    "ELECTRIC": ("Direct electricity", "ELECTRICITY", "ELECTRICITY"),
    "BIO": ("Biofuel boiler", "BIO", "BIO"),
}
PUMPS = ("GROUND_PUMP", "AIR_PUMP", "EXHAUST_PUMP")
CARRIERS = {"DISTRICT": "district heating", "ELECTRICITY": "electricity", "BIO": "biofuel"}


@dataclass
class Climate:
    place: str
    latitude: float
    temperatures: tuple  # °C, January to December
    sun: tuple  # kWh/m² on the level ground each month
    coldest: tuple  # °C over 1, 2, 3 and 4 days
    said: list[str] = field(default_factory=list)  # where the figures come from


@dataclass
class Use:
    """How the building is used, as the rules want it reckoned."""

    inside: float  # °C
    air: float  # l/s m²
    inner: float  # W/m² from people and appliances
    hot_water: float  # kWh/m² a year
    running: float = 0.0  # kWh/m² of electricity for fans, pumps and common light, in a building that recovers heat
    cooling: float = 0.0  # kWh/m² of electricity for cooling, a typical figure. 0: the rules ask for no cooling


@dataclass
class Limit:
    value: float
    source: str
    unit: str


@dataclass
class Demand:
    """The year's needs before the rules weigh them, kWh/m² of floor."""

    heating: float  # to the rooms, with losses of control and airing
    hot_water: float
    circulation: float
    running: float  # fans, pumps and common lighting
    heating_factor: float  # heat for each kWh bought
    water_factor: float
    heating_carrier: str
    water_carrier: str
    cooling: float = 0.0  # electricity


@dataclass(frozen=True)
class Summer:
    """How much of the sun's heat a room can take."""

    one: float  # W/m² on an upright window on a sunny day, glass to one side
    two: float  # and to two sides at the same time
    most: float  # W/m² of floor that a room can take
    good: float
    source: str
    law: str  # what the building rules themselves say


class RuleSet:
    """The questions every rule set answers. This one has no country: plain figures and no limits."""

    key, name = "NONE", "None (figures only)"
    link = ""
    energy_name, power_name = "Bought energy", "Electric power"
    energy_unit, power_unit = "kWh/m² a year", "W/m²"
    categories = {"HOUSE": "One- or two-family house", "FLATS": "Apartment building", "OFFICE": "Office"}
    default_place = ""

    def places(self) -> list[str]:
        return []

    def nearest(self, latitude: float, longitude: float) -> str:
        return self.default_place

    def climate(self, place: str, at: tuple | None = None) -> Climate:
        """at: latitude and longitude of the site, when they are known."""
        raise NotImplementedError

    def use(self, category: str, area: float, flats: int) -> tuple[Use | None, list[str]]:
        """(the use, what that rests on). None when the rules ask for a method that is not here."""
        raise NotImplementedError

    def applies(self, area: float) -> str:
        """Why the rules do not apply to this building, or nothing."""
        return ""

    def mean_u(self, category: str, area: float, storeys: int) -> Limit | None:
        return None

    def part_u(self, kind: str) -> Limit | None:
        """What a single part should reach: ROOF, WALL, FLOOR, WINDOW, DOOR."""
        return None

    def energy(self, need: Demand, place: str) -> float:
        return (need.heating + need.circulation) / need.heating_factor + need.hot_water / need.water_factor + need.running + need.cooling  # fmt: skip

    def energy_limit(self, category: str, area: float, place: str) -> Limit | None:
        return None

    def power(self, category: str, area: float, flats: int, room: float, water: float, circulation: float, factor: float) -> float:  # fmt: skip
        """room, water, circulation: W/m² of heat on the coldest day."""
        return (room + water + circulation) / factor

    def power_limit(self, category: str, area: float, place: str) -> Limit | None:
        return None

    def summer(self, category: str) -> Summer | None:
        return None

    power_note = "No official formula yet"
    inner_heats = True  # what people and appliances give is taken off the power that is needed
    garage_counts = True  # a warm garage in the building is part of its floor
    left_out_uses = ""  # which parts are not to be counted, in words

    def close(self, category: str) -> float:
        """How near its limit the energy number may come before it is too close to call."""
        return 0.10


def every() -> dict[str, RuleSet]:
    from . import sweden

    return {r.key: r for r in (sweden.Bfs2026(), sweden.Bbr(), sweden.NoRules())}


def get(key: str) -> RuleSet:
    found = every()
    return found.get(key) or next(iter(found.values()))
