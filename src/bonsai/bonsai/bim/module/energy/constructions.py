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
"""The U-value of a construction from the names and thicknesses of its layers. No Blender here (fork, 2026-12-31).

What a material leads (W/mK) is taken from the material itself, else from its name ("λ 0,033"), else from materials.csv by a word
in its name: that is a guess, and said so. Which side is out need not be known: outside a ventilated air gap nothing counts, and
the side with the most insulation is the inside."""

from __future__ import annotations

import csv
import functools
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from .thermal import CAVITY, RSE, RSI, Layer, NeedsDetail, air_gaps, layers_only, u_value

LIST = Path(__file__).with_name("materials.csv")
TIMBER, WOOL = 0.13, 0.037
STUD = re.compile(r"regel|\bregl|\bstud|\bbjälk|\bjoist", re.I)
STEEL = re.compile(r"stål|steel|plåt|metal", re.I)
EMPTY = re.compile(r"oisoler|ej isoler|uninsul|not insul", re.I)  # joists or studs with only air between them
FILLED = re.compile(r"ull\b|isoler|insul|\bwool|cellulosa|cellplast|träfiber", re.I)
SAID = re.compile(r"(?:λ|lambda)\s*=?\s*(0[.,]\d+|\d\d\b)", re.I)
APART = re.compile(r"\((?:s|cc? ?)?([3-9]\d0|1[0-2]\d0)\)|\b(?:cc|s) ?([3-6]\d0)\b", re.I)
WIDE = re.compile(r"\b(\d{2,3})\s*[x×*]\s*(\d{2,3})\b")
SLIM, WHOLE = (36.0, 0.12), (45.0, 0.15)
"""(mm, part of a wall that is timber) with studs 600 apart, plates and noggings counted: SINTEF report 25 section 2.1.1 (36 and
48 mm); BR 443 4.4.1 has 0.15 for all. In between a straight line"""
CROSS = 0.01  # joists, and battens that cross the studs: width / spacing and this for what lies across (BR 443 4.5)
MAIN = 95.0  # mm: a layer of studs this deep has plates of its own, also when a deeper one stands beside it. Our own judgement
ONE_LAYER = 245.0  # mm: thicker insulation is laid in more than one layer, with the joints apart. Our own judgement
LOOSE = re.compile(r"lösull|loose.?fill|cellulosa|cellulose", re.I)
THIN = 15.0  # mm: an unknown layer up to this is taken to insulate nothing. Thicker ones have to be told


@dataclass(frozen=True)
class Raw:
    """A layer as the model says it."""

    name: str
    mm: float
    leads: float | None = None  # W/mK, when the material says
    ventilated: bool | None = None


@dataclass
class Studs:
    """The timber frame that is drawn in the wall."""

    part: float  # of the wall's area
    mm: float


@dataclass
class Result:
    u: float | None = None  # W/m²K. None for a floor on the ground: see r
    r: float | None = None  # m²K/W of the layers alone
    guesses: list[str] = field(default_factory=list)
    lacks: list[str] = field(default_factory=list)
    """What has to be told before a U-value can be worked out."""
    heavy: bool = False
    """Concrete or masonry on the warm side."""
    kind: str = ""
    """TIMBER, STEEL, OUTSIDE (heavy, insulated outside), SANDWICH, or nothing"""


@functools.lru_cache(maxsize=1)
def _rows() -> list[tuple]:
    with open(LIST, encoding="utf-8", newline="") as f:
        return [(re.compile(r["words"], re.I), float(r["w_mk"]) if r["w_mk"] else None, r["kind"], r["reads_as"], r["source"]) for r in csv.DictReader(f, delimiter=";")]  # fmt: skip


@functools.lru_cache(maxsize=2000)
def look_up(name: str) -> tuple[float | None, str, str]:
    """(W/mK, kind, what it was read as) from a material's name."""
    for words, leads, kind, reads_as, _source in _rows():
        if words.search(name):
            return leads, kind, reads_as
    return None, "UNKNOWN", ""


def spacing(type_name: str) -> float:
    """mm between the studs, when the type says it: "(450)", "cc 600", "s600"."""
    found = APART.search(type_name or "")
    return float(found[1] or found[2]) if found else 0.0


def timber_part(wide: float, apart: float, main: bool) -> float:
    """How much of a layer is timber. main: the studs of a wall. Otherwise joists or crossed battens."""
    if not main:
        return wide / apart + CROSS
    (w0, p0), (w1, p1) = SLIM, WHOLE
    at_600 = p0 + (p1 - p0) * min(max((wide - w0) / (w1 - w0), 0.0), 1.0)
    # plates and noggings stay as they are when the studs stand closer or are wider than 48 mm
    return at_600 + wide / apart - min(wide, 48.0) / 600


