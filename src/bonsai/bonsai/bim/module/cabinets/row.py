# This file was generated with the assistance of an AI coding tool.

"""A kitchen or a row of cupboards as a list of pieces: read from the model, and written back (fork, 2027-01-01).

A row is what stands side by side on one line: cabinets, fillers and end panels with the same back, turned the same way
and without gaps. What is the same after a change keeps its element and is only moved; a cabinet that becomes another
kind or width is still the same element too. The worktops over the low ones are fitted again, with holes for the bowls."""

from __future__ import annotations

import dataclasses

import ifcopenshell.util.element
import numpy as np
from mathutils import Matrix, Vector

import bonsai.core.geometry
import bonsai.tool as tool
from bonsai.bim.module.cabinets import builder, logic
from bonsai.bim.module.cabinets.logic import Piece

NEAR = 5.0  # mm: closer than this they stand side by side
LEVEL = 3.0  # mm
TALL = 1300.0  # mm: fillers and panels higher than this are tall ones


@dataclasses.dataclass
class Top:
    """A worktop over a row."""

    element: object
    box: tuple  # (x0, y0, x1, y1) from the row's left end, and
    z: float  # its underside above the row's own
    holes: list


@dataclasses.dataclass
class Row:
    matrix: Matrix  # of its left end, in metres; X runs along the wall to the right as seen from the room
    on_wall: bool
    pieces: list[Piece]
    tops: list[Top] = dataclasses.field(default_factory=list)
    container: object = None
    unread: int = 0  # worktops with another shape than a plain board: left as they are

    @property
    def length(self) -> float:
        return sum(p.width for p in self.pieces)


def part_of(element) -> str:
    """FILLER, PANEL or WORKTOP for a loose piece of a run, empty for anything else. Those from before 2027 are known
    by their name."""
    if element is None or not element.is_a("IfcFurnishingElement") or ifcopenshell.util.element.get_type(element):
        return ""
    if part := ifcopenshell.util.element.get_pset(element, builder.PSET, builder.PART):
        return part.removesuffix("_TALL")
    first = (element.Name or "").split(" ")[0]
    return {"Passbit": "FILLER", "Täcksida": "PANEL", "Bänkskiva": "WORKTOP"}.get(first, "")


def is_in_a_row(element) -> bool:
    return (
        element is not None and not element.is_a("IfcTypeObject") and bool(builder.data_of(element) or part_of(element))
    )


def _matrix(element) -> Matrix | None:
    obj = tool.Ifc.get_object(element)
    return obj.matrix_world.copy() if obj is not None else None


def _place(inverse: Matrix, element) -> tuple[float, float, float] | None:
    """Where a cabinet is in a row's own axes, millimetres; None when it is turned another way."""
    if (matrix := _matrix(element)) is None:
        return None
    local = inverse @ matrix
    turned = np.abs(np.array(local.to_3x3()) - np.eye(3)).max()
    return tuple(c * 1000 for c in local.translation) if turned < 0.003 else None


def _extent(inverse: Matrix, element, box) -> tuple | None:
    """(x0, y0, z0, x1, y1, z1) of a loose piece in a row's own axes, or None when it stands askew. In a mirrored copy
    its own axes can lie the other way round."""
    if box is None or (matrix := _matrix(element)) is None:
        return None
    local = np.array(inverse @ matrix)
    if np.abs(np.abs(local[:3, :3]) - np.round(np.abs(local[:3, :3]))).max() > 0.003:
        return None
    ends = np.asarray(box) @ np.round(local[:3, :3]).T + local[:3, 3] * 1000
    return (*ends.min(0).tolist(), *ends.max(0).tolist())


def _piece(element, inverse: Matrix) -> Piece | None:
    """The piece an element is when it stands on the line of a row, with its place there, or None."""
    from bonsai.bim.module.furniture import symbols

    if data := builder.data_of(element):
        at = _place(inverse, element)
        if at is None or abs(at[1]) > LEVEL or abs(at[2]) > LEVEL:
            return None
        size = data["width"], data["depth"], data["height"], data.get("plinth", logic.PLINTH)
        mirrored = builder.is_mirror_image(ifcopenshell.util.element.get_type(element) or element)
        materials = builder.materials_of(data)
        return Piece(data["kind"], *size, data.get("letter"), materials, mirrored, element, at[0])
    part = part_of(element)
    if part not in ("FILLER", "PANEL") or (found := _extent(inverse, element, symbols._box(element))) is None:
        return None
    x0, y0, z0, x1, y1, z1 = found
    if abs(y1) > LEVEL or abs(z0) > LEVEL:
        return None
    kind = part + ("_TALL" if z1 - z0 > TALL else "")
    return Piece(kind, round(x1 - x0, 1), round(y1 - y0, 1), round(z1 - z0, 1), element=element, x=x0)


