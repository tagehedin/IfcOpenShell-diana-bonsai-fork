# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Dion Moult <dion@thinkmoult.com>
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
# This file was generated with the assistance of an AI coding tool.

"""Clash history across runs (fork bolt-on): New / Still open / Resolved / Approved, plus a warning
when the results are older than the models they were made from.

Where it lives: ``clashes/<set>.history.json`` next to the set's results (``clashes/<set>.json``).
The results file is rewritten by every run; the history file is what remembers. It is a plain,
versioned JSON file, so it travels with the project folder and teammates see the same approvals.
Nothing is stored on the clash rows in the .blend: the list looks each row up here by its key, so
undo, reopening the file or a teammate's approval can never leave the two out of step.

A clash is the same clash in two runs when it involves the same two elements (GlobalIds, in either
order) and is the same kind of clash: hard (the elements overlap - collision, protrusion, pierce)
or soft (closer than the clearance). A protrusion that becomes a pierce is the same problem, so the
hard kinds share one key.

Statuses
- New: first seen in this run (or back after it was resolved, or its approval was lifted).
- Still open ("open"): seen in the previous run and still there.
- Approved: someone accepted it, with a reason. It stays approved while it persists, unless the
  geometry changed a lot (the contact point moved more than MOVE_LIMIT, or the depth/gap changed
  more than DEPTH_LIMIT): then it shows up as New again with a note why.
- Resolved: gone in this run, although the pair and kind were checked. "removed" when one of the two
  elements no longer exists, else "fixed".

Guard: a consultant re-exporting with new GlobalIds would make every clash look resolved and new.
If more than GUARD_SHARE of the elements a file had in open clashes no longer exist in it, those
clashes are not marked resolved: they are kept "unmatched" and the panel warns.
"""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from math import dist
from pathlib import Path
from typing import TYPE_CHECKING, Union

import bpy

import bonsai.tool as tool

if TYPE_CHECKING:
    from bonsai.bim.module.clash.prop import Clash, ClashSet

HISTORY_VERSION = 1
# "Changed a lot" for an approved clash: the contact point (middle of p1-p2) moved further than this,
# or the depth/gap changed by more than DEPTH_LIMIT (only compared when the clash set mode is the same).
MOVE_LIMIT = 0.10  # m
DEPTH_LIMIT = 0.025  # m
# Resolved clashes are listed for this many runs after they were resolved, then dropped.
KEEP_RESOLVED_RUNS = 10
# Re-export guard: share of a file's elements (in open clashes) that may disappear in one run,
# and the least number of elements before the guard applies at all.
GUARD_SHARE = 0.5
GUARD_MIN = 5

STATUS_LABELS = {
    "new": "New",
    "open": "Still open",
    "approved": "Approved",
    "resolved": "Resolved",
}
STATUS_ICONS = {
    "new": "ADD",
    "open": "RADIOBUT_ON",
    "approved": "CHECKMARK",
    "resolved": "CHECKBOX_HLT",
}
FILTER_ITEMS = [
    ("ALL", "All", "Show every clash of this run"),
    ("new", "New", "Only clashes found for the first time in this run (or back again)"),
    ("open", "Still Open", "Only clashes that were already there in the previous run"),
    ("approved", "Approved", "Only clashes someone accepted, with the reason"),
    ("resolved", "Resolved", "Clashes that were there before and are gone in this run"),
]


# ----------------------------------------------------------------------------------------------
# Keys, paths, file stamps
# ----------------------------------------------------------------------------------------------


def family(clash_type: str) -> str:
    return "soft" if clash_type == "clearance" else "hard"


def clash_key(a_global_id: str, b_global_id: str, clash_type: str) -> str:
    first, second = sorted((a_global_id, b_global_id))
    return f"{first}|{second}|{family(clash_type)}"


def history_path(clash_set_name: str) -> Path:
    results = tool.Clash.get_clash_json_path(clash_set_name)
    return results.with_name(f"{results.stem}.history.json")


def _stamp(path: Union[str, Path]) -> Union[list, None]:
    """[size, mtime] of a file, None if it doesn't exist."""
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return None
    return [st.st_size, round(st.st_mtime, 3)]


class _Seen:
    """What the panel knows about files on disk. It is drawn again for every step it is scrolled, and the project may be
    on a network drive where each question takes long, so it is told the last answer at once and a thread asks again."""

    stamps: dict[str, tuple[float, Union[list, None]]] = {}
    wanted: set[str] = set()
    thread: Union[threading.Thread, None] = None


def _ask_the_disk() -> None:
    while _Seen.wanted:
        path = _Seen.wanted.pop()
        stamp = _stamp(path)
        if path in _Seen.stamps:  # else everything was asked to be looked up anew meanwhile
            _Seen.stamps[path] = (time.monotonic(), stamp)


def _seen_stamp(path: Union[str, Path]) -> Union[list, None]:
    """_stamp for drawing: at most a few seconds old while the panel is drawn. Only the first time it waits for the disk."""
    key = str(path)
    if (known := _Seen.stamps.get(key)) is None:
        known = _Seen.stamps[key] = (time.monotonic(), _stamp(path))
    elif time.monotonic() - known[0] > 1.0:
        _Seen.wanted.add(key)
        if _Seen.thread is None or not _Seen.thread.is_alive():
            _Seen.thread = threading.Thread(target=_ask_the_disk, name="Clash files", daemon=True)
            _Seen.thread.start()
    return known[1]


def is_there(path: Union[str, Path]) -> bool:
    """Is there a file? For the conditions of buttons: they too are asked for every time the panel is drawn."""
    return _seen_stamp(path) is not None


def look_again() -> None:
    """A file was written: what was known about files no longer holds."""
    _Seen.stamps.clear()


def _trust_the_history(clash_set_name: str) -> None:
    """Lets load() skip the disk while the panel is drawn, when the thread has just looked."""
    path = history_path(clash_set_name)
    stamp, cached = _seen_stamp(path), _Cache.entries.get(str(path))
    if cached and cached[0] == stamp and time.monotonic() - _Seen.stamps[str(path)][0] < 3.0:
        _Cache.fresh[clash_set_name] = (time.monotonic(), str(path))


