# Bonsai fork: CAD2 lines of what lies above the cut plane.
#
# A plan shows some things above the cut as a dashed-dotted outline: wall cabinets, beams, suspended ceilings
# (Plan 11 test 2026-12-11; Martin's Revit DXF A-40-P-08-11 draws them with the line type "Punktstreckad"). CAD2 skipped everything above the cut. These elements now give the outline of their shape
# laid flat in the drawing plane, on the "<stem>-above" layer (CENTER linetype).
# How far above the cut an element may start and still be drawn: a storey height above the usual 1.2 m cut.
# Classes drawn above the cut. Coverings only as ceilings: window trim and claddings above the cut are not drawn.
# diana-bonsai-fork 2026-12-11: a stair flight above the cut (the upper run in a stairwell) shows its steps, as the
# A-40 Revit plans draw it (A-45C---EL): every tread's outline, not only the flight's.
"""Coloured elevations and sections (fork, 2026-12-24): the model's surfaces under the lines, in the colours of their
IFC styles, with shadows if wanted. Martin: "vi ska sedan också klara av färglagda fasader, då visar man vyer från
modellen och visar ifc material".

CAD2 linework draws every element's triangles once for hidden lines; the same triangles, with the colour of each face,
make the picture here, so lines and colours always agree: same cut, same depth, same left-out elements, links included.
It becomes a PNG beside the drawing's SVG, under the lines, and follows onto sheets and into PDFs.

What the cut goes through is one flat colour: the areas its cut lines enclose are filled. Where they do not close, the
body is open where the cut took its front away, so a pixel that shows the INSIDE of an element that crosses the cut is
a cut surface too. That alone is not enough: some meshes have faces turned the wrong way."""

from __future__ import annotations

import os

import bpy
import gpu
import ifcopenshell.api.pset
import ifcopenshell.util.element
import numpy as np
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix

import bonsai.tool as tool
from bonsai.bim.module.cad2 import presentation, white_model
from bonsai.bim.module.cad2.presentation import BOARD_EARTH, COMPETITION, ENGRAVED, WHITE_MODEL

PSET = "EPset_Drawing"
SHOWN, SHADOWS = "SurfaceColours", "SurfaceShadows"  # also in the view templates' "content" group
SUFFIX = "-colours.png"
failed: list[str] = []  # GlobalIds of drawings that got no picture the last time they were drawn
PIXELS_PER_MM = 10  # on paper: 254 dpi
MAX_PIXELS = 4096  # the longer side of the picture
WHITE_PIXELS = 6000  # the same for the White Model, which is shown large
SHADOW_MAP = 4096
TILE = 2048  # pixels drawn at a time
UNSTYLED = (0.8, 0.8, 0.8, 1.0)
CUT = (0.30, 0.30, 0.30)
CUT_BEHIND = 0.0005  # m behind the cut plane, or it would be clipped away with what is in front
MIN_ALPHA = 0.55  # glass keeps some of its own colour, or a window is only the room behind it
_shaders: dict[str, gpu.types.GPUShader] = {}


# --- the drawing's setting ----------------------------------------------------------------------------------------


def is_shown(drawing) -> bool:
    return bool(drawing and ifcopenshell.util.element.get_pset(drawing, PSET, SHOWN))


def has_shadows(drawing) -> bool:
    """Until chosen: in elevations. In a section the roof would put every room in the dark."""
    pset = ifcopenshell.util.element.get_pset(drawing, PSET) or {}
    chosen = pset.get(SHADOWS)
    return pset.get("TargetView") == "ELEVATION_VIEW" if chosen is None else bool(chosen)


def set_shown(ifc_file, drawing, shown: bool, shadows: bool) -> None:
    pset = ifcopenshell.util.element.get_pset(drawing, PSET)
    pset = ifc_file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(ifc_file, product=drawing, name=PSET)
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={SHOWN: bool(shown), SHADOWS: bool(shadows)})


# --- collecting ---------------------------------------------------------------------------------------------------


FURNISHING = (
    "IfcFurniture",
    "IfcFurnishingElement",
    "IfcSystemFurnitureElement",
    "IfcSanitaryTerminal",
    "IfcElectricAppliance",
    "IfcLightFixture",
)


GROUND = "IfcGeographicElement"
EARTH = (0.42, 0.36, 0.28, 1.0)  # the ground's cut: lighter than the building's, which should stand out


CUT_PIECE = (0.22, 0.22, 0.22, 1.0)  # furniture where the cut of a white model goes through it


def cut_kind(stem: str | None) -> float:
    """1: the cut's colour. 0.75: its own colour, as a wardrobe cut through its side would be one black block."""
    return 0.75 if (stem or "").partition("~")[0] in (*FURNISHING, GROUND) else 1.0


