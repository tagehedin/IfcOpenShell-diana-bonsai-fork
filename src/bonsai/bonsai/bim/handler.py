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
#
# This file was modified with the assistance of an AI coding tool.

import os
import weakref
from collections.abc import Callable
from math import pi
from typing import Union

import bpy
import ifcopenshell.api.owner.settings
import ifcopenshell.util.element
import ifcopenshell.util.representation
import ifcopenshell.util.unit
from bpy.app.handlers import persistent
from mathutils import Vector

import bonsai.bim
import bonsai.core.model as core_model
import bonsai.tool as tool
from bonsai.bim import rename_undo  # fork: batch 6
from bonsai.bim.decorator_cache import (
    install_decorator_cache_handlers,
    uninstall_decorator_cache_handlers,
)
from bonsai.bim.ifc import IfcStore
from bonsai.bim.module.aggregate.decorator import AggregateDecorator
from bonsai.bim.module.georeference.decorator import GeoreferenceDecorator
from bonsai.bim.module.model.array import (
    ArrayPreviewDecorator,
    ArraySelectionHighlightDecorator,
)
from bonsai.bim.module.model.data import AuthoringData
from bonsai.bim.module.model.decorator import (
    BendPreviewDecorator,
    BoundingBoxDecorator,
    DoorSwingReadonlyDecorator,
    MEPSegmentExtendPreviewDecorator,
    MEPSystemPathDecorator,
    SlabDirectionDecorator,
    WallAxisDecorator,
    WallFilletPreviewDecorator,
    WallSystemPathDecorator,
)
from bonsai.bim.module.model.wall import WallGizmoPreviewDecorator
from bonsai.bim.module.nest.decorator import NestDecorator
from bonsai.bim.module.spatial.decorator import GridDecorator
from bonsai.bim.module.structural.decorator import LoadsDecorator, show_loads_after_load
from bonsai.tool.spatial import install_geom_cache_handlers, uninstall_geom_cache_handlers

cwd = os.path.dirname(os.path.realpath(__file__))
global_subscription_owner = object()
# Separate owner for per-object msgbus subscriptions (name, active_material_index).
# Using a dedicated owner allows clearing all per-object subscriptions at once
# during undo/redo without affecting other global subscriptions.
object_subscription_owner = object()


def name_callback(obj: Union[bpy.types.Object, bpy.types.Material], data: str) -> None:
    try:
        obj.name
    except:
        # The object is invalid but somehow still has a callback.
        # This can occur during undo/redo when the Python wrapper is stale.
        return
    # Blender names are up to 63 UTF-8 bytes
    if len(bytes(obj.name, "utf-8")) >= 63:
        return

    if isinstance(obj, bpy.types.Material):
        props = tool.Style.get_material_style_props(obj)
        if ifc_definition_id := props.ifc_definition_id:
            if props.is_renaming:
                props.is_renaming = False
                return
            tool.Ifc.get().by_id(ifc_definition_id).Name = obj.name
            refresh_ui_data()
        return

    props = tool.Blender.get_object_bim_props(obj)
    if not props.ifc_definition_id:
        return

    if props.is_renaming:
        props.is_renaming = False
        return

    element = tool.Ifc.get().by_id(props.ifc_definition_id)
    if "/" in obj.name:
        object_name = obj.name
        element_name = obj.name.split("/", 1)[1]
    else:
        element_name = obj.name
        object_name = element.is_a() + f"/{element_name}"
        obj.name = object_name  # NOTE: doesn't trigger infinite recursion

    if element.is_a("IfcGridAxis"):
        element.AxisTag = object_name.split("/")[1]
        refresh_ui_data()

    if not element.is_a("IfcRoot"):
        return
    element.Name = element_name
    if props.collection:
        props.collection.name = object_name
    refresh_ui_data()


def active_object_callback():
    refresh_ui_data()
    update_bim_tool_props()
    update_spatial_tool_props()
    tool.Structural.follow_active_item_load()
    tool.Geometry.sync_item_positions()


