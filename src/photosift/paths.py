from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from tempfile import TemporaryDirectory
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", PROJECT_ROOT))
PACKAGE_DIRECTORY = Path(__file__).resolve().parent
MODEL_DIRECTORY = Path(
    os.environ.get("PHOTOSIFT_MODEL_DIR", str(BUNDLE_ROOT / "models"))
).expanduser()
BRAND_DIRECTORY = PACKAGE_DIRECTORY / "assets"
DEFAULT_APP_ICON = BRAND_DIRECTORY / "photosift-icon.png"
DEFAULT_WINDOWS_ICON = BRAND_DIRECTORY / "photosift-icon.ico"
DEFAULT_DETECTOR_MODEL = MODEL_DIRECTORY / "face_detection_yunet_2023mar.onnx"
DEFAULT_RECOGNIZER_MODEL = MODEL_DIRECTORY / "face_recognition_sface_2021dec.onnx"
DEFAULT_TEXT_MODEL = MODEL_DIRECTORY / "text_detection_en_ppocrv3_2023may.onnx"


def desktop_database_path() -> Path:
    """Use a per-user database and migrate legacy data from this launch folder."""
    override = os.environ.get("PHOTOSIFT_DATABASE")
    if override:
        return Path(override).expanduser().resolve()
    if sys.platform == "win32":
        state = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        target = state / "PhotoSift" / "photosift.sqlite3"
    elif sys.platform == "darwin":
        target = Path.home() / "Library" / "Application Support" / "PhotoSift" / "photosift.sqlite3"
    else:
        state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
        if not state.is_absolute():
            state = Path.home() / ".local" / "state"
        target = state / "photosift" / "photosift.sqlite3"

    target.parent.mkdir(parents=True, exist_ok=True)
    legacy = Path("photosift.sqlite3").resolve()
    if not target.exists() and legacy.is_file():
        # Back up through SQLite so committed WAL data is included. Publish only
        # a complete backup, and keep data published by a simultaneous launch.
        with TemporaryDirectory(dir=target.parent) as temporary:
            snapshot = Path(temporary) / target.name
            with (
                closing(sqlite3.connect(legacy.as_uri() + "?mode=ro", uri=True)) as source,
                closing(sqlite3.connect(snapshot)) as destination,
            ):
                source.backup(destination)
            try:
                os.link(snapshot, target)
            except FileExistsError:
                pass
    return target
