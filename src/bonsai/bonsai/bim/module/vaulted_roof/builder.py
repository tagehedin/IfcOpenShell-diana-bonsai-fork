# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2020, 2021 Dion Moult <dion@thinkmoult.com>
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
"""Vaulted roofs in IFC (fork, 2026-12-26).

The roof is one IfcRoof: a closed timber shell per vault, tiles as thin coloured faces on it, and the seams between.
The steel under its seams are IfcBeams that follow it. Arches are IfcBeams, columns with branches IfcColumns.
What was drawn is kept in the pset AS_VaultedRoof, in metres in the element's own frame."""

from __future__ import annotations

import json

import ifcopenshell.util.element
import numpy as np
from mathutils import Matrix, Vector

import bonsai.tool as tool
from bonsai.bim.module.curtain_wall import builder as shared
from bonsai.bim.module.town.builder import Maker as TownMaker
from bonsai.bim.module.vaulted_roof import logic
from bonsai.bim.module.vaulted_roof.logic import RoofError

PSET = "AS_VaultedRoof"
TIMBER, STEEL, CONCRETE = "Limträ", "Stål, målat", "Betong"
TILE = "Keramik "
RIB = 0.14, 0.32  # m wide and deep
PLAIN = "röd"  # until another one colour is chosen
CODE = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"  # a letter for each colour of the palette
shared.MATERIALS.setdefault(TIMBER, ((0.80, 0.62, 0.42), 0.0))
shared.MATERIALS.setdefault(STEEL, ((0.55, 0.57, 0.58), 0.0))
for _name, _rgb in logic.PALETTE.items():
    shared.MATERIALS.setdefault(TILE + _name, (tuple(round((c / 255) ** 2.2, 4) for c in _rgb), 0.0))


def data_of(element) -> dict | None:
    """What was drawn: {"role": ROOF, BEAM, ARCH or TREE, ...}"""
    text = element is not None and ifcopenshell.util.element.get_pset(element, PSET, "Data")
    try:
        data = json.loads(text) if text else None
    except ValueError:
        return None
    return data if isinstance(data, dict) and "role" in data else None


def roofs() -> list:
    file = tool.Ifc.get()
    found = [e for e in file.by_type("IfcRoof") if tool.Ifc.get_object(e)] if file else []
    return [e for e in found if (data_of(e) or {}).get("role") == "ROOF"]


class Maker(TownMaker):
    def write(self, element, data: dict) -> None:
        text = self.file.createIfcText(json.dumps(data, ensure_ascii=False))
        shared._set_pset(self.file, element, PSET, {"Data": text})

    def shape_of(self, meshes: list) -> tuple:
        """meshes: (material, points, triangles, closed)"""
        items = []
        for material, points, triangles, closed in meshes:
            item = self._mesh(points, triangles, material)
            if closed and not self.ifc2x3:
                item.Closed = True
            items.append(item)
        kind = "SurfaceModel" if self.ifc2x3 else "Tessellation"
        shape = self.shapes.builder.get_representation(self.body, items, kind)
        return shape, list(dict.fromkeys(m[0] for m in meshes))

    def new(self, ifc_class: str, name: str, matrix: Matrix, data: dict, meshes: list, kind: str = "", container=None):
        element, _obj = self._element(name, matrix, container or self.container, ifc_class)
        if hasattr(element, "PredefinedType"):
            element.PredefinedType = "USERDEFINED"
        element.ObjectType = kind
        self.give_shape(element, *self.shape_of(meshes))
        self.write(element, data)
        return element


# ---------------------------------------------------------------- the roof


def _curves(data: dict) -> list:
    count = logic.sections(data["lines"])
    return [logic.curve(line, count) for line in data["lines"]]