def update_spatial_tool_props():
    """Sync ``BIMSpatialDecompositionProperties.space_height`` with the
    active object's height when it is an ``IfcSpace``, otherwise reset to
    the 3m default. Called from the msgbus active-object callback so Scene
    property writes happen outside ``draw()``."""
    obj = tool.Blender.get_active_object()
    props = tool.Spatial.get_spatial_props()
    if obj:
        element = tool.Ifc.get_entity(obj)
        if element and element.is_a("IfcSpace"):
            props.space_height = obj.dimensions.z
            return
    props.space_height = 3


def update_bim_tool_props():
    """Selection-driven BIM Tool sync: re-target user-intent enums
    (ifc_class, relating_type_id) AND refresh header values
    (extrusion_depth, length, x_angle) for the new active object."""
    ctx = _resolve_bim_tool_context()
    if ctx is None:
        return
    obj, current_tool, element = ctx

    props = tool.Model.get_model_props()
    aprops = tool.Drawing.get_annotation_props()
    TOOLS_TO_CLASSES_MAP = tool.Blender.get_tools_to_classes_map()
    is_annotation_tool = current_tool.idname == "bim.annotation_tool"
    if element.is_a("IfcTypeProduct") or element.is_a("IfcProduct"):
        element_type = ifcopenshell.util.element.get_type(element)
        if element_type:
            is_bim_tool = current_tool.idname == "bim.bim_tool"

            if is_annotation_tool and (object_type := tool.Drawing.get_annotation_type_object_type(element_type)):
                aprops.object_type = object_type
                try:
                    aprops.relating_type_id = str(element_type.id())
                except TypeError:
                    # EnumProperty items are rebuilt asynchronously when ifc_class changes;
                    # this assignment can race a stale item list. Skipping is harmless —
                    # the UI will resync on the next active_object_callback.
                    pass
                return

            if is_bim_tool:
                try:
                    props.ifc_class = element_type.is_a()
                except TypeError:
                    # ifc_class only lists element/space types present in the model, so an
                    # unsupported type (e.g. a raw IfcTypeProduct) or a stale item list mid-
                    # rebuild raises `enum "<class>" not found`. Skip rather than crash the
                    # handler — it re-fires on the next selection and the panel resyncs.
                    pass

            # Only assign when the target enum is the one that lists this type — otherwise
            # we hit `enum "<id>" not found in (...)` if the user selects an element of a
            # different class than the workspace tool was built for (e.g. selecting a wall
            # while the door tool is active).
            tool_class_match = TOOLS_TO_CLASSES_MAP.get(current_tool.idname) == element_type.is_a()
            bim_tool_class_match = is_bim_tool and props.ifc_class == element_type.is_a()
            if bim_tool_class_match or tool_class_match:
                try:
                    props.relating_type_id = str(element_type.id())
                except TypeError:
                    # Defensive: the enum item list can lag behind ifc_class assignment
                    # above. Skipping leaves the panel briefly out of sync rather than
                    # crashing the handler (which Blender re-fires on every selection).
                    pass

    if is_annotation_tool:
        return

    _read_headers_into_props(obj, element)


def refresh_bim_tool_headers():
    """Push the active IFC entity's current header float values
    (extrusion_depth, length, x_angle) into ``BIMModelProperties``.
    Enum-safe: never writes user-intent enum slots, which are owned by
    the selection callback."""
    ctx = _resolve_bim_tool_context()
    if ctx is None:
        return
    obj, current_tool, element = ctx
    if current_tool.idname not in tool.Blender.get_property_header_tools():
        return
    _read_headers_into_props(obj, element)


_tool_switch_owner = object()


def _on_tool_switch() -> None:
    """fork: an element selected first and the tool picked afterwards: the header still showed the storey and offset of
    the element before it, and its buttons would have moved this one there."""
    obj = tool.Blender.get_active_object()
    if obj is not None and tool.Ifc.get() and obj.select_get():
        refresh_bim_tool_headers()


def subscribe_to_tool_switch() -> None:
    bpy.msgbus.clear_by_owner(_tool_switch_owner)  # never two at once
    bpy.msgbus.subscribe_rna(
        key=(bpy.types.WorkSpace, "tools"), owner=_tool_switch_owner, args=(), notify=_on_tool_switch
    )


