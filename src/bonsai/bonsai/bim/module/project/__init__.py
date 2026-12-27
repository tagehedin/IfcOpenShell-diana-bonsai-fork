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

import bonsai.tool as tool

from . import (
    clipping_plane_fill,
    decorator,
    default_units,  # fork: New Project in millimetres
    gizmo,
    hidden_list,  # fork: the list of hidden things with a cross to show them again
    link_check,  # fork: Link Check panel and change report
    link_jobs,
    link_storeys,
    link_visibility,
    measure_decorator,
    nav_proxy,
    operator,
    prop,
    query_overlay,
    snap_warmup,  # fork: fills snapping caches while idle (first-G hitch)
    ui,
    visibility_why,  # fork: Why Can't I See It? / Show Hidden
    work_area,  # fork: Link Speed panel (Lean links, Work Area)
    workspace,
)

classes = (
    (
        clipping_plane_fill.ToggleClippingPlaneFill,
        clipping_plane_fill.ToggleLinkGenerateCutFills,
        operator.AddProjectLibrary,
        operator.AppendEntireLibrary,
        operator.AppendInspectedLinkedElement,
        operator.AppendLibraryElement,
        operator.AppendLibraryElementByQuery,
        operator.AssignLibraryDeclaration,
        operator.BIM_FH_import_ifc,
        operator.BIM_OT_apply_pending_opening_cuts,
        operator.BIM_OT_dismiss_pending_array_repair,
        operator.BIM_OT_dismiss_pending_opening_cuts,
        operator.BIM_OT_select_pending_array_repair,
        operator.BIM_OT_select_pending_opening_cuts,
        operator.BIM_OT_load_clipping_planes,
        operator.BIM_OT_save_clipping_planes,
        operator.AllWidgetsOff,
        operator.ChangeLibraryElement,
        operator.ClearMeasurement,
        operator.ClearRecentIFCProjects,
        operator.CreateClippingPlane,
        operator.CreateProject,
        operator.DeleteLastBMeasureWidget,
        operator.DeleteLastDimWidget,
        operator.DeleteLastLaserWidget,
        operator.DeleteLastXYZWidget,
        operator.DeleteLastZWidget,
        operator.DisableCulling,
        operator.DisableEditingHeader,
        operator.DisableEditingLink,
        operator.EditHeader,
        operator.EditLink,
        operator.EditProjectLibrary,
        operator.EnableCulling,
        operator.EnableEditingHeader,
        operator.EnableEditingLink,
        operator.ExportIFC,
        operator.FlipClippingPlane,
        operator.HideQueriedElementIfcClass,
        operator.IsolateQueriedElementIfcClass,
        operator.DeselectQueriedLinkedElement,
        operator.HideQueriedLinkedElement,
        operator.IFCFileHandlerOperator,
        operator.ImageScalingTool,
        operator.LinkIfc,
        operator.LoadBlendMetadataAndIFC,
        operator.LoadLink,
        operator.AutosavePrompt,
        operator.LoadAutosavedRecoveryPopup,
        operator.LoadLinkedProject,
        operator.LoadProject,
        operator.LoadProjectElements,
        operator.MeasureFaceAreaTool,
        operator.MeasureTool,
        operator.NewProject,
        operator.QueryLinkedElement,
        operator.RefreshClippingPlanes,
        operator.RefreshLibrary,
        operator.LoadAllLinks,
        operator.ReloadAllLinks,
        operator.ReloadLatestLinks,
        operator.ReloadLink,
        operator.ReloadSelectedLinks,
        operator.RelinkIfc,
        operator.RemoveProjectLibrary,
        operator.RevertProject,
        operator.RewindLibrary,
        operator.SaveLibraryFile,
        operator.SelectLibraryFile,
        operator.SelectLinkedModelElement,
        operator.SelectLinkHandle,
        operator.SelectSelectedLinkHandles,
        operator.ToggleFilterCategories,
        operator.ToggleLinkSelectability,
        operator.ToggleLinkVisibility,
        operator.ToggleLinkStoreyVisibility,
        operator.ToggleSelectedLinksSelectability,
        operator.ToggleSelectedLinksVisibility,
        operator.UnassignLibraryDeclaration,
        operator.UnlinkIfc,
        operator.UnlinkSelectedLinks,
        operator.UnloadLink,
        operator.UnloadSelectedLinks,
        workspace.ExploreHotkey,
        operator.GenerateUVMap,
        operator.BMeasureTool,
        operator.DIMTool,
        operator.XYZTool,
        operator.ZTool,
        operator.LaserTool,
        prop.LibraryBreadcrumb,
        prop.LibraryElement,
        prop.FilterCategory,
        prop.Link,
        prop.EditedObj,
        prop.MeasureLaserAxis,
        prop.MeasureLaserWidget,
        prop.MeasureBMeasureWidget,
        prop.MeasureVec3,
        prop.MeasureDimWidget,
        prop.MeasureLabeledPoint,
        prop.PendingArrayRepair,
        prop.PendingOpeningRecut,
        prop.BIMProjectProperties,
        prop.MeasureToolSettings,
        ui.BIM_MT_new_project,
        ui.BIM_MT_project,
        ui.BIM_PT_new_project_wizard,
        ui.BIM_MT_recent_projects,
        ui.BIM_PT_project,
        ui.BIM_PT_project_library,
        ui.BIM_PT_links,
        ui.BIM_PT_purge,
        ui.BIM_UL_library,
        ui.BIM_UL_filter_categories,
        ui.BIM_UL_links,
        gizmo.ClippingPlane,
    )
    + query_overlay.classes
    + hidden_list.classes
    + link_check.classes
    + work_area.classes
    + visibility_why.classes
)  # fork: link_check, work_area, visibility_why