def _picture_colours(matrix: Matrix, middles: np.ndarray, size: float) -> np.ndarray | None:
    """Colours of the underlay picture where the tiles lie; -1 beside it. None without a picture."""
    from bonsai.bim.module.underlag import picture

    found = picture.pictures()
    if not found or not found[0].data or not min(found[0].data.size):
        return None
    obj = found[0]
    image = obj.data
    wide, high = image.size
    pixels = np.empty(wide * high * image.channels, np.float32)
    image.pixels.foreach_get(pixels)
    pixels = pixels.reshape(high, wide, image.channels)[..., : min(3, image.channels)]
    if pixels.shape[2] < 3:
        pixels = np.repeat(pixels[..., :1], 3, axis=2)
    into = obj.matrix_world.inverted() @ matrix
    # five places on every tile: the middle value is not that of a joint
    spots = np.array([(0, 0), (0.25, 0), (-0.25, 0), (0, 0.25), (0, -0.25)]) * size
    places = (middles[:, None] + spots[None]).reshape(-1, 2)
    m = np.array(into)
    local = places @ m[:2, :2].T + m[:2, 3]
    longest = max(wide, high)
    offset = obj.empty_image_offset
    x = np.floor((local[:, 0] / obj.empty_display_size) * longest - offset[0] * wide).astype(int)
    y = np.floor((local[:, 1] / obj.empty_display_size) * longest - offset[1] * high).astype(int)
    inside = (x >= 0) & (x < wide) & (y >= 0) & (y < high)
    rgb = pixels[np.clip(y, 0, high - 1), np.clip(x, 0, wide - 1)] * 255
    rgb = np.median(rgb.reshape(-1, 5, 3), axis=1)
    paper = rgb.min(axis=1) > 246  # nothing is drawn there
    return np.where(inside.reshape(-1, 5).all(axis=1) & ~paper, logic.nearest_colours(rgb), -1)


def _colours(data: dict, matrix: Matrix, cells: np.ndarray) -> np.ndarray:
    """A number of the palette for every tile. Those from a picture are kept, so that the picture can go."""
    if data["mosaic"] == "PLAIN":
        return np.full(len(cells), logic.NAMES.index(data.get("colour", PLAIN)))
    if data["mosaic"] == "FRUIT":
        return logic.fruit(cells, data["tile"])
    seen = _picture_colours(matrix, logic._middle(cells, data["tile"]), data["tile"])
    if seen is None or (seen < 0).all():
        kept = data.get("picture")
        if not kept or abs(kept["tile"] - data["tile"]) > 1e-6:
            raise RoofError("Add a picture with the Underlay tool first, and set its scale. The tiles take its colours")
        x0, y0, wide = kept["x"], kept["y"], kept["wide"]
        high = len(kept["colours"]) // wide
        x = np.clip(cells[:, 0] - x0, 0, wide - 1)
        y = np.clip(cells[:, 1] - y0, 0, high - 1)
        letters = np.frombuffer(kept["colours"].encode(), np.uint8).reshape(high, wide)[y, x].astype(int) - ord("A")
        return np.where((letters < 0) | (letters >= len(logic.NAMES)), logic.NAMES.index("grön"), letters)
    if (seen < 0).any():  # beside the picture: as the closest tile on it
        import shapely

        middles = logic._middle(cells, data["tile"])
        on = np.flatnonzero(seen >= 0)
        seen[seen < 0] = seen[
            on[shapely.STRtree(shapely.points(middles[on])).nearest(shapely.points(middles[seen < 0]))]
        ]
    low = cells.min(axis=0)
    wide, high = cells.max(axis=0) - low + 1
    letters = np.full((high, wide), ".")
    letters[cells[:, 1] - low[1], cells[:, 0] - low[0]] = [CODE[c] for c in seen]
    data["picture"] = {
        "x": int(low[0]), "y": int(low[1]), "wide": int(wide), "tile": data["tile"],
        "colours": "".join(letters.ravel()),
    }  # fmt: skip
    return seen


def has_picture(data: dict) -> bool:
    """There is something to take colours from: a picture under the model, or what was taken from one before."""
    from bonsai.bim.module.underlag import picture

    kept = data.get("picture")
    return bool(picture.pictures()) or bool(kept and abs(kept["tile"] - data["tile"]) < 1e-6)


def _seam(line: np.ndarray, width: float):
    half = width / 2
    return logic.sweep(line, [(-half, -0.05), (half, -0.05), (half, 0.16), (-half, 0.16)])


