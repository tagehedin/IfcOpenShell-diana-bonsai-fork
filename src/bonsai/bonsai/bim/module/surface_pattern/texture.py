# This file was generated with the assistance of an AI coding tool.

"""The same patterns in the 3D view (Material Preview and renders): a UV map worked out by core.Face, and joints added to
the Blender material. Only in Blender: nothing of this goes into the IFC file, which keeps the pattern and its placement."""

from __future__ import annotations

import math

import bpy
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.surface_pattern import core

UV = "AS Pattern"
NODE = "AS Pattern"
JOINT_COLOUR = 0.45  # of the tile's own colour
THINNEST = 2.0  # mm: joints given as 0 still show


def _mesh(obj) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    from bonsai.bim.module.cad2.drawing_view import _mesh_arrays

    return _mesh_arrays(obj.data)


def _loops(mesh) -> tuple[np.ndarray, np.ndarray]:
    """(vertex, polygon) of every corner."""
    vertex, total = np.empty(len(mesh.loops), np.int32), np.empty(len(mesh.polygons), np.int32)
    mesh.loops.foreach_get("vertex_index", vertex)
    mesh.polygons.foreach_get("loop_total", total)
    return vertex, np.repeat(np.arange(len(total)), total)


def _faces(obj, element) -> list[tuple[core.Face, np.ndarray]]:
    """[(face, corners of the mesh that belong to it)]"""
    if not isinstance(obj.data, bpy.types.Mesh) or not len(obj.data.polygons) or obj.mode == "EDIT":
        return []
    co, tris, polygon = _mesh(obj)
    _, of_loop = _loops(obj.data)
    return [(face, np.flatnonzero(np.isin(of_loop, polygon[face.triangles]))) for face in core.faces(element, co, tris)]


def update(obj, element) -> bool:
    """Lay the UV map after the pattern's placement, and give the materials their joints."""
    found = _faces(obj, element)
    if not found:
        return False
    mesh = obj.data
    layer = mesh.uv_layers.get(UV) or mesh.uv_layers.new(name=UV, do_init=False)
    if layer is None:  # Blender allows 8 maps
        return False
    along, between = found[0][0].pattern.pitch
    uv = np.tile(np.array((along / 2, between / 2), np.float32), (len(mesh.loops), 1))  # elsewhere: inside a tile
    vertex, _ = _loops(mesh)
    co, _, _ = _mesh(obj)
    for face, corners in found:
        uv[corners] = face.to_pattern(face.flatten(co[vertex[corners]]))
    layer.uv.foreach_set("vector", uv.ravel())
    slots = np.empty(len(mesh.polygons), np.int32)
    mesh.polygons.foreach_get("material_index", slots)
    _, of_loop = _loops(mesh)
    for face, corners in found:
        for slot in np.unique(slots[of_loop[corners]]):
            if slot < len(obj.material_slots) and (material := obj.material_slots[slot].material):
                show(material, face.pattern)
    mesh.update()
    return True


def restore(material) -> None:
    """Bonsai has built the material's nodes anew (another view mode, an edited style): the joints once more."""
    if (sizes := material.get(NODE)) is not None:
        show(material, core.Pattern("", *sizes))


def show(material, pattern: core.Pattern) -> None:
    """Joints in a Blender material: a brick texture that darkens its colour. Where a mesh has no such UV map, the
    attribute is missing, its alpha is 0 and the material looks as before."""
    if material.node_tree is None:
        return
    material[NODE] = [pattern.width, pattern.height, pattern.joint, pattern.shift]
    nodes, links = material.node_tree.nodes, material.node_tree.links
    along, between = pattern.pitch
    mix = nodes.get(NODE)
    if mix is None:
        shader = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
        if shader is None:
            return
        colour = shader.inputs["Base Color"]
        mix = nodes.new("ShaderNodeMix")
        mix.name = mix.label = NODE
        mix.data_type, mix.blend_type = "RGBA", "MULTIPLY"
        mix.location = shader.location.x - 220, shader.location.y
        first, second = [s for s in mix.inputs if s.type == "RGBA"]
        second.default_value = (JOINT_COLOUR, JOINT_COLOUR, JOINT_COLOUR, 1.0)
        if colour.is_linked:
            links.new(colour.links[0].from_socket, first)
        else:
            first.default_value = colour.default_value
        place, brick, both = (nodes.new(t) for t in ("ShaderNodeAttribute", "ShaderNodeTexBrick", "ShaderNodeMath"))
        for node, name, back in ((place, " Place", 820), (brick, " Joints", 620), (both, " Mask", 420)):
            node.name, node.location = NODE + name, (shader.location.x - back, shader.location.y - 200)
        place.attribute_name = UV
        both.operation = "MULTIPLY"
        brick.inputs["Scale"].default_value = 1.0
        brick.inputs["Mortar Smooth"].default_value = 0.0
        links.new(place.outputs["Vector"], brick.inputs["Vector"])
        links.new(brick.outputs[1], both.inputs[0])
        links.new(place.outputs["Alpha"], both.inputs[1])
        links.new(both.outputs[0], mix.inputs[0])
        links.new(next(s for s in mix.outputs if s.type == "RGBA"), colour)
    brick = nodes[NODE + " Joints"]
    # the texture shifts the courses the other way; boards are bricks too long to end
    brick.offset, brick.offset_frequency = ((1.0 - pattern.shift) % 1.0 if along else 0.0), 2
    brick.inputs["Brick Width"].default_value = along or 10000.0
    brick.inputs["Row Height"].default_value = between
    brick.inputs["Mortar Size"].default_value = max(pattern.joint, THINNEST) / 2000  # on each side of the edge


