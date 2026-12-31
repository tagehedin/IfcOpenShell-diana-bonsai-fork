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

sweden_numbers.csv: every number with its paragraph. sweden_paragraphs.csv: subject -> paragraph."""

from __future__ import annotations

from pathlib import Path

from . import INF, BuildingClass, Load, Pick, RuleSet, Stairwell, Use, read_numbers, read_paragraphs

HERE = Path(__file__).parent
NUMBERS = read_numbers(HERE / "sweden_numbers.csv")


def _n(code: str) -> float:
    return NUMBERS[code].value


FEW, SOME = int(_n("one_door_other")), int(_n("one_door_sleeping"))
LONGER = _n("sprinkler")
HOME_STAIRS = {"Tr1": 20, "Tr2": 16}  # 7 kap. 11 § 4 and 6
WORK_STAIRS = {"Tr1": 16, "Tr2": 8}  # 7 kap. 11 § 3 and 5

# 2 kap. 10-20 §§. way, shared: 7 kap. 19-20 §§. one_door: 7 kap. 11 §. windows: 13-14 §§. bearing: 3 kap. 14-17 §§.
_HOME = {"home": True, "own_rooms": True, "routes": True, "way": 45.0, "shared": 30.0, "sprinkled": LONGER, "one_door": SOME, "windows": True, "one_stair": HOME_STAIRS, "bearing": (15, 15)}  # fmt: skip
_CROWD = {"way": 30.0, "shared": 15.0, "sprinkled": LONGER}  # fmt: skip
USES = {
    "3A": Use(
        "Dwellings",
        "Flats and houses for people who can get out by themselves",
        high_windows=True,
        alarms=True,
        **_HOME,
    ),  # fmt: skip
    "3B": Use("Shared housing", "Living units with shared rooms", **_HOME),
    "3C": Use(
        "Sheltered housing",
        "Homes for people who may find it hard to get out by themselves",
        alarms=True,
        sprinklers="the building",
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
        roof_free=True,
    ),  # fmt: skip
    "2A": Use(
        "Shop, school, restaurant, up to 150 persons",
        "People who do not know the building",
        roof_free=True,
        clear_garage=(45.0, 30.0),
        one_door=FEW,
        **_CROWD,
    ),  # fmt: skip
    "2B": Use(
        "The same, more than 150 persons",
        "Assembly rooms, big shops, schools",
        clear_garage=(45.0, 30.0),
        bearing=(30, 60),
        bearing_wet=(15, 30),
        roof_free=True,
        **_CROWD,
    ),  # fmt: skip
    "2C": Use(
        "Night club, more than 150 persons",
        "Alcohol is served to more than a small extent",
        way=15.0,
        shared=7.5,
        sprinkled=2.0,
        bearing=(30, 60),
        bearing_wet=(15, 30),
        roof_free=True,
    ),  # fmt: skip
    "4": Use(
        "Hotel",
        "Guests who sleep and do not know the building",
        guests=True,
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
    ),  # fmt: skip
    "5C": Use(
        "Ward",
        "Health care where people need help to get out",
        one_door=FEW,
        bearing=(30, 30),
        sprinklers="its compartments",
        sprinklers_full=True,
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
FIRE_WALL = ((800, "EI 90-M"), (1600, "EI 180-M"), (INF, "EI 240-M"))
SECTION = (
    (800, "EI 60-M"),
    (1600, "EI 90-M"),
    (INF, "EI 120-M"),
)  # 5 kap. 31 §: two periods less in Br2 and Br3, never below 60
CLASSES = {
    "Br0": BuildingClass("Br0", designed=True),
    "Br1": BuildingClass(
        "Br1",
        # 5 kap. 28 §; with sprinklers two classification periods less, never below EI 60
        boundary=((800, int(_n("ei_br1")), 60), (1600, int(_n("ei_br1_1600")), 60), (INF, int(_n("ei_br1_over")), 90)),
        bearing=((4, 60, 0, 0), (8, 90, 60, 0), (INF, 90, 0, 0)),  # 3 kap. 10 §
        load_counts=True,
        section=FIRE_WALL,  # 5 kap. 31 §
        rescue=True,
        fire_wall=FIRE_WALL,  # 6 kap. 6 §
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
        bearing=((INF, 30, 0, 15),),  # 3 kap. 9 §
        section=SECTION,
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
        section=SECTION,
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
    ("How the stairwells are built", "Whether they meet Tr1 or Tr2", "stairwell_kinds"),
    ("Help out through windows", "Whether the fire brigade has the time and the equipment", "rescue"),
    ("Alarms and sprinklers", "Where more than smoke alarms are needed, and how they are built", "alarms_all"),
)
UNCHECKED = (
    (
        "Fire lobby between garage and stairwell",
        "A door straight from a garage to an escape route is pointed out. How the lobby is built, and lobbies to battery stores and large kitchens, is not looked at",
        "fire_lobby",
    ),  # fmt: skip
    (
        "Access balconies and outdoor stairs",
        "They must be screened in EI 30 from windows closer than 5 m, unless one can go two ways or the fire brigade helps. Glazed ones always",
        "gallery_screen",
    ),  # fmt: skip
    (
        "People who cannot use stairs",
        "Without sprinklers they must be able to leave the compartment; public premises need two places to wait or ways out without steps",
        "cannot_use_stairs",
    ),  # fmt: skip
    (
        "Corridors",
        "Parts of at most 60 m, and a wall and a door between a shared corridor and the stairwell",
        "route_parts",
    ),
    ("Smoke vents in stairwells", "At the top, or windows that open on every second storey, in Br1", "stair_vent"),
    (
        "Smoke vents elsewhere",
        "Basements over 10 m², closed garages over 100 m², and storage over 10 m² on the top floor of buildings over four storeys",
        "smoke_vent",
    ),  # fmt: skip
    ("Dry risers and fire lifts", "Needed above 24 m and above 30 m", "riser"),
    (
        "Windows facing each other or in a corner, and roofs below higher walls",
        "Between compartments: 5 m, 2 m in a corner, and 8 m of roof. Only windows above each other are looked at",
        "facade_angle",
    ),  # fmt: skip
    ("Eaves, attics, shafts and ducts", "How fire is kept from passing the compartments there", "eaves_attics"),
    (
        "Width of corridors and stairs, and how doors open and lock",
        "Escape routes are at least 0.90 m wide, 1.20 m for more than 150 persons",
        "door_fittings",
    ),  # fmt: skip
)

BFS2024 = RuleSet(
    key="SE_BFS2024",
    name="Sweden: BFS 2024:7 (Boverket's fire regulation)",
    link="https://rinfo.boverket.se/BFS2024-7/pdf/BFS2024-7.pdf",
    law="BFS 2024:7, Boverket's fire regulation, with the changes in BFS 2025:10: the simple rules (preciserade krav). It holds for work applied for from 1 July 2026; work that came in before may follow the older BBR, and then all of it: that is not checked here",  # fmt: skip
    read="The rules were read up to 31 December 2026. A proposal of 3 December 2026 may change them around 1 May 2027",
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
    loads=(
        Load(
            "LOW", "At most 800 MJ/m²", "Homes, offices, schools, hotels, restaurants, food shops, car garages", 800.0
        ),
        Load("MIDDLE", "800 to 1600 MJ/m²", "Shopping centres", 1600.0),
        Load("HIGH", "Over 1600 MJ/m²", "Storage, archives, libraries", 1800.0),
    ),
    areas=((250, _n("cell_area_low")), (800, _n("cell_area")), (INF, _n("cell_area_high"))),
    bearing_steps=((800, 0), (1600, 2), (INF, 3)),  # 3 kap. 12 §
    assumed=(
        "Escape routes are also the fire brigade's way in (tillträdesväg), so a door to them may have half the time",
    ),
    engineer=ENGINEER,
    unchecked=UNCHECKED,
)
