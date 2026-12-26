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
"""Painted perspective views (fork, 2026-12-24): the model as in the presentation drawings (cad2/presentation.py), but
from any camera. Sun and shadows, layered stone, leaves in different greens, air between near and far.

Blender's own viewport shadows draw a volume for every leaf: a wood of 1.5 million leaves hung the graphics card of an
old laptop. A shadow map draws each leaf once, and the triangles go to the card in portions."""

from __future__ import annotations

import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector

import bonsai.tool as tool
from bonsai.bim.module.cad2 import engraving, presentation, white_model

NEVER = ("IfcSpace", "IfcOpeningElement", "IfcVirtual", "IfcAnnotation", "IfcGrid", "IfcZone")
PORTION = 150_000  # triangles at a time
SHADOW_MAP = 4096
PART = 2048  # pixels, drawn twice as large
UNSTYLED = (0.8, 0.8, 0.8, 1.0)
SHELL = ("IfcRoof", "IfcSlab", "IfcWall", "IfcCovering", "IfcSite", "IfcGeographicElement", "IfcCurtainWall")
_shaders: dict = {}


def _shader(name: str):
    if name in _shaders:
        return _shaders[name]
    info = gpu.types.GPUShaderCreateInfo()
    info.push_constant("MAT4", "worldToClip")
    info.vertex_in(0, "VEC3", "pos")
    iface = gpu.types.GPUStageInterfaceInfo(f"painted_{name}_iface")
    if name == "far":
        info.push_constant("VEC4", "plane")  # how far a point is: dot(plane.xyz, p) + plane.w
        iface.smooth("FLOAT", "away")
        info.vertex_out(iface)
        info.vertex_source(
            "void main() { gl_Position = worldToClip * vec4(pos, 1.0); away = dot(plane.xyz, pos) + plane.w; }"
        )
        info.fragment_source("void main() { fragColor = vec4(away, 0.0, 0.0, 1.0); }")
    else:
        info.typedef_source("struct Light { mat4 worldToSun; vec4 sun; vec4 eye; vec4 shade; vec4 sky; };")
        info.uniform_buf(0, "Light", "light")
        info.sampler(0, "FLOAT_2D", "shadowMap")
        info.vertex_in(1, "VEC4", "colour")
        info.vertex_in(2, "VEC4", "facing")  # w: presentation.kind_of
        iface.smooth("VEC3", "at")
        iface.smooth("VEC4", "faceColour")
        iface.smooth("VEC4", "faceNormal")
        info.vertex_out(iface)
        info.vertex_source(
            "void main() { gl_Position = worldToClip * vec4(pos, 1.0); at = pos; faceColour = colour; faceNormal = facing; }"
        )
        info.fragment_source(
            presentation.MATERIALS + "void main() {"
            "  vec3 n = normalize(faceNormal.xyz); vec3 look = normalize(at - light.eye.xyz);"
            "  if (dot(n, look) > 0.0) n = -n;"
            "  float kind = floor(faceNormal.w + 0.5);"
            "  float toSun = dot(n, light.sun.xyz); float lit = 0.0;"
            "  if (toSun > 0.02 || kind == 2.0) {"
            "    vec4 s = light.worldToSun * vec4(at, 1.0); vec2 uv = s.xy * 0.5 + 0.5;"
            "    vec2 px = 1.0 / vec2(textureSize(shadowMap, 0));"
            "    float slant = max(abs(toSun), 0.1);"
            "    float slack = light.eye.w * (1.0 + 2.0 * sqrt(1.0 - slant * slant) / slant);"
            "    for (int i = -2; i <= 2; i++) for (int j = -2; j <= 2; j++)"
            "      lit += s.z <= texture(shadowMap, uv + vec2(float(i), float(j)) * px).r + slack ? 0.04 : 0.0;"
            "  }"
            "  vec3 base = pow(max(faceColour.rgb, 0.0), vec3(1.0 / 2.4));"
            "  base = material(base, kind, at, n);"
            "  float sunny = lit * clamp(toSun * 1.6, 0.0, 1.0);"
            "  if (kind == 2.0) sunny = lit * (toSun > 0.0 ? 0.45 + 0.55 * min(toSun * 1.4, 1.0) : 0.35);"  # light through a leaf
            "  vec3 inShade = light.shade.rgb * (0.92 + 0.12 * n.z);"
            "  if (light.shade.w > 0.5) inShade = light.shade.rgb * (0.97 + 0.07 * n.z + 0.06 * dot(n.xy, light.sun.xy));"
            "  vec3 c = base * mix(inShade, vec3(1.10, 1.05, 0.96), sunny);"
            "  float alpha = faceColour.a;"
            "  if (light.sun.w > 1.5) {"  # competition
            "    c = board(pow(max(faceColour.rgb, 0.0), vec3(1.0 / 2.4)), kind, at, n, sunny);"
            "    if (light.shade.w > 0.5) c = mix(c, vec3(1.0), 0.45);"
            "  }"
            "  if (light.sun.w < 1.5 && (kind == 4.0 || (kind == 3.0 && abs(n.z) < 0.8))) {"  # falling water: strands that wander a little
            "    c = falling(at, n, sunny);"
            "    fragColor = vec4(min(c, 1.0), 1.0); return;"
            "  }"
            "  if (kind == 3.0 || alpha < 0.99) {"  # water and glass give back the sky
            "    vec3 wave = kind == 3.0 ? normalize(n + 0.10 * vec3(grain(at * vec3(1.5, 5.0, 1.0)) - 0.5, grain(at * vec3(5.0, 1.5, 1.0) + 9.0) - 0.5, 0.0)) : n;"
            "    float give = 0.10 + 0.75 * pow(1.0 - abs(dot(wave, look)), 3.0);"
            "    c = mix(c, light.sky.rgb, give); alpha = max(alpha, give);"
            "  }"
            "  fragColor = vec4(min(c, 1.0), alpha);"
            "}"
        )
    info.fragment_out(0, "VEC4", "fragColor")
    _shaders[name] = gpu.shader.create_from_info(info)
    return _shaders[name]


