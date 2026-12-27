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

"""Clashes in Simple: choose a clash set, tick the linked files to check against each other, run, look at all of it, and
write issues (BCF Project 2) about what is found. All of it is Bonsai's own data, so the panels show the same."""

import os

import bpy

import bonsai.tool as tool
from bonsai.bim.module.bcf2 import bcfstore
from bonsai.bim.module.bcf2 import prop as bcf_prop
from bonsai.bim.module.clash.operator import _link_abs_ifc_path

from . import issues, menus
from .menus import Tile

MODE = "CLASHES"
BAR = (
    ("SETS", "Clash Sets", [[(4, 6), (6, 6)], [(9, 6), (20, 6)], [(4, 12), (6, 12)], [(9, 12), (20, 12)], [(4, 18), (6, 18)], [(9, 18), (20, 18)]]),
    ("FILES", "Files", [[(12, 3), (21, 8), (12, 13), (3, 8), (12, 3)], [(3, 12), (12, 17), (21, 12)], [(3, 16), (12, 21), (21, 16)]]),
    ("RUN", "Execute", [[(7, 4), (19, 12), (7, 20), (7, 4)]]),
    ("ACTIVATE", "Activate All", [[(2, 12), (7, 7), (12, 5), (17, 7), (22, 12), (17, 17), (12, 19), (7, 17), (2, 12)], [(12, 9), (15, 12), (12, 15), (9, 12), (12, 9)]]),
    ("NEW", "New Issue", [[(4, 4), (20, 4), (20, 16), (11, 16), (7, 20), (7, 16), (4, 16), (4, 4)], [(12, 7), (12, 13)], [(9, 10), (15, 10)]]),
    ("EDIT", "Comment", [[(5, 19), (6, 15), (16, 5), (19, 8), (9, 18), (5, 19)], [(14, 7), (17, 10)]]),
    ("ISSUES", "Issues", [[(4, 4), (20, 4), (20, 16), (11, 16), (7, 20), (7, 16), (4, 16), (4, 4)], [(8, 8), (16, 8)], [(8, 12), (14, 12)]]),
    ("CLEAR", "Clear View", [[(2, 12), (7, 7), (12, 5), (17, 7), (22, 12), (17, 17), (12, 19), (7, 17), (2, 12)], [(4, 20), (20, 4)]]),
    ("PANELS", "Panels", [[(3, 5), (21, 5), (21, 19), (3, 19), (3, 5)], [(9, 5), (9, 19)], [(5, 9), (7, 9)], [(5, 12), (7, 12)]]),
)  # fmt: skip


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 'es' if word.endswith('sh') else 's'}"


# --- clash sets ------------------------------------------------------------------------------------------------


_real: dict[tuple[str, str], str] = {}  # what _path found out
_linked: tuple = (None, [])  # what the links were when they were looked up, (name, path, place in the list) of each


def _path(name: str) -> str:
    """The same text for the same file, however it was written. Asked for in every picture, and the disk may be a slow one
    on the network, so it is only asked once."""
    if not name:
        return ""
    if (key := (name, bpy.data.filepath)) not in _real:
        _real[key] = os.path.normcase(os.path.realpath(bpy.path.abspath(name)))
    return _real[key]


def _look_up_again() -> None:
    global _linked
    _linked = (None, [])
    _real.clear()


def _links() -> list[tuple[str, str, int]]:
    """(file name, path, its place in the list) of every link that is loaded. Looked up when the links change."""
    global _linked
    links = tool.Project.get_project_props().links
    now = (bpy.data.filepath, tuple((link.filepath, link.is_loaded) for link in links))
    if _linked[0] != now:
        found = [(_link_abs_ifc_path(link), i) for i, link in enumerate(links)]
        _linked = (now, [(os.path.basename(path), path, i) for path, i in found if path])
    return _linked[1]


def files() -> list[tuple[str, str]]:
    """(name, path) of the IFC files that are linked and loaded; one that is linked several times stands once."""
    found = {}
    for name, path, _i in _links():
        found.setdefault(_path(path), (name, path))
    return sorted(found.values(), key=lambda f: f[0].lower())


