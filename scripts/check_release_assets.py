from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
REQUIRED_MODELS = (
    "face_detection_yunet_2023mar.onnx",
    "face_recognition_sface_2021dec.onnx",
    "text_detection_en_ppocrv3_2023may.onnx",
)


def main() -> int:
    errors: list[str] = []
    icon = ROOT / "src" / "smart_cleanup" / "assets" / "photosift-icon.png"
    readme_icon = ROOT / "assets" / "photosift-icon.png"
    windows_icon = ROOT / "assets" / "photosift-icon.ico"
    try:
        with Image.open(icon) as image:
            if image.mode != "RGBA" or image.getextrema()[3][0] != 0:
                errors.append("packaged PNG icon must contain a transparent background")
            if image.size != (512, 512):
                errors.append("packaged PNG icon must be 512x512")
    except OSError as error:
        errors.append(f"cannot read packaged PNG icon: {error}")
    if readme_icon.is_file() and icon.is_file() and readme_icon.read_bytes() != icon.read_bytes():
        errors.append("README and packaged PNG icons are out of sync")
    if not windows_icon.is_file():
        errors.append("Windows ICO asset is missing")
    for name in REQUIRED_MODELS:
        if not (ROOT / "models" / name).is_file():
            errors.append(f"release model is missing: models/{name}")
    if errors:
        print("Release asset check failed:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print("Release assets are present and the packaged logo is transparent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