def _sources(clash_set_data: dict) -> dict[str, str]:
    """{normalised absolute IFC path: group letters} of a clash set dict as export_clash_sets writes it."""
    out: dict[str, str] = {}
    for group in tool.Clash.CLASH_SOURCE_GROUP_LITERALS:
        for source in clash_set_data.get(group) or []:
            path = source.get("file") if isinstance(source, dict) else None
            if path:
                key = os.path.normpath(bpy.path.abspath(path))
                out[key] = out.get(key, "") + group
    return out


def source_stamps(clash_set_data: dict) -> dict[str, dict]:
    """What the run was made from: each IFC's and its link cache's size and modification time."""
    return {
        path: {"ifc": _stamp(path), "cache": _stamp(path + ".cache.blend"), "groups": groups}
        for path, groups in _sources(clash_set_data).items()
    }


def element_guids(ifc_path: str) -> Union[set[str], None]:
    """GlobalIds of every element in an IFC, read from its link cache database (fast). None when
    there is no cache database - then nothing is said about deleted elements for that file."""
    sqlite_path = ifc_path + ".cache.sqlite"
    if not os.path.isfile(sqlite_path):
        return None
    try:
        con = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
        try:
            return {row[0] for row in con.execute("SELECT global_id FROM elements") if row[0]}
        finally:
            con.close()
    except sqlite3.Error as e:
        print(f"[Clash history] Couldn't read element ids from {sqlite_path}: {e}")
        return None


def _file_name(path: str) -> str:
    """The file name of a path written on Linux or Windows, compared case-insensitively."""
    return re.split(r"[\\/]", path or "")[-1].casefold()


def path_remap(old_paths, current_paths) -> dict[str, str]:
    """{old path: current path} for paths the history recorded that are not among the set's files now,
    but whose file name is that of exactly one current file. The history keeps absolute paths, so a
    project folder that moved (another computer, a teammate's OneDrive path, another drive letter)
    would otherwise make every earlier clash "not checked" forever (review 2026-12-16)."""
    current = set(current_paths)
    by_name: dict[str, list[str]] = {}
    for path in current:
        by_name.setdefault(_file_name(path), []).append(path)
    out = {}
    for path in set(old_paths):
        if path and path not in current and len(match := by_name.get(_file_name(path), [])) == 1:
            out[path] = match[0]
    return out


def _settings_signature(clash_set_data: dict) -> str:
    keys = (
        "mode",
        "tolerance",
        "clearance",
        "allow_touching",
        "group_rules",
        "pair_rules",
        "skip_pairs",
        "ignore_rules",  # clash rules (rules.py)
        "duplicates",
    )
    return json.dumps({k: clash_set_data.get(k) for k in keys}, sort_keys=True, default=str)


def _checked_pairs(clash_set_data: dict) -> set[str]:
    groups = [g for g in tool.Clash.CLASH_SOURCE_GROUP_LITERALS if clash_set_data.get(g)]
    pairs = {g1 + g2 for i, g1 in enumerate(groups) for g2 in groups[i + 1 :]}
    return pairs - set(clash_set_data.get("skip_pairs") or [])


def _soft_checked(clash_set_data: dict, pair: str) -> bool:
    """Could this run report clearance (soft) clashes for this pair at all?"""
    rule = (clash_set_data.get("pair_rules") or {}).get(pair) or {}
    if rule.get("mode") == "hard":
        return False
    if rule.get("mode") == "clearance":
        return True
    if clash_set_data.get("mode") == "clearance":
        return True
    rules = clash_set_data.get("group_rules") or {}
    return any("clearance" in (rules.get(g) or {}) for g in pair)


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M")


def _midpoint(p1, p2) -> tuple[float, float, float]:
    return tuple((a + b) / 2 for a, b in zip(p1, p2))


# ----------------------------------------------------------------------------------------------
# Reading and writing the history file
# ----------------------------------------------------------------------------------------------


def empty_history(clash_set_name: str) -> dict:
    return {"version": HISTORY_VERSION, "clash_set": clash_set_name, "runs": [], "clashes": {}}


class _Cache:
    # path -> (file stamp, history dict, counts)
    entries: dict[str, tuple] = {}
    # Bumped whenever the clash list or its statuses change, so the list filter recomputes.
    generation: int = 0
    # Stale check: (set name) -> (time checked, message)
    stale: dict[str, tuple[float, str]] = {}
    # set name -> (time the history file was last looked at, its path)
    fresh: dict[str, tuple[float, str]] = {}
    # (results path, its stamp) -> content digest, so a copied results file is hashed once
    digests: dict[tuple, Union[str, None]] = {}


def invalidate() -> None:
    _Cache.generation += 1
    _Cache.stale.clear()
    _Cache.fresh.clear()
    _Seen.stamps.clear()


def load(clash_set_name: str) -> dict:
    """The set's history, from a small in-memory cache that rereads the file when it changed on disk
    (e.g. a teammate approved something). A missing or broken file gives an empty history; a broken
    one is kept aside as .broken.json so nothing is lost."""
    now = time.monotonic()
    fresh = _Cache.fresh.get(clash_set_name)
    if fresh and now - fresh[0] < 1.0 and (cached := _Cache.entries.get(fresh[1])):
        return cached[1]  # looked at the file less than a second ago: draw() calls this per row
    path = history_path(clash_set_name)
    _Cache.fresh[clash_set_name] = (now, str(path))
    stamp = _stamp(path)
    cached = _Cache.entries.get(str(path))
    if cached and cached[0] == stamp:
        return cached[1]
    data = empty_history(clash_set_name)
    if stamp is not None:
        try:
            with open(path, encoding="utf-8") as f:
                loaded = json.load(f)
            if not isinstance(loaded, dict) or not isinstance(loaded.get("clashes"), dict):
                raise ValueError("not a clash history file")
            if loaded.get("version", 1) > HISTORY_VERSION:
                print(f"[Clash history] {path.name} was written by a newer Bonsai - reading what this version knows.")
            loaded.setdefault("runs", [])
            data = loaded
        except (OSError, ValueError) as e:
            broken = path.with_name(path.stem + ".broken.json")
            print(f"[Clash history] {path.name} can't be read ({e}); kept as {broken.name}, starting a new history.")
            try:
                os.replace(path, broken)
            except OSError:
                pass
            stamp = None
    _Cache.entries[str(path)] = (stamp, data, _counts(data))
    return data


