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
"""The words that are read from a model or a price list, in Swedish and in English (fork, 2026-12-31). No Blender here.

Everything else in this module speaks English. A model may name its types, rooms and layers in either language, and so may the one
who writes in the price list."""

from __future__ import annotations

import re

PARTS = {  # key: (in the window, in the price list, other words that a price list may use)
    "GROUND_SLAB": ("Ground slabs", "Ground slab", ("platta på mark", "slab on ground")),
    "FOUNDATION": ("Foundations", "Foundation", ("grund",)),
    "OUTER_WALL": ("Outer walls", "Outer wall", ("yttervägg", "external wall", "exterior wall")),
    "SCREEN": ("Screens", "Screen", ("beklädnad",)),
    "INNER_WALL": ("Inner walls", "Inner wall", ("innervägg", "internal wall", "interior wall")),
    "FLOOR": ("Floors", "Floor", ("bjälklag",)),
    "BALCONY": ("Balconies", "Balcony", ("balkong",)),
    "ROOF": ("Roofs", "Roof", ("tak",)),
    "FRAME": ("Frames", "Frame", ("stomme",)),
    "COLUMN": ("Columns", "Column", ("pelare",)),
    "BEAM": ("Beams", "Beam", ("balk",)),
    "WINDOW": ("Windows", "Window", ("fönster",)),
    "GLAZED_FACADE": ("Glazed facades", "Glazed facade", ("fasadparti", "curtain wall")),
    "OUTER_DOOR": ("Outer doors", "Outer door", ("ytterdörr", "external door", "exterior door")),
    "INNER_DOOR": ("Inner doors", "Inner door", ("innerdörr", "internal door", "interior door")),
    "STAIR": ("Stairs", "Stair", ("trappa",)),
    "RAMP": ("Ramps", "Ramp", ()),
    "LIFT": ("Lifts", "Lift", ("hiss", "elevator")),
    "RAILING": ("Railings", "Railing", ("räcke",)),
    "DECKING": ("Decks", "Decking", ("altan",)),
    "KITCHEN": ("Kitchens", "Kitchen", ("kök",)),
    "WARDROBE": ("Wardrobes", "Wardrobe", ("garderob",)),
    "BATHROOM": ("Bathrooms", "Bathroom", ("badrum",)),
    "TOILET": ("Toilets", "Toilet", ("wc",)),
    "LAUNDRY": ("Laundries", "Laundry", ("tvätt",)),
    "INSTALLATIONS": ("Installations", "Installations", ("installationer",)),
}
"""In the order a house is built."""
ORDER = tuple(PARTS)
UNITS = {"m²": ("m2",), "m": (), "m³": ("m3",), "pcs": ("st", "pc"), "m² floor": ("m² bta", "m2 bta", "m² gfa", "m2 gfa", "m2 floor")}  # fmt: skip
"""unit: other ways to write it. "m² floor" is the gross floor area of the whole building."""

KINDS = {
    "HOUSE": ("house", "one-family house", "villa", "småhus"),
    "FLATS": ("flats", "multi-family house", "flerbostadshus"),
}
"""The kinds of houses a price can be meant for. Empty: for both."""

SAME = (  # one of them in the price list stands for all of them in the model
    ("betong", "concrete"),
    ("tegel", "brick"),
    ("regel", "stud", "bjälke", "joist"),
    ("kl-trä", "klt", "clt", "cross-laminated", "cross laminated", "korslimmat", "massivträ"),
    ("lättbetong", "gasbetong", "lightweight concrete", "aerated concrete"),
    ("håldäck", "hålbjälklag", "hollow core", "hollow-core"),
    ("lägenhetsskiljande", "party wall", "wall between flats", "separating wall"),
    ("gips", "plasterboard", "gypsum", "drywall"),
    ("isolering", "insulation"),
    ("mineralull", "mineral wool"),
    ("puts", "render"),
    ("trä", "timber", "wood"),
    ("stål", "steel"),
    ("kakel", "klinker", "tile"),
    ("glas", "glass"),
    ("gallerdurk", "grating"),
    ("glasbetong", "glasblock", "glass block", "glass brick"),
    ("glasparti", "glazed screen", "glazed partition"),
    ("lägenhetsdörr", "tamburdörr", "apartment door", "flat entrance door"),
    ("lucka", "hatch"),
    ("rak", "straight"),
)
_same = {word: group for group in SAME for word in group}


def alike(word: str) -> tuple:
    """The word itself, and what it is called in the other language."""
    return _same.get(word, (word,))


# ---------------------------------------------------------------- what a layer is made of