class Surfaces:
    def __init__(self, presentation: int = 0):
        self.presentation = int(presentation)  # cad2/presentation.py: 0, PAINTED or COMPETITION
        self.earth = BOARD_EARTH if self.presentation == COMPETITION else EARTH
        self.triangles: list[np.ndarray] = []
        self.colours: list[np.ndarray] = []
        self.is_cut: list[np.ndarray] = []
        self.kinds: list[np.ndarray] = []  # presentation.kind_of

    def cut_kind(self, stem: str | None) -> float:
        """In a white model the town round it, whole blocks as one volume, is not as black as the building's own walls."""
        if self.presentation == WHITE_MODEL and (stem or "").startswith("IfcBuildingElementProxy"):
            return 0.75
        return cut_kind(stem)

    def add(self, mesh, matrix, wco, tris, poly, elem, normal, point, stems) -> None:
        """The faces of one object, before anything is simplified. elem: which of the stems (layers) each belongs to."""
        if not len(tris):
            return
        table = np.array([tuple(m.diffuse_color) if m else UNSTYLED for m in mesh.materials] or [UNSTYLED], np.float32)
        slot = np.zeros(len(mesh.polygons), np.int32)
        if len(table) > 1:
            mesh.polygons.foreach_get("material_index", slot)
        if np.linalg.det(matrix[:3, :3]) < 0:
            tris = tris[:, ::-1]  # mirrored: its faces have turned inside out
        world = wco[tris].astype(np.float32)
        d = (world - point) @ normal
        n = int(elem.max()) + 1
        low, high = np.full(n, np.inf), np.full(n, -np.inf)
        np.minimum.at(low, elem, d.min(axis=1))
        np.maximum.at(high, elem, d.max(axis=1))
        self.triangles.append(world)
        self.colours.append(table[np.minimum(slot[poly], len(table) - 1)])
        kinds = np.array([presentation.kind_of(m.name) if m else 0.0 for m in mesh.materials] or [0.0], np.float32)
        self.kinds.append(kinds[np.minimum(slot[poly], len(table) - 1)])
        kind = np.array([self.cut_kind(stem) for stem in stems] + [1.0], np.float32)
        ground = np.array([(stem or "").partition("~")[0] == GROUND for stem in stems] + [False])
        if ground.any():  # its inside, seen where the cut took its front away, is earth too
            through = (low < 0) & (high > 0) & ground[np.minimum(np.arange(n), len(stems))]
            inner = through[elem] & (np.cross(world[:, 1] - world[:, 0], world[:, 2] - world[:, 0]) @ normal > 0)
            self.colours[-1][inner] = self.earth
        self.is_cut.append((((low < 0) & (high > 0)) * kind[np.minimum(np.arange(n), len(stems))])[elem])

    def add_cut(self, segments: np.ndarray, point, normal, axis_x, axis_y, stem, mesh, polygons) -> None:
        """The cut lines (N,2,3) of one element: fill what they enclose. polygons: the faces of mesh they come from."""
        flat = (segments - point) @ np.column_stack((axis_x, axis_y))
        filled = enclosed(flat)
        if not len(filled):
            return
        world = point + normal * CUT_BEHIND + filled[:, :, :1] * axis_x + filled[:, :, 1:] * axis_y
        # turned from the viewer and marked as cut: the shader gives it the cut's colour
        turned = np.cross(world[:, 1] - world[:, 0], world[:, 2] - world[:, 0]) @ normal < 0
        world[turned] = world[turned][:, ::-1]
        self.triangles.append(world.astype(np.float32))
        colour = UNSTYLED
        if (kind := self.cut_kind(stem)) < 1 and len(mesh.materials):
            slots = [mesh.polygons[int(i)].material_index for i in polygons]
            material = mesh.materials[min(max(set(slots), key=slots.count), len(mesh.materials) - 1)]
            colour = (*material.diffuse_color[:3], 1.0) if material else UNSTYLED
            if self.presentation == WHITE_MODEL and stem.partition("~")[0] in FURNISHING:
                colour = CUT_PIECE
            if stem.partition("~")[0] == GROUND:
                colour = self.earth
        self.colours.append(np.tile(np.array(colour, np.float32), (len(world), 1)))
        self.is_cut.append(np.full(len(world), kind, np.float32))
        self.kinds.append(np.zeros(len(world), np.float32))

    def of_ghosts(self) -> np.ndarray:
        """Which triangles are trees and people: all of a piece that has any leaves or people's material."""
        return np.concatenate([np.full(len(k), bool(((k == 2.0) | (k == 6.0)).any())) for k in self.kinds])

    def add_whole(self, entity, matrix: np.ndarray, point, normal) -> bool:
        """A piece of furniture, a plant or a person as it is in the round, not as its silhouette."""
        found = _body(entity)
        if found is None:
            return False
        local, colours, kinds = found
        world = (local @ matrix[:3, :3].T + matrix[:3, 3]).astype(np.float32)
        d = (world - point) @ normal
        through = d.min() < 0 < d.max()
        if through:  # what the cut opens shows the inside in its own colour: grey, as the rest of the model is white
            colours = np.where((kinds == 7.0)[:, None], colours, np.array(CUT_PIECE, np.float32))
        self.triangles.append(world)
        self.colours.append(colours)
        self.is_cut.append(np.full(len(world), 0.75 if through else 0.0, np.float32))
        self.kinds.append(kinds)
        return True

    def add_plant(self, entity, matrix: np.ndarray) -> bool:
        """A plant with all its leaves instead of its silhouette. False when it is not one of the furniture tool's."""
        from bonsai.bim.module.furniture import symbols

        found = symbols.leaves_and_wood(ifcopenshell.util.element.get_type(entity) or entity)
        if found is None:
            return False
        colours = _style_colours(entity)
        of_its_own = _kind_of_piece(entity)
        green = max(colours, key=lambda c: c[1] - (c[0] + c[2]) / 2) if colours else UNSTYLED[:3]
        other = [c for c in colours if c != green]
        for is_leaves, local in found:
            world = local @ matrix[:3, :3].T + matrix[:3, 3]
            colour = green if is_leaves else (other[0] if other else (0.10, 0.07, 0.05))
            if (
                is_leaves and green[1] > green[0] and of_its_own == 2.0
            ):  # leaves let light through: not as dark as their surface
                colour = tuple(0.72 * c + 0.28 * t for c, t in zip(green, (0.42, 0.52, 0.22)))
            self.triangles.append(world.astype(np.float32))
            self.colours.append(np.tile(np.array((*colour, 1.0), np.float32), (len(world), 1)))
            self.is_cut.append(np.zeros(len(world), np.float32))
            kind = 2.0 if is_leaves or self.presentation == COMPETITION else 0.0
            kind = of_its_own if of_its_own in (1.0, 6.0) else kind
            self.kinds.append(np.full(len(world), kind, np.float32))
        return True

    def add_flat(self, entity, world: np.ndarray) -> None:
        """A piece drawn as its silhouette (furniture in plans, plants): one light tone of its own colour."""
        colour = _light_tone(entity)
        self.triangles.append(world.astype(np.float32))
        self.colours.append(np.tile(np.array(colour, np.float32), (len(world), 1)))
        self.is_cut.append(np.zeros(len(world), np.float32))
        kind = _kind_of_piece(entity) if self.presentation == COMPETITION else 0.0
        self.kinds.append(np.full(len(world), kind, np.float32))


