# Bonsai - OpenBIM Blender Add-on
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

"""The window with the issues in Clashes: the list with a camera before each, and all that is written in the one that is
chosen. A click on a text opens it for typing, Enter keeps it. The issues are those of BCF Project 2, and are changed with
its own operators, so the panel shows the same."""

import time
from functools import lru_cache

import blf
import bpy

import bonsai.tool as tool
from bonsai.bim.module.bcf2 import bcfstore
from bonsai.bim.module.bcf2 import prop as bcf_prop
from bonsai.bim.module.project import hidden_list

FIELD = (0.075, 0.08, 0.09, 1.0)
MARKED = (0.62, 0.22, 0.10, 1.0)
CAMERA = [[(3, 7), (8, 7), (10, 4), (14, 4), (16, 7), (21, 7), (21, 19), (3, 19), (3, 7)], ((12, 13), 3.6)]
CROSS = [[(6, 6), (18, 18)], [(18, 6), (6, 18)]]
PLUS = [[(12, 5), (12, 19)], [(5, 12), (19, 12)]]
AGAIN = [[(19, 9), (16, 6), (12, 5), (8, 6), (5, 9), (5, 14), (8, 18), (12, 19), (16, 18), (19, 15)], [(19, 4), (19, 9), (14, 9)]]  # fmt: skip

# key: (label, the property of the topic, the project's own list of values)
CHOICES = {
    "STATUS": ("Status", "status", "topic_statuses"),
    "TYPE": ("Type", "type", "topic_types"),
    "PRIORITY": ("Priority", "priority", "priorities"),
    "STAGE": ("Stage", "stage", "stages"),
    "ASSIGNED": ("Assigned to", "assigned_to", "users"),
    "DUE": ("Due date", "due_date", ""),
}
TEXTS = {"TITLE": "title", "DESCRIPTION": "description"}
LONG = ("DESCRIPTION", "COMMENT", "NEW_COMMENT")  # Shift Enter begins a new line
ORDER = ("TITLE", "DESCRIPTION", *CHOICES, "NEW_COMMENT")  # Tab

is_open = False
first = {"LIST": 0, "BODY": 0}  # the uppermost line that is shown
_fits = {"LIST": 1, "BODY": 1}
_count = {"LIST": 0, "BODY": 0}
_tracks: dict[str, tuple] = {}  # (bottom, top) of the scrollbars
_window: dict[int, tuple] = {}  # region: (x0, y0, x1, y1), and where the list ends
_remembered = ""  # the issue that was chosen in the last step Ctrl Z goes back to
_followed = None  # the issue the list was last scrolled to
_places: dict[tuple, tuple] = {}  # field: where its text stands, to put the caret where it is clicked
typing: "Typing | None" = None
_written: list = [0, 0]  # the line with the caret, and the last one that belongs to it
_seen: tuple = ()  # what was typed when the window last followed the caret


def bcf():
    from . import clash_menu

    return clash_menu.bcf()


def topics() -> list:
    from . import clash_menu

    return list(bcf().topics) if clash_menu.has_project() else []


def chosen():
    found, now = topics(), bcf().active_topic_index
    return found[max(0, min(now, len(found) - 1))] if found else None


def forget() -> None:
    global typing, _followed, _remembered
    typing, _followed, _remembered = None, None, ""
    first.update(LIST=0, BODY=0)
    _window.clear()
    _places.clear()


def remember() -> None:
    """Choosing an issue is no step for Ctrl Z. Before the chosen one is changed it becomes one, or undoing the change
    would also go back to the issue that was chosen earlier, and the next change would land in that one."""
    global _remembered
    now = chosen().name if chosen() else ""
    if now != _remembered:
        _remembered = now
        bpy.ops.ed.undo_push(message="Choose Issue")


def show(on: bool) -> None:
    global is_open
    is_open = on


# --- typing ----------------------------------------------------------------------------------------------------


class Typing:
    """A text that is being changed: where the caret is, and from where it is marked."""

    def __init__(self, key: str, guid: str, text: str, choices: list[str]):
        self.key, self.guid, self.text, self.before = key, guid, text, text
        self.caret = self.mark = len(text)
        self.choices, self.picked, self.wrong = choices, -1, ""

    def marked(self) -> tuple[int, int]:
        return min(self.caret, self.mark), max(self.caret, self.mark)

    def mark_all(self) -> None:
        self.mark, self.caret = 0, len(self.text)

    def put(self, words: str) -> None:
        a, b = self.marked()
        self.text = self.text[:a] + words + self.text[b:]
        self.caret = self.mark = a + len(words)
        self.wrong, self.picked = "", -1

    def move(self, to: int, marking: bool) -> None:
        self.caret = max(0, min(to, len(self.text)))
        if not marking:
            self.mark = self.caret

    def word(self, step: int) -> int:
        """Where the next word begins, or the one before."""
        at = self.caret
        if step < 0:
            while at > 0 and self.text[at - 1].isspace():
                at -= 1
            while at > 0 and not self.text[at - 1].isspace():
                at -= 1
            return at
        while at < len(self.text) and not self.text[at].isspace():
            at += 1
        while at < len(self.text) and self.text[at].isspace():
            at += 1
        return at

    def erase(self, step: int, whole_word: bool) -> None:
        if self.caret == self.mark:
            self.mark = self.word(step) if whole_word else max(0, min(self.caret + step, len(self.text)))
        self.put("")

    def fitting(self) -> list[str]:
        """The values to choose from: all of them until something is typed."""
        typed = self.text.strip().lower()
        if self.text == self.before:
            return self.choices
        return [c for c in self.choices if typed in c.lower()]