def _refresh_headers_after_undo() -> None:
    """fork: undo and redo also bring back the tool header's old numbers, which may belong to another element, and
    the active object does not change, so nothing read them again: "Set offset" would then have used the wrong one.
    A timer, because writing properties inside the undo handler is not safe."""

    def refresh() -> None:
        window = bpy.context.window or next(iter(bpy.context.window_manager.windows), None)
        if window is None or not tool.Ifc.get():
            return
        try:
            with bpy.context.temp_override(window=window):
                refresh_bim_tool_headers()
        except Exception as error:  # the header is only a display: never disturb an undo
            print(f"Tool header not refreshed after undo: {error!r}")
            return
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()

    # Right after an undo every object still reports the origin, until Blender has brought the scene up to date. Wait for
    # that instead of asking for it here: Blender was seen to crash twice in exactly that request (2026-12-24).
    if not bpy.app.background:
        bpy.app.timers.register(refresh, first_interval=0.1)


def _resolve_bim_tool_context():
    """Return ``(obj, current_tool, element)`` when an active BIM workspace
    tool sees a resolvable IFC element; ``None`` otherwise. Defensive
    against stripped operator contexts — a missing ``active_object`` /
    ``mode`` / ``workspace`` short-circuits to ``None`` instead of raising."""
    obj = tool.Blender.get_active_object()
    if not obj:
        return None
    mode = getattr(bpy.context, "mode", None)
    workspace = getattr(bpy.context, "workspace", None)
    if mode is None or workspace is None:
        return None
    current_tool = workspace.tools.from_space_view3d_mode(mode)
    if not current_tool or current_tool.idname not in tool.Blender.get_list_of_tools():
        return None
    element = tool.Ifc.get_entity(obj)
    if not element:
        return None
    return obj, current_tool, element


def _read_headers_into_props(obj, element):
    from bonsai.bim.module.model import value_live  # fork

    with value_live.by_bonsai():
        _read_headers(obj, element)


def _read_headers(obj, element):
    """Populate ``BIMModelProperties`` header values from the active
    object's IFC extrusion. Enum-safe: writes only header floats, never
    user-intent enum slots, so it is safe to call on the post-commit hook."""
    props = tool.Model.get_model_props()
    # Pre-select the element's current storey and compute live offset — applies to all element types,
    # so it runs before the extrusion early-returns (windows/doors have mapped bodies, no extrusion).
    if container := ifcopenshell.util.element.get_container(element):
        if container.is_a("IfcBuildingStorey"):
            from bonsai.bim.module.model.offset_live import get_offset_from_storey

            props.target_storey = str(container.id())
            # World Z, same as the "get" arrow: Block members are parented, so location.z is local.
            # Writing anything but the real offset here would look like a user edit to offset_live.
            props.wall_offset_from_level = get_offset_from_storey(obj)
    if getattr(element, "FillsVoids", None):
        from bonsai.bim.module.model.fill_inset import measure_inset

        if (inset := measure_inset(obj)) is not None:
            # the real value (to 0.01 mm, hiding float noise; within fill_inset's tolerance, so not an edit)
            props.fill_inset = round(inset, 5) + 0.0

    representation = ifcopenshell.util.representation.get_representation(element, "Model", "Body", "MODEL_VIEW")
    if not representation:
        return

    extrusion = tool.Model.get_extrusion(representation)
    if not extrusion:
        return

    def get_x_angle(extrusion: ifcopenshell.entity_instance) -> float:
        x, y, z = extrusion.ExtrudedDirection.DirectionRatios
        x_angle = Vector((0, 1)).angle_signed(Vector((y, z)))
        return x_angle

    si_conversion = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    if not AuthoringData.is_loaded:
        AuthoringData.load_again()  # fork

    from bonsai.bim.module.model import type_memory  # fork

    props = tool.Model.get_model_props()
    if AuthoringData.data["active_material_usage"] == "LAYER2":
        x_angle = get_x_angle(extrusion)
        axis = tool.Model.get_wall_axis(obj)["reference"]
        props.extrusion_depth = core_model.vertical_height_from_extrusion_depth(
            extrusion.Depth * si_conversion, x_angle
        )
        props.length = (axis[1] - axis[0]).length
        type_memory.remember_slope(x_angle)  # fork

    elif AuthoringData.data["active_material_usage"] == "LAYER3":
        x_angle = tool.Model.get_existing_x_angle(extrusion)  # fork: 11 degrees, not -169 for layers that run down
        x_angle = (x_angle + pi / 2) % pi - pi / 2
        type_memory.remember_slope(0 if tool.Cad.is_x(x_angle, 0, tolerance=0.001) else x_angle)

    elif AuthoringData.data["active_material_usage"] == "PROFILE":
        if abs(obj.matrix_world.col[2].z) < 0.5:  # fork: a beam's length must not become the next wall's height
            type_memory.remember_height(extrusion.Depth * si_conversion)
        props.extrusion_depth = extrusion.Depth * si_conversion