def group_of(clash_set, path: str) -> str:
    """The letter of the group the file is in; every group is checked against the others."""
    for group, sources in clash_set.get_clash_sources().items():
        if any(_path(s.name) == _path(path) for s in sources):
            return group
    return ""


def _links_of(path: str) -> list:
    """The links that show this file, one for each time it is linked."""
    links = tool.Project.get_project_props().links
    return [links[i] for _name, of, i in _links() if _path(of) == _path(path)]


def _is_link_shown(link) -> bool:
    from bonsai.bim.module.project import nav_proxy

    if link.is_hidden or not (handle := tool.Project.get_link_empty_handle(link)):
        return False
    if nav_proxy._State.shell_on and handle.name in nav_proxy._State.hidden_by_us:
        return True  # simplified while the view turns: it comes back by itself
    return not handle.hide_get()


def is_file_shown(path: str) -> bool | None:
    """None: the file is not linked or not loaded, so there is nothing to show."""
    links = _links_of(path)
    return any(_is_link_shown(link) for link in links) if links else None


def switch_file(path: str) -> None:
    """Hide or show the whole linked model, as the eye in the Outliner does."""
    from bonsai.bim.module.project import nav_proxy

    links, show = _links_of(path), not is_file_shown(path)
    every = list(tool.Project.get_project_props().links)
    for link in links:
        if show and link.is_hidden:  # hidden in the Links panel, which takes it out of the view layer
            bpy.ops.bim.toggle_link_visibility(link_index=every.index(link), mode="VISIBLE")
        if handle := tool.Project.get_link_empty_handle(link):
            if not show and handle.name in nav_proxy._State.hidden_by_us:
                nav_proxy._State.hidden_by_us.remove(handle.name)  # or it is shown again when the view stops
            handle.hide_set(not show)


def file_rows() -> list[tuple[str, list[tuple[str, str]], tuple, bool, bool]]:
    """(group, (name, path) of its files, colour, clashes shown, own objects shown) of the set, for the list at the left. The files of
    a group are shown and hidden together, as in the panel: these are its own two switches."""
    if (clash_set := active_set()) is None:
        return []
    looks = {item.name: item for item in tool.Clash.get_clash_props().group_highlight_colors}
    found = []
    for group, sources in clash_set.get_clash_sources().items():
        names = [(os.path.basename(s.name.replace("\\", "/")), s.name) for s in sources if s.name]
        if names and (look := looks.get(group)):
            found.append((group, names, tuple(look.color), look.show_highlight, look.show_own_objects))
    return found


def switch(group: str, what: str) -> None:
    look = next((c for c in tool.Clash.get_clash_props().group_highlight_colors if c.name == group), None)
    if look is not None:
        prop = "show_highlight" if what == "CLASHES" else "show_own_objects"
        setattr(look, prop, not getattr(look, prop))


def active_set():
    return tool.Clash.get_clash_props().active_clash_set


def _set_note(clash_set) -> str:
    n = sum(len(s) for s in clash_set.get_clash_sources().values())
    found = _plural(len(clash_set.clashes), "clash") if clash_set.clashes_loaded else "not run or loaded"
    return f"{_plural(n, 'file')}   {found}"


def _choose_set(index: int):
    def do(context, operator):
        tool.Clash.get_clash_props().active_clash_set_index = index
        menus.show(MODE, "")

    return do


def _new_set(context, operator) -> None:
    bpy.ops.bim.add_clash_set()
    props = tool.Clash.get_clash_props()
    props.active_clash_set_index = len(props.clash_sets) - 1
    menus.show(MODE, "FILES" if files() else "")


def _tick(path: str):
    """In a group of its own, so that it is checked against all other files; or out of the set."""

    def do(context, operator):
        clash_set = active_set()
        sources = clash_set.get_clash_sources()
        if group := group_of(clash_set, path):
            taken = sources[group]
            for i in reversed(range(len(taken))):
                if _path(taken[i].name) == _path(path):
                    taken.remove(i)
        elif free := next((g for g, s in sources.items() if not len(s)), None):
            sources[free].add().name = bpy.path.relpath(path) if _can_be_relative(path) else path
        else:
            operator.report(
                {"WARNING"}, f"A set can have {len(sources)} groups. Put this file in one of them under Panels"
            )
            return
        bpy.ops.ed.undo_push(message="Files to Clash")

    return do