UNINSULATED = re.compile(r"oisoler\w*|\b(un|non-?)insulat\w*|\bwithout insulation|\butan isolering", re.I)
INSULATION = re.compile(r"isol|insul|mineralull|stenull|glasull|cellplast|cellulosa|träfiber|polystyr|\b(eps|xps|pir)\b|rock ?wool|(mineral|stone|glass) wool|cellulose|wood fib", re.I)  # fmt: skip
TILES = re.compile(r"pann(a|or)\b|takpann|taktegel|\broof(ing)? tile|\b(concrete|clay) (roof(ing)? )?tile", re.I)
COVERING = re.compile(r"sedum|\bgräs|\bjord|grus|singel|papp\b|tätskikt|\bplåt|puts\b|parkett|klinker|kakel|\b(soil|gravel|grass|felt|render|parquet)\b|sheet metal|metal sheet", re.I)  # fmt: skip
_AERATED = re.compile(
    r"(lätt|gas|por|cell)betong|(aerated|light-?weight|cellular) concrete|aircrete|siporex|ytong", re.I
)
_HOLLOW = re.compile(r"håldäck|hålbjälk|hollow.?core|\bhd/?f?[- ]?(platt|element|bjälk|\d{3})|\bhd/f", re.I)
_CLT = re.compile(r"\bkl[- ]?(trä|vägg|skiva|platt|bjälk)|\bklt\b|\bclt\b|cross[- ]laminated|korslimm|massivträ", re.I)
_CONCRETE = re.compile(r"(?<!glas)(?<!trä)betong|concrete", re.I)
_STEEL_BEAM = re.compile(r"stålbalk|steel beam|\b(hea|heb|ipe|vkr)\b", re.I)
_TIMBER = re.compile(r"regel|reglar|\bstud|bjälk(?!lag)|träbjälklag|\bjoist|\brafter|\btruss|takstol|\bsparr|balk(?!ong)|\bbeam|timber frame|trästomme|limträ|glulam", re.I)  # fmt: skip
SOLID = (
    80.0  # mm: concrete and cross-laminated timber from here on carry, also beside thicker studs. A topping is thinner
)


def structure(name: str) -> frozenset:
    """What a layer could carry with: CONCRETE, HOLLOW (concrete too), AERATED, CLT, STUD (studs and joists, also steel studs)."""
    if TILES.search(name) or AIR.search(name):
        return frozenset()
    for pattern, found in ((_AERATED, ("AERATED",)), (_HOLLOW, ("HOLLOW", "CONCRETE")), (_CLT, ("CLT",)), (_CONCRETE, ("CONCRETE",)), (_STEEL_BEAM, ()), (_TIMBER, ("STUD",))):  # fmt: skip
        if pattern.search(name):
            return frozenset(found)
    return frozenset()


_structural = {w: k for k, one in (("CONCRETE", "betong"), ("STUD", "regel"), ("CLT", "kl-trä"), ("AERATED", "lättbetong"), ("HOLLOW", "håldäck")) for w in alike(one)}  # fmt: skip


def bears(word: str) -> str:
    """The kind of structure that a word in the price list asks for, or nothing."""
    return _structural.get(word, "")


def is_in(word: str, layer: str) -> bool:
    """Is a layer made of what the price list says? "betong" is not in "Betongpannor"."""
    if kind := bears(word):
        return kind in structure(layer)
    if word in _same.get("tegel", ()) and TILES.search(layer) or word in _same.get("kakel", ()) and TILES.search(layer):
        return False
    layer = UNINSULATED.sub(" ", layer)
    if word in _same.get("trä", ()):
        layer = re.sub(r"träull\w*|träfiber\w*|wood[- ]?(wool|fib\w*)", " ", layer, flags=re.I)
    return any(w in layer.lower() for w in alike(word))


def carrier(layers) -> str | None:
    """The layer that carries, of [(name, mm)]. None: thicknesses are not known, so nobody can tell. "": none of them does."""
    if not any(mm > 0 for _name, mm in layers):
        return None
    could = [(mm, name) for name, mm in layers if structure(name)]
    solid = [(mm, name) for mm, name in could if mm >= SOLID and "STUD" not in structure(name)]
    rest = [(mm, name) for name, mm in layers if not (AIR.search(name) or TILES.search(name) or COVERING.search(name) or INSULATION.search(UNINSULATED.sub("", name)))]  # fmt: skip
    return max(solid or could or rest, default=(0, ""), key=lambda l: l[0])[1]


def _key(text: str) -> str:
    return " ".join(text.lower().replace("_", " ").split())


_parts = {_key(w): key for key, (many, one, more) in PARTS.items() for w in (key, many, one, *more)}
_units = {_key(w): key for key, more in UNITS.items() for w in (key, *more)}


def part_of(text: str) -> str | None:
    return _parts.get(_key(text))


def unit_of(text: str) -> str | None:
    return _units.get(_key(text))


def kind_of(text: str) -> str | None:
    """HOUSE, FLATS, "" for both, or None when it is something else."""
    text = _key(text)
    return "" if not text else next((k for k, names in KINDS.items() if text == k.lower() or text in names), None)