def active_material_index_callback(obj, data):
    from bonsai.bim.module.style.data import BlenderMaterialStyleData

    # Simple UI for showing whether blender material is linked to IFC style,
    # no need to update the entire UI.
    BlenderMaterialStyleData.is_loaded = False


# fork: perf rank 5 - active_material_index is watched with ONE type-level subscription instead of one per IFC
# object. The callback ignores which object changed (it only marks the material/style UI data stale), so the
# behaviour is the same; Blender's msgbus cost grows with the number of subscriptions on the same property, so
# rebuild_element_maps on Ctrl+Z / redo went from 490 to 250 ms on a 6,100-object model (A-40, 2026-12-16).
_ami_type_subscribed = False
_ami_owner = object()  # own owner, so a file load can drop exactly this subscription


def subscribe_active_material_index() -> None:
    global _ami_type_subscribed
    if _ami_type_subscribed:
        return
    bpy.msgbus.clear_by_owner(_ami_owner)  # never two at once
    bpy.msgbus.subscribe_rna(
        key=(bpy.types.Object, "active_material_index"),
        owner=_ami_owner,
        args=(None, "active_material_index"),
        notify=active_material_index_callback,
        options={"PERSISTENT"},
    )
    _ami_type_subscribed = True


def reset_active_material_index_subscription() -> None:
    """Drop the type-level subscription; the next setup_listeners adds it again. Called on undo/redo (with the
    per-object ones) and on every file load, where Blender may have cleared the message bus already."""
    global _ami_type_subscribed
    bpy.msgbus.clear_by_owner(_ami_owner)
    _ami_type_subscribed = False


def clear_object_subscriptions() -> None:
    """Clear every per-object subscription (and the type-level one, re-added on the next setup_listeners)."""
    bpy.msgbus.clear_by_owner(object_subscription_owner)
    reset_active_material_index_subscription()
    reset_name_subscription()  # fork: perf round 2


# fork: perf round 2 - renames of IFC objects and style materials are watched with ONE type-level subscription per
# type (Object.name, Material.name) instead of one subscription per object. Subscribing 6,000+ objects one by one
# (and clearing them again) cost ~180 ms on every Ctrl+Z / redo on A-40. A type-level notification does not say
# which object was renamed, so every linked object's last seen name is remembered (setup_listeners ->
# remember_name) and _names_changed compares: an object whose name differs, or whose is_renaming flag is set (Bonsai
# renamed it itself; the per-object callback always cleared that flag), goes through the same name_callback as
# before. Blender delivers msgbus notifications after the operator/event, coalesced, exactly as before.
_name_type_subscribed = False
_name_owner = object()
_name_snapshot: dict[int, str] = {}  # obj.as_pointer() -> name when last seen


def remember_name(obj: Union[bpy.types.Object, bpy.types.Material, None]) -> None:
    # None or a removed object is tolerated, as the old per-object subscribe_to did (IFC redo can relink a name
    # that no longer exists)
    try:
        _name_snapshot[obj.as_pointer()] = obj.name
    except (ReferenceError, AttributeError):
        pass


def subscribe_names() -> None:
    global _name_type_subscribed
    if _name_type_subscribed:
        return
    bpy.msgbus.clear_by_owner(_name_owner)  # never two at once
    for id_type in (bpy.types.Object, bpy.types.Material):
        bpy.msgbus.subscribe_rna(
            key=(id_type, "name"), owner=_name_owner, args=(), notify=_names_changed, options={"PERSISTENT"}
        )
    _name_type_subscribed = True


def reset_name_subscription() -> None:
    """Drop the type-level name subscriptions and the remembered names; the next setup_listeners adds them again."""
    global _name_type_subscribed
    bpy.msgbus.clear_by_owner(_name_owner)
    _name_type_subscribed = False
    _name_snapshot.clear()