def _can_be_relative(path: str) -> bool:
    here = bpy.data.filepath
    return bool(here) and os.path.splitdrive(here)[0].lower() == os.path.splitdrive(path)[0].lower()


def _load_results() -> None:
    """The results of an earlier run, when the set has none loaded."""
    if not active_set().clashes_loaded and bpy.ops.bim.load_executed_clash.poll():
        bpy.ops.bim.load_executed_clash()


def activate_all(context, operator) -> None:
    from bonsai.bim.module.clash import history

    _load_results()
    clash_set = active_set()
    if not len(clash_set.clashes):
        text = "No clashes were found" if clash_set.clashes_loaded else "Press Execute first"
        operator.report({"INFO"}, text)
        return
    shown = history.visible_rows(clash_set)  # as the list in the panel is filtered
    chosen = 0
    for i, clash in enumerate(clash_set.clashes):
        clash.selected = shown is None or i in shown
        chosen += clash.selected
    if not chosen:
        operator.report({"INFO"}, "The filter under Panels hides all clashes")
        return
    bpy.ops.bim.select_clash("EXEC_DEFAULT", True, move_camera=False)
    operator.report({"INFO"}, f"{_plural(chosen, 'clash')} shown")


# --- issues ----------------------------------------------------------------------------------------------------


def bcf():
    return tool.Bcf2.get_bcf_props()


def has_project() -> bool:
    return bcfstore.Bcf2Store.get_bcfxml() is not None


def is_saved() -> bool:
    """Has it a file of our own that a new issue can be saved to at once?"""
    path = bcf().bcf_file
    return bool(path) and not bcfstore.is_protected(path) and bcfstore.is_own_file(path)


def _save(operator) -> None:
    """To our own file. A file that was received is never written to."""
    if not is_saved():
        operator.report({"WARNING"}, "The issue has no file yet: press Issues, then Save")
        return
    try:
        level, message = bcfstore.save_own_copy()
    except Exception as e:
        level, message = "ERROR", f"The BCF file could not be saved: {e}"
    if level != "INFO" and message:
        operator.report({level}, message)


def _run_bcf(name: str, **settings):
    def do(context, operator):
        menus.show(MODE, "")
        getattr(bpy.ops.bcf2, name)("INVOKE_DEFAULT", True, **settings)

    return do


def _open_topic(index: int):
    def do(context, operator):
        bpy.ops.bcf2.open_topic_viewpoint("EXEC_DEFAULT", True, index=index)

    return do


# --- the bar ---------------------------------------------------------------------------------------------------


def tiles(context, key: str) -> list[Tile]:
    if key == "SETS":
        props = tool.Clash.get_clash_props()
        now = props.active_clash_set_index
        found = [Tile(s.name, _choose_set(i), _set_note(s), i == now) for i, s in enumerate(props.clash_sets)]
        return [*found, Tile("New Clash Set", _new_set)]
    if key == "FILES":
        clash_set = active_set()
        found = []
        for name, path in files() if clash_set else ():
            group = group_of(clash_set, path)
            found.append(Tile(name, _tick(path), f"Group {group.upper()}" if group else "not checked", bool(group)))
        return found
    topics = bcf().topics if has_project() else ()
    now = bcf().active_topic_index
    return [
        Tile("Open BCF", _run_bcf("load_bcf_project")),
        Tile("Save BCF", _run_bcf("save_bcf_project", save_current_bcf=True)),
        *(
            Tile(t.title, _open_topic(i), "   ".join(p for p in (t.status, t.assigned_to) if p), i == now)
            for i, t in enumerate(topics)
        ),
    ]


def ready(context, key: str) -> bool:
    clash_set = active_set()
    if key == "FILES":
        return bool(files())
    if key == "RUN":
        return clash_set is not None and bool(clash_set.get_group_pairs())
    if key == "ACTIVATE":
        return clash_set is not None and (not clash_set.clashes_loaded or bool(len(clash_set.clashes)))
    if key == "EDIT":
        return has_project() and bcf().active_topic is not None
    return True


