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

"""The standard look of our drawings (fork, 2027-01-02).

Everything that decides how a working drawing looks on paper, in one place: the pens, the letters (Liberation Sans, see
drawing/drawing_font.py), the dimensions with figures of 2.5 mm, the fire boundaries, the dashed line between open rooms, stairs drawn whole, the colours of studs, insulation and plywood, and how
doors, windows, rooms and walls are marked. A project gets it with its first drawing, written into its file, so that it
looks the same on every computer. A project that already has drawings keeps its look until somebody chooses "Standard
Look" in the drawing's look menu; whatever is changed afterwards, in the windows for lines, colours and tags, holds."""

from __future__ import annotations

import json
import re

import bpy
import ifcopenshell.util.element

import bonsai.tool as tool
from bonsai.bim.module.cad2 import fire_lines, plot_styles, room_lines, whole_stairs
from bonsai.bim.module.drawing import dimension_style, drawing_font

PROP = "Standard"  # in EPset_DrawingLayerStyles on the project
PENS = {  # office pen per kind of line, where it is not the usual one
    "IfcWallExternal-cut": 1,
    "IfcWallExternalLoadBearing-cut": 1,
    "IfcWallLoadBearing-cut": 1,
    "IfcWall-cut": 4,
    "IfcSlab-cut": 1,
    "IfcColumn-cut": 7,
    "IfcStairFlight-cut": 1,
    "IfcRailing-cut": 1,
    "IfcRailing-projection": 141,
    "IfcCurtainWall-cut": 141,
    "IfcWindow-cut": 4,
    "IfcElectricAppliance-projection": 141,
    "IfcTransportElement-projection": 141,
}
FIRE, FIRE_PAST = 0.5, True
# what a drawing's tags are like until something else is chosen for it, see simple/tags.py
TAGS = {
    "doors": True,
    "rooms": True,
    "apartments": True,
    "walls": True,
    "fire": True,
    "own": False,
    "hinge": True,
    "large": True,
    "numbers": "STORAGE",
    "decimals": True,
    "lines": True,
    "fire_walls": False,
}
STUDS = ("regel", "reglar", "stud", "träsyll", "framing")
WOOL = ("mineralull", "stenull", "glasull", "isoler", "insul", "wool")
STEEL = ("stål", "steel", "metal")
WOOD = ("trä", "wood", "timber")
BOARDS = ("plywood", "osb")


def colour_of(name: str) -> str | None:
    """What a layer of this material is filled with where it is cut. Insulation alone, and studs that are not said to be
    of steel or wood, are left white: a facade would otherwise be one large field of colour."""
    name = (name or "").casefold()
    has = lambda words: any(w in name for w in words)
    if has(BOARDS):
        return "#00ff40"
    if not has(STUDS):
        return None
    if has(WOOL):
        return "#fdefde" if re.search(r"(?<!\d)45(?!\d)", name) else "#ffff80"
    return "#c0c0c0" if has(STEEL) else "#fdefde" if has(WOOD) else None


def _stored(file) -> dict:
    projects = file.by_type("IfcProject") if file else []
    return (ifcopenshell.util.element.get_pset(projects[0], fire_lines.PSET) or {}) if projects else {}


def is_on(file) -> bool:
    """The project follows the standard: materials and tags that nobody has chosen for look as it says."""
    return bool(_stored(file).get(PROP))


def is_as_said(file) -> bool:
    """Nothing has been changed since."""
    from bonsai.bim.module.drawing.operator import stored_layer_styles

    if not is_on(file):
        return False
    styles = stored_layer_styles(file) or {}
    return (
        all(styles.get(k, {}).get("dxf_color") == aci and styles[k].get("visible", True) for k, aci in PENS.items())
        and dimension_style.now() == dimension_style.LARGE
        and fire_lines.looks() == (FIRE, FIRE_PAST)
        and room_lines.shown()
        and whole_stairs.shown()
    )


def apply(file) -> None:
    """Call from a tool.Ifc.Operator. Layers that the standard says nothing about keep what they have."""
    from bonsai.bim.module.drawing.operator import stored_layer_styles

    styles = dict(stored_layer_styles(file) or {})
    for layer, aci in PENS.items():
        colour, weight = plot_styles.resolve(aci, 0.25)
        styles[layer] = {"svg_fill": "", "dxf_layer_name": "", "linetype": "CONTINUOUS"} | styles.get(layer, {})
        styles[layer] |= {"visible": True, "svg_color": colour, "dxf_color": aci, "line_weight": weight}
    fire_lines.edit_project(
        {
            PROP: True,
            "LayerStyles": json.dumps(styles),
            fire_lines.WEIGHT_PROP: FIRE,
            fire_lines.PAST_PROP: FIRE_PAST,
            room_lines.PROP: True,
            whole_stairs.PROP: True,
        }
    )
    dimension_style.set_style(dimension_style.LARGE)
    drawing_font.forget()
    bpy.ops.bim.load_layer_styles_from_ifc()


def with_the_first(file, drawing) -> bool:
    """A project's first drawing brings the standard with it, unless somebody has chosen a look already."""
    others = any(a.ObjectType == "DRAWING" and a != drawing for a in file.by_type("IfcAnnotation"))
    if others or _stored(file) or len(tool.Drawing.get_document_props().layer_styles):
        return False
    apply(file)
    return True


class StandardLook(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_drawing_standard"
    bl_label = "Standard Look"
    bl_description = (
        "Our usual pens, letters, dimensions, fire boundaries and layer colours, in every drawing of the project. The open "
        "drawing is drawn again, the others when they are updated next. Tags already placed stay as they are"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def _execute(self, context):
        from bonsai.bim.module.cad2.layer_colours import LayerColours
        from bonsai.bim.module.drawing_publish import publish

        apply(tool.Ifc.get())
        if (drawing := LayerColours._drawing(context)) is not None:
            if error := publish.rebuild_drawing(context, drawing):
                self.report({"ERROR"}, f"{drawing.Name} could not be drawn: {error}")
        return {"FINISHED"}


CLASSES_TO_REGISTER = (StandardLook,)
