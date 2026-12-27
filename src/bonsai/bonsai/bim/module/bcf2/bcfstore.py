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

# This file was generated with the assistance of an AI coding tool.
import os
import time
from typing import Union

import bcf.bcfxml
import bpy

import bonsai.tool as tool


class Bcf2Store:
    bcfxml: Union[bcf.bcfxml.BcfXml, None] = None
    # The file the BCF in memory belongs to ("" = none, or a new project not saved yet). Ctrl+Z can
    # revert the panel's bcf_file (it is stored in the .blend) but never the BCF in memory.
    filepath: str = ""
    # BCF edits only reach disk via Save Current Project / Save Project As - track what hasn't.
    dirty: bool = False
    # >0 while loading a project/topics: loading sets panel fields whose update callbacks run
    # Edit operators, which must not count as user changes.
    loading: int = 0
    # A file that could not be read, and when. This is asked for in every picture that is drawn: without a pause a missing
    # file, or no file at all, meant a question to the disk each time (seen on a network drive 2026-12-27).
    unreadable: tuple = ("", 0.0)
    PAUSE = 10.0  # s

    @classmethod
    def get_bcfxml(cls) -> Union[bcf.bcfxml.BcfXml, None]:
        if not cls.bcfxml:
            props = tool.Bcf2.get_bcf_props()
            bcf_filepath = props.bcf_file
            if not bcf_filepath:  # none: joined with the folder it would be the folder itself
                return None
            if cls.unreadable[0] == bcf_filepath and time.monotonic() - cls.unreadable[1] < cls.PAUSE:
                return None
            if not os.path.isabs(bcf_filepath):
                bcf_filepath = os.path.abspath(os.path.join(bpy.path.abspath("//"), bcf_filepath))
            if bcf_filepath:
                try:
                    from bonsai.bim.module.bcf2.viewpoint_capture import bcf3_xml_handler

                    cls.bcfxml = bcf.bcfxml.load(bcf_filepath, bcf3_xml_handler())
                    cls.filepath = props.bcf_file
                    cls.unreadable = ("", 0.0)
                except:
                    # there will be a plenty of "Permission denied" errors
                    # as many poll() methods will try to access the bcfxml simultaneously
                    # the first time it's loaded
                    cls.unreadable = (props.bcf_file, time.monotonic())
        return cls.bcfxml

    @classmethod
    def set(cls, bcfxml: Union[bcf.bcfxml.BcfXml, None], filepath: str) -> None:
        if bcfxml is None or bcfxml is not cls.bcfxml:
            # Another project (or none): undo entries point at the old project's topic objects.
            # Saving re-sets the same object, which keeps the history.
            from bonsai.bim.module.bcf2.undo import Bcf2UndoStore

            Bcf2UndoStore.reset()
        props = tool.Bcf2.get_bcf_props()
        if bcfxml is None and filepath:
            # Load here rather than through get_bcfxml, whose bare except hides why a file can't be
            # read - and would then retry the bad file silently on every panel redraw.
            from bonsai.bim.module.bcf2.viewpoint_capture import bcf3_xml_handler

            path = filepath if os.path.isabs(filepath) else os.path.abspath(bpy.path.abspath(filepath))
            try:
                bcfxml = bcf.bcfxml.load(path, bcf3_xml_handler())
                if bcfxml is None:
                    raise ValueError("empty result")
                bcfxml.version  # reads bcf.version: fails here for non-BCF zips
            except Exception as e:
                cls.set(None, "")
                raise ValueError(f"Not a readable BCF 2.1/3.0 file: {os.path.basename(path)} ({e})") from e
        cls.bcfxml = bcfxml
        cls.filepath = filepath
        # Loading from / saving to a file: in sync with it. A brand-new project only exists in memory.
        cls.dirty = bool(bcfxml is not None and not filepath)
        props.bcf_file = filepath
        if bcfxml is None:
            # Unloaded: the topic rows (and the comments panel drawn from them) must go too, or their
            # buttons act on a BCF that is no longer there.
            props.topics.clear()

        # Set bcf_version prop on load.
        if filepath or bcfxml:
            bcfxml = cls.get_bcfxml()
            assert bcfxml
            bcf_v2 = (bcfxml.version.version_id or "").startswith("2")
            props.bcf_version = "2" if bcf_v2 else "3"

    @classmethod
    def set_by_filepath(cls, filepath: str) -> None:
        cls.set(None, filepath)

    @classmethod
    def unload_bcfxml(cls) -> None:
        cls.set(None, "")