def strip(context) -> Tile | None:
    if (clash_set := active_set()) is None:
        return None
    return Tile(clash_set.name, lambda c, o: bpy.ops.bim.fork_simple_clash_set("INVOKE_DEFAULT"), _set_note(clash_set))


def press(context, key: str, operator) -> None:
    from . import modes

    if key == "FILES":
        _look_up_again()
    if key == "PANELS":
        modes.toggle_panels(context.window, MODE)
    elif key == "ISSUES":
        issues.show(not issues.is_open)
    elif key == "SETS":
        menus.show(MODE, key)
    elif key == "NEW":
        bpy.ops.bim.fork_simple_issue("INVOKE_DEFAULT", new=True)
    elif key == "EDIT":
        if has_project() and bcf().active_topic is not None:
            issues.show(True)
            bpy.ops.bim.fork_simple_issue_type("INVOKE_DEFAULT", key="NEW_COMMENT")
        else:
            operator.report({"INFO"}, "Choose an issue under Issues first")
    elif key == "CLEAR":
        if _is_viewpoint_open(context):
            bpy.ops.bcf2.close_bcf_viewpoint()
        if bpy.ops.bim.hide_clash.poll():
            bpy.ops.bim.hide_clash()
    elif key == "FILES" and not files():
        operator.report({"INFO"}, "No linked IFC file is loaded. Link the files to check first")
    elif active_set() is None and key == "FILES":
        _new_set(context, operator)
    elif active_set() is None:
        operator.report({"INFO"}, "Press Files and tick what to check first")
    elif key == "FILES":
        menus.show(MODE, key)
    elif key == "RUN":
        if len(active_set().get_group_pairs()) == 0:
            operator.report({"INFO"}, "Press Files and tick at least two files")
        else:
            menus.run(
                context,
                Tile("Execute", lambda c, o: bpy.ops.bim.execute_blender_clash("INVOKE_DEFAULT", True)),
                operator,
            )
    elif key == "ACTIVATE":
        menus.run(context, Tile("Activate All", activate_all), operator)


def _is_viewpoint_open(context) -> bool:
    from bonsai.bim.module.bcf2.operator import _is_viewpoint_open as is_open

    return bool(is_open(context))


class ClashSetSettings(bpy.types.Operator):
    bl_idname = "bim.fork_simple_clash_set"
    bl_label = "Clash Set"
    bl_description = "Name of the set, and what counts as a clash"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=380, confirm_text="Done")

    def draw(self, context):
        clash_set, layout = active_set(), self.layout
        if clash_set is None:
            return
        layout.use_property_split, layout.use_property_decorate = True, False
        layout.prop(clash_set, "name")
        layout.prop(clash_set, "mode")
        if clash_set.mode == "intersection":
            layout.prop(clash_set, "tolerance")
        elif clash_set.mode == "collision":
            layout.prop(clash_set, "allow_touching")
        else:
            layout.prop(clash_set, "clearance")

    def execute(self, context):
        return {"FINISHED"}


def _values(attribute: str, fallback: tuple):
    """What can be chosen: the project's own words when a BCF file is open."""

    def search(self, context, text):
        return bcf_prop.get_extensions_items(self, context, text, attribute) if has_project() else list(fallback)

    return search


def no_author() -> bool:
    return bcf().author.strip() in ("", "john@doe.com")  # Bonsai's example must not be sent to anyone