def _names_changed(*args) -> None:
    for obj in list(IfcStore.id_map.values()):
        try:
            key = obj.as_pointer()
            name = obj.name
        except (ReferenceError, AttributeError):  # removed since it was linked
            continue
        old = _name_snapshot.get(key)
        if old is None:
            continue  # never had a listener (the per-object code would not have called back either)
        if old == name:
            if isinstance(obj, bpy.types.Material):
                flagged = tool.Style.get_material_style_props(obj).is_renaming
            else:
                flagged = tool.Blender.get_object_bim_props(obj).is_renaming
            if not flagged:
                continue
        # fork: batch 6 - remember which IFC value goes with which object name, so Ctrl+Z / redo can put it back
        element, attr, value_before = rename_undo.read_value(obj)
        try:
            name_callback(obj, "name")
            if attr and old is not None and old != name:
                value_after = getattr(element, attr, None)
                if value_after != value_before:
                    rename_undo.record(element, attr, old, value_before, obj.name, value_after, typed_obj_name=name)
        except Exception:
            # review: the per-object callbacks were independent; one broken object (e.g. its IFC element removed
            # behind Bonsai's back) must not stop the other renames from reaching the IFC, now or on every later one
            import traceback

            traceback.print_exc()
        try:
            _name_snapshot[key] = obj.name  # name_callback may have renamed it (adds the IfcClass/ prefix)
        except ReferenceError:
            pass


def subscribe_to(obj: bpy.types.ID, data_path: str, callback: Callable[[bpy.types.ID, str], None]):
    try:
        subscribe_to = obj.path_resolve(data_path, False)
    except:
        return
    bpy.msgbus.subscribe_rna(
        key=subscribe_to,
        owner=object_subscription_owner,
        args=(
            obj,
            data_path,
        ),
        notify=callback,
        options={
            "PERSISTENT",
        },
    )


def refresh_ui_data():
    """Refresh cached UI data.

    Note that calling non-ifc-operators by itself doesn't refresh the UI data
    and it need to be refreshed manually if needed.
    """
    import bonsai.bim.ui
    from bonsai.bim import modules

    bonsai.bim.ui.refresh()

    for name, value in modules.items():
        try:
            getattr(value, "data").refresh()
        except AttributeError:
            pass

        # TODO: deprecate prop purge functions and refactor into data classes.
        try:
            getattr(value, "prop").purge()
        except AttributeError:
            pass

    tool.Ifc.notify_listeners()

    if isinstance(ifc_file := tool.Ifc.get(), ifcopenshell.sqlite):
        ifc_file.clear_cache()

    if tool.Web.get_web_props().is_connected:
        tool.Web.send_webui_data()


_just_read = None  # fork: the IFC that load_post read for the .blend being opened


@persistent
def loadIfcStore(scene: bpy.types.Scene) -> None:
    global _just_read
    reset_active_material_index_subscription()  # fork: perf rank 5 - re-subscribed by relink below / next link
    reset_name_subscription()  # fork: perf round 2 - same for the type-level name subscriptions
    rename_undo.clear()  # fork: batch 6 - renames remembered for undo belong to the previous file
    from bonsai.bim import ifc_location

    # fork: load_post had to read the IFC already; a large one took twice as long to open
    if _just_read is None or IfcStore.file is not _just_read or IfcStore.path != ifc_location.stored_path():
        IfcStore.purge()
    _just_read = None
    refresh_ui_data()
    if not tool.Ifc.get():
        tool.Autosave.cancel_timer()
        return
    tool.Ifc.schema()
    IfcStore.relink_all_objects()
    tool.Autosave.reset_timer()


@persistent
def undo_post(scene: bpy.types.Scene) -> None:
    props = tool.Blender.get_bim_props()
    if IfcStore.last_transaction != props.last_transaction:
        IfcStore.last_transaction = props.last_transaction
        IfcStore.undo(until_key=props.last_transaction)
        refresh_ui_data()
    tool.Ifc.rebuild_element_maps()
    from bonsai.bim.module.spatial import storey_field

    storey_field.sync_after_undo()  # fork: heights typed in the spatial panel
    if rename_undo.sync_after_undo():  # fork: batch 6 - plain renames are Blender-only steps; bring the IFC along
        refresh_ui_data()
    _refresh_headers_after_undo()