def _body(entity):
    """(triangles, colours, kinds) of the element's shape in its own frame, metres. The same for all of a type."""
    import ifcopenshell.geom
    import ifcopenshell.util.representation
    import ifcopenshell.util.shape

    shape = None
    for source in (entity, ifcopenshell.util.element.get_type(entity)):  # its own shape goes before its type's
        if shape is None and source is not None:
            shape = ifcopenshell.util.representation.get_representation(source, "Model", "Body", "MODEL_VIEW")
    if shape is None:
        return None
    shape = ifcopenshell.util.representation.resolve_representation(shape)
    key = (id(tool.Ifc.get()), shape.id())
    if key not in _bodies:
        if len(_bodies) > 200:
            _bodies.clear()
        try:
            made = ifcopenshell.geom.create_shape(ifcopenshell.geom.settings(), shape)
        except RuntimeError:
            made = None
        _bodies[key] = None
        if made is not None:
            points = ifcopenshell.util.shape.get_vertices(made)
            faces = ifcopenshell.util.shape.get_faces(made)
            of = np.array(ifcopenshell.util.shape.get_faces_material_style_ids(made), np.int32)
            table, kinds = [UNSTYLED], [0.0]
            for m in made.materials:
                c, t = m.diffuse, m.transparency if m.has_transparency() else 0.0
                table.append((c.r(), c.g(), c.b(), 1.0 - t))
                kinds.append(presentation.kind_of(_style_name(m.instance_id())))
            of = np.where((of >= 0) & (of < len(table) - 1), of + 1, 0)
            _bodies[key] = points[faces], np.array(table, np.float32)[of], np.array(kinds, np.float32)[of]
    return _bodies[key]


_bodies: dict = {}


def _style_name(number: int) -> str:
    """Of the surface style that one of its parts, or the style itself, belongs to."""
    try:
        part = tool.Ifc.get().by_id(number)
    except RuntimeError:
        return ""
    if part.is_a("IfcSurfaceStyle"):
        return part.Name or ""
    return next((i.Name or "" for i in tool.Ifc.get().get_inverse(part) if i.is_a("IfcSurfaceStyle")), "")


