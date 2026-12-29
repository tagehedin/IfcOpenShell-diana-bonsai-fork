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

"""Where the face is in front of the screen. Runs as a program of its own beside Blender:

    python camera.py <folder with cv2> <model file> <part of the camera's name, or a film>

It writes one line per picture, "x y z" in millimetres from the camera (to the user's right, up, away from the screen),
"-" when there is no face, and "! text" when something is wrong. Only these numbers leave it: no picture is stored or
sent anywhere. The first line, "= name", tells which camera it is. It ends, and the camera goes off, as soon as Blender closes the pipe or is gone."""

import math
import os
import re
import sys
import threading
import time
from pathlib import Path

SPREAD = 38.0  # millimetres: how far eyes, nose and mouth of an adult lie from their middle, on average
BOX = 150.0  # the side of a square as large as the face
WIDTH = 480  # of the picture that is searched: at 320 the distance is unsteady, at 640 it costs twice the time
PRETENDED = re.compile(r"virtual|\bobs\b|droidcam|\bndi\b|snap camera|manycam", re.I)  # OBSBOT is a real one
INFRARED = re.compile(
    r"\bir\b|infrared", re.I
)  # for signing in to Windows: listed as a camera, sees no ordinary picture
PACE, REST = 1 / 30, 1 / 10  # seconds between two searches: when the head moves, and when it has been still a while
MOVED = 15.0  # millimetres: more than somebody who sits still sways
FOCAL = 0.85  # of the width of the picture; an ordinary web camera


def place(face, width: int, height: int) -> tuple[float, float, float]:
    """The point between the eyes. `face` is a row from the detector: box, right eye, left eye, nose, mouth corners."""
    right, left = (face[4], face[5]), (face[6], face[7])
    middle = ((right[0] + left[0]) / 2, (right[1] + left[1]) / 2)
    points = [(face[4 + 2 * i], face[5 + 2 * i]) for i in range(5)]
    centre = sum(p[0] for p in points) / 5, sum(p[1] for p in points) / 5
    spread = math.sqrt(sum(math.dist(p, centre) ** 2 for p in points) / 5)
    # two measures of the size, wrong in different ways: together they are steadier than either (pixels per millimetre)
    scale = max(math.sqrt(spread / SPREAD * math.sqrt(face[2] * face[3]) / BOX), 1e-6)
    focal = FOCAL * width
    # the camera looks at the user: what is to the left in its picture is to the user's right
    return (width / 2 - middle[0]) / scale, (height / 2 - middle[1]) / scale, focal / scale


def say(text: str) -> None:
    try:
        print(text, flush=True)
    except OSError:
        os._exit(0)


def _end_with_blender() -> None:
    sys.stdin.read()
    os._exit(0)


def _names_on_linux() -> list[tuple[int, str]]:
    found = []
    for place in Path("/sys/class/video4linux").glob("video*"):
        if (place / "index").read_text().strip() == "0":  # the others of a camera give no pictures
            found.append((int(place.name[5:]), (place / "name").read_text().strip()))
    return sorted(found)


def _names_on_windows() -> list[tuple[int, str]] | None:
    """Built-in ones and those on USB alike. Asks DirectShow, in the same order as OpenCV counts them. There is no simpler way to their names."""
    import ctypes
    import uuid
    from ctypes import byref, c_long, c_ulong, c_void_p, c_wchar_p

    def guid(text: str):
        return (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)

    def call(thing, place: int, kinds: tuple, *values) -> int:
        table = ctypes.cast(thing, ctypes.POINTER(ctypes.POINTER(c_void_p))).contents
        return ctypes.WINFUNCTYPE(c_long, c_void_p, *kinds)(table[place])(thing, *values)

    class Variant(ctypes.Structure):
        _fields_ = [("kind", ctypes.c_ushort), ("_", ctypes.c_ushort * 3), ("text", c_void_p), ("more", c_void_p)]

    ole, oleaut = ctypes.windll.ole32, ctypes.windll.oleaut32
    ole.CoInitialize(None)
    maker, cameras = c_void_p(), c_void_p()
    system, wanted = guid("62BE5D10-60EB-11D0-BD3B-00A0C911CE86"), guid("29840822-5B84-11D0-BD3B-00A0C911CE86")
    video, bag_kind = guid("860BB310-5D01-11D0-BD3B-00A0C911CE86"), guid("55272A00-42CB-11CE-8135-00AA004BB851")
    if ole.CoCreateInstance(byref(system), None, 1, byref(wanted), byref(maker)) != 0:
        return None
    if call(maker, 3, (c_void_p, c_void_p, c_ulong), byref(video), byref(cameras), 0) != 0:
        return []
    found = []
    while True:
        one, bag, value = c_void_p(), c_void_p(), Variant()
        if call(cameras, 3, (c_ulong, c_void_p, c_void_p), 1, byref(one), None) != 0:
            return found
        name = ""
        if call(one, 9, (c_void_p,) * 4, None, None, byref(bag_kind), byref(bag)) == 0:
            if call(bag, 3, (c_wchar_p, c_void_p, c_void_p), "FriendlyName", byref(value), None) == 0:
                name = ctypes.wstring_at(value.text) if value.text else ""
                oleaut.VariantClear(byref(value))
            call(bag, 2, ())
        call(one, 2, ())
        found.append((len(found), name))


