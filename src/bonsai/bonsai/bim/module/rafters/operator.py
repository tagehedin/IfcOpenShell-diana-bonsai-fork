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
"""The window "Rafters", and what the card says about them (fork, 2027-01-02)."""

from __future__ import annotations

import bpy
import ifcopenshell.util.element
import shapely
from bpy_extras.view3d_utils import location_3d_to_region_2d, region_2d_to_origin_3d, region_2d_to_vector_3d
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.cabinets import operator as surfaces
from bonsai.bim.module.rafters import builder, logic, select
from bonsai.bim.module.rafters.logic import RoofError, Settings

PLACES = (
    ("EVEN", "Evenly", "From side to side, with a timber at each side and beside each hole. The spacing is the widest there is between them"),
    ("EAVES", "From the Edge", "The first one at the edge: the eaves for those along the eaves, otherwise the side at the left seen from outside"),
    ("MIDDLE", "From the Middle", "One in the middle of the slope, the others out from it"),
    ("POINT", "From a Point", "One where you click, the others out from it"),
)  # fmt: skip
FIELDS = ("size", "spacing", "rows", "lies", "place", "edge")
TICKS = ("trimmers", "doubled", "hips", "level", "across")
COUNTED = 8  # slopes: with more of them the window would be slow after every change
_laid: list = []  # ids of the slopes the window is for, one list for each set of rafters
_told: list = []  # (icon, text) in the window


def what_is_known(slopes: list, settings: Settings, every) -> list[tuple[str, str]]:
    """What the window says of some roofs before anything is made."""
    out, count, length, done = [], 0, 0.0, []
    for own in slopes:
        layer = logic.rafter_layer(own[0].layers())
        if settings.inside and layer is None:
            out.append(("ERROR", "The roof has no layer that can be rafters: they begin at its upper side"))
        elif settings.inside and settings.height * settings.rows > layer[1] + 1:
            out.append(("ERROR", f"The layer of rafters is {layer[1]:.0f} mm, these take {settings.height * settings.rows:.0f} mm"))  # fmt: skip
        timbers, _seen = builder.layout(own, settings, every, {}, None)
        # a hip rafter that two of them share counts once
        timbers = [t for t in timbers if t.kind not in ("HIP", "VALLEY") or not any(builder._is_hip_of(t, s) for s in done)]  # fmt: skip
        count, length, done = count + len(timbers), length + sum(t.length for t in timbers) / 1000, [*done, *own]
    return [("INFO", f"{count} timbers, {length:.0f} m in all"), *dict.fromkeys(out)]


def _again(self=None, context=None) -> None:
    """The window counts anew after every change. Nothing is done while it is not open."""
    _told.clear()
    if not _laid:
        return
    try:
        settings = props().to_settings()
        if settings.place == "POINT":
            _told.append(("INFO", "Press Lay, then click where one of them lies"))
        elif len(_laid) > COUNTED:
            _told.append(("INFO", f"{len(_laid)} slopes"))
        else:
            every = builder.read_all()
            _told.extend(what_is_known([[every[i] for i in ids] for ids in _laid], settings, every))
    except RoofError as error:
        _told.append(("ERROR", str(error)))
    except KeyError:
        _told.append(("ERROR", "The outline of this roof can't be read"))


