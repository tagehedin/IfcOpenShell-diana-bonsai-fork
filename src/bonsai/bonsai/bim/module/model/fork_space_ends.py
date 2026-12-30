"""Space ends a drawing as Enter does, or takes the number that is typed: it starts one in Simple, and it is closer to
the hand (fork, Martin 2026-12-30)."""

import bpy


class _Enter:
    """An event of the space bar that says it is Enter."""

    type, ascii, unicode = "RET", "", ""

    def __init__(self, event):
        self._event = event

    def __getattr__(self, name):
        return getattr(self._event, name)


def _writes_a_space(tool) -> bool:
    """5' 3 1/2" and =3000 + 200 have spaces in them."""
    if not tool.tool_state.is_input_on:
        return False
    typed = "".join(str(c) for c in getattr(tool, "number_input", None) or ())
    return typed.startswith("=") or bpy.context.scene.unit_settings.system == "IMPERIAL"


def read(tool, event):
    """The event as the tool is to see it. The press that started the tool, held down or let go, is not one of its own."""
    if event.type != "SPACE":
        return event
    if event.value == "PRESS":
        if event.is_repeat or event.ctrl or event.shift or event.alt or event.oskey or _writes_a_space(tool):
            return event
        tool._fork_space_down = True
        return _Enter(event)
    if event.value == "RELEASE" and getattr(tool, "_fork_space_down", False):
        tool._fork_space_down = False
        return _Enter(event)
    return event