def cameras() -> list[tuple[int, str]] | None:
    """[(number, name)], or None when they can't be listed. The numbers change when something is plugged in, so a camera is chosen by its name."""
    try:
        if sys.platform == "win32":
            return _names_on_windows()
        return _names_on_linux() if sys.platform == "linux" else None
    except Exception:
        return None


def choose(found: list[tuple[int, str]], wanted: str) -> list[tuple[int, str]]:
    """Those to try, the best first. Without a wish: not the ones that other programs pretend to be."""
    if wanted:
        return [c for c in found if wanted.casefold() in c[1].casefold()]
    real = [c for c in found if not PRETENDED.search(c[1])]
    return sorted(real, key=lambda c: bool(INFRARED.search(c[1])))


def _open(cv2, number: int):
    ways = {"win32": cv2.CAP_DSHOW, "linux": cv2.CAP_V4L2}  # the names are counted as these do
    for _attempt in range(2):
        camera = cv2.VideoCapture(number, ways.get(sys.platform, cv2.CAP_ANY))
        if camera.isOpened() and camera.read()[0]:
            return camera
        camera.release()
        time.sleep(0.3)
    return None


def main(library: str, model: str, source: str) -> None:
    """Without a `library`: only whether there is a camera."""
    film = Path(source).suffix == ".png"
    if library:
        threading.Thread(target=_end_with_blender, daemon=True).start()
        sys.path.insert(0, library)
        import cv2

        cv2.setNumThreads(1)  # Blender needs the processor more
    if film:
        camera = cv2.VideoCapture(source)
    else:
        found = cameras()
        tried = [(0, "Camera")] if found is None else choose(found, source)
        if not tried:
            there = ", ".join(name for _number, name in found)
            return say("! Webcam not found" + (f". There is: {there}" if there else ""))
        if not library:
            return say(f"= {tried[0][1]}")
        for number, name in tried:
            if (camera := _open(cv2, number)) is not None:
                break
        else:
            if found is None:
                return say("! Webcam not found")
            return say(
                f"! {tried[0][1]} does not answer. Another program may be using it, or it is blocked in the system"
            )
        say(f"= {name}")
        camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        camera.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    detector, size, missed = None, None, 0
    last, still, searched = None, time.perf_counter(), 0.0
    while True:
        # every picture is taken from the camera, or old ones would queue up; not every one is searched
        ok = camera.grab()
        now = time.perf_counter()
        if ok and not film and now - searched < (REST if now - still > 2 else PACE) * 0.9:
            continue
        searched = now
        picture = None
        if ok:
            ok, picture = camera.retrieve()
        if not ok:
            if film:
                return
            missed += 1
            if missed > 50:
                return say("! The camera stopped answering")
            time.sleep(0.02)
            continue
        missed = 0
        if film:
            time.sleep(1 / 30)
        height, width = picture.shape[:2]
        picture = cv2.resize(picture, (WIDTH, round(height * WIDTH / width)), interpolation=cv2.INTER_AREA)
        height, width = picture.shape[:2]
        if size != (width, height):
            size = (width, height)
            detector = cv2.FaceDetectorYN.create(model, "", size, 0.7)
        faces = detector.detect(picture)[1]
        if faces is None or not len(faces):
            say("-")
            continue
        nearest = max(faces, key=lambda f: f[2] * f[3])  # the one at the screen, not somebody behind
        spot = place([float(v) for v in nearest], width, height)
        # the distance is three times as unsteady as the rest
        if last is None or math.dist(spot[:2], last[:2]) > MOVED or abs(spot[2] - last[2]) > 3 * MOVED:
            last, still = spot, now
        say("%.1f %.1f %.1f" % spot)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # names of cameras can hold any letter
    try:
        main(*sys.argv[1:4])
    except Exception as error:
        say(f"! {type(error).__name__}: {error}".replace("\n", " ")[:300])
