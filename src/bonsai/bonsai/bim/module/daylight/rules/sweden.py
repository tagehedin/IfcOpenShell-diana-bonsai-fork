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
"""Sweden. Every text was opened and read 2026-12-31.

BFS 2024:8, 4 kap. 1 § (in force since 1 July 2025): "Bostäder ska vara utformade så att de har tillgång till dagsljus
motsvarande en dagsljusfaktor om minst 1,0 procent, för minst halva den sammanlagda bedömda ytan av samtliga rum i
bostaden, där människor vistas mer än tillfälligt." So the whole home is judged, and one room may be darker.
  https://rinfo.boverket.se/BFS2024-8/pdf/BFS2024-8.pdf
4 kap. 2 §: a view out where one gathers and eats. 4 kap. 3 §: premises need "tillräckligt dagsljus", without a number.
13 kap. 5 §: premises made into homes may do with 0,8 procent, on the grounds in 12 kap. 1 § and 13 kap. 5 §.
BBR 6:322 (BFS 2011:6, last wording BFS 2016:6; advice BFS 2014:3): every room; glass at least 10 % of the floor by the
simplified method in SS 91 42 01, "en dagsljusfaktor på cirka 1 %" where the conditions of the standard are met.
  https://rinfo.boverket.se/BFS2011-6/dok/BFS2024-5_Konsolidering.pdf
Which one: BFS 2024:14, transition points 1-3: BBR only when the application came to the municipality before 1 July 2026,
and then all the old rules.  https://rinfo.boverket.se/BFS2011-6/pdf/BFS2024-14.pdf
12 kap. 1 §: "Vid ändring av byggnad ska den ändrade delen uppfylla kraven i 2-11 kap.", with adaptation on seven grounds.
12 kap. 2 §: making it worse is only allowed if the building still complies, on certain grounds, or if it is negligible.
Rooms: "utrymme för samvaro, matlagning, måltider eller sömn och vila" (Konsekvensutredning BFS 2024:8, on 4 kap. 1 §).
The same text: "Exempelvis ingår normalt inte ytor för fast inredning som exempelvis förvaringsskåp" in the assessed floor,
and (7.9.6) "Vistelserum i bostäder helt utan fönster och utblick kan inte anses uppfylla" 3 kap. 9 § PBF.
  https://rinfo.boverket.se/BFS2024-8/dok/BFS2024-8_Konsekvensutredning.pdf
Points and what is assumed: 0.3 to 0.5 m apart, 0.8 m above the floor, some 0.5 m from the walls; the point: half the
depth, 1 m from the darkest side wall, 0.8 m up; floor 20-40 %, ceiling 70-90 %, walls 50-80 %, neighbours 30-50 %,
ground 20 %; three panes let 67-74 % through (FOJAB for Boverket, Utredning av lättnader av dagsljuskrav, 2025-05-23).
  https://www.boverket.se/globalassets/publikationer/dokument/2025/utredning-dagsljus-i-andringsregler.pdf"""

from . import Limit, Rules

HOME = ("Sovrum", "Vardagsrum", "Allrum", "Kök", "Matplats")
STUDY = ("Arbetsrum",)  # work is not among what Boverket names: a light study must not hide dark rooms
LIGHTER = (0.30, 0.80, 0.90)
# floor, walls, ceiling as Miljöbyggnad 3.1 and consultants have them; Setup's own 0.3, 0.7, 0.8 are from SBUF 13209
WINDOW = "a room to live in without any window cannot be accepted, whatever the rest of the home gets (3 kap. 9 § PBF, Boverket's impact assessment of BFS 2024:8, 7.9.6)"
PREMISES = ("Kontor", "Mötesrum", "Personalrum", "Samlingslokal")
SETUP = {"ground": 0.20, "height": 0.85, "spacing": 0.50, "margin": 0.50}
# 0.85 m as SS-EN 17037 has it (notes/daylight.md); the regulation gives no height. The older point is 0.8 m up
OLD_SETUP = {**SETUP, "height": 0.80}
OLDER = "Only when the application came to the municipality before 1 July 2026, and then with all the old rules"
FREE = "4 kap. 3 § asks for enough daylight and a view in premises, but gives no number"

RULES = [
    Rules(
        "SE_2024",
        "Sweden: BFS 2024:8",
        "At least half of a home's floor needs a daylight factor of 1.0 %",
        (Limit("SHARE", 0.01, "BFS 2024:8, 4 kap. 1 §", part=0.5),),
        HOME,
        PREMISES,
        FREE,
        (
            "A home is judged as a whole: a room may be darker when others are lighter. The strip 0.5 m from the walls is not counted, nor the floor under kitchen units and built-in wardrobes that are drawn",
            "In homes that share kitchen or living room, the private part and the shared rooms must each hold by themselves (4 kap. 1 §). That is not checked here",
            "A view out is also asked for where one gathers and eats (4 kap. 2 §). That is not checked here",
        ),
        SETUP,
        STUDY,
        LIGHTER,
        WINDOW,
    ),
    Rules(
        "SE_2024_ALTERED",
        "Sweden: alteration or extension",
        "As BFS 2024:8 for the part that is altered, and the light may not become worse. Before and after are compared",
        (Limit("SHARE", 0.01, "BFS 2024:8, 12 kap. 1 § and 4 kap. 1 §", part=0.5),),
        HOME,
        PREMISES,
        FREE,
        (
            "The altered part must reach the same as a new home. That may be adapted on seven grounds, such as care for the building or a cost out of proportion (12 kap. 1 §). Whether one of them applies is not checked here",
            "Less light than before is only allowed if the home still reaches it, on certain grounds, or if the difference is negligible (12 kap. 2 §)",
            "Before is worked out with what is marked Demolished and without what is marked New, in the rooms as they are drawn now. Which part of the home is altered is not checked: the whole home is judged",
            "A view out is also asked for where one gathers and eats (4 kap. 2 §). That is not checked here",
        ),
        SETUP,
        STUDY,
        LIGHTER,
        WINDOW,
        "12 kap. 2 §",
        "12 kap. 1 §",
    ),
    Rules(
        "SE_2024_CONVERTED",
        "Sweden: premises made into homes",
        "As BFS 2024:8, but 0.8 % may do on certain grounds",
        (Limit("SHARE", 0.008, "BFS 2024:8, 13 kap. 5 §", part=0.5),),
        HOME,
        PREMISES,
        FREE,
        ("0.8 % may only be used where 1.0 % would hardly make the light better, or where it would spoil a building of special value (13 kap. 5 §)",),
        SETUP,
        STUDY,
        LIGHTER,
        WINDOW,
    ),
    Rules(
        "SE_BBR",
        "Sweden: older BBR 6:322",
        OLDER,
        (Limit("POINT", 0.01, "BBR 6:322"), Limit("GLASS", 0.10, "BBR 6:322, advice (SS 91 42 01)", decides=False)),
        (*HOME, *STUDY, *PREMISES),
        (),
        "",
        (
            "When the older rules may be used: BFS 2024:14, transition points 1 to 3",
            "Glass as 10 % of the floor is a shortcut that only holds under the conditions of SS 91 42 01. They are not checked here, so the daylight factor decides",
            "Direct sun in one room of a home is also asked for (BBR 6:323). That is not checked here",
        ),
        OLD_SETUP,
        (),
        LIGHTER,
    ),
]  # fmt: skip