@persistent
def redo_post(scene: bpy.types.Scene) -> None:
    props = tool.Blender.get_bim_props()
    if IfcStore.last_transaction != props.last_transaction:
        IfcStore.last_transaction = props.last_transaction
        IfcStore.redo(until_key=props.last_transaction)
        refresh_ui_data()
    tool.Ifc.rebuild_element_maps()
    from bonsai.bim.module.spatial import storey_field

    storey_field.sync_after_undo()  # fork: heights typed in the spatial panel
    if rename_undo.sync_after_undo():  # fork: batch 6 - plain renames are Blender-only steps; bring the IFC along
        refresh_ui_data()
    _refresh_headers_after_undo()


# Cache is important as those entities will be retrieved very often,
# for every IfcOwnerHistory creation or update.
class SettingsCache:
    APPLICATION_ID: Union[int, None] = None
    USER_ID: Union[int, None] = None

    _file: Union[weakref.ReferenceType[ifcopenshell.file], None] = None

    @classmethod
    def get_file(cls) -> Union[ifcopenshell.file, None]:
        if cls._file is None:
            return None
        return cls._file()

    @classmethod
    def set_file(cls, file: ifcopenshell.file) -> None:
        cls._file = weakref.ref(file)


def get_application(ifc: ifcopenshell.file) -> ifcopenshell.entity_instance:
    if SettingsCache.get_file() is ifc and SettingsCache.APPLICATION_ID is not None:
        try:
            app = ifc.by_id(SettingsCache.APPLICATION_ID)
            return app
        except RuntimeError:
            pass

    # Use only main part from the version to avoid flooding advanced users projects with IfcApplications.
    version = tool.Blender.get_bonsai_version().split("-")[0]
    identifier = f"Bonsai-{version}"
    for element in ifc.by_type("IfcApplication"):
        if element.ApplicationIdentifier == identifier:
            return element
    application_developer = next((org for org in ifc.by_type("IfcOrganization") if org.Name == "IfcOpenShell"), None)
    application = ifcopenshell.api.owner.add_application(
        ifc,
        application_developer=application_developer,
        version=version,
        application_full_name="Bonsai",
        application_identifier=identifier,
    )
    SettingsCache.APPLICATION_ID = application.id()
    SettingsCache.set_file(ifc)
    return application


def get_user(ifc: ifcopenshell.file) -> Union[ifcopenshell.entity_instance, None]:
    # TODO: cache this for even faster application retrieval. It honestly makes a difference on long scripts.
    if SettingsCache.get_file() is ifc and SettingsCache.USER_ID is not None:
        try:
            user = ifc.by_id(SettingsCache.USER_ID)
            return user
        except RuntimeError:
            pass

    if pao := next(iter(ifc.by_type("IfcPersonAndOrganization")), None):
        SettingsCache.USER_ID = pao.id()
        SettingsCache.set_file(ifc)
        return pao
    elif ifc.schema == "IFC2X3":
        if (person := next(iter(ifc.by_type("IfcPerson")), None)) is None:
            person = ifcopenshell.api.owner.add_person(ifc)
        if (organization := next(iter(ifc.by_type("IfcOrganization")), None)) is None:
            organization = ifcopenshell.api.owner.add_organisation(ifc)
        pao = ifcopenshell.api.owner.add_person_and_organisation(ifc, person=person, organisation=organization)
        SettingsCache.USER_ID = pao.id()
        SettingsCache.set_file(ifc)
        return pao


def viewport_shading_changed_callback(area: bpy.types.Area) -> None:
    shading_type = area.spaces.active.shading.type
    tool.Style.restore_material_style_types(shading_type)
    if shading_type == "SOLID":
        area.spaces.active.shading.color_type = "MATERIAL"


def subscribe_to_viewport_shading_changes():
    """Subscribe to changes in viewport shading mode"""
    # NOTE: couldn't find a way to make it work for new areas too
    # it starts working for them after blender restart though
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type != "VIEW_3D":
                continue
            shading = area.spaces.active.shading
            key = shading.path_resolve("type", False)

            bpy.msgbus.subscribe_rna(
                key=key, owner=global_subscription_owner, args=(area,), notify=viewport_shading_changed_callback
            )