def load_to_change(clash_set_name: str) -> dict:
    """The history as it is on disk now: what is written back must hold what a teammate approved a moment ago."""
    _Cache.fresh.pop(clash_set_name, None)
    return load(clash_set_name)


def save(clash_set_name: str, data: dict) -> None:
    path = history_path(clash_set_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        # Readable for normal sets; compact for huge ones (tens of thousands of clashes).
        json.dump(data, f, indent=1 if len(data["clashes"]) < 5000 else None)
    os.replace(tmp, path)  # never a half-written history
    _Cache.entries[str(path)] = (_stamp(path), data, _counts(data))
    invalidate()


def _counts(data: dict) -> dict[str, int]:
    counts = {"new": 0, "open": 0, "approved": 0, "resolved": 0, "unmatched": 0, "ruled_out": 0, "not_checked": 0}
    last_run = data["runs"][-1]["run"] if data["runs"] else None
    for entry in data["clashes"].values():
        if entry.get("ruled_out") and entry.get("status") != "resolved":
            counts["ruled_out"] += 1  # left out of the last run by a clash rule: not in the list
        elif entry.get("unmatched_since"):
            counts["unmatched"] += 1
        elif entry.get("status") != "resolved" and last_run is not None and entry.get("last_run") != last_run:
            # fork review: not in this run's results (its pair was skipped, its file left the set):
            # not in the list either, so not counted as New / Still open / Approved.
            counts["not_checked"] += 1
        else:
            counts[entry.get("status", "new")] = counts.get(entry.get("status", "new"), 0) + 1
    return counts


def counts(clash_set_name: str) -> dict[str, int]:
    load(clash_set_name)
    return _Cache.entries[str(history_path(clash_set_name))][2]


def get_entry(clash_set_name: str, clash: Clash) -> Union[dict, None]:
    return load(clash_set_name)["clashes"].get(clash_key(clash.a_global_id, clash.b_global_id, clash.clash_type))


# ----------------------------------------------------------------------------------------------
# Comparing a run with the history
# ----------------------------------------------------------------------------------------------


def update(
    data: dict,
    clash_set_data: dict,
    guid_sets: dict[str, Union[set[str], None]],
    results_stamp: Union[list, None],
    when: Union[str, None] = None,
    ruled_out=None,
) -> dict:
    """Compare one run's results (``clash_set_data["clashes"]``) with the history and update it in
    place. Returns a summary of the run. Pure Python (no Blender data), so it can be tested alone.

    ``guid_sets``: {normalised IFC path: GlobalIds in that file, or None if unknown}.
    ``ruled_out``: (entry) -> True when a clash rule left that earlier clash out of this run (a group's
    filter dropped one of its elements, or an ignore rule covers the pair): it is then neither resolved
    nor open, just not checked (rules.ruled_out_predicate)."""
    when = when or _now()
    runs = data["runs"]
    run_no = (runs[-1]["run"] + 1) if runs else 1
    entries: dict[str, dict] = data["clashes"]
    mode = clash_set_data.get("mode", "")
    checked_pairs = _checked_pairs(clash_set_data)
    previous_signature = runs[-1].get("settings") if runs else None
    signature = _settings_signature(clash_set_data)

    file_of: dict[str, str] = {}
    for path, guids in guid_sets.items():
        for guid in guids or ():
            file_of.setdefault(guid, path)

    # The project folder moved since earlier runs: point their file paths at the same files here.
    remap = path_remap((e.get(f"{s}_file") for e in entries.values() for s in ("a", "b")), guid_sets)
    if remap:
        for entry in entries.values():
            for side in ("a", "b"):
                if (path := entry.get(f"{side}_file")) in remap:
                    entry[f"{side}_file"] = remap[path]

    summary = {
        "new": 0,
        "open": 0,
        "approved": 0,
        "resolved": 0,
        "removed": 0,
        "unmatched": 0,
        "reapproval": 0,
        "not_checked": 0,
        "ruled_out": 0,
    }

    def missing(entry: dict, side: str) -> bool:
        path = entry.get(f"{side}_file")
        guids = guid_sets.get(path) if path else None
        return guids is not None and entry.get(f"{side}_global_id") not in guids

    # Re-export guard, per file, on the history as it was before this run: how many of the elements
    # the file had in unresolved clashes are gone now?
    referenced: dict[str, set[str]] = {}
    vanished: dict[str, set[str]] = {}
    for entry in entries.values():
        if entry.get("status") == "resolved":
            continue
        for side in ("a", "b"):
            path = entry.get(f"{side}_file")
            if not path or guid_sets.get(path) is None:
                continue
            guid = entry.get(f"{side}_global_id")
            referenced.setdefault(path, set()).add(guid)
            if missing(entry, side):
                vanished.setdefault(path, set()).add(guid)
    suspect = {
        path
        for path, guids in referenced.items()
        if len(guids) >= GUARD_MIN and len(vanished.get(path, ())) / len(guids) > GUARD_SHARE
    }

    seen: set[str] = set()
    for result in (clash_set_data.get("clashes") or {}).values():
        key = clash_key(result["a_global_id"], result["b_global_id"], result["type"])
        if key in seen:
            continue  # the same pair reported for two group pairs: one history entry
        seen.add(key)
        p1, p2, distance = list(result["p1"]), list(result["p2"]), float(result["distance"])
        entry = entries.get(key)
        if entry is None:
            entry = entries[key] = {"status": "new", "first_seen": when, "first_run": run_no}
        else:
            entry.pop("unmatched_since", None)
            entry.pop("ruled_out", None)
            status = entry.get("status", "new")
            if status == "approved":
                approval = entry.get("approval") or {}
                moved = dist(_midpoint(p1, p2), _midpoint(approval.get("p1", p1), approval.get("p2", p2)))
                if (entry.get("type") == "duplicate") != (result["type"] == "duplicate"):
                    # fork: reported as a duplicate in one run and a clash in the other (the duplicate
                    # check switched on/off): the two put their point in different places.
                    moved = 0.0
                same_mode = approval.get("mode", mode) == mode
                depth_change = abs(distance - approval.get("distance", distance)) if same_mode else 0.0
                if moved > MOVE_LIMIT or depth_change > DEPTH_LIMIT:
                    what = (
                        f"moved {moved * 1000:.0f} mm"
                        if moved > MOVE_LIMIT
                        else f"depth/gap changed {depth_change * 1000:.0f} mm"
                    )
                    entry["status"] = "new"
                    entry["note"] = f"Approval lifted {when}: the clash {what} since it was approved."
                    entry["lifted_approval"] = approval
                    entry.pop("approval", None)
                    summary["reapproval"] += 1
            elif status == "resolved":
                entry["status"] = "new"
                entry["note"] = f"Back again: it was resolved {entry.get('resolved_at', '')}."
                if approval := entry.pop("approval", None):
                    # An approval was for the clash as it was: a clash that went away and came back
                    # is looked at again (the old approval stays on record).
                    entry["lifted_approval"] = approval
                    entry["note"] += (
                        f" It was approved before by {approval.get('by', '')}: {approval.get('reason', '')}"
                    )
                entry.pop("resolved_at", None)
                entry.pop("resolved_run", None)
                entry.pop("resolved_reason", None)
            else:
                entry["status"] = "open"
        entry.update(
            {
                "a_global_id": result["a_global_id"],
                "b_global_id": result["b_global_id"],
                "a_name": f"{result.get('a_ifc_class', '')}/{result.get('a_name', '')}",
                "b_name": f"{result.get('b_ifc_class', '')}/{result.get('b_name', '')}",
                "type": result["type"],
                "pair": result.get("pair", "ab"),
                "p1": p1,
                "p2": p2,
                "distance": distance,
                "last_seen": when,
                "last_run": run_no,
            }
        )
        for side in ("a", "b"):
            if path := file_of.get(result[f"{side}_global_id"]):
                entry[f"{side}_file"] = path
        summary[entry["status"]] += 1

    # Clashes of earlier runs that are not in this one.
    gone = [(key, entry) for key, entry in entries.items() if key not in seen and entry.get("status") != "resolved"]

    def checked(entry: dict) -> bool:
        pair = entry.get("pair", "ab")
        if pair not in checked_pairs:
            return False
        if family(entry.get("type", "")) == "soft" and not _soft_checked(clash_set_data, pair):
            return False
        for side in ("a", "b"):
            path = entry.get(f"{side}_file")
            if path and path not in guid_sets:
                return False  # that file isn't part of the set any more
        return True

    unmatched_files: set[str] = set()
    for key, entry in gone:
        if ruled_out is not None and ruled_out(entry):
            entry["ruled_out"] = when
            summary["ruled_out"] += 1
            continue
        entry.pop("ruled_out", None)
        if not checked(entry):
            summary["not_checked"] += 1
            continue
        lost = [side for side in ("a", "b") if missing(entry, side)]
        # Unmatched by the re-export guard stays unmatched while its element is still missing: after the
        # re-export, the new ids' clashes dilute the share and the guard alone would let these resolve
        # quietly one run later. "Mark Unmatched as Resolved" is the way out (review 2026-12-16).
        if any(entry.get(f"{side}_file") in suspect for side in lost) or (lost and entry.get("unmatched_since")):
            entry.setdefault("unmatched_since", when)
            summary["unmatched"] += 1
            unmatched_files.update(entry.get(f"{side}_file") for side in lost)
            continue
        entry.pop("unmatched_since", None)
        entry["status"] = "resolved"
        entry["resolved_at"] = when
        entry["resolved_run"] = run_no
        entry["resolved_reason"] = "removed" if lost else "fixed"
        summary["resolved"] += 1
        if lost:
            summary["removed"] += 1

    # Resolved clashes are only listed for a while.
    for key in [
        k
        for k, e in entries.items()
        if e.get("status") == "resolved" and e.get("resolved_run", run_no) < run_no - KEEP_RESOLVED_RUNS
    ]:
        del entries[key]

    run = {
        "run": run_no,
        "time": when,
        "mode": mode,
        "settings": signature,
        "settings_changed": previous_signature is not None and previous_signature != signature,
        "sources": source_stamps(clash_set_data),
        "results": results_stamp,
        "suspect_files": sorted(suspect | (unmatched_files - {None})),
        "summary": summary,
        "rules": clash_set_data.get("rule_report"),
    }
    runs.append(run)
    del runs[:-50]  # the run log stays short
    data["version"] = HISTORY_VERSION
    return summary


def record_run(
    clash_set_name: str, results_path: Union[str, Path], save_file: bool = True, ruled_out=None
) -> Union[dict, None]:
    """Compare the set's freshly loaded results (ClashStore) with its history and save the history.
    Returns the run summary, or None when there are no results for the set."""
    result = tool.Clash.get_clash_set(clash_set_name)
    if result is None:
        return None
    data = load_to_change(clash_set_name)
    guid_sets = {path: element_guids(path) for path in _sources(result)}
    summary = update(data, result, guid_sets, _stamp(results_path), ruled_out=ruled_out)
    data["runs"][-1]["results_hash"] = _digest(results_path)
    if save_file:
        save(clash_set_name, data)
    else:
        invalidate()
    return summary


def ensure_recorded(clash_set_name: str, results_path: Union[str, Path]) -> Union[dict, None]:
    """After Load Executed Clash: results made without a history run (older Bonsai, another
    computer, the history file deleted) are recorded now as a run, so they get statuses too."""
    data = load(clash_set_name)
    stamp = _stamp(results_path)
    if any(same_results(run, results_path, stamp) for run in data["runs"]):
        invalidate()
        return None
    return record_run(clash_set_name, results_path)


def _digest(path: Union[str, Path]) -> Union[str, None]:
    try:
        with open(path, "rb") as f:
            return hashlib.blake2b(f.read(), digest_size=16).hexdigest()
    except OSError:
        return None


def same_results(run: dict, results_path: Union[str, Path], stamp: Union[list, None]) -> bool:
    """Is the results file the one this run recorded? Same size and time, or - when the file was copied
    or synced and only its time differs - the same content (review 2026-12-16: a copied results file
    was recorded as a second run, turning every New into Still open and hiding the stale warning)."""
    recorded = run.get("results")
    if recorded == stamp:
        return True
    if stamp is None or not recorded or recorded[0] != stamp[0] or not run.get("results_hash"):
        return False
    key = (str(results_path), tuple(stamp))
    if key not in _Cache.digests:
        _Cache.digests[key] = _digest(results_path)
    return _Cache.digests[key] == run["results_hash"]


def summary_text(summary: dict) -> str:
    parts = [f"{summary['new']} new", f"{summary['open']} still open", f"{summary['resolved']} resolved"]
    if summary.get("approved"):
        parts.append(f"{summary['approved']} approved")
    text = ", ".join(parts)
    if summary.get("reapproval"):
        text += f". {summary['reapproval']} approved clash(es) changed a lot and are New again"
    if summary.get("ruled_out"):
        text += f". {summary['ruled_out']} earlier clash(es) left out by the clash rules"
    if summary.get("unmatched"):
        text += (
            f". {summary['unmatched']} clash(es) not marked resolved: most of a model's elements have new ids "
            "(re-exported?)"
        )
    return text


# ----------------------------------------------------------------------------------------------
# Is the loaded result older than the models?
# ----------------------------------------------------------------------------------------------


def _fmt_time(mtime: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime))