# ---------------------------------------------------------------- what is seen


def _in_the_round(obj):
    """(triangles, colours, kinds) of something that is shown as a flat symbol now, as furniture is after a plan was
    open. None when it is shown as it is."""
    entity = tool.Ifc.get_entity(obj)
    if entity is None or not entity.is_a("IfcElement"):
        return None
    now = tool.Geometry.get_active_representation(obj)
    if now is None or not now.is_a("IfcShapeRepresentation"):
        return None
    kind, name, view = tool.Geometry.get_subcontext_parameters(now.ContextOfItems)
    if view in (None, "MODEL_VIEW", "NOTDEFINED") and kind != "Plan" and name in (None, "Body", "Facetation"):
        return None  # a plan's symbols can be called Body too, but for the plan
    from bonsai.bim.module.cad2 import surface_colours

    return surface_colours._body(entity)


def gather(context, lifted=None, shell: list | None = None, objects=None):
    """(triangles, colours, kinds, whether it is a tree or a person) of every visible object with faces.
    lifted: object -> metres to raise it, None to leave it out.
    shell: gets which triangles belong to roofs, floors, walls and the ground.
    objects: instead of the visible ones. What is shown as a flat symbol now is taken in the round."""
    graph = context.evaluated_depsgraph_get()
    triangles, colours, kinds, ghosts = [], [], [], []
    shapes: dict = {}
    for obj in context.visible_objects if objects is None else objects:
        if obj.type != "MESH" or obj.name.startswith(NEVER):
            continue
        whole = _in_the_round(obj)
        if whole is None and (not len(obj.data.polygons) or obj.display_type in {"WIRE", "BOUNDS"}):
            continue
        lift = lifted(obj) if lifted else 0.0
        if lift is None:
            continue
        key = obj.data.name_full if not obj.modifiers else obj.name_full
        if whole is not None:
            key = f"whole {obj.data.name_full}"
            shapes[key] = whole
        elif key not in shapes:
            mesh = obj.evaluated_get(graph).data
            mesh.calc_loop_triangles()
            n = len(mesh.loop_triangles)
            corners = np.empty(n * 3, np.int32)
            mesh.loop_triangles.foreach_get("vertices", corners)
            poly = np.empty(n, np.int32)
            mesh.loop_triangles.foreach_get("polygon_index", poly)
            co = np.empty(len(mesh.vertices) * 3, np.float32)
            mesh.vertices.foreach_get("co", co)
            slot = np.zeros(len(mesh.polygons), np.int32)
            mesh.polygons.foreach_get("material_index", slot)
            materials = [s.material for s in obj.material_slots]
            table = np.array([tuple(m.diffuse_color) if m else UNSTYLED for m in materials] or [UNSTYLED], np.float32)
            words = np.array([presentation.kind_of(m.name) if m else 0.0 for m in materials] or [0.0], np.float32)
            slot = np.minimum(slot[poly], len(table) - 1)
            shapes[key] = co.reshape(-1, 3)[corners].reshape(-1, 3, 3), table[slot], words[slot]
        local, colour, kind = shapes[key]
        if not len(local):
            continue
        m = np.array(obj.matrix_world, np.float32)
        m[2, 3] += lift
        triangles.append(local @ m[:3, :3].T + m[:3, 3])
        if (kind == 2.0).any():  # no tree and no leaf quite like the next
            dice = np.random.default_rng(len(triangles))
            leaf = np.repeat(dice.uniform(0.72, 1.3, len(kind) // 2 + 1), 2)[: len(kind), None]
            tree = dice.uniform(0.85, 1.18, 3)
            tint = np.where((kind == 2.0)[:, None], leaf * tree, 1.0).astype(np.float32)
            brighter = np.where((kind == 2.0) & (colour[:, 1] > colour[:, 0]), 0.2, 0.0)[:, None].astype(np.float32)
            rgb = colour[:, :3] * (1 - brighter) + np.array((0.42, 0.52, 0.22), np.float32) * brighter
            colour = np.column_stack((rgb * tint, colour[:, 3]))
        colours.append(colour)
        kinds.append(kind)
        if shell is not None:
            shell.append(np.full(len(kind), obj.name.startswith(SHELL)))
        ghosts.append(np.full(len(kind), bool(((kind == 2.0) | (kind == 6.0)).any())))
    if not triangles:
        return None
    # A single piece in 64 bits makes all of it so, and the graphics card then reads rubbish until it hangs
    numbers = (np.concatenate(part).astype(np.float32, copy=False) for part in (triangles, colours, kinds))
    return *numbers, np.concatenate(ghosts)


# ---------------------------------------------------------------- painting


def paint(context, to_eye: np.ndarray, projection: np.ndarray, width: int, height: int, indoors: bool, faded: bool,
          sun_from: str = "LEFT", look: int = presentation.PAINTED, seen=None, objects=None):  # fmt: skip
    """The view as a PIL image. to_eye: world to camera. projection: camera to clip. seen: from gather.
    objects: instead of the visible ones."""
    from PIL import Image

    shell: list = []
    seen = seen or gather(context, None, shell, objects)
    if seen is None:
        return None
    if look == presentation.WHITE_MODEL:
        envelope = np.concatenate(shell) if shell and indoors else None
        ground = _ground(context, objects) if shell and not indoors else (0.0, 0.0, 0.0, 0.0)
        return _white(seen, to_eye, projection, width, height, envelope, faded, sun_from, ground)
    options = (to_eye, projection, width, height, indoors, sun_from, look)
    ghosts = seen[3]
    if look == presentation.COMPETITION and ghosts.any() and not ghosts.all():
        without, depth, per_pixel = _paint([s[~ghosts] for s in seen], *options)
        everything = _paint(seen, *options)[0]
    else:
        without, depth, per_pixel = _paint(seen, *options)
        everything = None
    corners = None
    if look == presentation.PAINTED and ghosts.any() and not ghosts.all():
        corners = _paint([s[~ghosts] for s in seen], *options)[1]
    kinds = None
    if look == presentation.ENGRAVED:
        # The light changes the colours, so water and plants are told apart in a picture of their own
        wet, green = engraving.is_water(seen[1][:, :3]), engraving.is_green(seen[1][:, :3])
        plain = np.ones_like(seen[1])
        plain[:, :3] = np.where(wet[:, None], (0.02, 0.02, 0.9), np.where(green[:, None], (0.02, 0.9, 0.02), (0.9, 0.02, 0.02)))  # fmt: skip
        flat = _paint((seen[0], plain, np.zeros_like(seen[2]), seen[3]), *options)[0].argmax(axis=2)
        kinds = flat == 2, flat == 1
    air = projection[3, 3] == 0
    near, far = (22.0, 110.0) if air else (1e5, 2e5)
    if air and (seen_at := depth[np.isfinite(depth)]).size:  # from high above everything is far: what matters is clear
        middle = float(np.median(seen_at))
        near, far = max(near, middle), max(far, 4 * middle)
    air_between = {"near": near, "far": far, "open_air": air}
    image = presentation.finish(
        without, depth, per_pixel, False, None, **air_between, faded=faded, look=look, kinds=kinds, corners=corners
    )
    if everything is not None:
        image = presentation.ghosts(image, without, everything, faded)
    return Image.fromarray((image * 255 + 0.5).astype(np.uint8))


def _white(seen, to_eye, projection, width: int, height: int, envelope, faded: bool, sun_from: str, ground):
    from PIL import Image

    tris, colours, kinds = seen[:3]
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]).astype(np.float64)
    size = np.linalg.norm(n, axis=1)
    keep = size > 1e-10
    tris, colours, kinds, n = tris[keep], colours[keep], kinds[keep], n[keep] / size[keep, None]
    from_eye = np.linalg.inv(to_eye)
    eye, ahead = from_eye[:3, 3], -from_eye[:3, 2]
    seen_from = (eye, True) if projection[3, 3] == 0 else (ahead, False)
    near = None
    if envelope is not None:  # in a room only what is near is worth the shadow map's pixels
        envelope = envelope[keep]
        near = eye - 60, eye + 60
    picture, there, away = white_model.paint(
        tris, colours, 2 * kinds, n, projection @ to_eye, width, height, seen_from, sun_way(from_eye, sun_from), None,
        near, envelope, warmth=0.9 if envelope is not None else 0.45,
        sun_strength=1.9 if envelope is not None else 1.25, fade=ground,
    )  # fmt: skip
    fade = None
    if seen_from[1] and envelope is None and ground[3] == 0 and there.any():  # the town goes over into the paper
        middle = float(np.median(away[np.isfinite(away)]))
        fade = 1.35 * middle, max(3.2 * middle, 1.35 * middle + 40)
    edges = presentation._edges(height, width)[:, :, 0:1] if faded else None
    return Image.fromarray((white_model.on_paper(picture, there, away, fade, edges) * 255 + 0.5).astype(np.uint8))