def _apply_save_file_invariants(scene: bpy.types.Scene) -> None:
    """Invariants enforced on every load_post: msgbus subscription, IFC owner
    settings, scene-bound caches, load-transient parametric state, and the
    multi-instance lock probe."""
    global global_subscription_owner
    active_object_key = bpy.types.LayerObjects, "active"
    bpy.msgbus.subscribe_rna(
        key=active_object_key, owner=global_subscription_owner, args=(), notify=active_object_callback
    )

    ifcopenshell.api.owner.settings.get_user = get_user
    ifcopenshell.api.owner.settings.get_application = get_application
    AuthoringData.type_thumbnails = {}

    tool.Parametric.on_load_post(scene)

    if tool.Ifc.get() and bpy.data.is_saved:
        props = tool.Blender.get_bim_props()
        props.has_blend_warning = True


def _apply_user_preferences() -> None:
    """User-preference-driven UI setup: toolbar, BIM workspace, viewport shading
    subscription, scene-panel hijack, tab layout, snap defaults."""
    preferences = tool.Blender.get_addon_preferences()
    if not preferences.should_setup_toolbar:
        tool.Blender.unregister_toolbar()

    if preferences.should_setup_workspace:
        if "BIM" in bpy.data.workspaces:
            # fork: a file that was saved in one of Simple's five tabs opens in its first one, the model
            if preferences.activate_workspace:
                now, simple = bpy.context.window.workspace, bpy.data.workspaces.get("Simple")
                saved_in_simple = now.get("fork_simple_mode") or now.name.startswith("Simple")
                if not saved_in_simple:
                    bpy.context.window.workspace = bpy.data.workspaces["BIM"]
                elif simple is not None and now.get("fork_simple_mode", "MODEL") != "MODEL":
                    bpy.context.window.workspace = simple
        else:
            bpy.ops.workspace.append_activate(idname="BIM", filepath=os.path.join(cwd, "data", "workspace.blend"))

    # After appending the workspace to ensure BIM viewport is affected.
    subscribe_to_viewport_shading_changes()
    subscribe_to_tool_switch()

    # To improve usability for new users, we hijack the scene properties
    # tab. We override default scene properties panels with our own poll
    # to hide them unless the user has chosen to view Blender properties.
    for panel in tool.Blender.get_scene_panels_list():
        if panel in bonsai.bim.original_scene_panels_polls:
            continue
        tool.Blender.override_scene_panel(panel)
    tool.Blender.setup_tabs()

    if tool.Ifc.get() and bpy.data.is_saved:
        props = tool.Blender.get_bim_props()
        ifc = tool.Ifc.get()
        current_timestamp = ifc.header.file_name.time_stamp if ifc.header.file_name else ""
        props.has_blend_warning = bool(props.ifc_timestamp and props.ifc_timestamp != current_timestamp)

    if preferences.should_use_snap and (scene := bpy.context.scene):
        # Snapping is off by default in Blender, but in BIM, it's more useful to be on
        scene.tool_settings.use_snap = True
        # Match default Bonsai snaps
        scene.tool_settings.snap_elements_base = {"EDGE", "EDGE_PERPENDICULAR", "VERTEX", "EDGE_MIDPOINT", "FACE"}

    tool.Blender.sync_old_preferences()


