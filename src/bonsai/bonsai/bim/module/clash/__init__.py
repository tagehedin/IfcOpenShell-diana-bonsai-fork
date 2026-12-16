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

import bpy
from bpy.app.handlers import persistent

from . import decorator, history, operator, prop, rules_ops, ui, volume_jobs


@persistent
def _init_group_colors(dummy=None):
    from bonsai.bim.module.clash import storage
    from bonsai.bim.module.clash.prop import ensure_group_colors

    try:
        bpy.data.texts
    except AttributeError:
        # Restricted context during register(): do it as soon as Blender allows.
        bpy.app.timers.register(_init_group_colors, first_interval=0.1)
        return None
    # Files saved before clash data moved off the Scene: move it over first.
    storage.migrate_scene_clash_data()
    storage.migrate_layout()
    ensure_group_colors(storage.ensure_holder().BIMClashProperties)
    return None


@persistent
def _reload_icons_if_needed(dummy=None):
    import bonsai.bim as bim_mod

    if bim_mod.icons is not None:
        return
    import os

    icons_dir = os.path.join(os.path.dirname(bim_mod.__file__), "data", "icons")
    if not os.path.exists(icons_dir):
        return
    ip = bpy.utils.previews.new()
    for fn in os.listdir(icons_dir):
        if fn.endswith(".png"):
            ip.load(os.path.splitext(fn)[0], os.path.join(icons_dir, fn), "IMAGE")
    bim_mod.icons = ip
    if hasattr(bim_mod, "UIData"):
        bim_mod.UIData.is_loaded = False


classes = (
    operator.AddClashSet,
    operator.AddClashSource,
    operator.AddClashGroupClass,
    operator.AddClashSourceFromLink,
    operator.ToggleClashGroupPair,
    operator.SetClashGroupPairMode,
    operator.ExecuteBlenderClash,
    operator.ExecuteIfcClash,
    operator.ExportClashSets,
    operator.HideClash,
    operator.ImportClashSets,
    operator.LoadExecutedClash,
    operator.LoadSmartGroupsForActiveClashSet,
    operator.OpenClashView,
    operator.ReloadClashView,
    operator.RemoveClashSet,
    operator.RemoveClashSource,
    operator.RemoveClashGroupClass,
    operator.RemoveClashView,
    operator.SaveClashView,
    operator.SelectAllClashes,
    operator.SelectClash,
    operator.SelectClashListItem,
    operator.SelectClashSource,
    operator.SelectSmartGroup,
    operator.SmartClashGroup,
    prop.BIMGroupColor,
    prop.BIMLinkColorOverride,
    prop.BIMSavedViewPlane,
    prop.BIMSavedView,
    prop.ClashIntersectionVert,
    prop.ClashIntersectionTri,
    prop.Clash,
    prop.ClashSource,
    prop.ClashGroupRule,
    prop.ClashPairRule,
    prop.ClashIgnoreRule,  # fork: clash rules
    prop.SmartClashGroup,
    prop.ClashSet,
    prop.BIMClashProperties,
    ui.BIM_PT_ifcclash,
    ui.BIM_PT_saved_clash_views,
    ui.BIM_PT_saved_views_npanel,
    ui.BIM_UL_clashes,
    ui.BIM_UL_clash_sets,
    ui.BIM_UL_smart_groups,
    *history.classes,  # fork: clash history (New / Still open / Resolved / Approved)
    *rules_ops.classes,  # fork: clash rules (Where queries, ignore rules, duplicates)
)


def register():
    # The clash data lives on a hidden Text datablock (storage.py). The Scene pointer stays registered
    # only so files saved before that can be read and migrated.
    bpy.types.Scene.BIMClashProperties = bpy.props.PointerProperty(type=prop.BIMClashProperties)
    bpy.types.Text.BIMClashProperties = bpy.props.PointerProperty(type=prop.BIMClashProperties)
    history.register()  # fork
    rules_ops.register()  # fork
    bpy.app.handlers.load_post.append(_init_group_colors)
    bpy.app.handlers.load_post.append(_reload_icons_if_needed)
    bpy.app.handlers.exit_pre.append(decorator.free_gpu_resources_on_exit)
    bpy.app.handlers.load_pre.append(volume_jobs.cancel_on_load)
    bpy.app.handlers.load_pre.append(decorator.uninstall_on_load)
    bpy.app.handlers.exit_pre.append(volume_jobs.cancel_on_exit)
    bpy.types.STATUSBAR_HT_header.append(volume_jobs.draw_status)
    _init_group_colors()
    # Don't build the icon collection here: modules register before bonsai.bim.register()
    # creates bim.icons, which would then overwrite (and leak) ours. load_post covers reloads.


def unregister():
    # Uninstall before any properties/classes are torn down below - see
    # project/__init__.py's unregister() for the full rationale (Blender's
    # Extensions "Update" does unregister-old -> register-new in-place, without
    # a process restart, and a still-installed decorator keeps firing its
    # draw_handler_add callback against half-removed state in between).
    volume_jobs.VolumeJob.cancel()
    bpy.types.STATUSBAR_HT_header.remove(volume_jobs.draw_status)
    if volume_jobs.cancel_on_load in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(volume_jobs.cancel_on_load)
    if decorator.uninstall_on_load in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(decorator.uninstall_on_load)
    if volume_jobs.cancel_on_exit in bpy.app.handlers.exit_pre:
        bpy.app.handlers.exit_pre.remove(volume_jobs.cancel_on_exit)
    decorator.ClashDecorator.uninstall()
    operator.free_preview_collections()
    if _init_group_colors in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_init_group_colors)
    if _reload_icons_if_needed in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_reload_icons_if_needed)
    if decorator.free_gpu_resources_on_exit in bpy.app.handlers.exit_pre:
        bpy.app.handlers.exit_pre.remove(decorator.free_gpu_resources_on_exit)
    if bpy.app.timers.is_registered(_init_group_colors):
        bpy.app.timers.unregister(_init_group_colors)
    history.unregister()  # fork
    rules_ops.unregister()  # fork
    del bpy.types.Text.BIMClashProperties
    del bpy.types.Scene.BIMClashProperties