def hide(material) -> None:
    """Take the joints away and give the material its own colour back."""
    if NODE in material:
        del material[NODE]
    if material.node_tree is None or (mix := material.node_tree.nodes.get(NODE)) is None:
        return
    nodes, links = material.node_tree.nodes, material.node_tree.links
    first = next(s for s in mix.inputs if s.type == "RGBA")
    source = first.links[0].from_socket if first.is_linked else None
    for link in list(next(s for s in mix.outputs if s.type == "RGBA").links):
        target = link.to_socket
        links.remove(link)
        if source:
            links.new(source, target)
    for name in ("", " Place", " Joints", " Mask"):
        if node := nodes.get(NODE + name):
            nodes.remove(node)


def is_on() -> bool:
    return any(m.node_tree and m.node_tree.nodes.get(NODE) for m in bpy.data.materials)


def after_rebuild(obj, element) -> None:
    """A changed surface gets a new mesh, without the UV map (called by tool.Geometry)."""
    if isinstance(obj.data, bpy.types.Mesh) and is_on():
        update(obj, element)


def update_all(material_name: str | None = None) -> int:
    count = 0
    for obj in bpy.data.objects:
        element = tool.Ifc.get_entity(obj) if obj.type == "MESH" else None
        if element is None or not element.is_a("IfcElement") or not (wanted := core.sides(element)):
            continue
        if material_name is None or any(p.material == material_name for _, p in wanted):
            count += update(obj, element)
    return count


def remove_all() -> None:
    for material in bpy.data.materials:
        hide(material)
    for mesh in bpy.data.meshes:
        if layer := mesh.uv_layers.get(UV):
            mesh.uv_layers.remove(layer)


def placement_from_uv(obj, element) -> core.Placement | None:
    """Where the pattern lies now that the UV map was moved or turned by hand (size is the material's, so stretching
    is not followed). None: nothing to read."""
    layer = obj.data.uv_layers.get(UV) if isinstance(obj.data, bpy.types.Mesh) else None
    if layer is None:
        return None
    uv = np.empty(len(obj.data.loops) * 2, np.float32)
    layer.uv.foreach_get("vector", uv)
    uv = uv.reshape(-1, 2).astype(np.float64)
    co, _, _ = _mesh(obj)
    vertex, _ = _loops(obj.data)
    best = None
    for face, corners in _faces(obj, element):
        flat, now = face.flatten(co[vertex[corners]]), uv[corners]
        a, b = flat - flat.mean(axis=0), now - now.mean(axis=0)
        # the turn that lays the surface on its UV map best (least squares)
        turn = math.atan2((a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]).sum(), (a * b).sum())
        moved = float(np.abs(now - face.to_pattern(flat)).max())
        if best is None or moved > best[0]:  # the side the user has moved
            c, s = math.cos(turn), math.sin(turn)
            zero = flat.mean(axis=0) - np.array(((c, s), (-s, c))) @ now.mean(axis=0)
            best = moved, face, -turn, zero
    if best is None:
        return None
    _, face, turn, zero = best
    return place_at(face, element, zero, turn)


def place_at(face: core.Face, element, start: np.ndarray, turn: float) -> core.Placement:
    """The placement that puts a joint crossing at a point of the surface and the courses along a direction."""
    at = core.placement_of(element)
    own = face.turn - math.radians(at.angle) - (math.pi / 2 if face.pattern.across else 0.0)
    c, s = math.cos(own), math.sin(own)
    corner = face.start - np.array(((c, -s), (s, c))) @ (np.array((at.u, at.v)) / 1000)
    u, v = np.array(((c, s), (-s, c))) @ (start - corner) * 1000
    angle = math.degrees(turn - own - (math.pi / 2 if face.pattern.across else 0.0))
    return core.Placement(round(float(u), 3), round(float(v), 3), round((angle + 180.0) % 360.0 - 180.0, 4))