addon_keymaps = []


def register():
    default_units.register()
    if not bpy.app.background:
        bpy.utils.register_tool(workspace.ExploreTool, after={"builtin.transform"}, separator=True, group=False)
    bpy.types.Scene.BIMProjectProperties = bpy.props.PointerProperty(type=prop.BIMProjectProperties)
    bpy.types.Scene.MeasureToolSettings = bpy.props.PointerProperty(type=prop.MeasureToolSettings)
    hidden_list.register()
    query_overlay.register()
    link_jobs.register()
    link_check.register()  # fork
    work_area.register()  # fork
    nav_proxy.register()
    link_storeys.register()  # fork
    snap_warmup.register()  # fork
    bpy.app.handlers.load_post.append(decorator.check_outdated_links_on_load)
    bpy.app.handlers.load_post.append(decorator.toggle_decorations_on_load)
    bpy.app.handlers.load_post.append(measure_decorator.restore_measurement_widgets_on_load)
    bpy.app.handlers.load_post.append(link_visibility.load_post)
    bpy.app.handlers.save_pre.append(link_visibility.save_pre)
    bpy.app.handlers.undo_post.append(link_visibility.undo_redo_post)
    bpy.app.handlers.redo_post.append(link_visibility.undo_redo_post)
    bpy.app.handlers.undo_post.append(measure_decorator.restore_measurement_widgets_on_undo)
    bpy.app.handlers.redo_post.append(measure_decorator.restore_measurement_widgets_on_undo)
    bpy.app.handlers.depsgraph_update_post.append(link_visibility.depsgraph_update_post)
    bpy.types.TOPBAR_MT_file_import.append(ui.file_import_menu)
    bpy.types.TOPBAR_MT_file.prepend(ui.file_menu)
    bpy.types.TOPBAR_MT_file_context_menu.prepend(ui.file_menu)
    wm = bpy.context.window_manager
    if wm.keyconfigs.addon:
        km = wm.keyconfigs.addon.keymaps.get("Window")
        if not km:
            km = wm.keyconfigs.addon.keymaps.new("Window")
        kmi = km.keymap_items.new("wm.call_menu", "N", "PRESS", ctrl=True)
        kmi.properties.name = "BIM_MT_new_project"
        addon_keymaps.append((km, kmi))

        km = wm.keyconfigs.addon.keymaps.new(name="Window", space_type="EMPTY")
        kmi = km.keymap_items.new("bim.save_project", "S", "PRESS", ctrl=True)
        kmi.properties.should_save_as = False
        addon_keymaps.append((km, kmi))


def unregister():
    default_units.unregister()
    if not bpy.app.background:
        bpy.utils.unregister_tool(workspace.ExploreTool)
    tool.Autosave.cancel_timer()
    clipping_plane_fill.cancel_scheduled_regenerate()
    clipping_plane_fill.clear()
    # Uninstall every viewport decorator FIRST, before any of the properties they
    # read (Scene.BIMProjectProperties/MeasureToolSettings, addon prefs) are torn
    # down below - a decorator still installed at that point keeps firing its
    # draw_handler_add callback on every viewport redraw and crashes reading a
    # property that no longer exists. Reachable via Blender's Extensions "Update"
    # (unregister-old -> replace files -> register-new, all without a process
    # restart), not just add-on disable - .uninstall() is safe to call
    # unconditionally even when never installed (confirmed: draw_handler_remove on
    # a null handle raises ValueError, which every uninstall() already catches).
    for dec in (
        measure_decorator.LaserDecorator,
        measure_decorator.BMeasureDecorator,
        measure_decorator.DIMDecorator,
        measure_decorator.XYZDecorator,
        measure_decorator.ZDecorator,
        measure_decorator.AllToolsTextDecorator,
        decorator.MeasureDecorator,
        decorator.ProjectDecorator,
        decorator.ClippingPlaneDecorator,
    ):
        dec.uninstall()
    query_overlay.unregister()
    hidden_list.unregister()
    link_jobs.unregister()
    link_check.unregister()  # fork
    work_area.unregister()  # fork
    visibility_why.unregister()  # fork
    nav_proxy.unregister()
    link_storeys.unregister()  # fork
    snap_warmup.unregister()  # fork
    del bpy.types.Scene.BIMProjectProperties
    del bpy.types.Scene.MeasureToolSettings
    bpy.app.handlers.load_post.remove(decorator.check_outdated_links_on_load)
    bpy.app.handlers.load_post.remove(decorator.toggle_decorations_on_load)
    bpy.app.handlers.load_post.remove(measure_decorator.restore_measurement_widgets_on_load)
    bpy.app.handlers.load_post.remove(link_visibility.load_post)
    bpy.app.handlers.save_pre.remove(link_visibility.save_pre)
    bpy.app.handlers.undo_post.remove(link_visibility.undo_redo_post)
    bpy.app.handlers.redo_post.remove(link_visibility.undo_redo_post)
    bpy.app.handlers.undo_post.remove(measure_decorator.restore_measurement_widgets_on_undo)
    bpy.app.handlers.redo_post.remove(measure_decorator.restore_measurement_widgets_on_undo)
    bpy.app.handlers.depsgraph_update_post.remove(link_visibility.depsgraph_update_post)
    bpy.types.TOPBAR_MT_file.remove(ui.file_menu)
    bpy.types.TOPBAR_MT_file_context_menu.remove(ui.file_menu)

    wm = bpy.context.window_manager
    kc = wm.keyconfigs.addon
    if kc:
        for km, kmi in addon_keymaps:
            km.keymap_items.remove(kmi)
    addon_keymaps.clear()
