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
"""The White Model look (fork, 2026-12-26): a photograph of a model in white card. Only what has a strong colour keeps
it. Used by the drawings (surface_colours.py) and by pictures (painted_view).

The light is that of a whole sky: a shadow map from each of many directions, laid together. One map is one drawing of
the triangles, so a hundred of them take seconds on an old laptop. A drawing is lit as a model that was cut: nothing in
front of the cut throws a shadow, and the light falls in there."""

from __future__ import annotations

import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix

PORTION = 150_000  # triangles at a time
PART = 2048  # pixels at a time, drawn twice as large as they end up
SKY_MAP, SUN_MAP = 2048, 4096
SKY_FROM, SUN_FROM = 110, 12  # directions
SUN_WIDTH = 0.022  # radians: soft edges to the shadows
PAPER = np.array((1.0, 1.0, 1.0), np.float32)
CUT = (0.055, 0.055, 0.06)
_shaders: dict = {}


def _shader(name: str):
    if name in _shaders:
        return _shaders[name]
    info = gpu.types.GPUShaderCreateInfo()
    iface = gpu.types.GPUStageInterfaceInfo(f"white_model_{name}_iface")
    if name == "far":
        info.push_constant("MAT4", "worldToClip")
        info.push_constant("VEC4", "cutPlane")
        info.push_constant("VEC4", "toLight")
        info.vertex_in(0, "VEC3", "pos")
        iface.smooth("VEC2", "at")
        info.vertex_out(iface)
        info.vertex_source(
            "void main() { gl_Position = worldToClip * vec4(pos, 1.0);"
            " at = vec2(dot(toLight.xyz, pos), dot(cutPlane.xyz, pos) + cutPlane.w); }"
        )
        info.fragment_source("void main() { if (at.y < 0.0) discard; fragColor = vec4(at.x, 0.0, 0.0, 1.0); }")
        info.fragment_out(0, "VEC4", "fragColor")
    elif name in ("place", "glass"):
        info.push_constant("MAT4", "worldToClip")
        info.push_constant("VEC4", "cutPlane")
        info.push_constant("VEC4", "eye")  # w: 1 in perspective, else xyz is the way into the picture
        info.vertex_in(0, "VEC3", "pos")
        info.vertex_in(1, "VEC4", "colour")
        info.vertex_in(2, "VEC4", "facing")  # w: 2 * kind + how the cut is filled
        iface.smooth("VEC3", "at")
        iface.flat("VEC4", "faceColour")
        iface.flat("VEC4", "faceNormal")
        info.vertex_out(iface)
        info.vertex_source(
            "void main() { gl_Position = worldToClip * vec4(pos, 1.0); at = pos; faceColour = colour; faceNormal = facing; }"
        )
        start = (
            "void main() { if (dot(cutPlane.xyz, at) + cutPlane.w < 0.0) discard;"
            " vec3 look = eye.w > 0.5 ? normalize(at - eye.xyz) : eye.xyz; vec3 n = normalize(faceNormal.xyz);"
            " bool inside = dot(n, look) > 1e-4; if (inside) n = -n;"
        )
        if name == "place":
            info.fragment_source(
                start + " float kind = floor(faceNormal.w * 0.5 + 0.05); float isCut = faceNormal.w - 2.0 * kind;"
                " float flatly = inside && isCut > 0.5 ? (isCut > 0.9 ? 2.0 : 1.0) : 0.0;"
                " outPlace = vec4(at, 1.0); outNormal = vec4(n, kind); outColour = vec4(faceColour.rgb, flatly); }"
            )
            info.fragment_out(0, "VEC4", "outPlace")
            info.fragment_out(1, "VEC4", "outNormal")
            info.fragment_out(2, "VEC4", "outColour")
        else:
            info.fragment_source(
                start + " float give = 0.16 + 0.5 * pow(1.0 - abs(dot(n, look)), 3.0);"
                " fragColor = vec4(0.80, 0.87, 0.90, give); }"
            )
            info.fragment_out(0, "VEC4", "fragColor")
    else:  # over the whole picture
        info.vertex_in(0, "VEC2", "pos")
        iface.smooth("VEC2", "uv")
        info.vertex_out(iface)
        info.vertex_source("void main() { gl_Position = vec4(pos, 0.0, 1.0); uv = pos * 0.5 + 0.5; }")
        info.sampler(0, "FLOAT_2D", "places")
        info.sampler(1, "FLOAT_2D", "normals")
        info.sampler(2, "FLOAT_2D", "third")
        info.push_constant("MAT4", "worldToLight")
        info.push_constant("VEC4", "toLight")  # w: how much light
        info.push_constant("VEC4", "how")
        if name == "light":  # how: size of the map's pixel in metres, 1 into green, taps
            info.fragment_source(
                "float dice(vec3 p) { p = fract(p * vec3(0.1031, 0.1030, 0.0973)); p += dot(p, p.yzx + 33.33); return fract((p.x + p.y) * p.z); }"
                "void main() { ivec2 mine = ivec2(gl_FragCoord.xy) * 2; vec4 p = texelFetch(places, mine, 0);"
                " vec4 n = texelFetch(normals, mine, 0);"
                " if (p.w < 0.5) { mine += 1; p = texelFetch(places, mine, 0); n = texelFetch(normals, mine, 0); }"
                " if (p.w < 0.5) discard;"
                " bool leaf = n.w > 1.5 && n.w < 2.5; float turned = dot(n.xyz, toLight.xyz);"
                " if (leaf) turned = 0.35 + 0.5 * abs(turned);"
                " float got = 0.0;"
                " if (turned > 0.0) {"
                "   vec3 at = p.xyz + n.xyz * how.x * 2.0;"
                "   vec2 to = (worldToLight * vec4(at, 1.0)).xy * 0.5 + 0.5; vec2 px = 1.0 / vec2(textureSize(third, 0));"
                "   if (how.z < 0.5) to += (vec2(dice(vec3(gl_FragCoord.xy, how.w)), dice(vec3(gl_FragCoord.yx, how.w + 57.0))) - 0.5) * 2.5 * px;"
                "   float here = dot(toLight.xyz, at) + how.x * 0.8; int r = int(how.z);"
                "   if (how.z < 0.5) {"  # each direction stands for a cone of them: the farther off what is in the way, the softer
                "     float a = 6.2832 * dice(vec3(gl_FragCoord.xy, how.w + 11.0)), away = 0.4;"
                "     vec2 aside = vec2(cos(a), sin(a)) * sqrt(dice(vec3(gl_FragCoord.yx, how.w + 23.0))) * 0.17 / how.x * px;"
                "     float shut = 0.0;"
                "     for (int k = 0; k < 5; k++) {"
                "       float above = texture(third, to + aside * away).r - here;"
                "       if (above > (k == 0 ? 0.0 : away / 1.6) && (k == 4 || above <= away * 1.6)) shut = 1.0;"
                "       away *= 2.5;"
                "     }"
                "     got = 1.0 - shut;"
                "   } else for (int i = -r; i <= r; i++) for (int j = -r; j <= r; j++)"
                "     got += texture(third, to + vec2(float(i), float(j)) * px).r <= here ? 1.0 : 0.0;"
                "   got *= turned / float((2 * r + 1) * (2 * r + 1));"
                " }"
                " got *= toLight.w;"
                " fragColor = vec4(how.y < 0.5 ? got : 0.0, how.y > 0.5 && how.y < 1.5 ? got : 0.0, how.y > 1.5 ? got : 0.0, 1.0); }"
            )
        else:  # finished. fade: a place in plan, and how far from it the paper begins and is all there is. how: 1 in a room, strength of the sun, how much weak colour is kept
            info.sampler(3, "FLOAT_2D", "gathered")
            info.push_constant("VEC4", "fade")
            info.fragment_source(
                "float dice(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }"
                "vec3 light_here(vec4 p, vec4 n) {"  # it is worked out for every other pixel: that of the closest one on the same face
                "  ivec2 at = ivec2(gl_FragCoord.xy), size = textureSize(gathered, 0); vec3 got = vec3(0.0); float all = 0.0;"
                "  for (int i = -2; i <= 2; i++) for (int j = -2; j <= 2; j++) {"
                "    ivec2 to = clamp(at / 2 + ivec2(i, j), ivec2(0), size - 1);"
                "    vec4 q = texelFetch(places, to * 2, 0), m = texelFetch(normals, to * 2, 0);"
                "    if (q.w < 0.5) { q = texelFetch(places, to * 2 + 1, 0); m = texelFetch(normals, to * 2 + 1, 0); }"
                "    if (q.w < 0.5) continue;"
                "    float off = abs(dot(n.xyz, q.xyz - p.xyz)) / (distance(q.xyz, p.xyz) + 1e-4);"
                "    vec2 far = (vec2(to) + 0.5) * 2.0 - gl_FragCoord.xy;"
                "    float w = exp(-dot(far, far) * 0.12) * pow(max(dot(n.xyz, m.xyz), 0.0), 8.0) * (off < 0.2 ? 1.0 : 0.02) + 1e-6;"
                "    got += w * texelFetch(gathered, to, 0).rgb; all += w;"
                "  }"
                "  return all > 0.0 ? got / all : vec3(0.0);"
                "}"
                "void main() { vec4 p = texture(places, uv); vec4 n = texture(normals, uv); vec4 c = texture(third, uv);"
                " if (p.w < 0.5) { fragColor = vec4(1.0, 1.0, 1.0, 0.0); return; }"
                " vec3 own = max(c.rgb, 0.0);"
                " if (c.a > 1.5) { fragColor = vec4(toLight.xyz, 1.0); return; }"
                " float high = max(own.r, max(own.g, own.b)), low = min(own.r, min(own.g, own.b));"
                " vec3 seen = pow(own, vec3(1.0 / 2.2)); float grey = dot(seen, vec3(0.30, 0.59, 0.11));"
                " float shown = (pow(high, 0.4545) - pow(low, 0.4545)) / max(pow(high, 0.4545), 0.01);"
                " float strong = smoothstep(0.40, 0.52, shown);"
                " float weak = how.z * smoothstep(0.10, 0.30, shown) * (1.0 - strong);"
                " vec3 card = vec3(mix(0.52, 0.80, smoothstep(0.25, 0.75, grey)));"
                " if (n.w > 1.5 && n.w < 2.5) { card = vec3(0.40, 0.455, 0.36); strong = 0.0; weak = 0.0; }"
                " if (n.w > 4.5 && n.w < 5.5) card = vec3(0.74, 0.74, 0.725);"
                " if (n.w > 6.5) strong = 1.0;"
                " else if (n.w > 5.5) { card = vec3(0.115, 0.12, 0.13); strong = 0.0; weak = 0.0; }"
                " if (n.w > 2.5 && n.w < 4.5) { card = vec3(0.58, 0.68, 0.72); strong = 0.0; }"
                " vec3 paint = mix(card, mix(vec3(0.80), own * (0.80 / max(high, 0.05)), 0.62) * clamp(0.35 + high, 0.5, 1.0), weak);"
                " paint = mix(paint, own * 0.92 + 0.004, strong);"
                " if (c.a > 0.5) { fragColor = vec4(pow(paint * 0.80, vec3(1.0 / 2.2)), 1.0); return; }"
                " vec3 g = light_here(p, n);"
                " float open = clamp(g.r / max(0.5 + 0.5 * n.z, 0.12), 0.0, 1.0);"
                " vec3 light = vec3(0.90, 0.965, 1.05) * g.r * 0.80 + vec3(1.10, 1.0, 0.86) * g.g * how.y;"
                " light += vec3(1.0, 0.975, 0.94) * (0.05 + 0.24 * (0.5 - 0.5 * n.z) * (0.25 + 0.75 * open));"  # thrown back by the ground
                " if (how.x > 0.5) light += vec3(1.0, 0.965, 0.91) * (0.05 + 0.80 * g.b);"
                " vec3 lit = paint * light * 1.06;"
                " lit = lit / (1.0 + max(lit - 0.72, 0.0) * 0.9);"  # the lightest whites keep their shape
                " vec3 done = pow(clamp(lit, 0.0, 1.0), vec3(1.0 / 2.2));"
                " if (fade.w > 0.0) done = mix(done, vec3(1.0), smoothstep(fade.z, fade.w, distance(p.xy, fade.xy)));"
                " fragColor = vec4(done, 1.0); }"
            )
        info.fragment_out(0, "VEC4", "fragColor")
    _shaders[name] = gpu.shader.create_from_info(info)
    return _shaders[name]