def _norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(bpy.path.abspath(path))) if path else ""


def is_own_file(path: str) -> bool:
    n = _norm(path)
    return bool(n) and any(_norm(f.name) == n for f in tool.Bcf2.get_bcf_props().own_bcf_files)


def is_protected(path: str) -> bool:
    """Only BCF files we wrote ourselves (Save Project As from this .blend) may be overwritten.
    Every other existing file - the BCF someone sent, or any file loaded before this tracking
    existed - is treated as received and never written to. A new file name is always fine."""
    return bool(path) and os.path.exists(bpy.path.abspath(path)) and not is_own_file(path)


def remember_own_file(path: str) -> None:
    if not is_own_file(path):
        tool.Bcf2.get_bcf_props().own_bcf_files.add().name = path


_lazy_classes: dict = {}


def _lazy_viewpoint_class(base):
    """fork 2026-12-22 (BCF save speed): a viewpoint kept as the bytes it had in the file. It is parsed only when
    something reads it (opening the viewpoint, comparing); a viewpoint nobody touched is written back byte for byte
    instead of being parsed and serialised again (a Dalux viewpoint lists ~14,000 elements: that took seconds)."""
    if base in _lazy_classes:
        return _lazy_classes[base]
    import sys

    model = sys.modules[base.__module__].mdl

    class LazyViewpoint(base):
        def __init__(self, raw: bytes, snapshot, xml_handler) -> None:
            self._raw = raw
            self._parsed = None
            self.snapshot = snapshot
            self.bitmaps = {}
            from bcf.xml_parser import XmlParserSerializer

            self._xml_handler = xml_handler or XmlParserSerializer()

        @property
        def visualization_info(self):
            if self._parsed is None:
                self._parsed = self._xml_handler.parse(self._raw, model.VisualizationInfo)
            return self._parsed

        @visualization_info.setter
        def visualization_info(self, value) -> None:
            self._parsed = value
            self._raw = None

        def _save_bitmaps(self, bcf_zip, topic_dir: str) -> None:
            if self._raw is not None and self._parsed is None:
                for name, data in self.bitmaps.items():
                    bcf_zip.writestr(f"{topic_dir}/{name}", data)
            else:
                super()._save_bitmaps(bcf_zip, topic_dir)

        def _save_visinfo(self, bcf_zip, topic_dir: str, vp_name: str) -> None:
            if self._raw is not None and self._parsed is None:
                bcf_zip.writestr(f"{topic_dir}/{vp_name}", self._raw)
            else:  # read (and maybe changed) since loading: written from the parsed form, as before
                super()._save_visinfo(bcf_zip, topic_dir, vp_name)

    _lazy_classes[base] = LazyViewpoint
    return LazyViewpoint


def _viewpoint_refs(topic) -> list:
    """The topic's ViewPoint entries (BCF 2.1: markup.viewpoints, 3.0: topic.viewpoints.view_point)."""
    markup = getattr(topic, "markup", None)
    refs = getattr(markup, "viewpoints", None) if markup is not None else None
    if isinstance(refs, list):
        return refs
    inner = getattr(markup, "topic", None) if markup is not None else None
    vps = getattr(inner, "viewpoints", None) if inner is not None else None
    return list(getattr(vps, "view_point", None) or [])


def _load_viewpoints_raw(topic, xml_handler) -> bool:
    """Load a topic's viewpoints as raw bytes (see LazyViewpoint). False when this topic can't be done that way:
    then it is read the normal way."""
    import re
    import sys

    topic_dir = getattr(topic, "_topic_dir", None)
    if topic_dir is None or getattr(topic, "_viewpoints", None) is not None:
        return False
    base = getattr(sys.modules.get(type(topic).__module__), "VisualizationInfoHandler", None)
    if base is None:
        return False
    lazy = _lazy_viewpoint_class(base)
    loaded = {}
    for vpt in _viewpoint_refs(topic):
        if not vpt.viewpoint:
            continue
        path = topic_dir.joinpath(vpt.viewpoint)
        if not path.exists():
            continue
        raw = path.read_bytes()
        if re.search(rb"<(\w+:)?Reference\b", raw):
            # fork review 12-22: a viewpoint with bitmap files is read the normal way, so their names are read by the
            # XML parser (escaped names, prefixes), never guessed from the bytes
            return False
        snapshot = None
        if vpt.snapshot and topic_dir.joinpath(vpt.snapshot).exists():
            snapshot = topic_dir.joinpath(vpt.snapshot).read_bytes()
        loaded[vpt.viewpoint] = lazy(raw, snapshot, xml_handler)
    topic._viewpoints = loaded
    return True


