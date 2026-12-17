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

# This file was generated with the assistance of an AI coding tool.
"""Link colours = opened-IFC colours (diana-bonsai-fork, Martin 2026-12-17).

A link cache used to give each material only a Solid colour (the geometry iterator's diffuse, which is the
SurfaceColour multiplied by the DiffuseColour) and left the node Base Color at Blender's default light grey. So
a linked IFC showed white-ish in Material Preview / Rendered, while the same IFC opened in Bonsai showed its
colours. Martin's decision: link generation does exactly what opening the IFC does for the colour.

So a link material now gets, from the IfcSurfaceStyle the iterator names (read only, the IFC is never written):
- Solid colour (diffuse_color): SurfaceColour + alpha, as tool/loader.py create_surface_style_shading does.
- Base Color: for an IfcSurfaceStyleRendering (PHYSICAL / NOTDEFINED / FLAT) the one Diffuse rule,
  bim/module/style/surface_diffuse.base_colour (white or missing Diffuse -> SurfaceColour, a deliberate colour
  is kept, a factor scales the SurfaceColour); for shading-only styles and other reflectance methods the
  SurfaceColour, as tool/style.py switch_shading shows them.
- Alpha (node input) = 1 - Transparency, and blended drawing when transparent, as opening does.
Elements without a style keep Blender's default grey; a style we cannot read keeps the iterator's colour.

Old caches rebuild once: CACHE_KEY / RULE_VERSION go into <ifc>.cache.json (project/operator.py link_ifc).
"""

from __future__ import annotations

import os
from typing import Optional

import bpy

CACHE_KEY = "colour_rule"  # key in <ifc>.cache.json
RULE_VERSION = 1  # bump when the link colour rule changes, so existing caches rebuild once

DEFAULT_GREY = (0.8, 0.8, 0.8, 1.0)  # Blender's default material, as link caches always used for unstyled
NO_MATERIAL = (1.0, 1.0, 1.0, 1.0, 0.8, 0.8, 0.8, 1.0)  # faces without a material (Solid white, node default)
UNSTYLED = DEFAULT_GREY + DEFAULT_GREY
_PBR_METHODS = ("PHYSICAL", "NOTDEFINED", "FLAT")


def cache_is_current(data: dict, json_path=None, blend_path=None) -> bool:
    """data: the link's .cache.json. False for caches made before this rule (rebuild once).
    The cache worker writes .cache.json at the start and the .cache.blend at the end. If a rebuild fails or is
    killed, the old .cache.blend stays but the json already carries the new stamp; so the stamp only counts when
    the .cache.blend is not older than the json (a successful build always saves the blend after the json)."""
    if data.get(CACHE_KEY) != RULE_VERSION:
        return False
    if json_path is not None and blend_path is not None:
        try:
            return os.path.getmtime(blend_path) >= os.path.getmtime(json_path)
        except OSError:
            return False
    return True


class LinkColours:
    """Colours of the iterator's materials for one IFC file. colours(material) -> 8 floats:
    Solid RGBA then Base Color RGBA. Cached per style, so big links read each style once."""

    def __init__(self, ifc_file):
        self.file = ifc_file
        self._by_style: dict[int, tuple] = {}

    def colours(self, material) -> tuple:
        style_id = material.instance_id()
        if not style_id:
            return UNSTYLED
        result = self._by_style.get(style_id)
        if result is None:
            try:
                result = self._from_ifc(style_id)
            except Exception as error:  # a style we can't read: keep the iterator's colour, never fail the cache
                print(f"[Bonsai] link colour: style #{style_id} unread ({error}), using the iterator colour")
                result = None
            if result is None:
                result = _iterator_colours(material)
            self._by_style[style_id] = result
        return result

    def _from_ifc(self, style_id: int) -> Optional[tuple]:
        from bonsai import tool

        style = self.file.by_id(style_id)
        if style.is_a("IfcSurfaceStyle"):
            items = list(style.Styles or [])
        else:
            items = [style]
        # Same choice as tool/style.py switch_shading: a Rendering wins over a plain Shading.
        rendering = next((i for i in items if i.is_a("IfcSurfaceStyleRendering")), None)
        shading = rendering or next((i for i in items if i.is_a() == "IfcSurfaceStyleShading"), None)
        if shading is None:
            return None
        d = tool.Loader.surface_style_to_dict(shading)
        surface = d.get("SurfaceColour")
        if not surface:
            return None
        alpha = 1.0 - (d.get("Transparency") or 0.0)
        solid = tuple(surface) + (alpha,)
        base = tuple(surface)
        if rendering is not None and d.get("ReflectanceMethod") in _PBR_METHODS:
            from bonsai.bim.module.style import surface_diffuse

            rule = surface_diffuse.base_colour(d)
            base = tuple(rule) if rule is not None else DEFAULT_GREY[:3]
        return tuple(float(c) for c in solid + base + (alpha,))


def _iterator_colours(material) -> tuple:
    alpha = 1.0
    if material.has_transparency and material.transparency > 0:
        alpha = 1.0 - material.transparency
    rgb = (material.diffuse.r(), material.diffuse.g(), material.diffuse.b())
    return tuple(float(c) for c in rgb + (alpha,) + rgb + (alpha,))


def material_name(colours) -> str:
    """Name for a per-geometry link material. The old name (Solid RGBA) when the Base Color is the same colour,
    so unchanged links keep their material names."""
    solid, base = tuple(colours[:4]), tuple(colours[4:8])
    name = f"{solid[0]}-{solid[1]}-{solid[2]}-{solid[3]}"
    if base[:3] != solid[:3]:
        name += f" base {base[0]:.4f}-{base[1]:.4f}-{base[2]:.4f}"
    return name


def apply(blender_material: bpy.types.Material, colours) -> None:
    """Give a new link material its Solid colour, Base Color and Alpha (colours as LinkColours.colours)."""
    solid, base = tuple(colours[:4]), tuple(colours[4:8])
    blender_material.diffuse_color = solid
    tree = blender_material.node_tree
    if tree is None:  # Blender 5 materials always have a tree; older builds may not
        return
    bsdf = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        return
    bsdf.inputs["Base Color"].default_value = base[:3] + (1.0,)
    bsdf.inputs["Alpha"].default_value = base[3]
    if base[3] < 1.0:
        blender_material.blend_method = "BLEND"  # as tool/loader.py does for a transparent style


def material_key(blender_material) -> Optional[tuple]:
    """Key for merging link materials (lean_links.py): Solid colour and Base Color, so two styles with the same
    Solid colour but different Base Colors stay apart."""
    if blender_material is None:
        return None
    key = tuple(round(float(c), 4) for c in blender_material.diffuse_color)
    tree = blender_material.node_tree
    bsdf = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None) if tree else None
    if bsdf is not None:
        key += tuple(round(float(c), 4) for c in bsdf.inputs["Base Color"].default_value[:3])
    return key