def _studs(raw: Raw, apart: float, frame: Studs | None, main: bool, out: Result) -> list[Layer]:
    if EMPTY.search(raw.name):  # the timber is left out: a little on the safe side
        out.guesses.append(f"{raw.name}: still air between the timber")
        return [Layer(raw.mm / 1000, resistance=CAVITY if raw.mm >= 25 else 0.0)]
    size = WIDE.search(raw.name)
    wide = min(float(size[1]), float(size[2])) if size else 45.0
    insulation, _kind, reads = look_up(FILLED.search(raw.name) and re.sub(STUD, "", raw.name) or "mineralull")
    if raw.leads:
        insulation, reads = raw.leads, f"{raw.leads:g} W/mK"
    insulation = insulation or WOOL
    if not FILLED.search(raw.name):
        out.guesses.append(f"{raw.name}: mineral wool between the studs")
    else:
        out.guesses.append(f"{raw.name}: read as {reads} ({insulation:g} W/mK) between timber")
    if frame is not None:
        deep = min(frame.mm, raw.mm)
        out.guesses.append(f"{raw.name}: {frame.part * 100:.0f} % timber in {deep:.0f} mm, as its frame is drawn")
        rest = [Layer((raw.mm - deep) / 1000, ((1.0, insulation),))] if raw.mm - deep > 1 else []
        return [Layer(deep / 1000, ((1 - frame.part, insulation), (frame.part, TIMBER))), *rest]
    part = timber_part(wide, apart or 600.0, main)
    out.guesses.append(f"{raw.name}: {part * 100:.0f} % timber ({wide:.0f} mm timber, {apart or 600:.0f} apart{'' if apart else ' (guess)'})")  # fmt: skip
    return [Layer(raw.mm / 1000, ((1 - part, insulation), (part, TIMBER)))]


def work_out(raws, place: str, type_name: str = "", frame: Studs | None = None) -> Result:
    """place: WALL, ROOF, FLOOR (over open air) or GROUND."""
    out = Result()
    apart = spacing(type_name)
    if not raws:
        out.lacks.append("it has no layers")
        return out
    made: list[tuple[Raw, str, list[Layer]]] = []
    studs = [r for r in raws if STUD.search(r.name) and not STEEL.search(r.name) and look_up(r.name)[1] != "AIR"]
    framed = max(studs, key=lambda r: r.mm, default=None)  # the layer its drawn frame stands in
    host = None
    if frame is not None and framed is None:  # the frame is drawn, but the layers only say insulation
        thick = [r for r in raws if look_up(r.name)[1] == "INSULATION" and r.mm >= 45]
        host = max(thick, key=lambda r: r.mm, default=None)
    if frame is None and framed is None and place == "WALL" and _needs_studs(raws):
        host = max((r for r in raws if look_up(r.name)[1] == "INSULATION"), key=lambda r: r.mm)
        part = timber_part(45.0, apart or 600.0, True)
        out.guesses.append(f"{host.name}: nothing in this wall carries, so {part * 100:.0f} % timber is counted in it (45 mm studs, {apart or 600:.0f} apart, a guess)")  # fmt: skip
        frame = Studs(part, host.mm)
    elif frame is None and framed is None and place == "ROOF" and _needs_studs(raws):
        out.guesses.append("The roof has no joists in its layers: its insulation is counted as unbroken")
    for raw in raws:
        if raw.mm <= 0:
            continue
        leads, kind, reads = look_up(raw.name)
        if STUD.search(raw.name) and kind != "AIR":
            if STEEL.search(raw.name):
                out.kind = "STEEL"
                out.lacks.append(f"{raw.name}: steel through the insulation needs a detailed calculation")
                continue
            out.kind = "TIMBER"
            made.append(
                (
                    raw,
                    "INSULATION",
                    _studs(
                        raw,
                        apart,
                        frame if raw is framed else None,
                        place == "WALL" and (raw is framed or raw.mm >= MAIN),
                        out,
                    ),
                )
            )
            continue
        if kind == "AIR" and raw.leads is None:
            made.append((raw, "AIR", [Layer(raw.mm / 1000, resistance=CAVITY if raw.mm >= 25 else 0.0)]))
            continue
        if kind == "CAVITY" and raw.leads is None:  # behind the inner board: never ventilated
            made.append((raw, "CAVITY", [Layer(raw.mm / 1000, resistance=CAVITY if raw.mm >= 25 else 0.0)]))
            continue
        if raw.leads:
            leads = raw.leads
        elif said := SAID.search(raw.name):
            value = float(said[1].replace(",", "."))
            leads = value if value < 1 else value / 1000
        elif leads:
            out.guesses.append(f"{raw.name}: read as {reads}, {leads:g} W/mK")
        elif kind == "NONE":
            out.guesses.append(f"{raw.name}: counted as if it insulated nothing")
            continue
        elif raw.mm <= THIN:
            out.guesses.append(f"{raw.name}: not known, and so thin that it is counted as nothing")
            continue
        else:
            out.lacks.append(f"{raw.name}: say what it leads (W/mK, Pset_MaterialThermal.ThermalConductivity)")
            continue
        if raw is host:
            out.kind = "TIMBER"
            if not any(g.startswith(f"{raw.name}: nothing in this wall carries") for g in out.guesses):
                out.guesses.append(f"{raw.name}: {frame.part * 100:.0f} % timber in {min(frame.mm, raw.mm):.0f} mm, as its frame is drawn")  # fmt: skip
            rest = max(raw.mm - frame.mm, 0.0)
            layers = [Layer(min(frame.mm, raw.mm) / 1000, ((1 - frame.part, leads), (frame.part, TIMBER)))]
            made.append((raw, kind, layers + ([Layer(rest / 1000, ((1.0, leads),))] if rest else [])))
            continue
        made.append((raw, kind, [Layer(raw.mm / 1000, ((1.0, leads),))]))
    if out.lacks:
        return out
    ventilated = False
    if place in ("WALL", "ROOF"):
        made, ventilated = _inside_of_gap(made, out)
    layers = [l for _r, _k, ls in made for l in ls]
    kinds = [k for _r, k, _l in made]
    _what_it_is(made, kinds, out)
    try:
        out.r = layers_only(layers) if layers else 0.0
        if place != "GROUND":
            rsi = RSI[place]
            out.u = u_value(layers, rsi, (rsi if ventilated else RSE))
            single = _single(made) if place in ("WALL", "ROOF") else None
            if single is not None:
                out.u += air_gaps(out.u, single)
                out.guesses.append("Insulation in one layer: small gaps in it are counted (BR 443, up to 0.01 W/m²K)")
    except NeedsDetail as error:
        out.lacks.append(str(error))
        out.u = out.r = None
    return out


