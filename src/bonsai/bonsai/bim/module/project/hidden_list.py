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

"""What is hidden, at the bottom right of every 3D view, each line with a cross that shows it again (diana-bonsai-fork).

Three things can be on the list: objects and classes hidden in this model (here), clipping planes, and what is hidden or
isolated in the linked models (link_visibility.py, described by query_overlay.py, which also draws the list).

What was hidden here is remembered in the scene, so it follows undo and is saved with the file. A line goes away by
itself when its objects are shown in another way, for example with Blender's Alt+H.
"""

import json

import bpy
import ifcopenshell.util.element

import bonsai.tool as tool

PROP = "fork_hidden_here"
QUERIED = "fork_queried_here"  # GlobalId of the element of this model that Query Object was used on
MOST = 8  # lines for this model, before the rest share one line

rows: dict[int, list[tuple]] = {}  # region: [(x0, y0, x1, y1, action)], filled where the list is drawn
tops: dict[int, float] = {}  # region: the upper edge of the list, 0 without one; the card at the right lies above it
hover: tuple | None = None


# --- this model ------------------------------------------------------------------------------------------------


def _object(guid: str) -> bpy.types.Object | None:
    try:
        obj = tool.Ifc.get_object(tool.Ifc.get().by_guid(guid))
    except RuntimeError:  # the element has been deleted
        return None
    return obj if isinstance(obj, bpy.types.Object) and obj.name in bpy.context.view_layer.objects else None


def _records(scene) -> list[dict]:
    """[{"text", "guids"}], oldest first."""
    try:
        return json.loads(getattr(scene, PROP) or "[]")
    except ValueError:
        return []


def _still_hidden(record: dict) -> bool:
    return any((obj := _object(guid)) and obj.hide_get() for guid in record["guids"][:50])


def _hide(context, elements, text: str, isolated=False) -> int:
    """Only what is visible now is hidden and remembered: the cross must not show more than this hid."""
    guids = []
    for element in elements:
        obj = tool.Ifc.get_object(element)
        if not isinstance(obj, bpy.types.Object) or obj.name not in context.view_layer.objects or obj.hide_get():
            continue
        obj.select_set(False)
        obj.hide_set(True)
        guids.append(element.GlobalId)
    if guids:
        kept = [r for r in _records(context.scene) if _still_hidden(r)]
        setattr(context.scene, PROP, json.dumps([*kept, {"text": text, "guids": guids, "isolated": isolated}]))
        _changed(context)
    return len(guids)


def hide_element(context, element) -> int:
    """With its parts, and the doors and windows in it."""
    parts = ifcopenshell.util.element.get_decomposition(element)
    return _hide(context, [element, *parts], f"Hidden: {element.is_a()} {element.Name or element.GlobalId}")


def hide_elements(context, elements, what: str) -> int:
    parts = [p for e in elements for p in (e, *ifcopenshell.util.element.get_decomposition(e))]
    return _hide(context, list({p.id(): p for p in parts}.values()), f"Hidden: {what}")


def hide_class(context, ifc_class: str) -> int:
    """Every element of exactly this class in this model, with its parts; doors in the walls stay, as in the links."""
    elements = {e.id(): e for e in tool.Ifc.get().by_type(ifc_class, include_subtypes=False)}
    count = len(elements)
    for element in list(elements.values()):
        elements.update({p.id(): p for p in ifcopenshell.util.element.get_parts(element) or ()})
    return _hide(context, elements.values(), f"Hidden: {ifc_class} (all {count})")


def isolate(context, keep, what: str) -> int:
    """Only these elements, with their parts, stay visible in this model. Drawings, grids and storeys are left alone."""
    kept = {e.id() for e in keep}
    for element in keep:
        kept |= {e.id() for e in ifcopenshell.util.element.get_decomposition(element)}
        while element := ifcopenshell.util.element.get_aggregate(element):  # what it is a part of
            kept.add(element.id())
    elements = tool.Ifc.get().by_type("IfcElement") + tool.Ifc.get().by_type("IfcSpace")
    return _hide(context, [e for e in elements if e.id() not in kept], f"Isolated: {what}", isolated=True)


def show_all(context) -> None:
    _show(context, [guid for r in _records(context.scene) for guid in r["guids"]])
    _changed(context)


def queried(scene) -> str:
    return getattr(scene, QUERIED, "")


def queried_element(context):
    """The element of this model that Query Object was used on, unless it has been deleted since."""
    guid = queried(context.scene)
    return tool.Ifc.get().by_guid(guid) if guid and tool.Ifc.get() and _object(guid) else None


def query(context, obj: bpy.types.Object | None) -> None:
    """Its text shows at the bottom left, and it is selected, so that every other tool can go on with it."""
    if guid := queried(context.scene):
        setattr(context.scene, QUERIED, "")
        if before := _object(guid):
            before.select_set(False)
    if obj is not None:
        setattr(context.scene, QUERIED, tool.Ifc.get_entity(obj).GlobalId)
        for selected in context.selected_objects:
            selected.select_set(False)
        tool.Blender.set_active_object(obj)