def _ground(context, objects=None) -> tuple[float, float, float, float]:
    """Where the ground is to melt into the paper before its edge shows: middle in plan, from where, all gone."""
    found = [
        np.array([o.matrix_world @ Vector(c) for c in o.bound_box])[:, :2]
        for o in (context.visible_objects if objects is None else objects)
        if o.type == "MESH" and o.name.startswith(("IfcGeographicElement", "IfcSite")) and max(o.dimensions[:2]) > 30
    ]
    if not found:
        return 0.0, 0.0, 0.0, 0.0
    low, high = np.min([f.min(axis=0) for f in found], axis=0), np.max([f.max(axis=0) for f in found], axis=0)
    reach = float((high - low).min()) / 2
    return (*((low + high) / 2), 0.55 * reach, 0.98 * reach)


def sun_way(from_eye: np.ndarray, sun_from: str) -> np.ndarray:
    """Towards the sun, over the viewer's shoulder."""
    right, ahead = from_eye[:3, 0], -from_eye[:3, 2]
    level = np.array((ahead[0], ahead[1], 0.0))
    level = level / (np.linalg.norm(level) or 1.0)
    aside, back = {"LEFT": (-0.85, 0.55), "RIGHT": (0.85, 0.55), "BEHIND": (-0.25, 1.0), "AHEAD": (-0.6, -0.7)}[
        sun_from
    ]
    sun = right * aside - level * back + np.array((0.0, 0.0, 1.05))
    return sun / np.linalg.norm(sun)