def _kind_of_piece(entity) -> float:
    """presentation.kind_of for a piece of the furniture tool: 1 a rock, 2 a plant, 6 a person, 0 furniture."""
    from bonsai.bim.module.furniture import builder, foliage

    data = builder.data_of(ifcopenshell.util.element.get_type(entity) or entity) or {}
    if (kind := data.get("kind")) not in foliage.KINDS:
        return 0.0
    return {"PERSON": 6.0, "BOULDER": 1.0, "ROCK_LEDGE": 1.0}.get(kind, 2.0)


def enclosed(lines: np.ndarray) -> np.ndarray:
    """Triangles (T,3,2) covering the inside of loose, unordered lines (N,2,2), holes left open."""
    import shapely
    from mathutils.geometry import tessellate_polygon

    lines = np.round(lines, 4)
    lines = lines[np.abs(lines[:, 0] - lines[:, 1]).max(axis=1) > 0]
    if len(lines) < 3:
        return np.empty((0, 3, 2))
    faces = shapely.get_parts(shapely.polygonize([shapely.union_all(shapely.linestrings(lines))]))
    out = []
    a, b = lines[:, 0], lines[:, 1]
    for face in faces:
        if face.area < 1e-6:
            continue
        # Inside when a ray out of it crosses an odd number of lines; three rays, as one may graze a corner
        p = np.array(face.representative_point().coords[0])
        votes = 0
        for angle in (0.37, 2.41, 4.53):
            along = np.array((np.cos(angle), np.sin(angle)))
            across = np.array((-along[1], along[0]))
            side_a, side_b = (a - p) @ across, (b - p) @ across
            crosses = (side_a > 0) != (side_b > 0)
            t = side_a[crosses] / (side_a[crosses] - side_b[crosses])
            at = ((a[crosses] - p) @ along) * (1 - t) + ((b[crosses] - p) @ along) * t
            votes += int(np.count_nonzero(at > 0) % 2)
        if votes < 2:
            continue
        rings = [np.array(r.coords)[:-1] for r in (face.exterior, *face.interiors)]
        corners = np.concatenate(rings)
        found = tessellate_polygon([[(x, y, 0.0) for x, y in ring] for ring in rings])
        if len(found):
            out.append(corners[np.array(found)])
    return np.concatenate(out) if out else np.empty((0, 3, 2))


def _style_colours(entity) -> list[tuple]:
    return [
        tuple(part.SurfaceColour)[1:]
        for style in ifcopenshell.util.element.get_styles(ifcopenshell.util.element.get_type(entity) or entity)
        for part in (getattr(style, "Styles", None) or ())
        if part.is_a("IfcSurfaceStyleShading") and part.SurfaceColour
    ]


def _light_tone(entity) -> tuple[float, float, float, float]:
    """The greenest colour of a plant, the first one of anything else, halfway to white."""
    from bonsai.bim.module.furniture import symbols

    element = ifcopenshell.util.element.get_type(entity) or entity
    found = _style_colours(entity)
    if not found:
        return UNSTYLED
    colour = max(found, key=lambda c: c[1] - (c[0] + c[2]) / 2) if symbols.is_plant(element) else found[0]
    return (*(((c ** (1 / 2.2) + 1) / 2) ** 2.2 for c in colour), 1.0)


# --- the lines on top ----------------------------------------------------------------------------------------------


class Crowded:
    """Where the lines on paper lie so close that they would print as a black area: a grating, mesh, louvres. Its
    colours are in the picture already, so those lines are left out."""

    CELL = 2.0  # mm on paper
    MOST = 2.4  # mm of line per mm2; a 0.13 pen then covers a third of the paper

    def __init__(self, segments: list[np.ndarray], width: float, height: float):
        self.shape = (int(width / self.CELL) + 2, int(height / self.CELL) + 2)
        ink = np.zeros(self.shape[0] * self.shape[1])
        for seg in segments:
            cells, line, lengths = self._samples(seg)
            ink += np.bincount(cells, weights=lengths[line], minlength=len(ink))
        # Close together over a larger area too, or a joint that happens to fall in one cell would go
        around = np.pad(ink.reshape(self.shape), 1)
        around = sum(np.roll(around, (i, j), (0, 1)) for i in (-1, 0, 1) for j in (-1, 0, 1))[1:-1, 1:-1] / 9
        most = self.MOST * self.CELL**2
        self.is_crowded = (ink > most) & (around.ravel() > most)

    def _samples(self, seg: np.ndarray):
        """Cell and line of points at most half a millimetre apart, and how much line each point stands for."""
        vector = seg[:, 1] - seg[:, 0]
        length = np.hypot(vector[:, 0], vector[:, 1])
        n = np.maximum(np.ceil(length / 0.5).astype(np.int64), 1)
        line = np.repeat(np.arange(len(seg)), n)
        k = np.arange(len(line)) - np.repeat(np.cumsum(n) - n, n)
        at = seg[line, 0] + vector[line] * ((k + 0.5) / n[line])[:, None]
        x, y = (np.clip((at[:, i] / self.CELL).astype(np.int64), 0, self.shape[i] - 1) for i in (0, 1))
        return x * self.shape[1] + y, line, length / n

    def keep(self, seg: np.ndarray) -> np.ndarray:
        """The lines (N,2,2) that run mostly outside such places."""
        if not len(seg) or not self.is_crowded.any():
            return seg
        cells, line, _lengths = self._samples(seg)
        inside = np.bincount(line, weights=self.is_crowded[cells], minlength=len(seg))
        return seg[inside <= np.bincount(line, minlength=len(seg)) / 2]