def _show(context, guids) -> None:
    for guid in guids:
        if obj := _object(guid):
            obj.hide_set(False)
    gone = set(guids)
    setattr(context.scene, PROP, json.dumps([r for r in _records(context.scene) if not gone.issuperset(r["guids"])]))


def _changed(context) -> None:
    from . import visibility_why

    visibility_why.invalidate()
    for window in context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


# --- the list --------------------------------------------------------------------------------------------------


def lines(context, colour, blue) -> list[tuple]:
    """(colour, text, tail, action) for this model and the clipping planes."""
    found = []
    if tool.Ifc.get():
        hidden = [r for r in _records(context.scene) if _still_hidden(r)]
        found = [(blue if r.get("isolated") else colour, r["text"], "", ("here", tuple(r["guids"]))) for r in hidden]
        if len(found) > MOST:
            rest = tuple(guid for r in hidden[MOST - 1 :] for guid in r["guids"])
            found[MOST - 1 :] = [(colour, f"Hidden: + {len(hidden) - MOST + 1} more", "", ("here", rest))]
    planes = [p.obj for p in tool.Project.get_project_props().clipping_planes if p.obj]
    planes = [obj for obj in planes if obj.name in context.scene.objects]
    for i, obj in enumerate(planes, 1):
        found.append((colour, f"Clipping Plane {i}" if len(planes) > 1 else "Clipping Plane", "", ("plane", obj.name)))
    return found


def show_again(context, action: tuple) -> None:
    from . import link_visibility

    what = action[0]
    if what == "here":
        _show(context, action[1])
    elif what == "plane":
        _remove_plane(action[1])
    elif what == "link":
        link_visibility.show_elements(context, action[1])
    elif what == "isolation":
        link_visibility.end_isolation(context)
    _changed(context)


def _remove_plane(name: str) -> None:
    from . import operator

    planes = tool.Project.get_project_props().clipping_planes
    for i in reversed(range(len(planes))):
        if planes[i].obj is None or planes[i].obj.name == name:
            planes.remove(i)
    if obj := bpy.data.objects.get(name):
        mesh = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if mesh and not mesh.users:
            bpy.data.meshes.remove(mesh)
    if not operator.RefreshClippingPlanes.is_running:  # it is what takes the cut away
        bpy.ops.bim.refresh_clipping_planes("INVOKE_DEFAULT")


# --- Blender's side --------------------------------------------------------------------------------------------


def _at(context, x: float, y: float) -> tuple | None:
    for x0, y0, x1, y1, action in rows.get(context.region.as_pointer(), ()) if context.region else ():
        if x0 <= x <= x1 and y0 <= y <= y1:
            return action
    return None


class HiddenList(bpy.types.Gizmo):
    """Takes the mouse on the list only; the list itself is drawn with the other texts of the view."""

    bl_idname = "BIM_GT_fork_hidden_list"

    def draw(self, context):
        pass

    def test_select(self, context, location):
        global hover
        from bonsai.bim.module.simple import overlay

        before, hover = hover, None if overlay.is_drawing(context) else _at(context, *location)
        if hover != before:
            context.region.tag_redraw()
        return 0 if hover else -1


class HiddenListGroup(bpy.types.GizmoGroup):
    bl_idname = "BIM_GGT_fork_hidden_list"
    bl_label = "Hidden"
    bl_space_type = "VIEW_3D"
    bl_region_type = "WINDOW"
    bl_options = {"PERSISTENT", "SCALE"}

    def setup(self, context):
        gizmo = self.gizmos.new(HiddenList.bl_idname)
        gizmo.target_set_operator("bim.fork_show_again")


class ShowAgain(bpy.types.Operator):
    bl_idname = "bim.fork_show_again"
    bl_label = "Show Again"
    bl_options = {"INTERNAL", "UNDO"}

    @classmethod
    def description(cls, context, properties):
        what = hover[0] if hover else ""
        return {
            "plane": "Delete this clipping plane",
            "isolation": "Show the rest of the linked model again",
        }.get(what, "Show this again")

    def invoke(self, context, event):
        if not hover:
            return {"PASS_THROUGH"}
        self.action = hover
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        global hover
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            if _at(context, event.mouse_region_x, event.mouse_region_y) != self.action:
                return {"CANCELLED"}  # slid off: changed their mind
            hover = None
            show_again(context, self.action)
            return {"FINISHED"}
        if event.type in {"ESC", "RIGHTMOUSE", "WINDOW_DEACTIVATE"}:
            return {"CANCELLED"}
        return {"RUNNING_MODAL"}


classes = (ShowAgain, HiddenList, HiddenListGroup)


def register() -> None:
    for name in (PROP, QUERIED):
        setattr(bpy.types.Scene, name, bpy.props.StringProperty(options={"HIDDEN"}))


def unregister() -> None:
    global hover
    hover = None
    rows.clear()
    tops.clear()
    for name in (PROP, QUERIED):
        delattr(bpy.types.Scene, name)