def stale_message(clash_set: ClashSet) -> str:
    """'' if the loaded results still match the models, else what changed and what to do.
    Checked at most every 2 s per set (a few file stats), so it's cheap to call from draw()."""
    name = clash_set.name
    now = time.monotonic()
    cached = _Cache.stale.get(name)
    if cached and now - cached[0] < 2.0:
        return cached[1]
    try:
        message = _stale_message(name)
    except Exception as e:  # never break the panel over a file check
        print(f"[Clash history] Stale check failed: {e!r}")
        message = ""
    _Cache.stale[name] = (now, message)
    return message


def _stale_message(clash_set_name: str) -> str:
    data = load(clash_set_name)
    results_path = tool.Clash.get_clash_json_path(clash_set_name)
    results_stamp = _seen_stamp(results_path)
    run = data["runs"][-1] if data["runs"] else None
    if run and not same_results(run, results_path, results_stamp):
        run = None  # the history is about another results file
    changed: list[tuple[str, str]] = []
    if run:
        sources = run.get("sources", {})
        remap = {}
        if gone := [p for p in sources if _seen_stamp(p) is None]:
            # The project folder moved since the run: the same files under their new paths.
            if (result := tool.Clash.get_clash_set(clash_set_name)) is not None:
                remap = path_remap(gone, _sources(result))
        for path, recorded in sources.items():
            path = remap.get(path, path)
            now_ifc = _seen_stamp(path)
            if now_ifc is None or now_ifc == recorded.get("ifc"):
                continue
            cache = _seen_stamp(path + ".cache.blend")
            reloaded = cache is not None and cache != recorded.get("cache") and cache[1] >= now_ifc[1]
            changed.append((Path(path).name, ("reloaded " if reloaded else "saved ") + _fmt_time(now_ifc[1])))
        when = run.get("time", "")
    else:
        # No history for these results: compare file times.
        result = tool.Clash.get_clash_set(clash_set_name)
        if results_stamp is None or result is None:
            return ""
        for path in _sources(result):
            now_ifc = _seen_stamp(path)
            if now_ifc and now_ifc[1] > results_stamp[1] + 1:
                cache = _seen_stamp(path + ".cache.blend")
                reloaded = cache is not None and cache[1] >= now_ifc[1]
                changed.append((Path(path).name, ("reloaded " if reloaded else "saved ") + _fmt_time(now_ifc[1])))
        when = _fmt_time(results_stamp[1])
    if not changed:
        return ""
    names = ", ".join(f"{n} ({w})" for n, w in changed[:3]) + (
        f" and {len(changed) - 3} more" if len(changed) > 3 else ""
    )
    not_reloaded = any(w.startswith("saved") for _n, w in changed)
    advice = "Reload the links, then run the clash again." if not_reloaded else "Run Execute Blender Clash again."
    return f"Results from {when} are older than {names}. {advice}"


