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
"""Sweden (fork, 2026-12-31). Every source was opened on that day.

sweden_prices.csv is written for this add-on: nothing in it comes from Wikells or Bidcon.
sweden_prices_before.csv: rows that were in it once and have been changed. Never take a row away from there.
sweden_index.csv: SCB, Byggkostnadsindex excluding wage drift and VAT, 2015 = 100, the contractor's costs (table TAB4410, CC0).
sweden_statistics.csv: SCB, Priser för nyproducerade bostäder (tables TAB1626 and TAB5383, CC0).
sweden_climate.csv: a selection of Boverket's klimatdatabas, version 02.07.000 (free to use when Boverket is named as the source).
The Swedish words in it are looked for in the names of layers."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from . import RuleSet

HERE = Path(__file__).parent

SWEDEN = RuleSet(
    key="SE",
    name="Sweden",
    currency="kr",
    vat=25.0,  # mervärdesskattelagen (2023:200) 9 kap. 2 §, in its wording until 2028
    site=12.0,  # a guess for one-family houses. Multi-family houses: by_kind
    fee=10.0,  # a guess
    unforeseen=10.0,  # a guess
    gross=("BTA", "gross floor area"),
    inner=("BRA", "usable floor area"),
    homes=("BOA", "living area"),
    prices=HERE / "sweden_prices.csv",
    prices_before=HERE / "sweden_prices_before.csv",
    own_prices="Building part prices.csv",
    frame_vat=25.0,
    index=HERE / "sweden_index.csv",
    index_name="the cost index of SCB (Statistics Sweden)",
    statistics=HERE / "sweden_statistics.csv",
    statistics_name="SCB",
    # SCB's "byggnadspris": what the client pays for the building without the land, with VAT and with the client's own costs
    statistics_means="with VAT, without land",
    statistics_also="It also holds connections, sales and what the developer earns, so being near it proves nothing",
    # contractor: all weights but "6. Byggherrekostnader" in SCB's index, 8 210 and 8 060 of 10 000 (SCB, PR0502 2026-02-16,
    # appendix 4: 1790 and 1940 for the client). Those are shares of 2015. Moved to 2025, the year of the prices, with the index
    # of each half (TAB4410, means of 2025): flats 145.17 and 172.78, houses 143.71 and 164.09. Work them out again when the
    # statistics get a new year. Using them on a price is ours, not SCB's.
    # site: SBUF 13855, table 3.3, the mean of six multi-family projects: 9.3 % for the site and 5.9 % for its staff, of 83.2 %
    # that is not shared costs, which makes 18.3 %
    by_kind={"HOUSE": {"contractor": 0.784}, "FLATS": {"contractor": 0.794, "site": 18.0}},
    kinds={"HOUSE": "one-family houses built in groups", "FLATS": "multi-family houses"},
    regions=("All of Sweden", "Greater Stockholm", "Greater Gothenburg", "Greater Malmö", "Northern Sweden", "Central Sweden", "Southern Sweden"),
    climate=HERE / "sweden_climate.csv",
    climate_name="the climate database of Boverket (the national board of housing), version 02.07.000: conservative values, A1 to A3, transport and waste",
    # Boverket's report 2026:16, table 3: a PROPOSAL, A1-A5, from 1 January 2030. The act in force (2021:787) has no limit.
    # "Användbar golvarea" of 130 m² is A_temp, says the report itself
    climate_limits={"HOUSE": ((0, 150), (130, 130)), "FLATS": ((0, 235),)},
    climate_says="A proposal by Boverket (the national board of housing), not decided. More parts belong in it than are counted here",
    climate_usual={"HOUSE": 163, "FLATS": 234},  # boverket.se/sv/klimatdeklaration/om-klimatdeklaration/statistik
    climate_usual_says="Median of the climate declarations made in 2025, in Boverket's register",
)  # fmt: skip

NO_RULES = replace(
    SWEDEN, key="NONE", name="No rules: the sum only", statistics=None, regions=(), climate_limits={}, climate_usual={}
)
"""Swedish prices and VAT, but held against nothing."""