def _paint(seen, to_eye, projection, width: int, height: int, indoors: bool, sun_from: str, look: int):
    """What the card draws (H,W,3), the distances (H,W) and the size of a pixel in metres. In parts: a large picture
    at once is more than a small graphics card has room for."""
    picture, depth = np.empty((height, width, 3), np.float32), np.empty((height, width), np.float32)
    for x0 in range(0, width, PART):
        for y0 in range(0, height, PART):  # from the top
            w, h = min(PART, width - x0), min(PART, height - y0)
            part = np.eye(4)
            part[0, 0], part[0, 3] = width / w, (width - 2 * x0) / w - 1
            part[1, 1], part[1, 3] = height / h, 1 - (height - 2 * y0) / h
            place = slice(y0, y0 + h), slice(x0, x0 + w)
            picture[place], depth[place] = _paint_part(seen, to_eye, part @ projection, w, h, indoors, sun_from, look)
    seen_at = float(np.median(depth[np.isfinite(depth)])) if np.isfinite(depth).any() else 10.0
    per_pixel = 2 / projection[1, 1] / height * (seen_at if projection[3, 3] == 0 else 1.0)
    return picture, depth, per_pixel


def _paint_part(seen, to_eye, projection, width: int, height: int, indoors: bool, sun_from: str, look: int):
    from PIL import Image

    tris, colours, kinds = seen[:3]
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]).astype(np.float64)
    size = np.linalg.norm(n, axis=1)
    keep = size > 1e-10
    tris, colours, kinds, n = tris[keep], colours[keep], kinds[keep], n[keep] / size[keep, None]
    from_eye = np.linalg.inv(to_eye)
    eye, ahead = from_eye[:3, 3], -from_eye[:3, 2]
    sun = sun_way(from_eye, sun_from)

    # The sun's picture holds the closest 90 m, or the shadows of near things would be coarse
    corners = tris.reshape(-1, 3)
    near = np.linalg.norm(corners - eye, axis=1) < 90
    cast = corners[near] if near.any() else corners
    side = np.cross((0.0, 0.0, 1.0), sun)
    side /= np.linalg.norm(side)
    up = np.cross(sun, side)
    low = np.array([(cast @ a).min() for a in (side, up)] + [(corners @ -sun).min()])
    high = np.array([(cast @ a).max() for a in (side, up)] + [(corners @ -sun).max()])
    half, mid = np.maximum((high - low) / 2 * 1.01, 0.01), (high + low) / 2
    to_sun = np.eye(4)
    for row, axis in enumerate((side, up, -sun)):
        to_sun[row, :3], to_sun[row, 3] = axis / half[row], -mid[row] / half[row]

    solid = colours[:, 3] > 0.99
    facing = np.column_stack((n, kinds)).astype(np.float32)
    clear = np.nonzero(~solid)[0]
    clear = clear[np.argsort(-((tris[clear].mean(axis=1) - eye) @ ahead))]
    larger = 2
    # The offscreen is square: the picture lies in its middle
    square = max(width, height) * larger
    fit = np.diag((width * larger / square, height * larger / square, 1.0, 1.0))
    clip = Matrix((fit @ projection @ to_eye).tolist())

    def portions(which):
        for i in range(0, len(which), PORTION):
            yield which[i : i + PORTION]

    def state(on, blend="NONE"):
        gpu.state.depth_test_set("LESS_EQUAL" if on else "NONE")
        gpu.state.depth_mask_set(on)
        gpu.state.face_culling_set("NONE")
        gpu.state.blend_set(blend)

    def distances(size_px, world_to_clip, plane, empty):
        """What the "far" shader sees, as an offscreen: the caller frees it."""
        target = gpu.types.GPUOffScreen(size_px, size_px, format="RGBA32F")
        shader = _shader("far")
        with target.bind():
            gpu.state.active_framebuffer_get().clear(color=(empty, 0.0, 0.0, 1.0), depth=1.0)
        for which in portions(np.nonzero(solid)[0]):
            batch = batch_for_shader(shader, "TRIS", {"pos": tris[which].reshape(-1, 3)})
            with target.bind():
                state(True)
                shader.bind()
                shader.uniform_float("worldToClip", world_to_clip)
                shader.uniform_float("plane", plane)
                batch.draw(shader)
                state(False)
                gpu.state.active_framebuffer_get().read_color(0, 0, 1, 1, 4, 0, "FLOAT")  # let the card finish
        return target

    held = []
    try:
        shadow_map = distances(SHADOW_MAP, Matrix(to_sun.tolist()), tuple(to_sun[2]), 1e6)
        held.append(shadow_map)
        shade = (1.02, 1.0, 0.965) if indoors else (0.60, 0.655, 0.74)
        slack = 1.6 * float(max(half[:2])) * 2 / SHADOW_MAP / float(half[2])
        light = np.concatenate(
            (
                to_sun.T.ravel(),
                (*sun, float(look % presentation.ENGRAVED)),
                (*eye, slack),
                (*shade, float(indoors)),
                (0.80, 0.87, 0.91, 1.0),
            )
        ).astype(np.float32)
        light = gpu.types.GPUUniformBuf(light)
        picture = gpu.types.GPUOffScreen(square, square, format="RGBA8")
        held.append(picture)
        shader = _shader("surface")
        with picture.bind():
            gpu.state.active_framebuffer_get().clear(color=(0.90, 0.93, 0.94, 1.0), depth=1.0)
        for group, blend in ((np.nonzero(solid)[0], "NONE"), (clear, "ALPHA")):
            for which in portions(group):
                data = {
                    "pos": tris[which].reshape(-1, 3),
                    "colour": np.repeat(colours[which], 3, axis=0),
                    "facing": np.repeat(facing[which], 3, axis=0),
                }
                batch = batch_for_shader(shader, "TRIS", data)
                with picture.bind():
                    state(True, blend)
                    shader.bind()
                    shader.uniform_float("worldToClip", clip)
                    shader.uniform_block("light", light)
                    shader.uniform_sampler("shadowMap", shadow_map.texture_color)
                    batch.draw(shader)
                    state(False)
                    gpu.state.active_framebuffer_get().read_color(0, 0, 1, 1, 4, 0, "UBYTE")
        far = distances(square // larger, clip, (*ahead, -float(ahead @ eye)), 1e6)
        held.append(far)
        pixels, away = picture.texture_color.read(), far.texture_color.read()
    finally:
        state(False)
        for target in held:
            target.free()
    pixels.dimensions = square * square * 4
    away.dimensions = (square // larger) ** 2 * 4
    image = Image.frombuffer("RGBX", (square, square), np.array(pixels, np.uint8), "raw", "RGBX", 0, -1).reduce(larger)
    x, y = (square // larger - width) // 2, (square // larger - height) // 2
    image = np.asarray(image.convert("RGB").crop((x, y, x + width, y + height)), np.float32) / 255
    depth = np.array(away, np.float32).reshape(square // larger, square // larger, 4)[::-1, :, 0]
    depth = depth[y : y + height, x : x + width]
    depth = np.where(depth < 1e5, depth, np.inf)
    return image, depth


def is_indoors(context, eye) -> bool:
    """Whether something is close above the eye, or a high roof reaches out over it to most sides, as in a hall."""
    graph = context.evaluated_depsgraph_get()

    def covered(aside: float, turned: float, far: float) -> bool:
        way = (aside * np.cos(turned), aside * np.sin(turned), 1.0)
        hit = context.scene.ray_cast(graph, tuple(eye), way, distance=far)
        return hit[0] and not hit[4].name.startswith(("IfcGeographicElement", "IfcSpace"))

    if covered(0.0, 0.0, 4.0):
        return True
    return covered(0.0, 0.0, 30.0) and sum(covered(0.7, k * np.pi / 4, 36.0) for k in range(8)) >= 6