def _axes(element) -> Matrix | None:
    """The axes of the row an element stands in. A loose piece of a mirrored copy does not tell; its neighbours do."""
    if builder.data_of(element):
        return _matrix(element)
    from bonsai.bim.module.furniture import symbols

    own, box = _matrix(element), symbols._box(element)
    if own is None or box is None:
        return None
    for other in _cabinets():
        matrix = _matrix(other)
        if matrix is None or (found := _extent(matrix.inverted(), element, box)) is None:
            continue
        x0, y0, z0, x1, y1, z1 = found
        width = builder.data_of(other)["width"]
        if abs(y1) < LEVEL and min(abs(x0 - width), abs(x1), *((0.0,) if x0 < width and x1 > 0 else ())) < NEAR:
            if abs(z0) < LEVEL or (
                part_of(element) == "WORKTOP" and abs(z0 - builder.data_of(other)["height"]) < LEVEL
            ):
                return matrix
    return own


def _cabinets() -> list:
    file = tool.Ifc.get()
    classes = ("IfcFurnishingElement", *(("IfcFlowTerminal",) if file.by_type(logic.APPLIANCE + "Type") else ()))
    return [e for c in classes for e in file.by_type(c) if builder.data_of(e)]


def read(element) -> Row | None:
    """The row an element stands in, from left to right. None when it is not one of these pieces."""
    if not is_in_a_row(element) or (matrix := _axes(element)) is None:
        return None
    from bonsai.bim.module.furniture import symbols

    inverse = matrix.inverted()
    loose = [e for e in tool.Ifc.get().by_type("IfcFurnishingElement") if part_of(e)]
    found = [p for e in (*_cabinets(), *loose) if (p := _piece(e, inverse)) is not None]
    found.sort(key=lambda p: p.x)
    if part_of(element) == "WORKTOP":  # start from a cabinet under it
        over = _extent(inverse, element, symbols._box(element))
        under = [i for i, p in enumerate(found) if over and p.kind in logic.KINDS and over[0] - NEAR <= p.x < over[3]]
        at = under[0] if under else None
    else:
        at = next((i for i, p in enumerate(found) if p.element == element), None)
    if at is None:
        return None
    first = last = at
    while first > 0 and abs(found[first - 1].x + found[first - 1].width - found[first].x) <= NEAR:
        first -= 1
    while last < len(found) - 1 and abs(found[last].x + found[last].width - found[last + 1].x) <= NEAR:
        last += 1
    pieces = found[first : last + 1]
    start, end = pieces[0].x, pieces[-1].x + pieces[-1].width
    row = Row(matrix @ Matrix.Translation((start / 1000, 0.0, 0.0)), _hangs(pieces), pieces)
    row.container = ifcopenshell.util.element.get_container(element)
    for piece in pieces:
        piece.x -= start
    low = [p.height for p in pieces if logic.run_of(p.kind) == "BASE"]
    for other in (e for e in loose if part_of(e) == "WORKTOP" and not row.on_wall):
        box = symbols._box(other)
        if box is None:
            at = _place(inverse, other)
            row.unread += at is not None and abs(at[1]) < LEVEL and start - NEAR < at[0] < end
            continue
        if (over := _extent(inverse, other, box)) is None or not any(abs(over[2] - h) <= LEVEL for h in low):
            continue
        if abs(over[4]) > LEVEL or min(over[3], end) - max(over[0], start) < NEAR:
            continue
        cut = [_extent(inverse, other, ((a, b, 0.0), (c, d, 0.0))) for a, b, c, d in symbols.holes_of(other)]
        holes = [(h[0] - start, h[1], h[3] - start, h[4]) for h in cut if h]
        row.tops.append(Top(other, (over[0] - start, over[1], over[3] - start, over[4]), over[2], holes))
    return row


def _hangs(pieces: list[Piece]) -> bool:
    return any(p.kind in logic.KINDS and logic.KINDS[p.kind][0] == "WALL" for p in pieces)


# --- writing ---