def _roof_meshes(data: dict, matrix: Matrix) -> list:
    curves, lines = _curves(data), data["lines"]
    if len(curves) == 1:
        return [(TILE + logic.SEAM, *_seam(curves[0], data["seam"]), True)]
    grids = [logic.vault(a, b, line["rise"]) for a, b, line in zip(curves, curves[1:], lines)]
    meshes = [(TIMBER, *logic.body(grid, data["thickness"]), True) for grid in grids]
    if data.get("ribs"):
        for grid in grids:
            if found := logic.ribs(grid, data["ribs"], data["thickness"], RIB[0], RIB[1]):
                meshes.append((TIMBER, *logic.join(found), True))
    pieces = [piece for grid in grids for piece in logic.tiles(grid, data["tile"])]
    if pieces:
        cells, which = np.unique(np.array([c for c, _p, _f in pieces]), axis=0, return_inverse=True)
        colours = _colours(data, matrix, cells)[which.reshape(-1)]
        for number in np.unique(colours):
            mine = [pieces[i][1:] for i in np.flatnonzero(colours == number)]
            meshes.append((TILE + logic.NAMES[number], *logic.tidy(*logic.join(mine)), False))
    if data["seam"] > 0:
        meshes += [(TILE + logic.SEAM, *_seam(curve, data["seam"]), True) for curve in curves[1:-1]]
    return meshes


def add_line(points, settings: dict, roof=None):
    """One more line of this roof, or the first one of a new roof. (the roof, which line it is)"""
    line = {k: settings[k] for k in ("start", "middle", "end", "rise", "curve")}
    if roof is None:
        maker = Maker()
        storey = tool.Ifc.get_object(maker.container) if maker.container is not None else None
        level = storey.matrix_world.translation.z if storey else 0.0
        matrix = Matrix.Translation((*points[0][:2], level))
        data = {"role": "ROOF", **{k: settings[k] for k in ("thickness", "tile", "seam", "mosaic", "ribs")}}
        data["lines"] = [{"points": _into(matrix, points), **line}]
        return maker.new("IfcRoof", "Valvtak", matrix, data, _roof_meshes(data, matrix), "VAULTED"), 0
    data = data_of(roof)
    matrix = tool.Ifc.get_object(roof).matrix_world.copy()
    lines, at = logic.put_in(data["lines"], {"points": _into(matrix, points), **line})
    rebuild(roof, {**data, "lines": lines})
    return roof, at


def _into(matrix: Matrix, points) -> list:
    back = matrix.inverted()
    return [[round(c, 3) for c in (back @ Vector((*p[:2], 0.0)))[:2]] for p in points]


def rebuild(roof, data: dict) -> None:
    obj, maker = tool.Ifc.get_object(roof), Maker()
    meshes = _roof_meshes(data, obj.matrix_world.copy())
    maker.give_shape(roof, *maker.shape_of(meshes))
    maker.write(roof, data)
    obj.update_tag()
    if old := beams_of(roof):
        for beam in old:
            tool.Geometry.delete_ifc_object(tool.Ifc.get_object(beam))
        add_beams(roof)


def beams_of(roof) -> list:
    found = [e for e in tool.Ifc.get().by_type("IfcBeam") if tool.Ifc.get_object(e)]
    return [e for e in found if (d := data_of(e)) and d["role"] == "BEAM" and d["roof"] == roof.GlobalId]


def add_beams(roof, pipe: float = 0.4) -> list:
    """A steel pipe under every seam, where the vaults on both sides rest."""
    data, maker, out = data_of(roof), Maker(), []
    matrix = tool.Ifc.get_object(roof).matrix_world.copy()
    container = ifcopenshell.util.element.get_container(roof)
    for i, curve in enumerate(_curves(data)[1:-1]):
        under = curve - (0, 0, data["thickness"] + pipe / 2)
        its = {"role": "BEAM", "roof": roof.GlobalId, "line": i + 1}
        meshes = [(STEEL, *logic.tube(under, pipe / 2, 12), True)]
        out.append(maker.new("IfcBeam", "Takbalk", matrix, its, meshes, "ROOF_BEAM", container))
    if not out:
        raise RoofError("The beams lie between two vaults, and this roof has only one")
    return out


