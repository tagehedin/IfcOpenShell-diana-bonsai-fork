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
"""Sweden: BFS 2024:7, Boverket's fire regulation, as amended by BFS 2025:10 (in force 1 December 2025). Read 2026-12-31.

BFS 2024:7 came into force on 1 July 2025. BBR (BFS 2011:6) may be used only for work whose application or notification reached the
municipality before 1 July 2026 (BFS 2024:14, transition rule 3), and then all of it, never a mix.

These are the "preciserade krav", the simple rules. They hold for occupancy classes 1-5 and building classes 1-3 only (7 kap. 7 §). Anything
else, and every other way of reaching the same safety, is analytical design by a fire engineer.

sweden_numbers.csv: every number with its paragraph and the older BBR value. sweden_paragraphs.csv: subject -> paragraph."""

from __future__ import annotations

from pathlib import Path

from . import INF, BuildingClass, Pick, RuleSet, Stairwell, Use, read_numbers, read_paragraphs

HERE = Path(__file__).parent
NUMBERS = read_numbers(HERE / "sweden_numbers.csv")


def _n(code: str) -> float:
    return NUMBERS[code].value


FEW, SOME = int(_n("one_door_other")), int(_n("one_door_sleeping"))
LONGER = _n("sprinkler")
HOME_STAIRS = {"Tr1": 20, "Tr2": 16}  # 7 kap. 11 § 4 and 6
WORK_STAIRS = {"Tr1": 16, "Tr2": 8}  # 7 kap. 11 § 3 and 5

# 2 kap. 10-20 §§. way, shared: 7 kap. 19-20 §§. one_door: 7 kap. 11 §. windows: 13-14 §§. bearing: 3 kap. 14-17 §§.
# old_way, old_weight, old_sprinkled: BBR 5:331 (Vk2C with sprinklers is reckoned as Vk2B there: 30 m)
_HOME = {"home": True, "own_rooms": True, "routes": True, "way": 45.0, "shared": 30.0, "sprinkled": LONGER, "one_door": SOME, "windows": True, "one_stair": HOME_STAIRS, "bearing": (15, 15), "old_way": 45.0, "old_weight": 1.5}  # fmt: skip
_CROWD = {"way": 30.0, "shared": 15.0, "sprinkled": LONGER, "old_way": 30.0, "old_weight": 2.0, "old_sprinkled": LONGER}  # fmt: skip
USES = {
    "3A": Use(
        "Dwellings",
        "Flats and houses for people who can get out by themselves",
        high_windows=True,
        alarms=True,
        old_sprinkled=LONGER,
        **_HOME,
    ),  # fmt: skip
    "3B": Use("Shared housing", "Living units with shared rooms", **_HOME),
    "3C": Use(
        "Sheltered housing",
        "Homes for people who may find it hard to get out by themselves",
        alarms=True,
        sprinklers="the building",
        old_sprinkled=LONGER,
        **_HOME,
    ),  # fmt: skip
    "1": Use(
        "Offices, industry, storage",
        "People who know the building and are awake",
        way=45.0,
        shared=30.0,
        sprinkled=LONGER,
        one_door=SOME,
        windows=True,
        one_stair=WORK_STAIRS,
        old_way=45.0,
        old_weight=1.5,
        old_sprinkled=LONGER,
    ),  # fmt: skip
    "2A": Use(
        "Shop, school, restaurant, up to 150 persons",
        "People who do not know the building",
        clear_garage=(45.0, 30.0),
        one_door=FEW,
        **_CROWD,
    ),  # fmt: skip
    "2B": Use(
        "The same, more than 150 persons",
        "Assembly rooms, big shops, schools",
        clear_garage=(45.0, 30.0),
        bearing=(30, 60),
        **_CROWD,
    ),  # fmt: skip
    "2C": Use(
        "Night club, more than 150 persons",
        "Alcohol is served to more than a small extent",
        way=15.0,
        shared=7.5,
        sprinkled=2.0,
        bearing=(30, 60),
        old_way=15.0,
        old_weight=2.0,
        old_sprinkled=2.0,
    ),  # fmt: skip
    "4": Use(
        "Hotel",
        "Guests who sleep and do not know the building",
        own_rooms=True,
        routes=True,
        one_door=FEW,
        bearing=(15, 15),
        **_CROWD,
    ),  # fmt: skip
    "5A": Use("Preschool, day care", "People who need help to get out", one_door=FEW, bearing=(15, 15), **_CROWD),
    "5B": Use(
        "Care home",
        "Needs-tested housing where people need help to get out",
        care_home=True,
        own_rooms=True,
        routes=True,
        way=45.0,
        shared=30.0,
        sprinkled=LONGER,
        one_door=FEW,
        bearing=(30, 30),
        sprinklers="its compartments",
        old_way=45.0,
        old_weight=2.0,
        old_sprinkled=LONGER,
    ),  # fmt: skip
    "5C": Use(
        "Ward",
        "Health care where people need help to get out",
        one_door=FEW,
        bearing=(30, 30),
        sprinklers="its compartments",
        **_CROWD,
    ),  # fmt: skip
}

