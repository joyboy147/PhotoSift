from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
REQUIRED_MODELS = (
    "face_detection_yunet_2023mar.onnx",
    "face_recognition_sface_2021dec.onnx",
    "text_detection_en_ppocrv3_2023may.onnx",
)
REQUIRED_LICENCES = {
    "YUNET-MIT.txt": "c83b8120c50ccbd4c4f96edf53141bdd566ebb8f8e9227e415326aa1b1aba958",
    "SFACE-APACHE-2.0.txt": "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30",
    "PPOCR-APACHE-2.0.txt": "609aaac97719da6b71cd3ffd08b5de08b75f582e5c50a196fab522b6d5087714",
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    errors: list[str] = []
    icon = ROOT / "src" / "smart_cleanup" / "assets" / "photosift-icon.png"
    readme_icon = ROOT / "assets" / "photosift-icon.png"
    windows_icon = ROOT / "assets" / "photosift-icon.ico"
    try:
        with Image.open(icon) as image:
            if image.mode not in {"RGB", "RGBA"}:
                errors.append("packaged PNG icon must be an RGB or RGBA image")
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
    if not (ROOT / "THIRD_PARTY_NOTICES.md").is_file():
        errors.append("THIRD_PARTY_NOTICES.md is missing")
    for name, expected_hash in REQUIRED_LICENCES.items():
        licence = ROOT / "licenses" / name
        if not licence.is_file():
            errors.append(f"model licence is missing: licenses/{name}")
        elif sha256(licence) != expected_hash:
            errors.append(f"model licence differs from reviewed upstream: {name}")
    if errors:
        print("Release asset check failed:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print("Release assets, models, and matching packaged logos are present.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