# --- drawing ------------------------------------------------------------------------------------------------------


def _shader(name: str):
    if name in _shaders:
        return _shaders[name]
    info = gpu.types.GPUShaderCreateInfo()
    info.push_constant("MAT4", "worldToClip")
    info.vertex_in(0, "VEC3", "pos")
    iface = gpu.types.GPUStageInterfaceInfo(f"cad2_{name}_iface")
    if name == "depth":
        iface.smooth("FLOAT", "z")
        info.vertex_out(iface)
        info.vertex_source("void main() { gl_Position = worldToClip * vec4(pos, 1.0); z = gl_Position.z; }")
        info.fragment_source("void main() { fragColor = vec4(z, 0.0, 0.0, 1.0); }")
    else:
        info.push_constant("MAT4", "worldToSun")
        info.push_constant("VEC4", "sun")  # to the sun; w = 1 with shadows
        info.push_constant("VEC4", "view")  # into the drawing; w = 1: presentation, warm light and cool shadows
        info.push_constant("VEC4", "cutColour")
        info.push_constant("FLOAT", "bias")
        info.sampler(0, "FLOAT_2D", "shadowMap")
        info.vertex_in(1, "VEC4", "colour")
        info.vertex_in(2, "VEC4", "facing")  # the face's normal; w: cut_kind where the element crosses the cut
        iface.smooth("VEC3", "inSun")
        iface.smooth("VEC3", "at")
        iface.smooth("VEC4", "faceColour")
        iface.smooth("VEC4", "faceNormal")
        info.vertex_out(iface)
        info.vertex_source(
            "void main() {"
            "  gl_Position = worldToClip * vec4(pos, 1.0);"
            "  inSun = (worldToSun * vec4(pos, 1.0)).xyz;"
            "  faceColour = colour; faceNormal = facing; at = pos;"
            "}"
        )
        info.fragment_source(
            presentation.MATERIALS + "void main() {"
            "  vec3 n = normalize(faceNormal.xyz);"
            "  float kind = floor(faceNormal.w * 0.5 + 0.05); float isCut = faceNormal.w - 2.0 * kind;"
            "  bool inside = dot(n, view.xyz) > 1e-4;"
            "  if (inside && isCut > 0.5) {"
            "    vec3 own = pow(max(faceColour.rgb, 0.0), vec3(1.0 / 2.2));"
            "    fragColor = vec4(isCut > 0.9 ? cutColour.rgb : own, 1.0); return;"
            "  }"
            "  if (inside) n = -n;"
            "  float toSun = dot(n, sun.xyz);"
            "  float lit = 1.0;"
            "  if (sun.w > 0.5) {"
            "    lit = 0.0;"
            "    if (toSun > 0.02) {"
            "      vec2 uv = inSun.xy * 0.5 + 0.5; vec2 px = 1.0 / vec2(textureSize(shadowMap, 0));"
            "      float slack = bias * (1.0 + 2.0 * sqrt(1.0 - toSun * toSun) / toSun);"
            "      for (int i = -1; i <= 1; i++) for (int j = -1; j <= 1; j++)"
            "        lit += inSun.z <= texture(shadowMap, uv + vec2(float(i), float(j)) * px).r + slack ? 1.0 / 9.0 : 0.0;"
            "    }"
            "  }"
            "  float shade = 0.70 + 0.06 * max(n.z, 0.0) + 0.46 * max(toSun, 0.0) * lit;"
            "  vec3 c = pow(max(faceColour.rgb, 0.0), vec3(1.0 / 2.2)) * min(shade, 1.05);"
            "  if (view.w > 0.5) {"
            "    float sunny = lit * clamp(toSun * 1.6, 0.0, 1.0);"
            "    if (kind == 2.0) sunny = lit * (0.45 + 0.55 * clamp(toSun * 1.4, 0.0, 1.0));"
            "    c = material(pow(max(faceColour.rgb, 0.0), vec3(1.0 / 2.4)), kind, at, n);"
            "    c *= mix(vec3(0.66, 0.70, 0.78) * (0.94 + 0.12 * max(n.z, 0.0)), vec3(1.07, 1.03, 0.96), sunny);"
            "    if (kind == 4.0 || (kind == 3.0 && abs(n.z) < 0.8)) c = falling(at, n, sunny);"
            "    if (view.w > 1.5) c = board(pow(max(faceColour.rgb, 0.0), vec3(1.0 / 2.4)), kind, at, n, sunny);"
            "  }"
            "  fragColor = vec4(min(c, 1.0), faceColour.a);"
            "}"
        )
    info.fragment_out(0, "VEC4", "fragColor")
    _shaders[name] = gpu.shader.create_from_info(info)
    return _shaders[name]