def _around(way: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    side = np.cross((0.0, 0.0, 1.0) if abs(way[2]) < 0.95 else (0.0, 1.0, 0.0), way)
    side /= np.linalg.norm(side)
    return side, np.cross(way, side)


def _sphere(n: int) -> np.ndarray:
    """n ways, evenly spread over the whole sphere."""
    z = 1 - 2 * (np.arange(n) + 0.5) / n
    turn = np.arange(n) * np.pi * (3 - 5**0.5)
    r = np.sqrt(1 - z * z)
    return np.column_stack((r * np.cos(turn), r * np.sin(turn), z))


def lights(sun, room: bool) -> list:
    """(towards the light, how much, 0 the sky 1 the sun 2 the room, pixels of the map)"""
    sky = _sphere(2 * SKY_FROM)
    sky = sky[sky[:, 2] > 0.04]
    much = 0.75 + 0.5 * sky[:, 2]
    much /= (much * sky[:, 2]).sum()  # level and free: 1
    out = [(d, w, 0, SKY_MAP) for d, w in zip(sky, much)]
    if room:
        out += [(d, 4 / SKY_FROM, 2, SKY_MAP) for d in _sphere(SKY_FROM)]
    if sun is not None:
        side, up = _around(sun)
        for i in range(SUN_FROM):
            r, a = SUN_WIDTH * ((i + 0.5) / SUN_FROM) ** 0.5, i * np.pi * (3 - 5**0.5)
            d = sun + r * (np.cos(a) * side + np.sin(a) * up)
            out.append((d / np.linalg.norm(d), 1 / SUN_FROM, 1, SUN_MAP))
    return out


def _state(on: bool, blend: str = "NONE") -> None:
    gpu.state.depth_test_set("LESS_EQUAL" if on else "NONE")
    gpu.state.depth_mask_set(on)
    gpu.state.face_culling_set("NONE")
    gpu.state.blend_set(blend)


def _wait() -> None:
    """Let the card finish: too much at once and an old one gives up."""
    gpu.state.active_framebuffer_get().read_color(0, 0, 1, 1, 4, 0, "FLOAT")


def paint(tris, colours, facing_w, normals, to_clip, width: int, height: int, eye, sun, cut_plane=None,
          open_box=None, envelope=None, warmth: float = 0.6, sun_strength: float = 1.25, cut_colour=CUT,
          fade=(0.0, 0.0, 0.0, 0.0)):  # fmt: skip
    """The picture (H,W,3) 0-1, where there is anything (H,W), and the way to it: metres along `eye` or from it.
    fade: (x, y, near, far), see the shader.

    to_clip: world to clip space. eye: (place, True) in perspective, (way into the picture, False) without.
    cut_plane: (point, way into the drawing): nothing in front of it is seen or shades. open_box: (low, high) corners
    of what the light is worked out for, at least what is seen. envelope: which triangles are the shell of the room the
    eye is in: the light of the room goes through them, or there would be none."""
    plane = (0.0, 0.0, 0.0, 1.0)
    if cut_plane is not None:
        point, way = cut_plane
        plane = (*way, -float(way @ point) + 0.0002)
    looking = (*eye[0], float(eye[1]))
    tris, colours = np.asarray(tris, np.float32), np.asarray(colours, np.float32)  # 64 bits hang the graphics card
    clear = colours[:, 3] <= 0.99
    facing = np.column_stack((normals, facing_w)).astype(np.float32)

    def batches(shader, which, whole=True):
        out = []
        for i in range(0, len(which), PORTION):
            w = which[i : i + PORTION]
            data = {"pos": tris[w].reshape(-1, 3)}
            if whole:
                data["colour"] = np.repeat(colours[w], 3, axis=0)
                data["facing"] = np.repeat(facing[w], 3, axis=0)
            out.append(batch_for_shader(shader, "TRIS", data))
        return out

    solid = np.nonzero(~clear)[0]
    seen = batches(_shader("place"), solid)
    glass = np.nonzero(clear)[0]
    if len(glass) and eye[1]:
        glass = glass[np.argsort(-np.linalg.norm(tris[glass].mean(axis=1) - eye[0], axis=1))]
    glass = batches(_shader("glass"), glass)
    # Fills of the cut lie on the cut itself and must not shade what is right behind them
    shades = solid if cut_plane is None else solid[(np.abs((tris[solid] - point) @ way) > 0.002).any(axis=1)]
    if cut_plane is not None:
        shades = shades[((tris[shades] - point) @ way).max(axis=1) > 0]
    lowest, highest = tris[shades].min(axis=1), tris[shades].max(axis=1)
    if open_box is not None:
        corners = tris[shades].reshape(-1, 3)
        inside = ((corners > open_box[0]) & (corners < open_box[1])).all(axis=1)
        corners = corners[inside] if inside.any() else corners
        room = corners.min(axis=0), corners.max(axis=0)

    larger = 2
    size = PART
    picture = np.ones((height, width, 3), np.float32)
    there = np.zeros((height, width), np.float32)
    away = np.full((height, width), np.inf, np.float32)
    whole = batch_for_shader(_shader("light"), "TRIS", {"pos": [(-1, -1), (3, -1), (-1, 3)]})
    last = batch_for_shader(_shader("last"), "TRIS", {"pos": [(-1, -1), (3, -1), (-1, 3)]})
    everything = lights(sun, envelope is not None)
    maps = {n: gpu.types.GPUOffScreen(n, n, format="RGBA32F") for n in {m for *_, m in everything}}
    kinds = ("RGBA32F", "RGBA16F", "RGBA16F", "RGBA16F", "RGBA16F")
    textures = [gpu.types.GPUTexture((size // 2, size // 2) if i == 3 else (size, size), format=f) for i, f in enumerate(kinds)]  # fmt: skip
    deep = gpu.types.GPUTexture((size, size), format="DEPTH_COMPONENT32F")
    places, normal, colour, gathered, done = textures
    first = gpu.types.GPUFrameBuffer(depth_slot=deep, color_slots=[places, normal, colour])
    adding = gpu.types.GPUFrameBuffer(color_slots=[gathered])
    final = gpu.types.GPUFrameBuffer(depth_slot=deep, color_slots=[done])
    step = size // larger
    try:
        for x0 in range(0, width, step):
            for y0 in range(0, height, step):  # from the top
                part = np.eye(4)
                part[0, 0], part[0, 3] = width / step, (width - 2 * x0) / step - 1
                part[1, 1], part[1, 3] = height / step, 1 - (height - 2 * y0) / step
                clip = Matrix((part @ to_clip).tolist())
                with first.bind():
                    first.clear(color=(0.0, 0.0, 0.0, 0.0), depth=1.0)
                    gpu.state.viewport_set(0, 0, size, size)
                    _state(True)
                    shader = _shader("place")
                    shader.bind()
                    shader.uniform_float("worldToClip", clip)
                    shader.uniform_float("cutPlane", plane)
                    shader.uniform_float("eye", looking)
                    for batch in seen:
                        batch.draw(shader)
                    _state(False)
                    _wait()
                at = _pixels(places, size)
                rough = at[::4, ::4].reshape(-1, 4)
                rough = rough[rough[:, 3] > 0.5]
                with adding.bind():
                    adding.clear(color=(0.0, 0.0, 0.0, 0.0))
                if not len(rough):
                    continue  # only paper
                # What can throw a shadow on what is seen in this part: the rest would only take time
                low, high = rough[:, :3].min(axis=0), rough[:, :3].max(axis=0)
                if open_box is not None:  # the same for every part, or the light would change where they meet
                    low, high = room
                reach = max(60.0, 4 * float(highest[:, 2].max() - low[2])) if len(shades) else 60.0
                near = ((highest[:, :2] > low[:2] - reach) & (lowest[:, :2] < high[:2] + reach)).all(axis=1)
                mine = shades[near] if near.any() else shades
                casts = batches(_shader("far"), mine, False)
                inner = batches(_shader("far"), mine[~envelope[mine]], False) if envelope is not None else None
                low, high = low - 0.05, high + 0.05
                box = np.array([[(low, high)[i][0], (low, high)[j][1], (low, high)[k][2]] for i in (0, 1) for j in (0, 1) for k in (0, 1)])  # fmt: skip
                for i, (way_to, much, which, pixels) in enumerate(everything):
                    side, up = _around(way_to)
                    flat = box @ np.column_stack((side, up))
                    lo, hi = flat.min(axis=0), flat.max(axis=0)
                    half, mid = np.maximum((hi - lo) / 2 * 1.01, 0.01), (hi + lo) / 2
                    d = tris_range(low, high, way_to)
                    to_light = np.eye(4)
                    to_light[0, :3], to_light[0, 3] = side / half[0], -mid[0] / half[0]
                    to_light[1, :3], to_light[1, 3] = up / half[1], -mid[1] / half[1]
                    to_light[2, :3], to_light[2, 3] = -way_to / d[1], d[0] / d[1]
                    to_light = Matrix(to_light.tolist())
                    with maps[pixels].bind():
                        gpu.state.active_framebuffer_get().clear(color=(-1e6, 0.0, 0.0, 1.0), depth=1.0)
                        _state(True)
                        shader = _shader("far")
                        shader.bind()
                        shader.uniform_float("worldToClip", to_light)
                        shader.uniform_float("cutPlane", plane)
                        shader.uniform_float("toLight", (*way_to, 0.0))
                        for batch in inner if which == 2 else casts:
                            batch.draw(shader)
                        _state(False)
                    with adding.bind():
                        gpu.state.viewport_set(0, 0, size // 2, size // 2)
                        _state(False, "ADDITIVE")
                        shader = _shader("light")
                        shader.bind()
                        shader.uniform_float("worldToLight", to_light)
                        shader.uniform_float("toLight", (*way_to, much))
                        shader.uniform_float(
                            "how", (2 * float(max(half)) / pixels, float(which), float(which == 1), float(i))
                        )
                        shader.uniform_sampler("places", places)
                        shader.uniform_sampler("normals", normal)
                        shader.uniform_sampler("third", maps[pixels].texture_color)
                        whole.draw(shader)
                        _state(False)
                        if i % 6 == 5:
                            _wait()
                with final.bind():
                    final.clear(color=(1.0, 1.0, 1.0, 0.0))
                    gpu.state.viewport_set(0, 0, size, size)
                    _state(False)
                    shader = _shader("last")
                    shader.bind()
                    shader.uniform_float("toLight", (*cut_colour, 1.0))
                    shader.uniform_float("fade", fade)
                    shader.uniform_float("how", (float(envelope is not None), sun_strength, warmth, 0.0))
                    for name, texture in (("places", places), ("normals", normal), ("third", colour), ("gathered", gathered)):  # fmt: skip
                        shader.uniform_sampler(name, texture)
                    last.draw(shader)
                    if glass:
                        gpu.state.depth_test_set("LESS_EQUAL")
                        gpu.state.blend_set("ALPHA")
                        shader = _shader("glass")
                        shader.bind()
                        shader.uniform_float("worldToClip", clip)
                        shader.uniform_float("cutPlane", plane)
                        shader.uniform_float("eye", looking)
                        for batch in glass:
                            batch.draw(shader)
                        _state(False)
                    _wait()
                w, h = min(step, width - x0), min(step, height - y0)
                place = slice(y0, y0 + h), slice(x0, x0 + w)
                got = _pixels(done, size)
                small = got.reshape(step, larger, step, larger, 4).mean(axis=(1, 3))
                picture[place] = small[:h, :w, :3]
                is_there = at[:, :, 3] > 0.5
                there[place] = is_there.reshape(step, larger, step, larger).mean(axis=(1, 3))[:h, :w]
                far = (at[:, :, :3] - eye[0]) @ _ahead(to_clip) if eye[1] else at[:, :, :3] @ np.asarray(eye[0])
                far = np.where(is_there, far, np.inf).reshape(step, larger, step, larger).min(axis=(1, 3))
                away[place] = far[:h, :w]
    finally:
        _state(False)
        for m in maps.values():
            m.free()
    if (
        envelope is not None
    ):  # under a roof everything is lit from all sides: the eye gets used to it, and sees more depth
        picture = 0.56 + (picture - 0.62) * 1.28
    return np.clip(picture, 0.0, 1.0), there, away


def tris_range(low, high, way) -> tuple[float, float]:
    """The middle of the box along a way and half its length, with room for what stands outside it."""
    mid, half = (low + high) / 2, (high - low) / 2
    return float(mid @ way), float(np.abs(way) @ half) * 1.05 + 400.0


def _ahead(to_clip) -> np.ndarray:
    ahead = np.asarray(to_clip)[3, :3]
    return ahead / (np.linalg.norm(ahead) or 1.0)


def _pixels(texture, size: int) -> np.ndarray:
    buffer = texture.read()
    buffer.dimensions = size * size * 4
    return np.array(buffer, np.float32).reshape(size, size, 4)[::-1]


def on_paper(picture, there, away, fade=None, faded_edges=None) -> np.ndarray:
    """What is far away goes over into the white paper. fade: (near, far) in metres."""
    keep = there[:, :, None]
    if fade is not None:
        t = np.clip((np.where(np.isfinite(away), away, fade[1]) - fade[0]) / max(fade[1] - fade[0], 1e-3), 0, 1)
        keep = keep * (1 - t * t * (3 - 2 * t))[:, :, None]
    if faded_edges is not None:
        keep = keep * faded_edges
    # the picture is already laid on white where only a part of a pixel is covered
    return np.clip(PAPER + (picture - PAPER) * np.where(there[:, :, None] > 0, keep / np.maximum(there[:, :, None], 1e-3), 0), 0, 1)  # fmt: skip