class ForkRafterProperties(bpy.types.PropertyGroup):
    """What the next ones get. The window and the tool On the Roof share them."""

    size: bpy.props.StringProperty(
        update=_again, name="Size", default="45 x 220", description="Width x height, in millimetres"
    )
    spacing: bpy.props.FloatProperty(
        update=_again,
        name="Spacing (mm)",
        default=900,
        min=20,
        max=10000,
        precision=0,
        step=10000,
        description="From middle to middle",
    )
    rows: bpy.props.IntProperty(
        update=_again, name="Rows", default=1, min=1, max=2, description="2: one on top of the other"
    )
    lies: bpy.props.EnumProperty(
        update=_again,
        name="Lie",
        items=(
            ("IN", "In the Roof", "In the roof's layer of rafters, from its upper side down"),
            ("UNDER", "Under the Roof", "Against the underside of the roof"),
        ),
    )
    place: bpy.props.EnumProperty(update=_again, name="Placed", items=PLACES)
    edge: bpy.props.FloatProperty(update=_again, 
        name="From the Edge (mm)", default=0, min=0, max=5000, precision=0, step=1000, description="Between the side of the slope and the first and last timber"
    )  # fmt: skip
    trimmers: bpy.props.BoolProperty(update=_again, name="Trimmers at Holes", default=True, description="At roof windows, hatches and dormers: a timber across those that stop there")  # fmt: skip
    doubled: bpy.props.BoolProperty(update=_again, name="Doubled Beside Holes", default=True, description="Two timbers side by side on each side of a hole")  # fmt: skip
    hips: bpy.props.BoolProperty(update=_again, name="Hip Rafters", description="One along every hip and valley, which the others end against. Without it they meet in a mitre")  # fmt: skip
    level: bpy.props.BoolProperty(update=_again, name="Level Cut at the Eaves", description="Their ends at the eaves are cut level. Otherwise upright. Only on slopes of 15° or more")  # fmt: skip
    across: bpy.props.BoolProperty(update=_again, name="Along the Eaves", description="Purlins: they lie along the eaves instead of down the slope")  # fmt: skip

    def to_settings(self) -> Settings:
        width, high = logic.size_of(self.size)
        return Settings(width, high, round(self.spacing, 1), self.rows, self.place, round(self.edge, 1), self.lies == "IN", self.across, self.level, self.trimmers, self.doubled, self.hips).checked()  # fmt: skip

    def take(self, s: Settings) -> None:
        self.size = f"{s.width:g} x {s.height:g}"
        self.lies = "IN" if s.inside else "UNDER"
        for key in ("spacing", "rows", "place", "edge", *TICKS):
            setattr(self, key, getattr(s, key))


def props():
    return bpy.context.window_manager.fork_rafters


def draw_settings(layout, p, holes: bool = True) -> None:
    col = layout.column(align=True)
    for key in FIELDS:
        if key == "edge" and p.place == "POINT":
            continue
        col.prop(p, key)
    col = layout.column(align=True)
    for key in TICKS:
        row = col.row()
        row.enabled = not (key == "doubled" and not p.trimmers) and not (key == "level" and p.across)
        row.prop(p, key)


def chosen(context) -> list:
    """The slopes that are selected, or whose rafters are."""
    if tool.Ifc.get() is None:
        return []
    out = []
    for obj in context.selected_objects:
        element = tool.Ifc.get_entity(obj)
        if element is None:
            continue
        if builder.is_slope(element):
            out.append(element)
        elif group := builder.group_of(element):
            out += builder.hosts_of(builder.data_of(group))
    return list(dict.fromkeys(out))


def whole_group(hosts: list):
    """The rafters that fill these slopes, not those of only a part of one."""
    for element in hosts:
        for group in builder.groups_on(element):
            if not builder.data_of(group).get("area"):
                return group
    return None


def _take_proposal(element) -> None:
    """Size, rows and place that the layers of the roof ask for."""
    found, p = builder.proposal(element), props()
    if "height" in found:
        p.size = f"{logic.size_of(p.size)[0]:g} x {found['height']:g}"
        p.rows = found["rows"]
    p.lies = "IN" if found["inside"] else "UNDER"


