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

"""What Parallax needs and Bonsai does not have: OpenCV, which reads the camera, and a small model that finds faces.
They are fetched once, the first time, into a folder of their own, and only used by the program beside Blender. Fixed
versions with known checksums: anything else is thrown away."""

import hashlib
import platform
import shutil
import sys
import threading
import urllib.request
import zipfile
from pathlib import Path

import bpy

_PYPI = "https://files.pythonhosted.org/packages/"
_NAME = "/opencv_python_headless-5.1.0.95-cp37-abi3-"
WHEELS = {  # (system, processor): (address, checksum, MB)
    ("win32", "x64"): (
        "26/d1/a52c8d8e1cecf86725930170dfba1c7c1f59674ac8f131e96583aa41433d" + _NAME + "win_amd64.whl",
        "2fd11ce2e88feb28869ad5762a31546ce0062e7c55c130c425ccd3918a19e4fa",
        48,
    ),
    ("linux", "x64"): (
        "37/63/6f18cf6b25aca818c5432317f9c9db3ee87d9f03d576d1e5953910429be3"
        + _NAME
        + "manylinux2014_x86_64.manylinux_2_17_x86_64.whl",
        "93cc83677f07791a9d3284bb6b9bbf7c2ffcca05aabcee239e68ca4abaf50aa1",
        58,
    ),
    ("darwin", "arm64"): (
        "a7/76/95bb6ecdb317bf839fc653d26055df7355b9290876ffebc0a8a68f0c8740" + _NAME + "macosx_15_0_arm64.whl",
        "512f5c704eeedd0c550cf2daca42e4312f6d30bb047680f1563c661eb9ee7e82",
        26,
    ),
}
MODEL = (
    "https://github.com/opencv/opencv_zoo/raw/f12e12798e8314f7c074a6656816c048dcc95b7a"
    "/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
    "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
)
VERSION = "5.1.0.95"

doing = ""  # what is being fetched, for the panel
failed = ""
_thread: threading.Thread | None = None


def wheel():
    processor = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    return WHEELS.get((sys.platform, processor))


def folder() -> Path:
    return Path(bpy.utils.user_resource("DATAFILES", path="bonsai_parallax")) / VERSION


def there() -> bool:
    return (folder() / "face.onnx").is_file()  # written last


def busy() -> bool:
    return _thread is not None and _thread.is_alive()


def _get(address: str, checksum: str, to: Path, what: str) -> None:
    global doing
    seen = hashlib.sha256()
    with urllib.request.urlopen(address, timeout=30) as answer, open(to, "wb") as file:
        total, done = int(answer.headers.get("Content-Length") or 0), 0
        while part := answer.read(1 << 18):
            file.write(part)
            seen.update(part)
            done += len(part)
            doing = f"Fetching {what}" + (f": {done * 100 // total} %" if total else "")
    if seen.hexdigest() != checksum:
        to.unlink()
        raise ValueError(f"{what} is not the file it should be, so it was thrown away")


def _fetch(target: Path) -> None:
    global doing, failed
    coming = target.with_name(target.name + ".part")
    try:
        shutil.rmtree(coming, ignore_errors=True)
        coming.mkdir(parents=True)
        address, checksum, _size = wheel()
        _get(_PYPI + address, checksum, coming / "cv.whl", "the camera library")
        doing = "Unpacking"
        with zipfile.ZipFile(coming / "cv.whl") as file:
            file.extractall(coming / "lib")
        (coming / "cv.whl").unlink()
        _get(*MODEL, coming / "face.onnx", "the face finder")
        shutil.rmtree(target, ignore_errors=True)
        coming.rename(target)
    except Exception as error:
        failed = f"{type(error).__name__}: {error}"
    doing = ""


def fetch() -> None:
    global _thread, failed
    if busy():
        return
    failed = ""
    _thread = threading.Thread(target=_fetch, args=(folder(),), daemon=True)
    _thread.start()
