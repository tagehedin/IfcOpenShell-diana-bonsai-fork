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
from mathutils import Matrix

PORTION = 150_000  # triangles at a time
SHADOW_MAP = 4096
STONE = ("sten", "berg", "stone", "rock", "skiffer", "granit", "murverk")
LEAVES = ("blad", "barr", "leaf", "leaves")
GROUND = ("mossa", "gräs", "lövt", "grus", "jord", "grass", "moss", "gravel", "soil")
WATER = ("vatten", "water")
FOAM = ("fors", "foam")
UNSTYLED = (0.8, 0.8, 0.8, 1.0)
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
        info.vertex_in(2, "VEC4", "facing")  # w: 0 plain, 1 stone, 2 leaves, 3 water, 4 foam, 5 ground
        iface.smooth("VEC3", "at")
        iface.smooth("VEC4", "faceColour")
        iface.smooth("VEC4", "faceNormal")
        info.vertex_out(iface)
        info.vertex_source(
            "void main() { gl_Position = worldToClip * vec4(pos, 1.0); at = pos; faceColour = colour; faceNormal = facing; }"
        )
        info.fragment_source(
            "float dice(vec3 p) { p = fract(p * 0.3183 + 0.1); p *= 17.0; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }"
            "float grain(vec3 p) {"
            "  vec3 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f);"
            "  return mix(mix(mix(dice(i), dice(i + vec3(1,0,0)), f.x), mix(dice(i + vec3(0,1,0)), dice(i + vec3(1,1,0)), f.x), f.y),"
            "    mix(mix(dice(i + vec3(0,0,1)), dice(i + vec3(1,0,1)), f.x), mix(dice(i + vec3(0,1,1)), dice(i + vec3(1,1,1)), f.x), f.y), f.z);"
            "}"
            "void main() {"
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
            "  if (kind == 1.0 && abs(n.z) > 0.9) {"  # flagstones, no two alike
            "    vec2 p = at.xy * vec2(1.25, 1.6); vec2 cell = floor(p); float first = 9.0, second = 9.0; vec2 mine = cell;"
            "    for (int i = -1; i <= 1; i++) for (int j = -1; j <= 1; j++) {"
            "      vec2 c = cell + vec2(float(i), float(j));"
            "      vec2 q = c + 0.5 + 0.7 * (vec2(dice(vec3(c, 1.0)), dice(vec3(c, 7.0))) - 0.5);"
            "      vec2 v = abs(p - q); float far_off = max(v.x, v.y) + 0.35 * min(v.x, v.y);"
            "      if (far_off < first) { second = first; first = far_off; mine = c; } else second = min(second, far_off);"
            "    }"
            "    base *= (0.88 + 0.22 * dice(vec3(mine, 3.0))) * mix(0.80, 1.0, smoothstep(0.02, 0.06, second - first)) * (0.96 + 0.08 * grain(at * 7.0));"
            "  } else if (kind == 1.0) {"  # courses of flat stones, each a little different
            "    float course = at.z * 9.0 + 0.7 * grain(at * vec3(0.8, 0.8, 0.0)); float row = floor(course);"
            "    float along = (at.x + at.y) * 1.6 + 7.0 * dice(vec3(row, 3.0, 1.0));"
            "    float stone = dice(vec3(floor(along), row, 5.0));"
            "    float gap = abs(n.z) < 0.7 ? smoothstep(0.0, 0.16, fract(course)) : 1.0;"
            "    base *= (0.80 + 0.30 * stone) * mix(0.72, 1.0, gap) * mix(vec3(1.04, 1.0, 0.94), vec3(0.97, 1.0, 1.04), dice(vec3(row, floor(along), 9.0)));"
            "  } else if (kind == 2.0) {"
            "    base *= 0.93 + 0.14 * grain(at * 2.5);"
            "  } else if (kind == 5.0) {"  # tufts, and broad patches
            "    float broad = grain(at * 0.55) * 0.6 + grain(at * 1.7) * 0.4;"
            "    base *= (0.84 + 0.20 * grain(at * 9.0) + 0.14 * grain(at * 31.0)) * mix(vec3(0.94, 1.0, 0.92), vec3(1.10, 1.03, 0.94), broad);"
            "  } else if (kind == 0.0) {"
            "    base *= 0.975 + 0.05 * grain(at * 3.0);"
            "  }"
            "  float sunny = lit * clamp(toSun * 1.6, 0.0, 1.0);"
            "  if (kind == 2.0) sunny = lit * (toSun > 0.0 ? 0.45 + 0.55 * min(toSun * 1.4, 1.0) : 0.35);"  # light through a leaf
            "  vec3 inShade = light.shade.rgb * (0.92 + 0.12 * n.z);"
            "  if (light.shade.w > 0.5) inShade = light.shade.rgb * (0.97 + 0.07 * n.z + 0.06 * dot(n.xy, light.sun.xy));"
            "  vec3 c = base * mix(inShade, vec3(1.10, 1.05, 0.96), sunny);"
            "  float alpha = faceColour.a;"
            "  if (kind == 4.0 || (kind == 3.0 && abs(n.z) < 0.8)) {"  # falling water: strands that wander a little
            "    vec2 flat_n = normalize(n.xy + vec2(1e-4, 0.0)); float across = dot(at.xy, vec2(-flat_n.y, flat_n.x));"
            "    float wander = across + 0.05 * grain(vec3(across * 2.0, at.z * 0.8, 3.0));"
            "    float strand = 0.55 * grain(vec3(wander * 5.0, at.z * 0.30, 1.0)) + 0.45 * grain(vec3(wander * 19.0, at.z * 0.7, 5.0));"
            "    if (abs(n.z) > 0.8) strand = 0.35 + 0.65 * grain(at * 3.5);"
            "    vec3 deep = vec3(0.47, 0.58, 0.60), white = vec3(0.97, 0.985, 0.98);"
            "    c = mix(deep, white, smoothstep(0.22, 0.62, strand)) * mix(vec3(0.80, 0.85, 0.92), vec3(1.04, 1.02, 0.98), sunny);"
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


def _kind(name: str) -> float:
    name = name.lower()
    for value, words in ((5.0, GROUND), (4.0, FOAM), (3.0, WATER), (2.0, LEAVES), (1.0, STONE)):
        if any(word in name for word in words):
            return value
    return 0.0


def gather(context):
    """(triangles, colours, kinds) of every visible object with faces."""
    graph = context.evaluated_depsgraph_get()
    triangles, colours, kinds = [], [], []
    shapes: dict = {}
    for obj in context.visible_objects:
        if obj.type != "MESH" or not len(obj.data.polygons) or obj.display_type in {"WIRE", "BOUNDS"}:
            continue
        if obj.name.startswith(("IfcSpace", "IfcOpeningElement", "IfcVirtual", "IfcAnnotation", "IfcGrid", "IfcZone")):
            continue
        key = obj.data.name_full if not obj.modifiers else obj.name_full
        if key not in shapes:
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
            words = np.array([_kind(m.name) if m else 0.0 for m in materials] or [0.0], np.float32)
            slot = np.minimum(slot[poly], len(table) - 1)
            shapes[key] = co.reshape(-1, 3)[corners].reshape(-1, 3, 3), table[slot], words[slot]
        local, colour, kind = shapes[key]
        if not len(local):
            continue
        m = np.array(obj.matrix_world, np.float32)
        triangles.append(local @ m[:3, :3].T + m[:3, 3])
        if (kind == 2.0).any():  # no tree and no leaf quite like the next
            dice = np.random.default_rng(len(triangles))
            leaf = np.repeat(dice.uniform(0.72, 1.3, len(kind) // 2 + 1), 2)[: len(kind), None]
            tree = dice.uniform(0.85, 1.18, 3)
            tint = np.where((kind == 2.0)[:, None], leaf * tree, 1.0).astype(np.float32)
            lift = np.where((kind == 2.0) & (colour[:, 1] > colour[:, 0]), 0.2, 0.0)[:, None].astype(np.float32)
            rgb = colour[:, :3] * (1 - lift) + np.array((0.42, 0.52, 0.22), np.float32) * lift
            colour = np.column_stack((rgb * tint, colour[:, 3]))
        colours.append(colour)
        kinds.append(kind)
    if not triangles:
        return None
    return np.concatenate(triangles), np.concatenate(colours), np.concatenate(kinds)


# ---------------------------------------------------------------- painting


def paint(context, to_eye: np.ndarray, projection: np.ndarray, width: int, height: int, indoors: bool, faded: bool,
          sun_from: str = "LEFT"):  # fmt: skip
    """The view as a PIL image. to_eye: world to camera. projection: camera to clip."""
    from PIL import Image

    from bonsai.bim.module.cad2 import presentation

    seen = gather(context)
    if seen is None:
        return None
    tris, colours, kinds = seen
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]).astype(np.float64)
    size = np.linalg.norm(n, axis=1)
    keep = size > 1e-10
    tris, colours, kinds, n = tris[keep], colours[keep], kinds[keep], n[keep] / size[keep, None]
    from_eye = np.linalg.inv(to_eye)
    right, eye = from_eye[:3, 0], from_eye[:3, 3]
    ahead = -from_eye[:3, 2]
    level = np.array((ahead[0], ahead[1], 0.0))
    level = level / (np.linalg.norm(level) or 1.0)
    # over the viewer's shoulder
    aside, back = {"LEFT": (-0.85, 0.55), "RIGHT": (0.85, 0.55), "BEHIND": (-0.25, 1.0), "AHEAD": (-0.6, -0.7)}[
        sun_from
    ]
    sun = right * aside - level * back + np.array((0.0, 0.0, 1.05))
    sun /= np.linalg.norm(sun)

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
            (to_sun.T.ravel(), (*sun, 1.0), (*eye, slack), (*shade, float(indoors)), (0.80, 0.87, 0.91, 1.0))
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
    seen_at = float(np.median(depth[np.isfinite(depth)])) if np.isfinite(depth).any() else 10.0
    per_pixel = 2 * seen_at / projection[1, 1] / height if projection[3, 3] == 0 else 2 / projection[1, 1] / height
    image = presentation.finish(image, depth, per_pixel, False, None, near=22.0, far=110.0, faded=faded)
    return Image.fromarray((image * 255 + 0.5).astype(np.uint8))


def is_indoors(context, eye) -> bool:
    """Whether something is close above the eye."""
    hit = context.scene.ray_cast(context.evaluated_depsgraph_get(), tuple(eye), (0.0, 0.0, 1.0), distance=4.0)
    return hit[0] and not hit[4].name.startswith(("IfcGeographicElement", "IfcSpace"))