# 2 kap. 5-8 §§: the first line that fits. house: a one- or two-family house, or an outbuilding belonging to one.
PICKS = (
    Pick("Br0", f"more than {_n('br0_above'):.0f} storeys above ground", above=(int(_n("br0_above")) + 1, INF)),
    Pick("Br0", f"more than {_n('br0_below'):.0f} storeys below ground", below=(int(_n("br0_below")) + 1, INF)),
    Pick("Br2", "a one- or two-family house of three storeys", above=(3, 3), house=True),
    Pick("Br1", "{above} storeys above ground", above=(int(_n("br1_from")), INF)),
    Pick("Br3", "two storeys in a one- or two-family house", above=(2, 2), house=True),
    Pick(
        "Br2",
        f"two storeys and a footprint of {{footprint:.0f}} m², more than {_n('br3_area'):.0f}",
        above=(2, 2),
        footprint_over=_n("br3_area"),
    ),  # fmt: skip
    Pick("Br3", f"two storeys and a footprint of at most {_n('br3_area'):.0f} m²", above=(2, 2)),
    Pick("Br3", "one storey above ground"),
)
_ROOF = "Not combustible, or BROOF(t2) on an approved base"
_ROOF_NEAR = f"{_ROOF}; the base not combustible within {_n('between'):.0f} m of another building"
_WOOD = "At least D-s2,d2, for example ordinary wood panel"
_LOW = ((INF, int(_n("ei_br23")), int(_n("ei_br23"))),)
CLASSES = {
    "Br0": BuildingClass("Br0", designed=True),
    "Br1": BuildingClass(
        "Br1",
        # 5 kap. 28 §; with sprinklers two classification periods less, never below EI 60
        boundary=((800, int(_n("ei_br1")), 60), (1600, int(_n("ei_br1_1600")), 60), (INF, int(_n("ei_br1_over")), 90)),
        bearing=((4, 60, ""), (8, 90, "Floors R 60"), (INF, 90, "")),  # 3 kap. 10 §
        rescue=True,
        fire_wall="EI 90-M",  # 6 kap. 6 §, at most 800 MJ/m²
        surfaces=(
            (
                "Facade",
                "Not combustible (A2-s1,d0), with exceptions for up to 8 storeys, the ground floor or a tested facade",
                "facade",
            ),  # fmt: skip
            ("Roof covering", _ROOF_NEAR, "roof"),
            ("Linings", "Ceilings B-s1,d0, walls C-s2,d0; in escape routes both B-s1,d0 and floor Cfl-s1", "linings"),
        ),
    ),
    "Br2": BuildingClass(
        "Br2",
        boundary=_LOW,
        bearing=((INF, 30, ""),),  # 3 kap. 9 §
        garage_apart=True,
        high_windows=True,
        split=True,
        surfaces=(
            ("Facade", _WOOD, "facade"),
            ("Roof covering", _ROOF_NEAR, "roof"),
            ("Linings", "Ceilings C-s2,d0; in escape routes ceiling and walls B-s1,d0 and floor Cfl-s1", "linings"),
        ),
    ),
    "Br3": BuildingClass(
        "Br3",
        boundary=_LOW,
        garage_apart=True,
        high_windows=True,
        split=True,
        surfaces=(
            ("Facade", _WOOD, "facade"),
            ("Roof covering", _ROOF, "roof"),
            ("Linings", "At least D-s2,d0; in escape routes ceiling B-s1,d0, walls C-s2,d0, floor Dfl-s1", "linings"),
        ),
    ),
}
ENGINEER = (
    (
        "Whether this is enough",
        "This is a check of the drawing, not an approval and not the fire protection document, brandskyddsdokumentation",
        "document",
    ),  # fmt: skip
    (
        "Other solutions than these rules",
        "Also everything in building class Br0 or occupancy class Vk0: analytical design",
        "analytical",
    ),  # fmt: skip
    (
        "Fire load and load-bearing",
        "How much there is to burn, and whether the structure really has its R class",
        "bearing_all",
    ),  # fmt: skip
    (
        "Stairwells and the fire brigade's way in",
        "Whether they meet Tr1 or Tr2, smoke vents, dry risers, fire lifts",
        "stairwell_kinds fire_brigade",
    ),  # fmt: skip
    ("Help out through windows", "Whether the fire brigade has the time and the equipment", "rescue"),
    (
        "Facades, attics, eaves, shafts and ducts",
        "How fire is kept from passing the compartments there; windows at an angle or facing each other",
        "facade_all",
    ),  # fmt: skip
    (
        "Sprinklers, alarms, and those who cannot use stairs",
        "Where they are needed and how they are built",
        "cannot_use_stairs alarms_all",
    ),  # fmt: skip
)

BFS2024 = RuleSet(
    key="SE_BFS2024",
    name="Sweden: BFS 2024:7 (Boverket's fire regulation)",
    link="https://rinfo.boverket.se/BFS2024-7/pdf/BFS2024-7.pdf",
    law="BFS 2024:7, Boverket's fire regulation, with the changes in BFS 2025:10: the simple rules (preciserade krav). It holds for work applied for from 1 July 2026; older BBR, Boverket's building rules, only for what came in before",  # fmt: skip
    older="Older BBR",
    numbers=NUMBERS,
    paragraphs=read_paragraphs(HERE / "sweden_paragraphs.csv"),
    uses=USES,
    use_prefix="Vk",
    dwelling="3A",
    premises="2A",
    elsewhere="1",
    classes=CLASSES,
    picks=PICKS,
    stairwells=(
        Stairwell(
            "Tr1",
            "Safer still, with overpressure. May be the only way out from flats in up to 20 storeys",
            _n("tr1_above"),
        ),  # fmt: skip
        Stairwell("Tr2", "May be the only way out from flats in up to 16 storeys", _n("tr2_above")),
    ),
    smoke_route="Sa3",  # 5 kap. 45 §
    smoke_stair="S200",
    densities={"SHOP": 0.5, "PUB": 3.0, "ASSEMBLY": 2.5},  # 2 kap. 4 §
    facing=((0.0, 0.0), (2.0, 1.0), (5.0, 4.0)),  # 6 kap. 7 §
    assumed=(
        "Fire load at most 800 MJ/m², so EI 60 in Br1 (homes, offices, schools, hotels: 600 MJ/m² besides the building itself, 2 kap. 2-3 §§)",
    ),  # fmt: skip
    engineer=ENGINEER,
)