class LayRafters(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_rafters"
    bl_label = "Rafters"
    bl_description = (
        "Lay rafters in the selected roof slopes. They end at the eaves and the ridge, go round roof windows, and follow "
        "the roof when it changes. A slope and its overhang, selected together, count as one"
    )
    bl_options = {"REGISTER", "UNDO"}

    anew: bpy.props.BoolProperty(
        name="Also Those Changed by Hand",
        description="Lay those again that were moved or deleted by hand. Otherwise they stay as they are",
        options={"SKIP_SAVE"},
    )
    by_hand: bpy.props.BoolProperty(options={"SKIP_SAVE", "HIDDEN"})

    @classmethod
    def poll(cls, context):
        if not chosen(context):
            cls.poll_message_set("Select one or more roof slopes first")
            return False
        return True

    def invoke(self, context, event):
        hosts = chosen(context)
        group = whole_group(hosts)
        if group is not None:
            data = builder.data_of(group)
            props().take(builder.settings_of(data))
            self.by_hand = bool(data["left"]) or len(builder.parts_of(group)) != len(data["made"])
        else:
            try:
                _take_proposal(hosts[0])
            except RoofError as error:
                self.report({"WARNING"}, str(error))
                return {"CANCELLED"}
        every = builder.read_all()
        _laid[:] = [[s.element.id() for s in own] for own in builder.together([every[h.id()] for h in hosts if h.id() in every])]  # fmt: skip
        _again()
        return context.window_manager.invoke_props_dialog(self, width=380, title="Rafters", confirm_text="Lay")

    def check(self, context):
        return True

    def draw(self, context):
        p = props()
        draw_settings(self.layout, p)
        if self.by_hand:
            self.layout.prop(self, "anew")
        for icon, text in _told:
            self.layout.label(text=text, icon=icon)
        self.layout.label(text="The size is your choice: nothing here works out what it carries", icon="BLANK1")

    def cancel(self, context):
        _forget()

    def _execute(self, context):
        hosts, p = chosen(context), props()
        try:
            settings = p.to_settings()
        except RoofError as error:
            self.report({"WARNING"}, str(error))
            return {"CANCELLED"}
        finally:
            _forget()
        if settings.place == "POINT" and not self._has_point(hosts):
            context.window_manager.fork_roof_parts.what = "RAFTERS"
            bpy.app.timers.register(_draw_soon, first_interval=0.05)
            return {"FINISHED"}
        return lay(self, context, hosts, settings, self.anew)

    @staticmethod
    def _has_point(hosts) -> bool:
        group = whole_group(hosts)
        return group is not None and bool(builder.data_of(group).get("point"))


def _forget() -> None:
    _laid.clear()
    _told.clear()


def _draw_soon():
    """The tool that is clicked with, in the 3D view: the window has closed by now."""
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                region = next(r for r in area.regions if r.type == "WINDOW")
                with bpy.context.temp_override(window=window, area=area, region=region):
                    bpy.ops.bim.fork_roof_part_draw("INVOKE_DEFAULT")
                return None
    return None


def lay(operator, context, hosts: list, settings: Settings, anew: bool = False, **where) -> set:
    """Rafters in these slopes, one set for each."""
    every, count, slopes, wrong, by_hand, maker = builder.read_all(), 0, [], "", 0, None
    unread = [h for h in hosts if h.id() not in every]
    if unread:
        wrong = "An outline with arcs, or one that was made in another program, can't get rafters"
    for own in builder.together([every[h.id()] for h in hosts if h.id() in every]):
        elements = [s.element for s in own]
        group = None if where.get("area") else whole_group(elements)
        if group is None and where.get("area"):
            group = _of_same_part(elements, where["area"])
        here = {k: v for k, v in where.items() if v}
        try:
            maker = maker or builder.Maker()
            done = builder.make(own, settings, every, group, anew, maker, **here)
        except RoofError as error:
            wrong = str(error)
            continue
        count, by_hand = count + done["count"], by_hand + done["by_hand"]
        slopes.append(done["group"])
    if slopes:
        from bonsai.bim.module.rafters import follow

        follow.again()  # those beside them: a hip rafter belongs to one of the two
        follow.note()
        select.take(slopes[0], context=context)
        for group in slopes[1:]:
            for part in builder.parts_of(group):
                if obj := tool.Ifc.get_object(part):
                    obj.select_set(True)
        kept = f". {by_hand} moved or deleted by hand stay as they were" if by_hand else ""
        operator.report({"INFO"}, f"{count} rafters in {len(slopes)} slope{'s' * (len(slopes) > 1)}{kept}")
    if wrong:
        operator.report({"WARNING"}, wrong)
    return {"FINISHED"} if slopes else {"CANCELLED"}


def _of_same_part(elements: list, area: list):
    """The rafters that fill the same part of a slope already."""
    new = shapely.Polygon([p[:2] for p in area])
    for element in elements:
        for group in builder.groups_on(element):
            old = builder.data_of(group).get("area")
            if old and new.intersection(shapely.Polygon([p[:2] for p in old])).area > 0.5 * new.area:
                return group
    return None


def under_pointer(context, points) -> list:
    """Where on a roof the clicks were seen. They are given in the plane that is drawn in, which in a view from the side is
    far from the roof under the pointer."""
    region, view = context.region, context.region_data
    if view is None or region is None:
        return points
    far = Vector((1e5, 1e5, 1e5))
    objects = [o for o in surfaces._surfaces(context, ("IfcSlab",), -far, far) if hasattr(o, "bound_box") and builder.is_slope(tool.Ifc.get_entity(o))]  # fmt: skip
    flat = tool.Model.get_polyline_props().insertion_polyline
    heights = [p.z for p in flat[0].polyline_points] if flat else []
    out = []
    for i, (x, y, *_rest) in enumerate(points):
        place = Vector((x, y, heights[i] if i < len(heights) else 0.0))
        spot = location_3d_to_region_2d(region, view, place)
        hit = None
        if spot is not None:
            start, way = region_2d_to_origin_3d(region, view, spot), region_2d_to_vector_3d(region, view, spot)
            hit = surfaces._cast(objects, start, way, 1e5)
        out.append(tuple(hit[0]) if hit else (x, y))
    return out


def lay_at(operator, context, points) -> set:
    """What was clicked on the roof: one point takes the slope under it, three or more go round a part of one."""
    settings = props().to_settings()
    obj, place, _normal = builder.roofs.host_at(context, *points[0][:2])
    element = tool.Ifc.get_entity(obj)
    if not builder.is_slope(element):
        raise RoofError("That is not a roof slope of this file")
    selected = chosen(context)
    hosts = [element]
    if element in selected:  # with its overhang, when that is selected too
        every = builder.read_all()
        own = builder.together([every[h.id()] for h in selected if h.id() in every])
        hosts = next(([s.element for s in o] for o in own if element in [s.element for s in o]), hosts)
    main = builder.together([builder.Seen(h) for h in hosts])[0][0]
    world = [(x * 1000, y * 1000, builder.height(main.plane, x * 1000, y * 1000)) for x, y, *_ in points]
    where = {"point": main.to_local(world[0]) if settings.place == "POINT" else None, "area": None}
    if len(points) > 2:
        where["area"] = [main.to_local(p) for p in world]
    elif len(points) == 2:
        raise RoofError("Click one place, or go round a part of the slope with three or more")
    return lay(operator, context, hosts, settings, **where)


class RemoveRafters(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_rafters_remove"
    bl_label = "Remove Rafters"
    bl_description = "Take away all rafters of the selected slopes. The roof stays"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and bool(builder.groups()) and bool(cls.found(context))

    @staticmethod
    def found(context) -> list:
        out = []
        for obj in context.selected_objects:
            element = tool.Ifc.get_entity(obj)
            if group := builder.group_of(element):
                out.append(group)
            elif builder.is_slope(element):
                out += builder.groups_on(element)
        return list(dict.fromkeys(out))

    def _execute(self, context):
        found = self.found(context)
        for group in found:
            builder.remove(group)
        self.report({"INFO"}, f"The rafters of {len(found)} slope{'s' * (len(found) > 1)} are gone")
        return {"FINISHED"}


def list_rows() -> list[list[str]]:
    """Name, size, length, number and metres of all timbers, those alike in one row, and the metres of every size last."""
    scale = builder.ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get()) * 1000
    found, sizes = {}, {}
    for group in builder.groups():
        for part in builder.parts_of(group):
            element_type = ifcopenshell.util.element.get_type(part)
            length = ifcopenshell.util.element.get_pset(part, builder.QTO, "Length")
            if element_type is None or not length:
                continue
            word, _, size = (element_type.Name or "").rpartition(" ")
            key = size, word, round(length * scale)
            found[key] = found.get(key, 0) + 1
            count, metres = sizes.get(size, (0, 0.0))
            sizes[size] = count + 1, metres + length * scale / 1000
    rows = [[word, size, str(length), str(n), f"{n * length / 1000:.2f}"] for (size, word, length), n in sorted(found.items())]  # fmt: skip
    return rows + [["Summa", size, "", str(n), f"{metres:.2f}"] for size, (n, metres) in sorted(sizes.items())]


class TimberList(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_rafters_list"
    bl_label = "Timber List"
    bl_description = "Number and lengths of all rafters and other roof timbers, in Excel beside the project. It is also among the schedules, to put on a sheet"  # fmt: skip
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not builder.groups():
            return False
        if not tool.Ifc.get_path():
            cls.poll_message_set("Save the project first: the list is written beside it")
            return False
        return True

    def _execute(self, context):
        import os

        import bonsai.core.drawing
        from bonsai.bim.module.schedule import export

        rows, title = list_rows(), "Takvirke"
        uri = f"schedules/{title}.xlsx"
        path = tool.Ifc.resolve_uri(uri)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            export.write_xlsx(path, title, ["Benämning", "Dimension", "Längd mm", "Antal", "Summa m"], rows)
        except PermissionError:
            self.report({"WARNING"}, f"{title}.xlsx is open in another program: close it and try again")
            return {"CANCELLED"}
        ifc_file = tool.Ifc.get()
        info = export._schedule_document(ifc_file, uri)
        if info is None:
            bonsai.core.drawing.add_document(tool.Ifc, tool.Drawing, "SCHEDULE", uri=uri)
            info = export._schedule_document(ifc_file, uri)
            info.Name = title
        tool.Drawing.create_svg_schedule(info)
        self.report({"INFO"}, f"{uri} is written")
        return {"FINISHED"}


class DashedRafters(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_rafters_dashed"
    bl_label = "Dashed Under the Roof"
    bl_description = "Show the rafters under the roof, dashed, in the plan that is open, or leave them out again"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        drawing = cls.drawing(context)
        return drawing is not None and bool(builder.groups()) and tool.Drawing.get_drawing_target_view(drawing) == "PLAN_VIEW"  # fmt: skip

    @staticmethod
    def drawing(context):
        element = tool.Ifc.get_entity(context.scene.camera) if tool.Ifc.get() and context.scene.camera else None
        return element if element is not None and element.ObjectType == "DRAWING" else None

    def _execute(self, context):
        from bonsai.bim.module.cad2 import drawing_view
        from bonsai.bim.module.rafters import drawing as drawn

        found = self.drawing(context)
        drawn.set_hidden(found, not drawn.shows_hidden(found))
        drawing_view.request_refresh()
        self.report({"INFO"}, f"{found.Name}: update the drawing to get it on paper")
        return {"FINISHED"}


# ---------------------------------------------------------------- for the card


def words(element) -> str | None:
    """What the card says about the rafters of a slope, or of the set one belongs to."""
    if builder.is_slope(element):
        found = builder.groups_on(element)
        if not found:
            return "None"
    elif group := builder.group_of(element):
        found = [group]
    else:
        return None
    data = builder.data_of(found[0])
    s = builder.settings_of(data)
    more = f", and {len(found) - 1} more" if len(found) > 1 else ""
    return f"{s.width:g} x {s.height:g}, c/c {s.spacing:g}{more}"


def title_of(element) -> str:
    """What one of them is called."""
    words = {builder.KINDS[k][0]: k.title() for k in builder.KINDS}
    kind = words.get(element.Name, "Rafter")
    return f"{kind} Rafter" if kind in ("Hip", "Valley") else kind


def length_words(element) -> str | None:
    if builder.group_of(element) is None:
        return None
    length = ifcopenshell.util.element.get_pset(element, builder.QTO, "Length")
    scale = builder.ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    return f"{length * scale * 1000:.0f} mm" if length else None


classes = (ForkRafterProperties, LayRafters, RemoveRafters, TimberList, DashedRafters)