MONTHS = ("jan", "feb", "mar", "apr", "ma[jy]", "jun", "jul", "aug", "sep", "o[kc]t", "nov", "dec")


def month_of(text: str) -> str | None:
    """2026-12, 2026 or 2026-12-31, and what Excel makes of it: dec-26. None: no date."""
    text = text.strip().lower()
    if not text or re.fullmatch(r"\d{4}(-(0[1-9]|1[0-2])(-\d\d)?)?", text):
        return text
    if found := re.fullmatch(r"([a-z]{3})[a-z]*\.?[- ](?:20)?(\d\d)", text):
        for n, month in enumerate(MONTHS, 1):
            if re.fullmatch(month, found[1]):
                return f"20{found[2]}-{n:02d}"
    return None


def shown(part: str) -> str:
    return PARTS[part][0] if part in PARTS else part


def is_yes(text: str) -> bool:
    """A mark in a table. Whoever writes "no" does not mean yes."""
    return text.strip().lower() not in ("", "no", "nej", "0", "-")


# ---------------------------------------------------------------- what an element is, by its name

AIR = re.compile(r"luft|\bair\b", re.I)
SURFACE = re.compile(r"ytskikt|surface finish", re.I)
OUTSIDE = re.compile(r"markplatt|gräs|\bjord|asfalt|\bmark\b(?! betong)|terräng|grus|plantering|paving|\bgrass|\blawn|\bsoil|asphalt|terrain|gravel|planting", re.I)  # fmt: skip
ON_GROUND = re.compile(r"på mark|bottenplatta|grundplatta|\bon (the )?(ground|grade)|\bground slab|\bbase slab", re.I)
OUTER = re.compile(r"yttervägg|takkant|\bfasad|\b(outer|external|exterior) wall|\bparapet|\bfa[cç]ade", re.I)
INNER = re.compile(
    r"innervägg|mellanvägg|lägenhetsskiljande|\bwall between flats|\b(inner|internal|interior|party|separating) wall|\bpartition",
    re.I,
)
OUTER_LITTERA = re.compile(r"YV|(EW|OW)\W?\d")
INNER_LITTERA = re.compile(r"IV|IW\W?\d")
CEILING = re.compile(r"undertak|innertak|^\s*UT[\dx]|\bceiling", re.I)
ROOF = re.compile(r"tak\b|\btak|taket\b|sedum|\broof", re.I)
FLOOR = re.compile(
    r"bjälklag|\bfloor (slab|structure|construction|deck)", re.I
)  # "Floor" alone is what programs call any slab
BALCONY = re.compile(r"balkong|\bbalcon", re.I)
LIFT = re.compile(r"\bhiss|\blift|\belevator", re.I)
DECKING = re.compile(r"trall|altan|\b(wood|wooden|timber) deck", re.I)
OUTER_DOOR = re.compile(r"ytterdörr|\b(outer|external|exterior|front) door|^(yd|yg|(fd|fö)(?![a-zåäö]))", re.I)
OUTER_DOOR_LITTERA = re.compile(r"yd|yg|fd|fö", re.I)
BASE = re.compile(r"bänkskåp|underskåp|högskåp|lådskåp|ugnsskåp|diskbänk|\b(base|tall|drawer|oven|sink) (cabinet|unit)", re.I)  # fmt: skip
HANGING = re.compile(r"väggskåp|överskåp|bänkskiva|köksfläkt|spisfläkt|\bwall (cabinet|unit)|worktop|countertop|\b(cooker|extractor|range) hood", re.I)  # fmt: skip
WARDROBE = re.compile(r"garderob|\bwardrobe", re.I)
CLEARANCE = re.compile(r"betjäningsarea|clearance|activity space", re.I)  # from the beginning of the name
TOILET = re.compile(r"^wc(?!.*bås)|\bwc-stol|toalettstol|\btoilet(?! (cubicle|partition|paper|roll|brush))|\bwater closet", re.I)  # fmt: skip
BATH = re.compile(r"badkar|dusch(?!draperi)|\bbathtub|\bshower(?! curtain)", re.I)
ROOMS = (  # (building part, what the room is used for, words in its name)
    ("BATHROOM", ("bad", "dusch", "bathroom", "shower", "shower room"), re.compile(r"\bbad|dusch|\bwc/?d|\bbath|\bshower", re.I)),
    ("TOILET", ("wc", "toilet"), re.compile(r"\bwc|toalett|\btoilet|\blavatory", re.I)),
    ("LAUNDRY", ("tvätt", "laundry"), re.compile(r"tvätt|\blaundry", re.I)),
    ("KITCHEN", ("kök", "kitchen"), re.compile(r"kök|\bkitchen", re.I)),
)  # fmt: skip
OTHER_GLASS = re.compile(r"gallerdurk|glasbetong|glasblock|\bgrating|\bglass (block|brick)", re.I)
"""Facades that a triple glazed window says nothing about."""
