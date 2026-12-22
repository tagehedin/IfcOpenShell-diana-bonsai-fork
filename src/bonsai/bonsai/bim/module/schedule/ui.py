from bpy.types import Panel, UIList

PICKER_LABELS = {"ATTRIBUTE": "Attribute", "TYPE_ATTRIBUTE": "Type Attribute", "PSET": "PSet", "PROP": "Property"}


def draw_cell(layout, col, cell) -> None:
    """COUNT and values that can't be typed (lists, references) are labels. An edited cell that has not been
    written yet is drawn in red, so the user sees what Update will write."""
    if col.source == "COUNT" or cell.is_readonly:
        layout.label(text=cell.value)
        return
    sub = layout.row(align=True)
    sub.alert = cell.value != cell.original
    sub.prop(cell, "value", text="")


class BIM_UL_schedule_columns(UIList):
    bl_idname = "BIM_UL_schedule_columns"

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        row = layout.row(align=True)
        row.prop(item, "name", text="", emboss=False)
        row.label(text=item.source[:4])


class BIM_PT_tab_ifc_schedule(Panel):
    bl_idname = "BIM_PT_tab_ifc_schedule"
    bl_label = "IFC Schedules"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_order = 1
    bim_tab_name = "DRAWINGS"

    @classmethod
    def poll(cls, context):
        import bonsai.tool as tool

        try:
            return tool.Blender.should_show_panel(context, cls.bim_tab_name, cls.bl_idname) and tool.Ifc.get()
        except Exception:
            return tool.Ifc.get() is not None

    def draw(self, context):
        layout = self.layout
        props = context.scene.BIMScheduleProperties

        # --- Template management ---
        box = layout.box()
        row = box.row(align=True)
        row.label(text="Schedules", icon="SPREADSHEET")
        row.operator("bim.add_schedule_template", icon="ADD", text="")
        row.operator("bim.duplicate_schedule_template", icon="DUPLICATE", text="")
        row.operator("bim.remove_schedule_template", icon="TRASH", text="")

        if not props.templates:
            box.label(text="No schedules. Press + to create one.", icon="INFO")
            return

        row = box.row(align=True)
        row.template_list("UI_UL_list", "schedules", props, "templates", props, "active_template_index", rows=3)

        template = props.templates[props.active_template_index]
        row = box.row(align=True)
        row.prop(template, "name", text="")
        row = box.row(align=True)
        row.prop(template, "ifc_class", text="Class")

        # --- Column configuration ---
        box2 = layout.box()
        row = box2.row(align=True)
        row.label(text="Columns", icon="LINENUMBERS_ON")
        row.operator("bim.add_schedule_column", icon="ADD", text="")
        row.operator("bim.remove_schedule_column", icon="REMOVE", text="")
        col_ops = row.column(align=True)
        op = col_ops.operator("bim.move_schedule_column", icon="TRIA_UP", text="")
        op.direction = "UP"
        op = col_ops.operator("bim.move_schedule_column", icon="TRIA_DOWN", text="")
        op.direction = "DOWN"

        box2.template_list(
            "BIM_UL_schedule_columns",
            "",
            template,
            "columns",
            template,
            "active_column_index",
            rows=4,
        )

        if template.columns and 0 <= template.active_column_index < len(template.columns):
            col = template.columns[template.active_column_index]
            sub = box2.box()
            sub.prop(col, "name", text="Label")
            sub.prop(col, "source", text="Source")
            if col.source == "COUNT":
                sub.label(text="Displays the number of instances in each group.", icon="INFO")
            else:
                # Pickers open a searchable list on click. draw() neither scans the model (that took seconds
                # per redraw on large MEP classes) nor writes properties (Blender forbids that in draw()).
                fields = [col.source] if col.source != "PSET" else ["PSET"] + (["PROP"] if col.pset_name else [])
                for field in fields:
                    current = {"PSET": col.pset_name, "PROP": col.prop_name}.get(field, col.attribute_name)
                    r = sub.row(align=True)
                    r.label(text=PICKER_LABELS[field])
                    op = r.operator("bim.pick_schedule_column_field", text=current or "Choose...", icon="DOWNARROW_HLT")
                    op.field = field

        # --- Sort & Group ---
        from bonsai.bim.module.schedule.prop import update_col_cache

        update_col_cache(template)

        box3 = layout.box()
        row = box3.row(align=True)
        row.label(text="Sort & Group", icon="SORTALPHA")
        row.operator("bim.add_schedule_sort_rule", icon="ADD", text="")
        row.operator("bim.remove_schedule_sort_rule", icon="REMOVE", text="")
        for i, srule in enumerate(template.sort_rules):
            r = box3.row(align=True)
            r.prop(srule, "column_index_enum", text="")
            r.prop(srule, "reverse", text="", icon="SORT_DESC" if srule.reverse else "SORT_ASC")
            r.prop(srule, "group", text="", icon="FOLDER_REDIRECT")

        # --- Filter ---
        box4 = layout.box()
        row = box4.row(align=True)
        row.label(text="Filter", icon="FILTER")
        row.operator("bim.add_schedule_filter_rule", icon="ADD", text="")
        row.operator("bim.remove_schedule_filter_rule", icon="REMOVE", text="")
        for i, frule in enumerate(template.filter_rules):
            r = box4.row(align=True)
            r.prop(frule, "enabled", text="", icon="CHECKBOX_HLT" if frule.enabled else "CHECKBOX_DEHLT")
            if i > 0:
                r.prop(frule, "combinator", text="")
            r.prop(frule, "column_index_enum", text="")
            r.prop(frule, "operator", text="")
            if frule.operator not in ("HAS_VALUE", "IS_EMPTY"):
                r.prop(frule, "value", text="")

        # --- Orientation + Itemize ---
        row = layout.row(align=True)
        row.prop(template, "orientation", text="", expand=False)
        row.prop(
            template,
            "itemize_all",
            text="",
            icon="LINENUMBERS_ON" if template.itemize_all else "LINENUMBERS_OFF",
            toggle=True,
        )
        # diana-bonsai-fork: renovation status; follows the project's "Ta med Rivs" unless set otherwise
        row = layout.row(align=True)
        row.prop(template, "demolished", expand=True)
        if template.include_demolished:
            layout.label(text="Demolished: included (saved in an older version)", icon="INFO")

        # --- Page size ---
        row = layout.row(align=True)
        if template.orientation == "HORIZONTAL":
            row.prop(props, "rows_per_page", text="Per Page")
        else:
            row.prop(props, "cols_per_page", text="Per Page")

        # --- Refresh + Update All ---
        row = layout.row(align=True)
        row.operator("bim.refresh_schedule", icon="FILE_REFRESH", text="Refresh")
        row.operator("bim.update_all_schedule_rows", icon="CHECKMARK", text="Update All")
        row = layout.row(align=True)
        row.operator("bim.schedule_export", icon="EXPORT", text="Excel").on_sheet = False
        row.operator("bim.schedule_export", icon="DOCUMENTS", text="Excel + Sheet").on_sheet = True

        if not props.is_loaded:
            # Rows are a snapshot of the model and are read again after opening a file (operator._on_load_post).
            layout.label(text="Press Refresh to load the rows from the model.", icon="INFO")
            return
        from bonsai.bim.module.schedule.operator import template_signature

        if props.loaded_signature != template_signature(template):
            layout.label(text="Columns changed: press Refresh to load data.", icon="INFO")
            return
        if props.n_demolished_left_out:  # diana-bonsai-fork: renovation status
            layout.label(
                text=f"{props.n_demolished_left_out} demolished element(s) left out and not counted.",
                icon="INFO",
            )

        # --- Pagination ---
        total = len(props.rows)
        per_page = props.rows_per_page if template.orientation == "HORIZONTAL" else props.cols_per_page
        max_page = max(0, (total - 1) // per_page) if total else 0
        page = min(props.page, max_page)

        row = layout.row(align=True)
        row.operator("bim.schedule_prev_page", icon="TRIA_LEFT", text="")
        row.label(text=f"Page {page + 1} / {max_page + 1}  ({total} elements)")
        row.operator("bim.schedule_next_page", icon="TRIA_RIGHT", text="")

        if not total:
            layout.label(text="No elements found.", icon="INFO")
            return

        start = page * per_page
        end = min(start + per_page, total)

        if template.orientation == "HORIZONTAL":
            # --- Horizontal: rows = elements, columns = properties ---
            header_box = layout.box()
            header_row = header_box.row(align=True)
            for i, col in enumerate(template.columns):
                header_row.label(text=col.name)
            header_row.label(text="", icon="FILE_REFRESH")

            # Find first sort rule with group=True for group headers.
            group_col_idx = -1
            for srule in template.sort_rules:
                if srule.group:
                    try:
                        group_col_idx = int(srule.column_index_enum)
                    except Exception:
                        pass
                    break

            prev_group_val = object()  # sentinel
            for abs_idx in range(start, end):
                row_data = props.rows[abs_idx]
                if group_col_idx >= 0 and group_col_idx < len(row_data.cells):
                    group_val = row_data.cells[group_col_idx].value
                    if group_val != prev_group_val:
                        grp = layout.box()
                        grp.label(text=group_val or "(empty)", icon="FOLDER_REDIRECT")
                        prev_group_val = group_val
                row_ui = layout.row(align=True)
                for col, cell in zip(template.columns, row_data.cells):
                    draw_cell(row_ui, col, cell)
                op = row_ui.operator("bim.update_schedule_row", icon="FILE_REFRESH", text="")
                op.row_index = abs_idx

        else:
            # --- Vertical: rows = properties, columns = elements ---
            elem_count = end - start
            for prop_idx, col in enumerate(template.columns):
                row_ui = layout.row(align=True)
                row_ui.label(text=col.name, icon="DOT")
                for abs_idx in range(start, end):
                    row_data = props.rows[abs_idx]
                    if prop_idx < len(row_data.cells):
                        draw_cell(row_ui, col, row_data.cells[prop_idx])
            if elem_count:
                update_row = layout.row(align=True)
                update_row.label(text="")
                for abs_idx in range(start, end):
                    op = update_row.operator("bim.update_schedule_row", icon="FILE_REFRESH", text="")
                    op.row_index = abs_idx
