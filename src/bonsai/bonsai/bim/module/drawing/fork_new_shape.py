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
"""What is placed while a drawing is open is shown as that drawing shows it, at once: a door with its swing in a plan.
Before, the swing came when the drawing was opened the next time (fork)."""

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.representation
import ifcopenshell.util.shape
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.file_token import file_token


def shape_for(drawing: ifcopenshell.entity_instance, element: ifcopenshell.entity_instance):
    """The shape this drawing shows of the element, or None if it is shown already (or there is none)."""
    from bonsai.bim.module.cad2 import drawing_trim

    obj = tool.Ifc.get_object(element)
    if obj is None:
        return None
    resolve = ifcopenshell.util.representation.resolve_representation
    shown = tool.Geometry.get_active_representation(obj)
    trim_contexts = drawing_trim.linework_trim_contexts(tool.Ifc.get(), drawing)
    if trim := drawing_trim.trim_representation(element, trim_contexts):
        return None if shown and shown.ContextOfItems.id() in trim_contexts else resolve(trim)
    now = tool.Geometry.get_subcontext_parameters(shown.ContextOfItems) if shown else None
    for subcontext in tool.Drawing.get_drawing_subcontexts(tool.Drawing.get_drawing_target_view(drawing)):
        if subcontext == now:
            return None
        if shape := ifcopenshell.util.representation.get_representation(element, *subcontext):
            return resolve(shape)
    return None


def show(context, element: ifcopenshell.entity_instance) -> None:
    """Show a new element as the open drawing does."""
    view = context.region_data
    if view is None or view.view_perspective != "CAMERA" or not context.scene.camera:
        return
    drawing = tool.Ifc.get_entity(context.scene.camera)
    if drawing is None or not drawing.is_a("IfcAnnotation"):
        return
    if (shape := shape_for(drawing, element)) is None:
        return
    if (mesh := tool.Geometry.get_representation_data(shape)) is not None:  # another of its type shows it already
        obj = tool.Ifc.get_object(element)
        tool.Geometry.change_object_data(obj, mesh, is_global=False)
        tool.Geometry.record_object_materials(obj)
    else:
        tool.Geometry.reimport_elements_batch({element.id(): shape})


def has_shape(obj, representation: ifcopenshell.entity_instance) -> bool:
    """Does the object show this already? Then it need not be made again, for this one and all others of its type."""
    shown = tool.Geometry.get_active_representation(obj)
    wanted = ifcopenshell.util.representation.resolve_representation(representation)
    return shown is not None and shown.id() == wanted.id()


_lines: dict[tuple, dict[str, list] | None] = {}


def lines(element_type: ifcopenshell.entity_instance, subcontexts) -> dict[str, list] | None:
    """The flat symbol a drawing shows of this type, for the preview at the mouse. None if it has none.

    It is made from the IFC file. Before, the preview gave the type itself another shape while the picture was being
    drawn, and Blender crashed when that shape was in use for a thumbnail just then."""
    shape = None
    for subcontext in subcontexts:
        if shape := ifcopenshell.util.representation.get_representation(element_type, *subcontext):
            break
    if shape is None or shape.ContextOfItems.ContextType != "Plan":
        return None
    shape = ifcopenshell.util.representation.resolve_representation(shape)
    key = (file_token(tool.Ifc.get()), shape.id())
    if key not in _lines:
        if len(_lines) > 200:
            _lines.clear()
        settings = ifcopenshell.geom.settings()
        settings.set("dimensionality", ifcopenshell.ifcopenshell_wrapper.CURVES_SURFACES_AND_SOLIDS)
        try:
            made = ifcopenshell.geom.create_shape(settings, shape)
        except RuntimeError:
            made = None
        _lines[key] = made and {
            "raw_verts": [Vector(v) for v in ifcopenshell.util.shape.get_vertices(made).tolist()],
            "edges": [tuple(e) for e in ifcopenshell.util.shape.get_edges(made).tolist()],
        }
    return _lines[key]