def _install_viewport_overlays() -> None:
    """Sync every Bonsai viewport decorator to its enabled state.

    Wrapped in uninstall/install of the decorator-cache bump handlers so a
    decorator's own install path doesn't double-bind to depsgraph_update_post
    via ``TokenCache`` instances created during their own ``install()``."""
    georeference_props = tool.Georeference.get_georeference_props()
    aggregate_props = tool.Aggregate.get_aggregate_props()
    nest_props = tool.Nest.get_nest_props()
    model_props = tool.Model.get_model_props()
    GeoreferenceDecorator.uninstall()
    AggregateDecorator.uninstall()
    GridDecorator.uninstall()
    NestDecorator.uninstall()
    WallAxisDecorator.uninstall()
    SlabDirectionDecorator.uninstall()
    MEPSystemPathDecorator.uninstall()
    WallSystemPathDecorator.uninstall()
    WallFilletPreviewDecorator.uninstall()
    BendPreviewDecorator.uninstall()
    MEPSegmentExtendPreviewDecorator.uninstall()
    WallGizmoPreviewDecorator.uninstall()
    DoorSwingReadonlyDecorator.uninstall()
    ArrayPreviewDecorator.uninstall()
    ArraySelectionHighlightDecorator.uninstall()
    LoadsDecorator.uninstall()
    LoadsDecorator.is_picking = False  # Loading a file ends running operators.
    uninstall_decorator_cache_handlers()
    uninstall_geom_cache_handlers()
    try:
        # Shown after the load handlers, as the IFC may not be loaded yet.
        if tool.Structural.get_structural_props().show_loads:
            bpy.app.timers.register(show_loads_after_load, first_interval=0.5)
        if georeference_props.should_visualise:
            GeoreferenceDecorator.install(bpy.context)
        if len(tool.Spatial.get_grid_props().grid_axes):  # fork: the axis tags were gone until the grid was edited
            GridDecorator.install(bpy.context)
        if aggregate_props.aggregate_decorator:
            AggregateDecorator.install(bpy.context)
        if nest_props.nest_decorator:
            NestDecorator.install(bpy.context)
        if model_props.show_wall_axis:
            WallAxisDecorator.install(bpy.context)
        if model_props.show_slab_direction:
            SlabDirectionDecorator.install(bpy.context)
        if model_props.show_paths:
            MEPSystemPathDecorator.install(bpy.context)
            WallSystemPathDecorator.install(bpy.context)
        if model_props.show_bounding_box:
            BoundingBoxDecorator.install(bpy.context)
        # Always-installed: draw() self-polls on Scene.BIMPreviewProperties.
        # wall_fillet.is_active, so installation has no cost when no preview
        # is open. No corresponding addon-preference toggle.
        WallFilletPreviewDecorator.install(bpy.context)
        # Always-installed siblings of WallFilletPreviewDecorator: each
        # self-polls on its own scene.BIMPreviewProperties subgroup or on
        # selection + hover gizmo state — zero cost when nothing is active.
        BendPreviewDecorator.install(bpy.context)
        MEPSegmentExtendPreviewDecorator.install(bpy.context)
        # Always-installed: draw_lines() self-polls on selection + hover state
        # for join / extend-to-wall / cursor-extend / cursor-split previews.
        # Free when no preview-eligible state is active.
        WallGizmoPreviewDecorator.install(bpy.context)
        # Always-installed: draw() self-polls on active object + IfcDoor +
        # parametric pset, so the cost is one bpy/IFC lookup per redraw when
        # nothing eligible is selected.
        DoorSwingReadonlyDecorator.install(bpy.context)
        # Always-installed: draw() self-polls on the active object's array
        # family membership, so installation has no cost when no array
        # element is selected.
        ArraySelectionHighlightDecorator.install(bpy.context)
        # Always-installed: draw() self-polls on props.is_editing — only
        # paints during an active array edit lifecycle.
        ArrayPreviewDecorator.install(bpy.context)
    finally:
        install_decorator_cache_handlers()
        install_geom_cache_handlers()


@persistent
def load_post(scene):
    """A .blend was opened. Never call this for another reason: it lets go of the open IFC (fork)."""
    global _just_read
    from bonsai.bim import ifc_location

    _just_read = None
    ifc_location.forget()
    IfcStore.purge()  # else the checks in set_up look at the IFC of the file that was open before
    set_up(scene)
    _just_read = IfcStore.file


def set_up(scene) -> None:
    """Also run once when Bonsai is switched on; a project may have been created by then."""
    from bonsai.bim import ifc_location

    ifc_location.on_blend_opened()  # fork: before anything asks for the IFC
    _apply_save_file_invariants(scene)
    from bonsai.bim.module.model import type_memory, value_live

    with value_live.by_bonsai():
        tool.Model.get_model_props().x_angle = 0  # fork: else new walls lean like the roof selected at the last save

    type_memory.forget_slope()
    _apply_user_preferences()
    _install_viewport_overlays()


@persistent
def save_pre(scene):
    ifc = tool.Ifc.get()
    if not ifc:
        return
    props = tool.Blender.get_bim_props()
    from bonsai.bim import ifc_location

    ifc_location.on_blend_saved(scene)  # fork: Blender passes the path it saves to
    props.ifc_timestamp = ifc.header.file_name.time_stamp if ifc.header.file_name else ""