# ----------------------------------------------------------------------------------------------
# The clash list: which rows does a status filter show?
# ----------------------------------------------------------------------------------------------


class _FilterCache:
    key: tuple = ()
    flags: list[int] = []


def row_statuses(clash_set: ClashSet) -> list[str]:
    data = load(clash_set.name)["clashes"]
    out = []
    for clash in clash_set.clashes:
        entry = data.get(clash_key(clash.a_global_id, clash.b_global_id, clash.clash_type))
        out.append(entry.get("status", "new") if entry else "")
    return out


def filter_flags(clash_set: ClashSet, status_filter: str, flag: int) -> list[int]:
    """UIList flags for the rows a status filter (and the Clashes / Duplicates switch) shows. Cached:
    walking tens of thousands of rows on every redraw would make the panel lag."""
    from bonsai.bim.module.clash import rules_ops  # fork: clash rules

    kind = rules_ops.kind_filter(clash_set)
    stamp = _Cache.entries.get(str(history_path(clash_set.name)), (None,))[0]
    key = (clash_set.name, len(clash_set.clashes), status_filter, flag, _Cache.generation, str(stamp), kind)
    if _FilterCache.key != key:
        statuses = row_statuses(clash_set) if status_filter not in ("ALL", "resolved") else None
        duplicates = rules_ops.duplicate_flags(clash_set) if kind else None
        want_duplicates = kind == "DUPLICATES"
        _FilterCache.flags = [
            flag
            if (statuses is None or statuses[i] == status_filter)
            and (duplicates is None or duplicates[i] == want_duplicates)
            else 0
            for i in range(len(clash_set.clashes))
        ]
        _FilterCache.key = key
    return _FilterCache.flags


