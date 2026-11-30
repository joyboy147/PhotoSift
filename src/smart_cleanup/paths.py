from __future__ import annotations

import os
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