class Issue(bpy.types.Operator):
    bl_idname = "bim.fork_simple_issue"
    bl_label = "Issue"
    bl_description = "Write an issue about what you see, or change and comment the one that is chosen"
    bl_options = {"UNDO", "INTERNAL"}

    new: bpy.props.BoolProperty(options={"SKIP_SAVE"})
    title: bpy.props.StringProperty(name="Title")
    description: bpy.props.StringProperty(name="Description")
    comment: bpy.props.StringProperty(name="New Comment")
    status: bpy.props.StringProperty(
        name="Status", search=_values("topic_statuses", ("Open", "Closed")), search_options={"SUGGESTION"}
    )
    priority: bpy.props.StringProperty(
        name="Priority", search=_values("priorities", ("Low", "Normal", "High")), search_options={"SUGGESTION"}
    )
    assigned_to: bpy.props.StringProperty(
        name="Assigned To", search=_values("users", ()), search_options={"SUGGESTION"}
    )
    due_date: bpy.props.StringProperty(name="Due Date", description="Such as 2027-01-31")

    _kept: dict = {}  # what was written in an issue that could not be made
    FIELDS = ("title", "description", "status", "priority", "assigned_to", "due_date")

    def invoke(self, context, event):
        topic = None if self.new else bcf().active_topic
        for key in self.FIELDS:
            setattr(self, key, (getattr(topic, key) or "") if topic else "")
        self.due_date = self.due_date[:10]
        self.comment = ""
        if self.new:
            for key, value in Issue._kept.items():
                setattr(self, key, value)
        title = "New Issue" if self.new else "Issue"
        return context.window_manager.invoke_props_dialog(
            self, width=520, title=title, confirm_text="Create Issue" if self.new else "Save"
        )

    def default_title(self) -> str:
        return f"Issue {len(bcf().topics) + 1 if has_project() else 1}"

    def wrong_date(self) -> bool:
        from bonsai.bim.module.bcf2.operator import _parse_due_date

        return bool(_parse_due_date(self.due_date)[1])

    def draw(self, context):
        layout = self.layout
        col = layout.column()
        col.use_property_split, col.use_property_decorate = True, False
        if self.new:
            col.prop(self, "title", placeholder=self.default_title())
        else:
            col.prop(self, "title")
        col.prop(self, "description")
        col.prop(self, "status", placeholder="As the newest issue" if self.new else "")
        col.prop(self, "priority")
        col.prop(self, "assigned_to")
        row = col.row()
        row.alert = self.wrong_date()
        row.prop(self, "due_date", placeholder="2027-01-31")
        if self.new:
            row = col.row()
            row.alert = no_author()
            row.prop(bcf(), "author", text="Your E-mail")
        elif topic := bcf().active_topic:
            shown = [c for c in topic.comments if c.comment.strip()]
            box = layout.box().column(align=True)
            box.label(text=_plural(len(shown), "comment") if shown else "No comments yet")
            for comment in shown[-8:]:
                box.label(text=f"{comment.date[:10]}  {comment.author}:  {comment.comment}")
        col = layout.column()
        col.use_property_split, col.use_property_decorate = True, False
        col.prop(self, "comment", text="Comment")
        if self.new:
            layout.label(text="The view as it is now goes with it, with a picture", icon="CAMERA_DATA")

    def execute(self, context):
        if self.wrong_date():
            self.due_date = ""
            self.report({"WARNING"}, "The due date was not a date such as 2027-01-31 and was left out")
        if self.new:
            if no_author():
                Issue._kept = {key: getattr(self, key) for key in (*self.FIELDS, "comment")}
                self.report({"ERROR"}, "Fill in your e-mail: every issue says who wrote it. Press New Issue again")
                return {"CANCELLED"}
            Issue._kept = {}
            title = self.title.strip() or self.default_title()
            if not has_project():
                bpy.ops.bcf2.new_bcf_project()
            if bpy.ops.bcf2.add_bcf_topic() != {"FINISHED"}:
                return {"CANCELLED"}
        else:
            title = self.title.strip()
            if bcf().active_topic is None or not title:
                self.report({"ERROR"}, "An issue needs a title")
                return {"CANCELLED"}
        topic = bcf().active_topic
        topic.title = title
        for key in self.FIELDS[1:]:
            value = getattr(self, key).strip()
            if key == "status" and not value:
                continue  # BCF needs one
            setattr(topic, key, value)
        bpy.ops.bcf2.edit_bcf_topic()
        if self.comment.strip():
            bcf().has_related_viewpoint = False
            bcf().comment = self.comment.strip()
            bpy.ops.bcf2.add_bcf_comment()
        issues.show(True)
        _save(self)
        return {"FINISHED"}