def list_is_filtered(clash_set: ClashSet) -> bool:
    """Does the list hide some rows (status filter, or the Clashes / Duplicates switch)?"""
    from bonsai.bim.module.clash import rules_ops  # fork: clash rules

    return get_filter() not in ("ALL", "resolved") or bool(rules_ops.kind_filter(clash_set))


def visible_rows(clash_set: ClashSet) -> Union[set[int], None]:
    """Indices the list shows with the current filters, None when it shows all."""
    if not list_is_filtered(clash_set):
        return None
    return {i for i, f in enumerate(filter_flags(clash_set, get_filter(), 1)) if f}


def get_filter() -> str:
    wm = bpy.context.window_manager
    return getattr(wm, "BIMClashReviewFilter", "ALL") if wm else "ALL"


# ----------------------------------------------------------------------------------------------
# Operators
# ----------------------------------------------------------------------------------------------


def _target_clashes(context, scope: str) -> list:
    props = tool.Clash.get_clash_props()
    clash_set = props.active_clash_set
    if not clash_set or not clash_set.clashes_loaded:
        return []
    if scope == "SELECTED":
        rows = visible_rows(clash_set)
        return [c for i, c in enumerate(clash_set.clashes) if c.selected and (rows is None or i in rows)]
    if scope == "SMART_GROUP":
        group = clash_set.active_smart_group
        if not group:
            return []
        ids = [g.name for g in group.global_ids]
        pairs = {frozenset(ids[i : i + 2]) for i in range(0, len(ids) - 1, 2)}
        return [c for c in clash_set.clashes if frozenset((c.a_global_id, c.b_global_id)) in pairs]
    clash = props.active_clash
    return [clash] if clash else []


SCOPE_ITEMS = [
    ("ACTIVE", "Active Clash", "The clash highlighted in the list"),
    ("SELECTED", "Ticked Clashes", "Every ticked clash the list shows"),
    ("SMART_GROUP", "Active Smart Group", "Every clash of the active smart group"),
]


def _history_poll(cls, context) -> bool:
    clash_set = tool.Clash.get_clash_props().active_clash_set
    if not clash_set or not clash_set.clashes_loaded:
        cls.poll_message_set("Load or run the clash set's results first.")
        return False
    if _seen_stamp(history_path(clash_set.name)) is None:  # asked for every time the buttons are drawn
        cls.poll_message_set(
            "These results have no history yet: run Execute Blender Clash (a quick ALT run isn't saved)."
        )
        return False
    return True


class ReviewClashes(bpy.types.Operator):
    bl_idname = "bim.review_clashes"
    bl_label = "Review Clashes"
    bl_description = (
        "Approve clashes with a reason (they stay approved in later runs while they don't change much), "
        "remove an approval, or add a comment. Saved in the clash set's history file next to the results"
    )
    # Not on the undo stack: the history file is shared on disk, Ctrl+Z can't take it back.
    # "Remove Approval" undoes an approval.
    bl_options = {"REGISTER"}

    action: bpy.props.EnumProperty(
        items=[
            ("APPROVE", "Approve", "Accept the clashes: they stay approved in later runs"),
            ("UNAPPROVE", "Remove Approval", "Make approved clashes open again"),
            ("COMMENT", "Comment", "Only write a comment"),
        ],
        name="Action",
    )
    scope: bpy.props.EnumProperty(items=SCOPE_ITEMS, name="Clashes")
    comment: bpy.props.StringProperty(
        name="Reason", description="Why it's accepted, or any comment. Shown with the clash in later runs"
    )

    @classmethod
    def poll(cls, context):
        return _history_poll(cls, context)

    def invoke(self, context, event):
        clashes = _target_clashes(context, self.scope)
        if not clashes:
            self.report({"WARNING"}, "No clashes to review: pick a clash, tick clashes or pick a smart group.")
            return {"CANCELLED"}
        if self.action == "UNAPPROVE":
            return self.execute(context)
        clash_set = tool.Clash.get_clash_props().active_clash_set
        entry = get_entry(clash_set.name, clashes[0]) or {}
        self.comment = entry.get("comment", "")
        return context.window_manager.invoke_props_dialog(self, title=self._title(len(clashes)), width=420)

    def _title(self, n: int) -> str:
        verb = {"APPROVE": "Approve", "UNAPPROVE": "Remove approval of", "COMMENT": "Comment on"}[self.action]
        return f"{verb} {n} clash{'es' if n != 1 else ''}"

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "comment", text="Reason" if self.action == "APPROVE" else "Comment")
        if self.action == "APPROVE":
            layout.label(text="Approved clashes stay approved while they don't move or change much.", icon="INFO")

    def execute(self, context):
        clash_set = tool.Clash.get_clash_props().active_clash_set
        clashes = _target_clashes(context, self.scope)
        if not clashes:
            self.report({"WARNING"}, "No clashes to review.")
            return {"CANCELLED"}
        comment = self.comment.strip()
        if self.action == "APPROVE" and not comment:
            self.report({"ERROR"}, "Write why the clash is accepted: approvals need a reason.")
            return {"CANCELLED"}
        data = load_to_change(clash_set.name)
        user = _user()
        changed = 0
        for clash in clashes:
            key = clash_key(clash.a_global_id, clash.b_global_id, clash.clash_type)
            entry = data["clashes"].get(key)
            if entry is None:
                continue  # results newer than the history - shouldn't happen after a run
            if self.action == "APPROVE":
                entry["status"] = "approved"
                entry["approval"] = {
                    "by": user,
                    "at": _now(),
                    "reason": comment,
                    "p1": list(clash.p1),
                    "p2": list(clash.p2),
                    "distance": clash.distance,
                    "mode": clash_set.mode,
                }
                entry["comment"] = comment
                entry.pop("note", None)
            elif self.action == "UNAPPROVE":
                if entry.get("status") != "approved":
                    continue
                entry["status"] = "open"
                entry.pop("approval", None)
                entry["note"] = f"Approval removed {_now()} by {user}."
            else:
                entry["comment"] = comment
            changed += 1
        if not changed:
            self.report({"INFO"}, "Nothing changed.")
            return {"CANCELLED"}
        save(clash_set.name, data)
        tool.Blender.update_viewport()
        word = {"APPROVE": "Approved", "UNAPPROVE": "Removed the approval of", "COMMENT": "Commented on"}[self.action]
        self.report({"INFO"}, f"{word} {changed} clash{'es' if changed != 1 else ''}.")
        return {"FINISHED"}


