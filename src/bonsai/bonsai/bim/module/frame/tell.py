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
"""What the frames say in the tab Analysis (fork, 2026-12-31): read from the model, nothing is worked out here.

It is never told for certain to hold: this is a draft, and an engineer has to check it."""

from __future__ import annotations

import bpy

import bonsai.tool as tool
from bonsai.bim.module.analysis.answer import Answer, Row, current, drop
from bonsai.bim.module.analysis.answer import keep as keep_answer
from bonsai.bim.module.frame import builder, operator, stability
from bonsai.bim.module.frame.wall import CannotStand

NEARLY = 95  # % of what a part can carry


def _wind(house) -> list[Row]:
    try:
        found = stability.check(house)
    except CannotStand as error:
        return [Row("Wind on the house", "", "MISSING", str(error), [], "The whole house")]
    return [
        Row(f"Wind on {v.level}, {v.way}", f"{v.need:.1f} of {v.can:.1f} kN/m" if v.nails else "too little wall", ("CLOSE" if v.need > 0.9 * v.can else "OK") if v.nails else "BAD", v.text, [], "The whole house")
        for v in found
    ]  # fmt: skip


def keep(_context=None) -> bool:
    """Tells about the frames that are in the model now. False without any."""
    frames = builder.all_frames()
    if not frames:
        drop("FRAME")
        return False
    rows, total, guessed, hosts, over = [], 0.0, 0.0, set(), 0
    for assembly in frames:
        data, host = builder.data_of(assembly), builder.host_of(assembly)
        if host is None:
            continue
        hosts.add(host.GlobalId)
        total += data["price"]
        guessed += data["guessed"]
        _part, why, most = data["most"]
        most *= 100
        state = "BAD" if most > 100 else "CLOSE" if most > NEARLY else "OK"
        over += most > 100
        said = f"{most:.0f} % used, {operator.english(why)}" if most else ""
        group = "Walls" if host.is_a("IfcWall") else "Floors and roofs"
        price = operator.kronor(data["price"]) if data["price"] else "with wall below"
        rows.append((group == "Walls", -data["price"], Row(builder.label(host), price, state, said, [host.GlobalId], group)))  # fmt: skip
    house = operator.open_house()
    wind = _wind(house)
    without = [h.element for h in (*house.decks, *house.walls) if h.element.GlobalId not in hosts]
    bad = over + sum(r.state == "BAD" for r in wind)
    headline = f"{len(rows)} frames for {operator.kronor(total)}"
    if bad:
        headline += f", but {bad} thing{'s do' if bad > 1 else ' does'} not hold"
    elif close := sum(row.state == "CLOSE" for row in (*wind, *(r for *_o, r in rows))):
        headline += f". {close} {'are' if close > 1 else 'is'} nearly fully used"
    site = house.site
    rests_on = [
        f"Snow {site.snow_zone:g} kN/m², wind {site.vb:g} m/s, terrain {site.terrain}, safety class {site.safety}",
        f"{operator.kronor(guessed)} of the price is estimated, not read from a shop. Change it in the price list" if guessed else "Every price is from the price list",
        "Eurocode 2 and 5 with the Swedish choices in BFS 2024:6. A draft: a structural engineer has to check it",
    ]  # fmt: skip
    left_out = [Row(builder.label(e), "no frame", "MISSING", "It has no frame yet. Settings, Whole Building makes one", [e.GlobalId]) for e in without]  # fmt: skip
    left_out += [
        Row("Foundation, joints and fittings between frames", "", "FACT", "Not worked out"),
        Row("Fire, sound and moisture of the frame", "", "FACT", "Not worked out here"),
        Row("Uplift of the roof and snow that drifts", "", "FACT", "Not worked out"),
    ]
    state = "BAD" if bad else "CLOSE" if any(r.state == "CLOSE" for *_o, r in rows) or without else "OK"
    lines = wind + [row for *_order, row in sorted(rows, key=lambda r: r[:2])]
    keep_answer(Answer("FRAME", headline, state, lines, rests_on, left_out, [bpy.path.basename(tool.Ifc.get_path()) or "This file"]))  # fmt: skip
    return True


def again() -> None:
    """After a change of the frames: only when somebody has asked about them."""
    if current("FRAME") is not None:
        keep()