def _frame(ax, ay, az, centre, half) -> np.ndarray:
    """World to clip space of a box: axes, centre and half sizes."""
    m = np.eye(4)
    for row, (axis, h) in enumerate(zip((ax, ay, az), half)):
        m[row, :3], m[row, 3] = axis / h, -(axis @ centre) / h
    return m


def _state(on: bool, blend: str = "NONE") -> None:
    gpu.state.depth_test_set("LESS_EQUAL" if on else "NONE")
    gpu.state.depth_mask_set(on)
    gpu.state.face_culling_set("NONE")
    gpu.state.blend_set(blend)


def sun_direction(axis_x: np.ndarray, normal: np.ndarray) -> np.ndarray:
    """To the sun: over the viewer's left shoulder, as shadows are drawn on elevations. Seen from above, the same."""
    if abs(normal[2]) > 0.99:
        v = np.array([-1.0, 1.0, 1.6])
    else:
        v = -axis_x * 0.8 - normal + np.array([0.0, 0.0, 1.0])
    return v / np.linalg.norm(v)


def render(camera, surfaces: Surfaces, depth: float, svg_scale: float, shadows: bool):
    """The drawing's whole frame as a PIL image, None without surfaces."""
    from PIL import Image

    if surfaces.presentation != COMPETITION or not surfaces.triangles:
        return _render(camera, surfaces, depth, svg_scale, shadows)
    ghosts = surfaces.of_ghosts()
    if not ghosts.any() or ghosts.all():
        return _render(camera, surfaces, depth, svg_scale, shadows)
    raw: list = []
    finished = _render(camera, surfaces, depth, svg_scale, shadows, ~ghosts, raw)
    if finished is None:
        return _render(camera, surfaces, depth, svg_scale, shadows)
    _render(camera, surfaces, depth, svg_scale, shadows, None, raw)
    out = presentation.ghosts(np.asarray(finished, np.float32) / 255, *raw, True)
    return Image.fromarray((out * 255 + 0.5).astype(np.uint8))