def _user() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return ""


class LinkClashesToBcfTopic(bpy.types.Operator):
    bl_idname = "bim.link_clashes_to_bcf_topic"
    bl_label = "Link to BCF Topic"
    bl_description = (
        "Remember that these clashes are reported in the active topic of BCF Project 2. "
        "The link is kept through later clash runs, so you can open the topic from the clash"
    )
    bl_options = {"REGISTER"}

    scope: bpy.props.EnumProperty(items=SCOPE_ITEMS, name="Clashes")
    unlink: bpy.props.BoolProperty(name="Unlink", default=False, options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return _history_poll(cls, context)

    def execute(self, context):
        clash_set = tool.Clash.get_clash_props().active_clash_set
        clashes = _target_clashes(context, self.scope)
        if not clashes:
            self.report({"WARNING"}, "No clashes to link: pick a clash, tick clashes or pick a smart group.")
            return {"CANCELLED"}
        topic = None
        if not self.unlink:
            bcf_props = tool.Bcf2.get_bcf_props()
            if not bcf_props.bcf_file and not len(bcf_props.topics):
                self.report({"ERROR"}, "Open or create a BCF project in BCF Project 2 first.")
                return {"CANCELLED"}
            if not (0 <= bcf_props.active_topic_index < len(bcf_props.topics)):
                self.report({"ERROR"}, "Pick (or add) a topic in BCF Project 2 first.")
                return {"CANCELLED"}
            topic = bcf_props.topics[bcf_props.active_topic_index]
            bcf_file = os.path.basename(bcf_props.bcf_file) if bcf_props.bcf_file else ""
        data = load_to_change(clash_set.name)
        n = 0
        for clash in clashes:
            entry = data["clashes"].get(clash_key(clash.a_global_id, clash.b_global_id, clash.clash_type))
            if entry is None:
                continue
            if topic is None:
                if entry.pop("bcf", None) is not None:
                    n += 1
            else:
                entry["bcf"] = {"topic_guid": topic.name, "title": topic.title, "file": bcf_file}
                n += 1
        if not n:
            self.report({"INFO"}, "Nothing changed.")
            return {"CANCELLED"}
        save(clash_set.name, data)
        if topic is None:
            self.report({"INFO"}, f"Unlinked {n} clash{'es' if n != 1 else ''} from their BCF topic.")
        else:
            self.report({"INFO"}, f"Linked {n} clash{'es' if n != 1 else ''} to BCF topic '{topic.title}'.")
        return {"FINISHED"}


class OpenClashBcfTopic(bpy.types.Operator):
    bl_idname = "bim.open_clash_bcf_topic"
    bl_label = "Open BCF Topic"
    bl_description = "Make the active clash's BCF topic the active topic in BCF Project 2"
    bl_options = {"REGISTER"}

    def execute(self, context):
        props = tool.Clash.get_clash_props()
        clash = props.active_clash
        entry = get_entry(props.active_clash_set.name, clash) if clash else None
        link = (entry or {}).get("bcf")
        if not link:
            self.report({"WARNING"}, "This clash isn't linked to a BCF topic.")
            return {"CANCELLED"}
        bcf_props = tool.Bcf2.get_bcf_props()
        for index, topic in enumerate(bcf_props.topics):
            if topic.name.lower() == link["topic_guid"].lower():
                bcf_props.active_topic_index = index
                self.report({"INFO"}, f"BCF topic '{topic.title}' is now active in BCF Project 2.")
                return {"FINISHED"}
        where = f" '{link['file']}'" if link.get("file") else ""
        self.report({"WARNING"}, f"Topic '{link.get('title', '')}' isn't in the open BCF project: load{where} first.")
        return {"CANCELLED"}


class ResolveUnmatchedClashes(bpy.types.Operator):
    bl_idname = "bim.resolve_unmatched_clashes"
    bl_label = "Mark Unmatched as Resolved"
    bl_description = (
        "Clashes whose elements disappeared from a model that got mostly new element ids were kept, not "
        "resolved. Use this when you've checked the elements really are gone"
    )
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return _history_poll(cls, context)

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        clash_set = tool.Clash.get_clash_props().active_clash_set
        data = load_to_change(clash_set.name)
        run_no = data["runs"][-1]["run"] if data["runs"] else 1
        n = 0
        for entry in data["clashes"].values():
            if entry.pop("unmatched_since", None):
                entry["status"] = "resolved"
                entry["resolved_at"] = _now()
                entry["resolved_run"] = run_no
                entry["resolved_reason"] = "removed"
                n += 1
        if not n:
            return {"CANCELLED"}
        save(clash_set.name, data)
        self.report({"INFO"}, f"{n} clash{'es' if n != 1 else ''} marked resolved.")
        return {"FINISHED"}


# ----------------------------------------------------------------------------------------------
# Panel
# ----------------------------------------------------------------------------------------------


def draw_summary(layout: bpy.types.UILayout, clash_set: ClashSet) -> None:
    """Above the clash list: stale warning, last run, counts per status and the status filter."""
    _trust_the_history(clash_set.name)
    if warning := stale_message(clash_set):
        box = layout.box()
        box.alert = True
        _wrapped_label(box, warning, icon="ERROR")
    data = load(clash_set.name)
    if not data["runs"]:
        layout.label(text="No clash history yet: Execute Blender Clash starts it.", icon="TIME")
        return
    run = data["runs"][-1]
    c = counts(clash_set.name)
    since = data["runs"][-2]["time"] if len(data["runs"]) > 1 else ""
    text = f"Run {run['run']}, {run.get('time', '')}" + (f" (compared with {since})" if since else "")
    layout.label(text=text, icon="TIME")
    if run.get("settings_changed"):
        _wrapped_label(
            layout,
            "The clash settings changed since the previous run: some clashes may be resolved or new because of "
            "the settings, not the model.",
            icon="INFO",
        )
    if c["unmatched"]:
        box = layout.box()
        box.alert = True
        _wrapped_label(
            box,
            f"{c['unmatched']} clash(es) were not marked resolved: most of the elements of "
            + ", ".join(Path(p).name for p in run.get("suspect_files", [])[:3])
            + " have new ids since the previous run (re-exported?). Check with the model's author.",
            icon="ERROR",
        )
        box.operator("bim.resolve_unmatched_clashes", icon="CHECKMARK")
    row = layout.row(align=True)
    row.prop(bpy.context.window_manager, "BIMClashReviewFilter", expand=True)
    row = layout.row(align=True)
    row.enabled = False
    row.label(text=f"New {c['new']}")
    row.label(text=f"Still open {c['open']}")
    row.label(text=f"Approved {c['approved']}")
    row.label(text=f"Resolved {c['resolved']}")
    if c.get("not_checked"):
        _wrapped_label(
            layout,
            f"{c['not_checked']} earlier clash(es) were not checked in this run (their group pair was skipped, "
            "their file left the set, or clearance wasn't checked): they keep their status and aren't in the list.",
            icon="INFO",
        )


def draw_resolved(layout: bpy.types.UILayout, clash_set: ClashSet, limit: int = 30) -> None:
    """The Resolved filter: resolved clashes aren't in this run's list, so they're listed from history."""
    data = load(clash_set.name)
    resolved = [e for e in data["clashes"].values() if e.get("status") == "resolved"]
    resolved.sort(key=lambda e: (-e.get("resolved_run", 0), e.get("a_name", "")))
    box = layout.box()
    if not resolved:
        box.label(text="No resolved clashes in the last runs.")
        return
    for entry in resolved[:limit]:
        row = box.row(align=True)
        reason = " (element removed)" if entry.get("resolved_reason") == "removed" else ""
        row.label(text=f"{entry.get('a_name', '')}  x  {entry.get('b_name', '')}", icon="CHECKBOX_HLT")
        row.label(text=f"{entry.get('resolved_at', '')}{reason}")
    if len(resolved) > limit:
        box.label(text=f"... and {len(resolved) - limit} more (in {history_path(clash_set.name).name}).")


def draw_active_details(layout: bpy.types.UILayout, clash_set: ClashSet, clash: Union[Clash, None]) -> None:
    """Below the clash list: the active clash's status, comment, BCF topic, and the review buttons."""
    if _seen_stamp(history_path(clash_set.name)) is None:
        return
    box = layout.box()
    entry = get_entry(clash_set.name, clash) if clash else None
    if entry:
        status = entry.get("status", "new")
        row = box.row()
        row.label(text=f"{STATUS_LABELS.get(status, status)} - first seen {entry.get('first_seen', '')}")
        row.label(icon=STATUS_ICONS.get(status, "NONE"))
        if approval := entry.get("approval"):
            _wrapped_label(
                box, f"Approved by {approval.get('by', '')} {approval.get('at', '')}: {approval.get('reason', '')}"
            )
        elif entry.get("comment"):
            _wrapped_label(box, f"Comment: {entry['comment']}")
        if entry.get("note"):
            _wrapped_label(box, entry["note"], icon="INFO")
        if link := entry.get("bcf"):
            row = box.row(align=True)
            row.label(text=f"BCF: {link.get('title', '')}", icon="URL")
            row.operator("bim.open_clash_bcf_topic", text="", icon="RESTRICT_SELECT_OFF")
            op = row.operator("bim.link_clashes_to_bcf_topic", text="", icon="X")
            op.scope = "ACTIVE"
            op.unlink = True
    row = box.row(align=True)
    row.label(text="Review:")
    row.prop(bpy.context.window_manager, "BIMClashReviewScope", text="")
    scope = bpy.context.window_manager.BIMClashReviewScope
    row = box.row(align=True)
    op = row.operator("bim.review_clashes", text="Approve", icon="CHECKMARK")
    op.action, op.scope = "APPROVE", scope
    op = row.operator("bim.review_clashes", text="Remove Approval", icon="LOOP_BACK")
    op.action, op.scope = "UNAPPROVE", scope
    op = row.operator("bim.review_clashes", text="Comment", icon="TEXT")
    op.action, op.scope = "COMMENT", scope
    row = box.row(align=True)
    row.operator("bim.link_clashes_to_bcf_topic", icon="URL").scope = scope


def draw_row_badge(layout: bpy.types.UILayout, clash_set_name: str, clash: Clash) -> None:
    entry = get_entry(clash_set_name, clash)
    if not entry:
        return
    status = entry.get("status", "new")
    sub = layout.row(align=True)
    sub.alignment = "RIGHT"
    if entry.get("bcf"):
        sub.label(text="", icon="URL")
    sub.label(text=STATUS_LABELS.get(status, status), icon=STATUS_ICONS.get(status, "NONE"))


def _wrapped_label(layout: bpy.types.UILayout, text: str, icon: str = "NONE", width: int = 70) -> None:
    import textwrap

    col = layout.column(align=True)
    for i, line in enumerate(textwrap.wrap(text, width) or [""]):
        col.label(text=line, icon=icon if i == 0 else "BLANK1" if icon != "NONE" else "NONE")


classes = (ReviewClashes, LinkClashesToBcfTopic, OpenClashBcfTopic, ResolveUnmatchedClashes)


def register() -> None:
    bpy.types.WindowManager.BIMClashReviewFilter = bpy.props.EnumProperty(
        name="Show", description="Which clashes the list shows", items=FILTER_ITEMS, default="ALL"
    )
    bpy.types.WindowManager.BIMClashReviewScope = bpy.props.EnumProperty(
        name="Review", description="Which clashes the review buttons below act on", items=SCOPE_ITEMS
    )


def unregister() -> None:
    del bpy.types.WindowManager.BIMClashReviewScope
    del bpy.types.WindowManager.BIMClashReviewFilter