def _read_all_parts(bcfxml) -> None:
    """Read every part the bcf library loads lazily into memory. The library copies parts it never
    read straight from the zip handle it opened at load; once the file is rewritten, that handle's
    offsets are stale and the copy fails (or copies garbage). With everything in memory, saving
    never needs the old handle again. Saving itself already parses every markup and viewpoint, so
    this only adds the small project-level parts and attachments. A part that can't be read here
    is left lazy - the save itself then reports the error (into a temp file, see save_bcf)."""
    for attr in ("version", "project_info", "extension_schema", "extensions", "documents"):
        try:
            getattr(bcfxml, attr, None)
        except Exception:
            pass
    handler = getattr(bcfxml, "_xml_handler", None)
    for topic in bcfxml.topics.values():
        try:
            getattr(topic, "markup", None)
            _load_viewpoints_raw(topic, handler)  # fork: unread viewpoints as bytes, not parsed (save speed)
        except Exception:
            pass
        for attr in ("markup", "viewpoints", "bim_snippet", "reference_files", "document_references"):
            try:
                getattr(topic, attr, None)
            except Exception:
                pass


def save_bcf(bcfxml, path: str) -> None:
    """Save, writing every rewritten file with the BCF's own XML handler. Viewpoints read from the
    file get the bcf library's default handler, which drops the xsi:noNamespaceSchemaLocation root
    attribute the received BCF has; files never read are copied unchanged anyway.

    Safe against data loss: the library writes the target file even when serialising fails halfway
    (leaving a near-empty zip), so we save into '<path>.saving' and only move it over the real file
    once it is complete. A failed save leaves the previous file untouched and raises."""
    import zipfile

    handler = getattr(bcfxml, "_xml_handler", None)
    _read_all_parts(bcfxml)
    if handler is not None:
        for topic in bcfxml.topics.values():
            for viewpoint in (getattr(topic, "_viewpoints", None) or {}).values():
                viewpoint._xml_handler = handler
    path = os.fspath(path)
    tmp_path = path + ".saving"
    old_filename = getattr(bcfxml, "_filename", None)
    try:
        bcfxml.save(tmp_path)
    except BaseException:
        bcfxml._filename = old_filename
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise
    # Windows can't replace a file that is still open, and the old handle is stale after this
    # anyway: close it first. Everything was read into memory above, so nothing needs it.
    old_zip = getattr(bcfxml, "_zip_file", None)
    if old_zip is not None:
        old_zip.close()
    try:
        os.replace(tmp_path, path)
    except OSError:
        # Target locked (e.g. open in another program on Windows): keep the old file, reopen it.
        bcfxml._filename = old_filename
        if old_filename and os.path.exists(old_filename):
            bcfxml._zip_file = zipfile.ZipFile(old_filename)
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise
    bcfxml._filename = path
    bcfxml._zip_file = zipfile.ZipFile(path)


def save_own_copy() -> tuple[str, str]:
    """Ctrl+S: save unsaved BCF changes, but only into a BCF we wrote ourselves.
    Returns (level, message) for the caller to report; ("", "") when there was nothing to save."""
    bcfxml = Bcf2Store.bcfxml
    if not (bcfxml and Bcf2Store.dirty):
        return "", ""
    path = tool.Bcf2.get_bcf_props().bcf_file
    if not path or not is_own_file(path):
        return "WARNING", "BCF changes NOT saved: no own copy yet - use Save As Own Copy... once, then Ctrl+S saves it"
    start = time.perf_counter()
    save_bcf(bcfxml, bpy.path.abspath(path))
    Bcf2Store.set(bcfxml, path)
    ms = (time.perf_counter() - start) * 1000
    return "INFO", f"BCF saved to {os.path.basename(path)} in {ms:.0f} ms"


@bpy.app.handlers.persistent
def save_post(*args) -> None:
    """Saving the .blend doesn't save the BCF - say so instead of letting it look saved."""
    if not (Bcf2Store.dirty and Bcf2Store.bcfxml):
        return
    msg = "BCF changes are NOT saved with the .blend - use Save Current Project or Save Project As"
    print(f"[BCF2] WARNING: {msg}")

    def popup():
        def draw(self, context):
            self.layout.label(text=msg)

        wm = bpy.context.window_manager
        if wm and wm.windows:
            wm.popup_menu(draw, title="Unsaved BCF changes", icon="ERROR")
        return None

    bpy.app.timers.register(popup, first_interval=0.1)


