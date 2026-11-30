from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MODEL_DIRECTORY = ROOT / "models"
MODELS = {
    "face_detection_yunet_2023mar.onnx": (
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    ),
    "face_recognition_sface_2021dec.onnx": (
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    ),
    "text_detection_en_ppocrv3_2023may.onnx": (
        "https://github.com/opencv/opencv_zoo/raw/main/models/text_detection_ppocr/text_detection_en_ppocrv3_2023may.onnx",
        "03f550c6b406fda8bf54bd8327815f6c7e2edd98cea02348c93d879254366587",
    ),
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main() -> int:
    MODEL_DIRECTORY.mkdir(exist_ok=True)
    for name, (url, expected) in MODELS.items():
        destination = MODEL_DIRECTORY / name
        if destination.is_file() and sha256(destination) == expected:
            print(f"Verified existing model: {name}")
            continue
        temporary = destination.with_suffix(destination.suffix + ".download")
        temporary.unlink(missing_ok=True)
        print(f"Downloading {name}...")
        try:
            urllib.request.urlretrieve(url, temporary)
            actual = sha256(temporary)
            if actual != expected:
                raise ValueError(
                    f"checksum mismatch for {name}: expected {expected}, got {actual}"
                )
            temporary.replace(destination)
        except Exception as error:
            temporary.unlink(missing_ok=True)
            print(f"Could not download {name}: {error}", file=sys.stderr)
            return 1
    print("All PhotoSift models are present and checksum-verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