def remove_beams(roof) -> None:
    for beam in beams_of(roof):
        tool.Geometry.delete_ifc_object(tool.Ifc.get_object(beam))


# ---------------------------------------------------------------- arch and column


def _level(maker: Maker) -> float:
    storey = tool.Ifc.get_object(maker.container) if maker.container is not None else None
    return storey.matrix_world.translation.z if storey else 0.0


def _arch_meshes(data: dict) -> list:
    return [(STEEL, *logic.arch((0, 0), (data["span"], 0), 0.0, data["rise"], data["deep"]), True)]


def add_arch(a, b, settings: dict):
    maker = Maker()
    along = np.subtract(b[:2], a[:2])
    data = {"role": "ARCH", "span": round(float(np.linalg.norm(along)), 3), "rise": settings["arch_rise"], "deep": settings["arch_depth"]}  # fmt: skip
    matrix = Matrix.Translation((*a[:2], _level(maker) + settings["arch_base"]))
    matrix = matrix @ Matrix.Rotation(float(np.arctan2(along[1], along[0])), 4, "Z")
    return maker.new("IfcBeam", f"Fackverksbåge {data['span']:.1f} m", matrix, data, _arch_meshes(data), "ARCH")


def change_arch(element, **changes) -> None:
    data, maker = {**data_of(element), **changes}, Maker()
    maker.give_shape(element, *maker.shape_of(_arch_meshes(data)))
    maker.write(element, data)
    tool.Ifc.get_object(element).update_tag()


def _vaults() -> list[tuple]:
    """[(place of the roof, vault, its outline, how far it reaches down)] of every roof"""
    out = []
    for roof in roofs():
        data = data_of(roof)
        if len(data["lines"]) < 2:
            continue
        matrix, curves = tool.Ifc.get_object(roof).matrix_world.copy(), _curves(data)
        down = data["thickness"] + (0.4 if beams_of(roof) else 0.0)
        for a, b, line in zip(curves, curves[1:], data["lines"]):
            grid = logic.vault(a, b, line["rise"])
            out.append((matrix, grid, logic.outline(grid).buffer(0.01), down))
    return out


def _under_roof(x: float, y: float, vaults: list | None = None) -> float | None:
    """How high the lowest roof reaches down here; None where there is none."""
    import shapely

    found = []
    for matrix, grid, outline, down in _vaults() if vaults is None else vaults:
        place = np.array([(matrix.inverted() @ Vector((x, y, 0.0)))[:2]])
        if outline.intersects(shapely.Point(place[0])):
            z = float(logic.heights(grid, place)[0]) - down
            found.append((matrix @ Vector((*place[0], z))).z)
    return min(found, default=None)


def add_trees(places, settings: dict) -> list:
    vaults = _vaults()
    return [add_tree(place, settings, vaults) for place in places]


def add_tree(place, settings: dict, vaults: list | None = None):
    """A trunk with branches up to the roof above; without one they end at the height that was given."""
    maker = Maker()
    level = _level(maker)
    fork, count = settings["fork"], int(settings["branches"])
    heads = []
    for i in range(count):
        turn = 2 * np.pi * (i + 0.5) / count
        x, y = np.cos(turn) * settings["spread"] / 2, np.sin(turn) * settings["spread"] / 2
        top = _under_roof(place[0] + x, place[1] + y, vaults)
        heads.append([round(float(v), 3) for v in (x, y, settings["tree_height"] if top is None else top - level)])
    if min(h[2] for h in heads) < fork + 0.2:
        raise RoofError("The roof is lower here than where the branches start")
    trunk, arms = logic.tree(heads, fork, settings["trunk"], 0.22)
    data = {"role": "TREE", "heads": heads, "fork": fork, "trunk": settings["trunk"]}
    matrix = Matrix.Translation((*place[:2], level))
    meshes = [(CONCRETE, *trunk, True), (STEEL, *arms, True)]
    return maker.new("IfcColumn", "Grenpelare", matrix, data, meshes, "BRANCHED")