@bpy.app.handlers.persistent
def load_post(*args) -> None:
    """After opening a .blend: forget the previous file's in-memory BCF, then make the topic list
    (stored in the .blend) match the BCF file on disk. BCF edits only reach the .bcf file via
    Save Current Project - anything not saved before Blender closed is gone from the file, but its
    list entry survived in the .blend, which broke the panel with KeyErrors on every redraw."""
    from bonsai.bim.module.bcf2 import operator, viewpoint_lines
    from bonsai.bim.module.bcf2.undo import Bcf2UndoStore

    Bcf2Store.bcfxml = None
    Bcf2Store.dirty = False
    Bcf2UndoStore.reset()
    # The open viewpoint's state belongs to the previous .blend: its saved view (render size, lens,
    # camera) must not be applied to this file by a later Close, and its lines must go.
    operator._saved_view = None
    viewpoint_lines.clear()
    Bcf2Store.filepath = tool.Bcf2.get_bcf_props().bcf_file if hasattr(bpy.context.scene, "BCFProperties2") else ""
    if hasattr(bpy.context.scene, "BCFProperties2") and tool.Bcf2.get_bcf_props().bcf_file:
        bpy.app.timers.register(_resync_topics, first_interval=0.1)


def _resync_topics():
    props = tool.Bcf2.get_bcf_props()
    bcf_file = props.bcf_file
    try:
        bcfxml = Bcf2Store.get_bcfxml()
    except Exception as e:
        print(f"[BCF2] Couldn't reload '{bcf_file}': {e!r}")
        return None
    if not bcfxml:
        print(f"[BCF2] BCF file '{bcf_file}' couldn't be opened - its topic list is out of date.")
        return None
    in_file = set(bcfxml.topics.keys())
    listed = {t.name: t.title for t in props.topics}
    if set(listed) == in_file:
        # Same topics: just refresh each row's stored viewpoint flag (rows saved before the flag
        # existed don't have it). Reads only the small markup files, never the viewpoints.
        for row in props.topics:
            row.has_viewpoint = bool(tool.Bcf2.get_topic_viewpoint_names(bcfxml.topics[row.name]))
        return None
    lost = [title or guid for guid, title in listed.items() if guid not in in_file]
    bpy.ops.bcf2.load_bcf_topics()
    print(
        f"[BCF2] Topic list reloaded from {os.path.basename(bcf_file)}"
        + (f"; not in the saved BCF file (unsaved last session): {', '.join(lost)}" if lost else "")
    )
    return None


def resync_after_undo() -> None:
    """undo_post/redo_post safety net. Ctrl+Z restores the panel (topic rows, bcf_file - stored in
    the .blend) but not the BCF in memory; BCF edits replay their own undo steps (undo.py), but Load,
    New and Unload can't be undone that way. The BCF in memory is what Ctrl+S saves, so the panel
    must show it: put the file name back and rebuild the rows when they no longer match."""
    if not hasattr(bpy.context.scene, "BCFProperties2"):
        return
    props = tool.Bcf2.get_bcf_props()
    bcfxml = Bcf2Store.bcfxml
    if bcfxml is None:
        if not Bcf2Store.filepath and (props.bcf_file or props.topics):
            # Undo across Unload: nothing is loaded any more, so the restored rows refer to nothing.
            props.bcf_file = ""
            props.topics.clear()
        return
    changed = props.bcf_file != Bcf2Store.filepath
    if changed:
        props.bcf_file = Bcf2Store.filepath
    if changed or {t.name for t in props.topics} != set(bcfxml.topics):
        print("[BCF2] Undo/redo: topic list rebuilt from the BCF in memory (loading a BCF can't be undone)")
        bpy.app.timers.register(_reload_rows, first_interval=0.0)


def _reload_rows():
    if Bcf2Store.bcfxml is None or not hasattr(bpy.context.scene, "BCFProperties2"):
        return None
    props = tool.Bcf2.get_bcf_props()
    active = props.active_topic.name if props.active_topic else None
    bpy.ops.bcf2.load_bcf_topics()
    index = next((i for i, t in enumerate(props.topics) if t.name == active), None)
    if index is not None and props.active_topic_index != index:
        props.active_topic_index = index
    return None