def _inside_of_gap(made: list, out: Result) -> tuple[list, bool]:
    """Without the ventilated gap and what lies outside it."""
    gaps = [i for i, (raw, kind, _l) in enumerate(made) if kind == "AIR" and raw.ventilated is not False and 0 < i < len(made) - 1]  # fmt: skip
    ventilated = False
    while gaps:
        i = gaps[0]
        before, after = made[:i], made[i + 1 :]

        def insulates(some) -> float:
            return sum(1 / sum(f / r for f, r in l.paths()) for _r, _k, ls in some for l in ls if all(r > 0 for _f, r in l.paths()))  # fmt: skip

        if made[i][0].ventilated is None:
            out.guesses.append(f"{made[i][0].name}: ventilated, so nothing outside it counts")
        made = before if insulates(before) >= insulates(after) else after
        ventilated = True
        gaps = [i for i, (raw, kind, _l) in enumerate(made) if kind == "AIR" and raw.ventilated is not False and 0 < i < len(made) - 1]  # fmt: skip
    return made, ventilated


def _needs_studs(raws) -> bool:
    """Insulation, but nothing that can carry: the studs were not told. A panel with sheet metal carries itself, and who typed
    what the insulation leads may have counted the timber."""
    kinds = [(r, look_up(r.name)[1]) for r in raws]
    if any(k in ("CONCRETE", "MASONRY", "METAL") or k == "TIMBER" and r.mm >= 45 or k == "UNKNOWN" and r.mm > THIN for r, k in kinds):  # fmt: skip
        return False
    if any(STUD.search(r.name) for r in raws):
        return False
    warm = [r for r, k in kinds if k == "INSULATION"]
    return bool(warm) and max(warm, key=lambda r: r.mm).leads is None and max(r.mm for r in warm) >= 45


def _single(made: list) -> Layer | None:
    """The insulation, when it is one layer of batts or boards. Loose fill has no joints."""
    warm = [(raw, ls) for raw, kind, ls in made if kind == "INSULATION" and raw.mm >= 25]
    if len(warm) != 1 or warm[0][0].mm > ONE_LAYER or LOOSE.search(warm[0][0].name) or EMPTY.search(warm[0][0].name):
        return None
    parts = [l for l in warm[0][1] if l.resistance is None]
    return max(parts, key=lambda l: l.thickness) if parts else None


def _what_it_is(made: list, kinds: list, out: Result) -> None:
    heavy = [i for i, (raw, k, _l) in enumerate(made) if k in ("CONCRETE", "MASONRY") and raw.mm >= 50]
    warm = [i for i, k in enumerate(kinds) if k == "INSULATION"]
    out.heavy = bool(heavy) and not out.kind
    if heavy and warm and not out.kind:
        both = min(heavy) < min(warm) and max(heavy) > max(warm)
        out.kind = "SANDWICH" if both else "OUTSIDE"
    elif not out.kind and any(k == "TIMBER" and raw.mm >= 40 for raw, k, _l in made):
        out.kind = "TIMBER"


def fingerprint(raws) -> tuple:
    return tuple(replace(r, mm=round(r.mm, 1)) for r in raws)