def _render(camera, surfaces: Surfaces, depth: float, svg_scale: float, shadows: bool, only=None, raw=None):
    """only: which triangles. raw: the picture as the card drew it is added to it."""
    from PIL import Image

    from bonsai.bim.module.cad2 import drawing_view

    if not surfaces.triangles:
        return None
    tris = np.concatenate(surfaces.triangles)
    colours = np.concatenate(surfaces.colours)
    is_cut = np.concatenate(surfaces.is_cut)
    if surfaces.presentation:  # what it is made of travels with it, in twos
        is_cut = is_cut + 2 * np.concatenate(surfaces.kinds)
    if only is not None:
        tris, colours, is_cut = tris[only], colours[only], is_cut[only]
    point, normal = drawing_view.cut_plane(camera)
    m = camera.matrix_world
    ax, ay = (np.array(m.col[i][:3]) / np.linalg.norm(m.col[i][:3]) for i in (0, 1))
    origin = np.array(m.translation[:])
    frame = camera.data.view_frame(scene=bpy.context.scene)
    half_x, half_y = max(abs(v.x) for v in frame), max(abs(v.y) for v in frame)
    # What cannot be seen or throw a shadow into the frame is left out
    d = (tris - point) @ normal
    keep = (d.max(axis=1) > 0) & (d.min(axis=1) < depth)
    tris, colours, is_cut = tris[keep], colours[keep], is_cut[keep]
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]).astype(np.float64)
    size = np.linalg.norm(n, axis=1)
    keep = size > 1e-12
    tris, colours, is_cut, n = tris[keep], colours[keep], is_cut[keep], n[keep] / size[keep, None]
    if not len(tris):
        return None
    out_w = max(1, round(2 * half_x * svg_scale * PIXELS_PER_MM))
    out_h = max(1, round(2 * half_y * svg_scale * PIXELS_PER_MM))
    shrink = min(1.0, MAX_PIXELS / max(out_w, out_h))
    out_w, out_h = max(1, round(out_w * shrink)), max(1, round(out_h * shrink))
    if surfaces.presentation == WHITE_MODEL:
        return _white(tris, colours, is_cut, n, (ax, ay, normal), point, origin, (half_x, half_y), depth,
                      _white_size(half_x, half_y, svg_scale), shadows)  # fmt: skip
    # drawn larger and averaged down: smooth edges
    larger = 2
    w, h = out_w * larger, out_h * larger

    to_clip = _frame(ax, ay, normal, origin, (half_x, half_y, 1.0))
    to_clip[2, :3], to_clip[2, 3] = 2 * normal / depth, -2 * (normal @ point) / depth - 1
    sun = sun_direction(ax, normal)
    side = np.cross((0.0, 0.0, 1.0), sun)
    side /= np.linalg.norm(side)
    up = np.cross(sun, side)
    corners = tris.reshape(-1, 3)
    box = np.column_stack((corners @ side, corners @ up, corners @ -sun))
    lo, hi = box.min(axis=0), box.max(axis=0)
    half = np.maximum((hi - lo) / 2 * 1.01, 0.01)
    mid = (hi + lo) / 2
    to_sun = _frame(side, up, -sun, side * mid[0] + up * mid[1] - sun * mid[2], half)

    solid = colours[:, 3] > 0.99
    facing = np.column_stack((n, is_cut)).astype(np.float32)
    far_first = np.nonzero(~solid)[0]
    far_first = far_first[np.argsort(-(tris[far_first].mean(axis=1) @ normal))]
    batches = []
    for which, blend in ((np.nonzero(solid)[0], "NONE"), (far_first, "ALPHA")):
        if len(which):
            c = colours[which].copy()
            c[:, 3] = 1.0 if blend == "NONE" else np.maximum(c[:, 3], MIN_ALPHA)
            data = {
                "pos": tris[which].reshape(-1, 3),
                "colour": np.repeat(c, 3, axis=0),
                "facing": np.repeat(facing[which], 3, axis=0),
            }
            batches.append((batch_for_shader(_shader("surface"), "TRIS", data), blend))

    result = Image.new("RGB", (w // larger, h // larger), "white")
    behind = np.full((h // larger, w // larger), np.inf, np.float32) if surfaces.presentation else None
    shadow_map = _offscreen([SHADOW_MAP, SHADOW_MAP // 2, SHADOW_MAP // 4] if shadows else [1], "RGBA32F")
    picture = None
    try:
        with shadow_map.bind():
            gpu.state.active_framebuffer_get().clear(color=(1e6, 0.0, 0.0, 1.0), depth=1.0)
            if shadows and solid.any():
                shader = _shader("depth")
                batch = batch_for_shader(shader, "TRIS", {"pos": tris[solid].reshape(-1, 3)})
                _state(True)
                shader.bind()
                shader.uniform_float("worldToClip", Matrix(to_sun.tolist()))
                batch.draw(shader)
        # In tiles: a whole sheet at once is more than a small graphics card has room for.
        picture = _offscreen([TILE, TILE // 2, TILE // 4], "RGBA8")
        tile = picture.width
        shader = _shader("surface")
        for x0 in range(0, w, tile):
            for y0 in range(0, h, tile):  # from the top
                part = np.eye(4)
                part[0, 0], part[0, 3] = w / tile, (w - 2 * x0) / tile - 1
                part[1, 1], part[1, 3] = h / tile, 1 - (h - 2 * y0) / tile
                with picture.bind():
                    gpu.state.active_framebuffer_get().clear(color=(1.0, 1.0, 1.0, 1.0), depth=1.0)
                    shader.bind()
                    shader.uniform_float("worldToClip", Matrix((part @ to_clip).tolist()))
                    shader.uniform_float("worldToSun", Matrix(to_sun.tolist()))
                    shader.uniform_float("sun", (*sun, float(shadows)))
                    shader.uniform_float("view", (*normal, float(surfaces.presentation % ENGRAVED)))
                    shader.uniform_float(
                        "cutColour",
                        (
                            *(CUT, presentation.CUT, presentation.BOARD_CUT, presentation.CUT)[surfaces.presentation],
                            1.0,
                        ),
                    )
                    shader.uniform_float("bias", float(max(0.01, 2 * max(half[:2]) / shadow_map.width) / half[2]))
                    shader.uniform_sampler("shadowMap", shadow_map.texture_color)
                    for batch, blend in batches:
                        _state(True, blend)
                        batch.draw(shader)
                    _state(False)
                    buffer = picture.texture_color.read()
                buffer.dimensions = tile * tile * 4
                pixels = np.array(buffer, dtype=np.uint8)
                image = Image.frombuffer("RGBX", (tile, tile), pixels, "raw", "RGBX", 0, -1)
                image = image.reduce(larger) if larger > 1 else image
                result.paste(image.convert("RGB"), (x0 // larger, y0 // larger))
                if behind is not None:
                    _depth_tile(behind, tris[solid], part @ to_clip, tile, larger, x0, y0, depth)
    finally:
        _state(False)
        shadow_map.free()
        if picture is not None:
            picture.free()
    if behind is not None:
        painted = np.asarray(result, np.float32) / 255
        if raw is not None:
            raw.append(painted)
        above = abs(normal[2]) > 0.99
        painted = presentation.finish(painted, behind, 2 * half_x / result.width, above, look=surfaces.presentation)
        result = Image.fromarray((painted * 255 + 0.5).astype(np.uint8))
    return result


def _white_size(half_x: float, half_y: float, svg_scale: float) -> tuple[int, int]:
    w, h = 2 * half_x * svg_scale * PIXELS_PER_MM, 2 * half_y * svg_scale * PIXELS_PER_MM
    shrink = min(1.0, WHITE_PIXELS / max(w, h))
    return max(1, round(w * shrink)), max(1, round(h * shrink))


def _soft(t):
    t = np.clip(t, 0, 1)
    return t * t * (3 - 2 * t)


def _white(tris, colours, is_cut, n, axes, point, origin, half, depth: float, size, shadows: bool):
    from PIL import Image

    ax, ay, normal = axes
    above = abs(normal[2]) > 0.99
    to_clip = _frame(ax, ay, normal, origin, (*half, 1.0))
    to_clip[2, :3], to_clip[2, 3] = 2 * normal / depth, -2 * (normal @ point) / depth - 1
    colours = colours.copy()
    picture, there, away = white_model.paint(
        tris, colours, is_cut, n, to_clip, *size, (normal, False), sun_direction(ax, normal) if shadows else None,
        (point, normal), warmth=0.55,
    )  # fmt: skip
    fade = None if above else (30.0, 110.0)
    wide, high = size  # the town does not stop at the frame: it melts into the paper there
    x, y = (np.arange(wide) + 0.5) / wide, (np.arange(high) + 0.5) / high
    sides, top, foot = np.minimum(x, 1 - x) / 0.07, y / (0.07 if above else 0.4), (1 - y) / 0.07
    down = np.minimum(top, foot) if above else top
    edges = _soft(down)[:, None] * _soft(sides)[None, :]
    if not above:  # only what stands behind: what is cut and what belongs to the building stays
        behind = np.clip((np.where(np.isfinite(away), away, 1e6) - point @ normal - 8.0) / 10.0, 0, 1)
        edges = _soft(sides)[None, :] * (1 - behind * (1 - _soft(down)[:, None]))
    picture = white_model.on_paper(picture, there, away - point @ normal, fade, edges[:, :, None])
    return Image.fromarray((picture * 255 + 0.5).astype(np.uint8))


def _depth_tile(behind, triangles, to_clip, tile: int, larger: int, x0: int, y0: int, depth: float) -> None:
    """Metres behind the cut for one tile of the picture, into its place in `behind`."""
    if not len(triangles):
        return
    size = tile // larger
    shader = _shader("depth")
    batch = batch_for_shader(shader, "TRIS", {"pos": triangles.reshape(-1, 3)})
    picture = gpu.types.GPUOffScreen(size, size, format="RGBA32F")
    try:
        with picture.bind():
            gpu.state.active_framebuffer_get().clear(color=(1e6, 0.0, 0.0, 1.0), depth=1.0)
            _state(True)
            shader.bind()
            shader.uniform_float("worldToClip", Matrix(to_clip.tolist()))
            batch.draw(shader)
            _state(False)
            buffer = picture.texture_color.read()
    finally:
        picture.free()
    buffer.dimensions = size * size * 4
    z = np.array(buffer, dtype=np.float32).reshape(size, size, 4)[::-1, :, 0]
    x, y = x0 // larger, y0 // larger
    place = behind[y : y + size, x : x + size]
    z = z[: place.shape[0], : place.shape[1]]
    place[...] = np.where(z < 1e5, (z + 1) / 2 * depth, np.inf)


def _offscreen(sizes: list[int], pixel_format: str):
    """The largest square the graphics card has room for just now."""
    for size in sizes:
        try:
            return gpu.types.GPUOffScreen(size, size, format=pixel_format)
        except RuntimeError as e:
            error = e
    raise error


def write(operator, root, surfaces: Surfaces, depth: float, svg_scale: float, width_mm: float, height_mm: float):
    """The picture beside the drawing's file, and in the linework under everything. Returns its size in pixels."""
    from lxml import etree

    guid = operator.drawing.GlobalId
    failed[:] = [*(g for g in failed if g != guid), guid]  # until it is written
    path = os.path.splitext(operator.get_svg_path())[0] + SUFFIX
    picture = render(operator.camera, surfaces, depth, svg_scale, has_shadows(operator.drawing))
    if picture is None:
        failed.remove(guid)
        return None
    picture.save(path, dpi=(25.4 * picture.width / width_mm,) * 2, compress_level=4)
    failed.remove(guid)
    image = etree.Element("{http://www.w3.org/2000/svg}image")
    image.set("{http://www.w3.org/1999/xlink}href", os.path.basename(path))
    for key, value in (("x", 0), ("y", 0), ("width", width_mm), ("height", height_mm)):
        image.set(key, str(value))
    image.set("preserveAspectRatio", "none")
    root.insert(0, image)
    if surfaces.presentation:
        presentation.lighten_lines(root, surfaces.presentation)
    return picture.size