@lru_cache(maxsize=256)
def spans(text: str, size: float, wide: float) -> tuple[tuple[int, int], ...]:
    """(from, to) in the text of every line it is written on. A line break and the space it breaks at are left out."""
    blf.size(0, size)
    found, start = [], 0
    for paragraph in text.split("\n"):
        end, at = start + len(paragraph), start
        while True:
            to = end
            if blf.dimensions(0, text[at:to])[0] > wide:
                low, high = at + 1, to  # the longest piece that fits
                while low < high:
                    middle = (low + high + 1) // 2
                    if blf.dimensions(0, text[at:middle])[0] <= wide:
                        low = middle
                    else:
                        high = middle - 1
                space = text.rfind(" ", at + 1, low + 1)
                to = space if space > at else low
            found.append((at, to))
            if to >= end:
                break
            at = to + 1 if text[to] == " " else to
        start = end + 1
    return tuple(found)


def _line_of(lines, at: int) -> int:
    return next((i for i in reversed(range(len(lines))) if lines[i][0] <= at), 0)


def _caret_at(field: tuple, x: float, y: float) -> int:
    """The place in the text that is nearest to the pointer."""
    if field not in _places or typing is None:
        return len(typing.text) if typing else 0
    left, top, high, wide, size = _places[field]
    lines = spans(typing.text, size, wide)
    a, b = lines[max(0, min(int((top - y) // high), len(lines) - 1))]
    blf.size(0, size)
    return min(range(a, b + 1), key=lambda i: abs(left + blf.dimensions(0, typing.text[a:i])[0] - x))


def _value(key: str, guid: str) -> str:
    topic = chosen()
    if key == "AUTHOR":
        return bcf().author
    if key == "PROJECT":
        return bcf().name
    if key == "NEW_COMMENT" or topic is None:
        return ""
    if key == "COMMENT":
        found = topic.comments.get(guid)
        return found.comment if found else ""
    text = getattr(topic, TEXTS[key] if key in TEXTS else CHOICES[key][1])
    return text[:10] if key == "DUE" else text


def _choices(context, key: str) -> list[str]:
    if key not in CHOICES or not (values := CHOICES[key][2]):
        return []
    found = bcf_prop.get_extensions_items(None, context, "", values)
    prop = CHOICES[key][1]
    for topic in topics():  # and those that the other issues use
        if (value := getattr(topic, prop)) and value not in found:
            found.append(value)
    return found


def _refusal(key: str, text: str) -> str:
    from bonsai.bim.module.bcf2.operator import _parse_due_date

    text = text.strip()
    if key == "TITLE" and not text:
        return "An issue needs a name"
    if key == "DUE" and _parse_due_date(text)[1]:
        return "Write the date as 2027-01-31"
    if key in ("STATUS", "TYPE") and not text and _is_version_3():
        return "This BCF version needs one"
    if key == "AUTHOR" and "@" not in text:
        return "An e-mail address"
    return ""


def _is_version_3() -> bool:
    return (bcfstore.Bcf2Store.get_bcfxml().version.version_id or "").startswith("3")


class WriteIssue(bpy.types.Operator):
    bl_idname = "bim.fork_simple_issue_write"
    bl_label = "Change Issue"
    bl_options = {"UNDO", "INTERNAL"}

    key: bpy.props.StringProperty()
    guid: bpy.props.StringProperty()
    text: bpy.props.StringProperty()

    def execute(self, context):
        from bonsai.bim.module.bcf2.operator import _now, _parse_due_date

        props, topic, text = bcf(), chosen(), self.text.strip()
        if self.key == "AUTHOR":
            props.author = text
            return {"FINISHED"}
        if self.key == "PROJECT":
            props.name = text
            return {"FINISHED"}
        handler = bcfstore.Bcf2Store.get_bcfxml().topics.get(topic.name) if topic else None
        if handler is None:
            self.report({"ERROR"}, "This issue is no longer in the BCF file")
            return {"CANCELLED"}
        if self.key == "NEW_COMMENT":
            props.has_related_viewpoint, props.comment = False, text
            bpy.ops.bcf2.add_bcf_comment()
            return {"FINISHED"}
        if self.key == "COMMENT":
            topic.comments[self.guid].comment = text
            bpy.ops.bcf2.edit_bcf_comment(comment_guid=self.guid)
            return {"FINISHED"}
        name = TEXTS[self.key] if self.key in TEXTS else CHOICES[self.key][1]
        setattr(topic, name, text)
        if _is_version_3() and not (topic.status and topic.type):
            # a file that lacks what its version asks for: Bonsai would refuse every other change too
            value = _parse_due_date(text)[0] if self.key == "DUE" else text or None
            setattr(handler.topic, {"status": "topic_status", "type": "topic_type"}.get(name, name), value)
            bcfstore.Bcf2Store.dirty = True
        else:
            bpy.ops.bcf2.edit_bcf_topic()
        from . import clash_menu

        if not clash_menu.no_author():
            handler.topic.modified_date, handler.topic.modified_author = _now(), props.author
            topic.modified_date, topic.modified_author = str(handler.topic.modified_date), props.author
        return {"FINISHED"}


class TypeInIssue(bpy.types.Operator):
    bl_idname = "bim.fork_simple_issue_type"
    bl_label = "Type in the Issue"
    bl_options = {"INTERNAL"}

    key: bpy.props.StringProperty()
    guid: bpy.props.StringProperty()

    def invoke(self, context, event):
        self.area, self.region = context.area, context.region
        self.open(context, self.key, self.guid)
        if self.key not in CHOICES and (at := _hover_point(context)) is not None:
            typing.move(_caret_at((self.key, self.guid), *at), False)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def open(self, context, key: str, guid: str) -> None:
        global typing
        typing = Typing(key, guid, _value(key, guid), _choices(context, key))
        if key in CHOICES:
            typing.mark_all()  # chosen or typed anew more often than changed
        self.topic = chosen().name if chosen() else ""
        self.area.tag_redraw()

    def end(self) -> set[str]:
        global typing
        typing = None
        self.area.tag_redraw()
        return {"FINISHED"}

    def cancel(self, context):
        self.end()

    def keep(self) -> bool:
        """What was typed; False when it can't be kept as it is."""
        if typing.picked >= 0 and typing.picked < len(found := typing.fitting()):
            typing.text = found[typing.picked]
        text = typing.text.strip()
        if text == typing.before.strip() or (not text and typing.key in ("COMMENT", "NEW_COMMENT")):
            return True
        if refusal := _refusal(typing.key, text):
            typing.wrong = refusal
            self.area.tag_redraw()
            return False
        remember()
        bpy.ops.bim.fork_simple_issue_write("EXEC_DEFAULT", True, key=typing.key, guid=typing.guid, text=text)
        return True

    def modal(self, context, event):
        if typing is None or not is_open or (chosen().name if chosen() else "") != self.topic:
            return self.end()
        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE", "TIMER"}:
            return {"PASS_THROUGH"}
        if event.type == "MOUSEMOVE":
            return {"PASS_THROUGH"}
        if event.value not in {"PRESS", "DOUBLE_CLICK"}:
            return {"RUNNING_MODAL"}
        if event.type in {"LEFTMOUSE", "RIGHTMOUSE"}:
            return self.click(context, event)
        if event.type == "ESC":
            return self.end()
        if event.type in {"RET", "NUMPAD_ENTER"} and not (event.shift and typing.key in LONG):
            return self.end() if self.keep() else {"RUNNING_MODAL"}
        if event.type == "TAB":
            if self.keep():
                places = [k for k in ORDER]
                now = places.index(typing.key) if typing.key in places else 0
                self.open(context, places[(now + (-1 if event.shift else 1)) % len(places)], "")
            return {"RUNNING_MODAL"}
        self.press(context, event)
        self.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def click(self, context, event):
        from . import overlay

        x, y = event.mouse_x - self.region.x, event.mouse_y - self.region.y
        action = None
        for x0, y0, x1, y1, a in overlay._buttons.get(self.region.as_pointer(), ()):
            if x0 <= x <= x1 and y0 <= y <= y1:
                action = a
        if action == ("issue", "edit", typing.key, typing.guid):
            if event.value == "DOUBLE_CLICK":
                typing.mark_all()
            else:
                typing.move(_caret_at((typing.key, typing.guid), x, y), event.shift)
            self.area.tag_redraw()
            return {"RUNNING_MODAL"}
        if action and action[:2] == ("issue", "pick"):
            typing.text, typing.picked = action[2], -1
            return self.end() if self.keep() else {"RUNNING_MODAL"}
        if not self.keep():
            return {"RUNNING_MODAL"}
        self.end()
        return {"FINISHED", "PASS_THROUGH"}  # and the click does what it was meant for

    def press(self, context, event) -> None:
        t, key, whole = typing, event.type, event.ctrl or event.oskey
        if key in {"BACK_SPACE", "DEL"}:
            t.erase(-1 if key == "BACK_SPACE" else 1, whole)
        elif key in {"RET", "NUMPAD_ENTER"}:
            t.put("\n")
        elif key in {"LEFT_ARROW", "RIGHT_ARROW"}:
            step = -1 if key == "LEFT_ARROW" else 1
            if t.caret != t.mark and not event.shift:
                t.move(t.marked()[step > 0], False)
            else:
                t.move(t.word(step) if whole else t.caret + step, event.shift)
        elif key in {"UP_ARROW", "DOWN_ARROW"}:
            step = -1 if key == "UP_ARROW" else 1
            if t.key in CHOICES:
                t.picked = max(-1, min(t.picked + step, len(t.fitting()) - 1))
            elif (t.key, t.guid) in _places:
                _left, _top, _high, wide, size = _places[t.key, t.guid]
                lines = spans(t.text, size, wide)
                now = _line_of(lines, t.caret)
                if 0 <= now + step < len(lines):
                    a, b = lines[now + step]
                    t.move(min(a + t.caret - lines[now][0], b), event.shift)
                else:
                    t.move(0 if step < 0 else len(t.text), event.shift)
        elif key in {"HOME", "END"}:
            a, b = 0, len(t.text)
            if not whole and (t.key, t.guid) in _places:
                lines = spans(t.text, _places[t.key, t.guid][4], _places[t.key, t.guid][3])
                a, b = lines[_line_of(lines, t.caret)]
            t.move(a if key == "HOME" else b, event.shift)
        elif whole and key == "A":
            t.mark_all()
        elif whole and key in {"C", "X"}:
            a, b = t.marked()
            if a != b:
                context.window_manager.clipboard = t.text[a:b]
                if key == "X":
                    t.put("")
        elif whole and key == "V":
            words = context.window_manager.clipboard.replace("\r\n", "\n").strip("\n")
            t.put(words if t.key in LONG else " ".join(words.split()))
        elif event.unicode and event.unicode.isprintable() and not (event.ctrl and not event.alt) and not event.oskey:
            t.put(event.unicode)  # Ctrl with Alt: AltGr writes @


def _hover_point(context):
    from . import overlay

    return overlay._mouse.get(context.region.as_pointer())


# --- the window ------------------------------------------------------------------------------------------------


def over(region, x: float, y: float) -> str:
    """The part of the window that is under the pointer."""
    if not is_open or region.as_pointer() not in _window:
        return ""
    x0, y0, x1, y1, end = _window[region.as_pointer()]
    if not (x0 <= x <= x1 and y0 <= y <= y1):
        return ""
    return "LIST" if y > end else "BODY"


def scroll(part: str, to: int) -> None:
    first[part] = max(0, min(to, _count[part] - 1))


def draw(s, context, right: float, top: float) -> None:
    """At the right, under Blender's axes."""
    global _followed
    from . import overlay as o

    _places.clear()
    if not is_open:
        _window.pop(s.region.as_pointer(), None)
        return
    u, size = s.u, 11 * s.u
    wide = max(260 * u, min(360 * u, (s.right - s.left) * 0.42))
    x1, x0 = right, right - wide
    low = max(s.bottom + 14 * u, hidden_list.tops.get(s.region.as_pointer(), 0.0) + 10 * u)
    low = o._clear_of_the_bar(s, x0, low)
    if top - low < 170 * u:
        return
    found, topic = topics(), chosen()
    high = 28 * u
    room = top - low - 40 * u
    rows = min(len(found), max(3, int(room * (0.36 if topic else 0.9) // high)))
    now = bcf().active_topic_index
    _count["LIST"], _fits["LIST"] = len(found), rows
    if topic is not None and _followed != topic.name:  # another one was chosen: it is seen, and read from its start
        if not first["LIST"] <= now < first["LIST"] + rows:
            first["LIST"] = now - rows // 2
        _followed, first["BODY"] = topic.name, 0
    first["LIST"] = max(0, min(first["LIST"], len(found) - rows))
    lines = _body(s, o, context, topic, x0 + 12 * u, x1 - 16 * u) if topic else []
    space = room - rows * high - 10 * u
    _follow_the_caret(lines, space)
    shown, used = _shown(lines, space)
    tall = 40 * u + max(rows * high, 26 * u) + (used + 14 * u if lines else 6 * u)
    y = top
    o._card(x0 - 3 * u, y - tall - 3 * u, x1 + 3 * u, y + 3 * u, (*o.CARD[:3], 0.97), 9 * u)
    s.buttons.append((x0 - 3 * u, y - tall - 3 * u, x1 + 3 * u, y + 3 * u, ("nothing",)))
    _header(s, o, x0, x1, y, found)
    y -= 38 * u
    if not found:
        o._write("No issues yet. New makes one of what you see", x0 + 12 * u, y - 16 * u, size, o.DIM)
    is_view = _view_is_open(context)
    bar = 12 * u if len(found) > rows else 0
    for i in range(first["LIST"], first["LIST"] + rows):
        _row(s, o, found[i], i, i == now, is_view, x0 + 5 * u, x1 - 5 * u - bar, y)
        y -= high
    if bar:
        _scrollbar(s, o, "LIST", x1 - 12 * u, y + rows * high, y)
    y = min(y, top - 64 * u)
    _window[s.region.as_pointer()] = (x0, top - tall, x1, top, y - 4 * u)
    if not lines:
        return
    o._card(x0 + 10 * u, y - 5 * u, x1 - 10 * u, y - 4 * u, o.HOVER, 0)
    y -= 12 * u
    above = y
    for line_high, paint in shown:
        paint(y)
        y -= line_high
    if len(shown) < len(lines):
        _scrollbar(s, o, "BODY", x1 - 11 * u, above, y)


def _follow_the_caret(lines: list, space: float) -> None:
    """What is typed is seen, also when the field was below the edge."""
    global _seen
    now = (typing.key, typing.guid, typing.text, typing.caret) if typing else ()
    if now == _seen:
        return
    _seen = now
    if not typing or not lines:
        return
    at, last = _written
    top = min(first["BODY"], at)
    while top < at and sum(line[0] for line in lines[top : last + 1]) > space:
        top += 1
    first["BODY"] = top


def _shown(lines: list, space: float) -> tuple[list, float]:
    """The lines from the first one on that there is room for. The last ones fill the window when it is scrolled down."""
    _count["BODY"] = len(lines)
    last, left = len(lines), space
    while last > 0 and lines[last - 1][0] <= left:
        left -= lines[last - 1][0]
        last -= 1
    first["BODY"] = max(0, min(first["BODY"], last))
    shown, used = [], 0.0
    for line in lines[first["BODY"] :]:
        if used + line[0] > space:
            break
        shown.append(line)
        used += line[0]
    _fits["BODY"] = max(1, len(shown))
    return shown, used


def _view_is_open(context) -> bool:
    from . import clash_menu

    return clash_menu._is_viewpoint_open(context)


def _header(s, o, x0: float, x1: float, y: float, found: list) -> None:
    from . import clash_menu

    u, size = s.u, 11 * s.u
    x = x1 - 6 * u
    unsaved = bcfstore.Bcf2Store.dirty
    buttons = [("new", "New", None)]
    if found or clash_menu.has_project():
        # A new issue goes to our own file at once, changes in the fields wait for Save: the word tells which it is.
        is_safe = not unsaved and bcf().bcf_file
        buttons.append(("save", "Saved" if is_safe else "Save", o.HOT if unsaved else None))
    buttons.append(("open", "Open", None))
    for what, name, back in buttons:
        w = o._width(name, size) + 18 * u
        x -= w
        s.button(x, y - 30 * u, x + w, y - 5 * u, ("issue", what), back)
        o._write(name, x + 9 * u, y - 21 * u, size, o.TEXT if back or what != "save" else o.DIM)
        x -= 2 * u
    o._write("Issues", x0 + 12 * u, y - 21 * u, 13 * u, o.TEXT)
    count = x0 + 20 * u + o._width("Issues", 13 * u)
    if found and count + 24 * u < x:
        o._write(str(len(found)), count, y - 21 * u, size, o.DIM)


def _row(s, o, topic, index: int, on: bool, is_view: bool, x0: float, x1: float, y: float) -> None:
    u, size, small = s.u, 11 * s.u, 10 * s.u
    s.button(x0, y - 27 * u, x1, y - 1 * u, ("issue", "choose", index), o.LIGHT if on else None)
    ink = o.DARK if on else o.TEXT
    if topic.has_viewpoint:
        look = ("issue", "look", index)
        s.button(x0, y - 27 * u, x0 + 28 * u, y - 1 * u, look, o.HOT if on and is_view else None)
        lit = o.TEXT if o._hover == look or (on and is_view) else ink
        o._icon(CAMERA, x0 + 6 * u, y - 5 * u, 17 * u, lit)
    status = o._short(topic.status, small, (x1 - x0) * 0.3)
    right = x1 - 8 * u - o._width(status, small)
    o._write(status, right, y - 18 * u, small, o.DARK if on else o.DIM)
    o._write(o._short(topic.title, size, right - x0 - 42 * u), x0 + 34 * u, y - 18 * u, size, ink)


def _scrollbar(s, o, part: str, x: float, top: float, bottom: float) -> None:
    u, action = s.u, ("issue", "bar", part)
    _tracks[part] = (bottom, top)
    count, fits = max(_count[part], 1), _fits[part]
    s.buttons.append((x - 4 * u, bottom, x + 10 * u, top, action))
    o._card(x + 1 * u, bottom + 2 * u, x + 6 * u, top - 2 * u, FIELD, 2.5 * u)
    track = top - bottom - 4 * u
    long = max(18 * u, track * fits / count)
    at = top - 2 * u - (track - long) * first[part] / max(count - fits, 1)
    o._card(x + 1 * u, at - long, x + 6 * u, at, o.TEXT if o._hover == action else o.OFF, 2.5 * u)


def _body(s, o, context, topic, x0: float, x1: float) -> list[tuple]:
    """(height, paint(y)) of each line about the issue."""
    u, size, small, high = s.u, 11 * s.u, 10 * s.u, 15 * s.u
    lines = []

    def label(name: str):
        lines.append((17 * u, lambda y: o._write(name, x0, y - 13 * u, small, o.DIM)))

    def gap(tall: float = 7):
        lines.append((tall * u, lambda y: None))

    def field(key: str, guid: str = "", hint: str = "", left: float = x0, plain: bool = False, name: str = ""):
        """One line for each line of the text, so that a long one can be scrolled through."""
        live = typing if typing and (typing.key, typing.guid) == (key, guid) else None
        text = live.text if live else _value(key, guid)
        wide = x1 - left - 16 * u
        found, action = spans(text, size, wide), ("issue", "edit", key, guid)
        for i, (a, b) in enumerate(found):
            top, last = 5 * u if i == 0 else 0, 5 * u if i == len(found) - 1 else 0

            def paint(y, i=i, a=a, b=b, top=top, last=last):
                back = o.DARK if live else o.HOVER if o._hover == action else None if plain else FIELD
                y0 = y - high - top - last
                if i == 0:
                    _places[key, guid] = (left + 8 * u, y - top, high, wide, size)
                    if name:
                        o._write(name, x0, y - top - 11 * u, small, o.DIM)
                elif (key, guid) not in _places:  # its first lines are scrolled away
                    _places[key, guid] = (left + 8 * u, y + i * high, high, wide, size)
                s.buttons.append((left, y0, x1, y, action))
                if back:
                    o._card(left, y0, x1, y, back, 4 * u if len(found) == 1 else 0)
                base = y - top - 11 * u
                if live:
                    _marking(o, live, text, a, b, left + 8 * u, base, high, size, u)
                if text:
                    o._write(text[a:b], left + 8 * u, base, size, o.TEXT)
                elif not live:
                    o._write(hint, left + 8 * u, base, size, o.OFF)

            lines.append((high + top + last, paint))
            if live and found[_line_of(found, live.caret)] == (a, b):
                _written[:] = [len(lines) - 1] * 2
        if live and live.wrong:
            lines.append((16 * u, lambda y: o._write(live.wrong, left + 8 * u, y - 12 * u, small, o.HOT)))
        if live and live.key in CHOICES:
            for i, value in enumerate(live.fitting()[:9]):

                def choose(y, i=i, value=value):
                    pick = ("issue", "pick", value)
                    s.button(left + 4 * u, y - 21 * u, x1, y, pick, o.LIGHT if live.picked == i else None)
                    o._write(value, left + 14 * u, y - 15 * u, size, o.DARK if live.picked == i else o.TEXT)

                lines.append((21 * u, choose))
            _written[1] = len(lines) - 1

    field("TITLE", hint="Name")
    gap(4)
    label("Description")
    field("DESCRIPTION", hint="What is it about?")
    gap()
    for key, (name, _prop, _values) in CHOICES.items():
        hint = "2027-01-31" if key == "DUE" else "-"
        field(key, hint=hint, left=x0 + 84 * u, name=name)
        gap(3)
    gap(4)
    lines.append((32 * u, lambda y: _views(s, o, context, topic, x0, x1, y)))
    gap(4)
    comments = [c for c in topic.comments if c.comment.strip()]
    label(f"Comments   {len(comments)}" if comments else "Comments")
    field("NEW_COMMENT", hint="Write a comment")
    gap(4)
    for comment in reversed(comments):  # the newest first
        guid, who = comment.name, f"{comment.date[:16].replace('T', ' ')}   {comment.author}"

        def head(y, guid=guid, who=who, view=comment.viewpoint):
            o._write(o._short(who, small, x1 - x0 - 54 * u), x0 + 8 * u, y - 14 * u, small, o.DIM)
            remove = ("issue", "remove", "COMMENT", guid)
            s.button(x1 - 22 * u, y - 19 * u, x1, y - 1 * u, remove)
            o._icon(CROSS, x1 - 17 * u, y - 4 * u, 12 * u, o.TEXT if o._hover == remove else o.OFF)
            if view:
                see = ("issue", "view", view)
                s.button(x1 - 46 * u, y - 19 * u, x1 - 24 * u, y - 1 * u, see)
                o._icon(CAMERA, x1 - 42 * u, y - 3 * u, 14 * u, o.TEXT if o._hover == see else o.DIM)

        lines.append((19 * u, head))
        field("COMMENT", guid, plain=True)
        gap(3)
    gap(4)
    for text in _history(topic):
        lines.append(
            (16 * u, lambda y, text=text: o._write(o._short(text, small, x1 - x0), x0, y - 12 * u, small, o.DIM))
        )
    gap()
    lines.append((26 * u, lambda y: _line_button(s, o, x0, x1, y, ("issue", "metadata"), "Files, links and labels")))
    lines.append(
        (26 * u, lambda y: _line_button(s, o, x0, x1, y, ("issue", "remove", "TOPIC", ""), "Delete this issue"))
    )
    gap()
    field("AUTHOR", hint="E-mail", left=x0 + 84 * u, name="You")
    gap(3)
    field("PROJECT", hint="-", left=x0 + 84 * u, name="Project")
    return lines


def _history(topic) -> list[str]:
    day = lambda text: text[:16].replace("T", " ")
    found = [f"Created {day(topic.creation_date)}   {topic.creation_author}"]
    if topic.modified_date:
        found.append(f"Changed {day(topic.modified_date)}   {topic.modified_author}")
    return found


def _line_button(s, o, x0: float, x1: float, y: float, action: tuple, name: str) -> None:
    u = s.u
    s.button(x0 - 4 * u, y - 24 * u, x1, y - 1 * u, action)
    o._write(name, x0 + 4 * u, y - 17 * u, 11 * u, o.TEXT if o._hover == action else o.DIM)


def _views(s, o, context, topic, x0: float, x1: float, y: float) -> None:
    """The pictures of the issue: open one, add what is seen now, take the chosen one again, or remove it."""
    u, size = s.u, 11 * s.u
    names = [item[0] for item in bcf_prop.getBcfViewpoints(None, context)]
    now = tool.Blender.get_enum_safe(topic, "viewpoints") or ""
    o._write("Views", x0, y - 19 * u, 10 * u, o.DIM)
    x, end = x0 + 84 * u, x1 - 84 * u
    for i, name in enumerate(names, 1):
        w = max(24 * u, o._width(str(i), size) + 14 * u)
        if x + w > end:
            o._write("...", x, y - 19 * u, size, o.DIM)
            break
        s.button(x, y - 28 * u, x + w, y - 3 * u, ("issue", "view", name), o.LIGHT if name == now else FIELD)
        o._write(str(i), x + (w - o._width(str(i), size)) / 2, y - 19 * u, size, o.DARK if name == now else o.TEXT)
        x += w + 3 * u
    marks = [("add_view", PLUS)] + ([("again", AGAIN), ("remove_view", CROSS)] if now else [])
    x = x1 - 27 * u * len(marks)
    for what, mark in marks:
        action = ("issue", what)
        s.button(x, y - 28 * u, x + 25 * u, y - 3 * u, action)
        o._icon(mark, x + 5 * u, y - 8 * u, 15 * u, o.TEXT if o._hover == action else o.DIM)
        x += 27 * u


def _marking(o, live: Typing, text: str, a: int, b: int, x: float, base: float, high: float, size: float, u: float):
    """What is marked in this line, and the caret."""
    start, end = live.marked()
    if start != end and start <= b and end >= a:
        left, right = o._width(text[a : max(a, start)], size), o._width(text[a : min(b, end)], size)
        o._card(x + left - u, base - 4 * u, x + right + u, base + high - 4 * u, MARKED, 1 * u)
    lines = spans(text, size, _places[live.key, live.guid][3])
    if lines[_line_of(lines, live.caret)] == (a, b):
        at = x + o._width(text[a : live.caret], size)
        o._card(at, base - 4 * u, at + 1.5 * u, base + high - 4 * u, o.TEXT, 0)


ABOUT = {
    "choose": "Read and change this issue. Double click to go to its view",
    "look": "Go to the view of this issue",
    "edit": "Click to type. Enter keeps it, Esc leaves it as it was",
    "pick": "Choose this",
    "view": "Go to this view",
    "add_view": "Add a view: what you see now, with a picture",
    "again": "Replace the chosen view with what you see now",
    "remove_view": "Remove the chosen view",
    "remove": "Delete this. Ctrl Z brings it back",
    "metadata": "The model files, links, labels and documents of this issue",
    "new": "Write an issue about what you see",
    "save": "Save the issues in a BCF file",
    "open": "Open a BCF file",
    "bar": "Pull, or use the mouse wheel",
}


def about(action: tuple) -> str:
    if action[1] == "save" and bcfstore.Bcf2Store.dirty:
        return "There are changes that are not in the BCF file yet. Click to save it, or press Ctrl S"
    if action[1] == "save" and (path := bcf().bcf_file):
        return f"Everything is saved in {path.replace(chr(92), '/').split('/')[-1]}. A new issue is saved at once"
    return ABOUT.get(action[1], "")


_clicked: tuple = (-1, 0.0)


def press(context, what: str, rest: list, operator) -> None:
    global _clicked
    from . import clash_menu

    if what in ("view", "add_view", "again", "remove_view", "remove"):
        remember()

    if what in ("choose", "look"):
        twice = _clicked[0] == rest[0] and time.monotonic() - _clicked[1] < 0.5
        _clicked = (-1, 0.0) if twice else (rest[0], time.monotonic())
        if what == "look" or twice:
            bpy.ops.bcf2.open_topic_viewpoint("EXEC_DEFAULT", True, index=rest[0])
        elif bcf().active_topic_index != rest[0]:
            bcf().active_topic_index = rest[0]
    elif what == "edit":
        bpy.ops.bim.fork_simple_issue_type("INVOKE_DEFAULT", key=rest[0], guid=rest[1])
    elif what == "view":
        try:
            chosen().viewpoints = rest[0]
        except TypeError:  # a comment about a view that has been removed
            operator.report({"INFO"}, "This view is no longer in the issue")
            return
        bpy.ops.bcf2.activate_bcf_viewpoint("EXEC_DEFAULT", True)
    elif what == "add_view":
        bpy.ops.bcf2.add_bcf_viewpoint("EXEC_DEFAULT", True)
    elif what == "again":
        bpy.ops.bcf2.update_bcf_viewpoint("EXEC_DEFAULT", True)
    elif what == "remove_view":
        bpy.ops.bcf2.remove_bcf_viewpoint("EXEC_DEFAULT", True)
    elif what == "remove" and rest[0] == "TOPIC":
        bpy.ops.bcf2.remove_bcf_topic("EXEC_DEFAULT", True)
        operator.report({"INFO"}, "The issue is deleted. Ctrl Z brings it back")
    elif what == "remove":
        bpy.ops.bcf2.remove_bcf_comment("EXEC_DEFAULT", True, comment_guid=rest[1])
    elif what == "metadata":
        bpy.ops.wm.call_panel("INVOKE_DEFAULT", name="BIM_PT_bcf2_metadata", keep_open=True)
    elif what == "new":
        clash_menu.press(context, "NEW", operator)
    elif what == "open":
        bpy.ops.bcf2.load_bcf_project("INVOKE_DEFAULT", True)
    elif what == "save":
        if clash_menu.is_saved():
            clash_menu._save(operator)
        else:
            bpy.ops.bcf2.save_bcf_project("INVOKE_DEFAULT", True, save_current_bcf=True)


class ScrollIssues(bpy.types.Operator):
    bl_idname = "bim.fork_simple_issue_scroll"
    bl_label = "Scroll"
    bl_options = {"INTERNAL"}

    part: bpy.props.StringProperty()

    def invoke(self, context, event):
        self.area, self.region = context.area, context.region
        self.pull(event)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def pull(self, event) -> None:
        bottom, top = _tracks[self.part]
        part = (top - (event.mouse_y - self.region.y)) / max(top - bottom, 1)
        scroll(self.part, round(part * _count[self.part] - _fits[self.part] / 2))
        self.area.tag_redraw()

    def modal(self, context, event):
        if event.type == "MOUSEMOVE":
            self.pull(event)
        elif event.type in {"LEFTMOUSE", "ESC", "RIGHTMOUSE", "WINDOW_DEACTIVATE"}:
            return {"FINISHED"}
        return {"RUNNING_MODAL"}


class WheelOverIssues(bpy.types.Operator):
    """Over the window the wheel moves the list or the text; anywhere else it zooms, as always."""

    bl_idname = "bim.fork_simple_issue_wheel"
    bl_label = "Scroll the Issues"
    bl_options = {"INTERNAL"}

    step: bpy.props.IntProperty()

    @classmethod
    def poll(cls, context):
        from . import answers, links, palette

        windows = is_open and bool(_window) or bool(links._window) or bool(answers._window) or palette.is_open
        return windows and context.region is not None

    def invoke(self, context, event):
        from . import answers, links, palette

        if palette.wheel(context.region, event.mouse_region_x, event.mouse_region_y, self.step):
            context.region.tag_redraw()
            return {"FINISHED"}
        at = context.region, event.mouse_region_x, event.mouse_region_y, self.step
        if links.wheel(*at) or answers.wheel(*at):
            context.region.tag_redraw()
            return {"FINISHED"}
        part = over(context.region, event.mouse_region_x, event.mouse_region_y)
        if not part:
            return {"PASS_THROUGH"}
        scroll(part, first[part] + self.step * (1 if part == "LIST" else 2))
        context.region.tag_redraw()
        return {"FINISHED"}