def sizes(pieces: list[Piece], settings: dict, on_wall: bool) -> None:
    """Give those that have no size yet that of the others in the row, or what the settings have for a new run."""
    known: dict[str, Piece] = {}
    for p in pieces:
        if p.depth and (on_wall or p.kind not in logic.USUAL):  # a fridge says nothing about the cupboard beside it
            known.setdefault("WALL" if on_wall else logic.run_of(p.kind), p)
    known.setdefault("TALL", known.get("WARDROBE"))
    known.setdefault("WARDROBE", known.get("TALL"))
    for p in pieces:
        if p.depth and p.height:
            continue
        run = "WALL" if on_wall else logic.run_of(p.kind)
        if p.kind in logic.USUAL and not on_wall:
            _, p.height, p.depth = logic.usual(p.kind)
        elif (alike := known.get(run)) is not None:
            p.depth, p.height, p.plinth = alike.depth, alike.height, alike.plinth
        elif {settings.get("run"), run} <= {"TALL", "WARDROBE"} or settings.get("run") == run:
            p.depth, p.height = settings["depth"], settings["height"]
            p.plinth = settings.get("plinth", logic.PLINTH)
        else:
            _, _, p.height, p.depth, _ = logic.RUNS[run]
            p.plinth = settings.get("plinth", logic.PLINTH)


def stretches(pieces: list[Piece]) -> list[tuple[float, float, float, list]]:
    """[(from, to, height, holes)] of the worktops over the low ones that stand side by side."""
    out: list = []
    for p in pieces:
        if logic.run_of(p.kind) != "BASE":
            continue
        cut = logic.holes_over(p)
        if out and abs(out[-1][1] - p.x) < 1.0 and abs(out[-1][2] - p.height) < 1.0:
            x0, _, height, holes = out[-1]
            out[-1] = (x0, p.x + p.width, height, holes + cut)
        else:
            out.append((p.x, p.x + p.width, p.height, cut))
    return [s for s in out if any(p.kind in logic.KINDS and s[0] <= p.x < s[1] for p in pieces)]


def check(pieces: list[Piece]) -> None:
    """Raises when one of them cannot be made."""
    if not pieces:
        raise logic.CabinetError("There are no pieces in the row.")
    for i, p in enumerate(pieces, 1):
        if p.width < 1:
            raise logic.CabinetError(f"Piece {i} has no width.")
        if p.kind in logic.KINDS:
            try:
                logic.boxes(p.kind, p.width, p.depth, p.height, p.plinth)
            except logic.CabinetError:
                raise logic.CabinetError(f"{logic.name_of(p.kind)}, {p.width:.0f} wide: too small.") from None


def write(row: Row, pieces: list[Piece], settings: dict, worktop: bool) -> list:
    """Make the model as the list says. Returns the elements of the row, the worktops last. settings: as for a new run
    (ForkCabinetProperties.to_settings); they count where the row itself says nothing."""
    sizes(pieces, settings, row.on_wall)
    logic.set_out(pieces)
    check(pieces)  # before anything is changed
    kept = [p.element for p in pieces if p.element is not None]
    for old in row.pieces:
        if old.element is not None and old.element not in kept:
            _remove(old.element)
    before = {p.element: p for p in row.pieces if p.element is not None}
    spread = next((p.materials for p in (*pieces, *row.pieces) if p.materials), None) or settings["materials"]
    out = []
    for p in pieces:
        out.append(_write_piece(row, p, before.get(p.element), spread))
    return out + _write_tops(row, pieces, settings, worktop, spread)


def _remove(element) -> None:
    if obj := tool.Ifc.get_object(element):
        tool.Geometry.delete_ifc_object(obj)


def _move(element, row: Row, by: float) -> None:
    """Along the row, millimetres. One that stands right already is not touched."""
    if abs(by) < 0.02:
        return
    obj = tool.Ifc.get_object(element)
    obj.matrix_world.translation += row.matrix.to_3x3() @ Vector((by / 1000, 0.0, 0.0))
    _write_place(obj)


def _write_place(obj) -> None:
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)


def _reshape(element, name: str, part: str, box: tuple, place: Matrix, spread: dict, holes=()) -> None:
    builder.Maker(spread).reshape(element, name, part, box, holes)
    obj = tool.Ifc.get_object(element)
    obj.matrix_world = place
    _write_place(obj)


def _write_piece(row: Row, p: Piece, was: Piece | None, spread: dict):
    place = row.matrix @ Matrix.Translation((p.x / 1000, 0.0, 0.0))
    if p.kind in logic.LOOSE:
        name, box = f"{logic.LOOSE[p.kind][2]} {p.width:.0f}", (0.0, -p.depth, 0.0, p.width, 0.0, p.height)
        if was is None:
            return builder.Maker(spread).loose(name, "front", box, place, row.container, kind=p.kind)
        if was.kind != p.kind or (was.width, was.depth, was.height) != (p.width, p.depth, p.height):
            _reshape(p.element, name, "front", box, place, spread)
            builder.set_part(p.element, p.kind)
        else:
            _move(p.element, row, p.x - was.x)
        return p.element
    size = p.width, p.depth, p.height, p.plinth
    if was is None:
        maker = builder.Maker(p.materials or spread)
        relating_type = maker.type_for(p.kind, *size, p.letter)
        return maker.cabinet(relating_type, place, row.container, maker.class_of(p.kind)[0])
    element = p.element
    if (was.kind, was.width, was.depth, was.height, was.plinth) != (p.kind, *size):
        letter = p.letter
        if was.kind != p.kind and letter == logic.LETTERS.get(was.kind, ""):
            letter = None
        element = builder.swap(element, p.kind, *size, letter)
    _move(element, row, p.x - was.x)
    return element


def _write_tops(row: Row, pieces: list[Piece], settings: dict, worktop: bool, spread: dict) -> list:
    wanted = stretches(pieces) if worktop and not row.on_wall else []
    old = {id(t): t for t in row.tops}
    had = stretches([dataclasses.replace(p) for p in row.pieces]) if row.tops else []
    # one worktop over one stretch may have been drawn out past its ends, to a wall or round a corner: it stays so
    ends = (0.0, 0.0)
    if len(had) == len(row.tops) == len(wanted) == 1:
        ends = row.tops[0].box[0] - had[0][0], row.tops[0].box[2] - had[0][1]
    out = []
    for x0, x1, height, holes in wanted:
        x0, x1 = x0 + ends[0], x1 + ends[1]
        top = max(old.values(), key=lambda t: min(t.box[2], x1) - max(t.box[0], x0), default=None)
        if row.unread and top is None:
            continue
        if top is None:
            deepest = max(p.depth for p in pieces if logic.run_of(p.kind) == "BASE")
            front, back = -deepest - settings.get("overhang", logic.WORKTOP_OVERHANG), 0.0
        else:
            old.pop(id(top))
            front, back = top.box[1], top.box[3]
        holes = [(a, max(b, front + 5), c, min(d, back - 5)) for a, b, c, d in holes]
        if top is not None and np.allclose(top.box, (x0, front, x1, back), atol=0.5) and _same(top.holes, holes):
            out.append(top.element)
            continue
        place = row.matrix @ Matrix.Translation((x0 / 1000, 0.0, height / 1000))
        name, box = f"Bänkskiva {x1 - x0:.0f}", (0.0, front, 0.0, x1 - x0, back, logic.WORKTOP)
        cut = [(a - x0, b, c - x0, d) for a, b, c, d in holes]
        if top is None:
            out.append(builder.Maker(spread).loose(name, "worktop", box, place, row.container, holes=cut))
        else:
            _reshape(top.element, name, "worktop", box, place, spread, cut)
            out.append(top.element)
    for top in old.values():
        _remove(top.element)
    return out


def _same(a: list, b: list) -> bool:
    return len(a) == len(b) and (not a or np.allclose(sorted(a), sorted(b), atol=0.5))


def fit_worktop(element) -> None:
    """After a cabinet was given another kind: holes in the worktop where there are bowls now, and none where there are
    not."""
    row = read(element)
    if row and row.tops:
        _write_tops(
            row, row.pieces, {}, True, next((p.materials for p in row.pieces if p.materials), builder.MATERIALS)
        )


def matched(row: Row, wanted: list[tuple[str, float]]) -> list[Piece]:
    """Pieces for a list of kinds and widths, with the elements that are there already where they are the same."""
    import difflib

    old = [(p.kind, p.width) for p in row.pieces]
    new = [Piece(kind, width) for kind, width in wanted]
    for what, a0, a1, b0, b1 in difflib.SequenceMatcher(None, old, wanted, autojunk=False).get_opcodes():
        if what == "delete" or what == "insert":
            continue
        for was, piece in zip(row.pieces[a0:a1], new[b0:b1]):
            take_over(was, piece, row.on_wall)
    return new


def take_over(was: Piece, piece: Piece, on_wall: bool) -> None:
    """Let a piece of the list be the one that stands there, with what it keeps of it."""
    if (was.kind in logic.LOOSE) != (piece.kind in logic.LOOSE):
        return
    piece.element, piece.materials, piece.mirrored = was.element, was.materials, was.mirrored
    same_run = logic.run_of(was.kind) == logic.run_of(piece.kind)
    if was.kind == piece.kind or on_wall or (same_run and not {was.kind, piece.kind} & set(logic.USUAL)):
        piece.depth, piece.height, piece.plinth, piece.letter = was.depth, was.height, was.plinth, was.letter
