"""Compare face detection with and without the low-light pass.

Images are darkened and given noise in a temporary directory; originals are never
modified. Use only synthetic, public-domain or consented images.
"""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

import cv2
import numpy as np

from smart_cleanup.faces import OpenCvFaceEngine
from smart_cleanup.image_io import decode_opencv_image
from smart_cleanup.lighting import measure_lighting
from smart_cleanup.paths import DEFAULT_DETECTOR_MODEL, DEFAULT_RECOGNIZER_MODEL


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--faces", type=Path, required=True, help="one face per image")
    parser.add_argument("--no-faces", type=Path, required=True)
    arguments = parser.parse_args()

    models = (DEFAULT_DETECTOR_MODEL, DEFAULT_RECOGNIZER_MODEL)
    engines = {
        "normal pass only": OpenCvFaceEngine(
            *models, low_light_detection_threshold=None
        ),
        "with low-light pass": OpenCvFaceEngine(*models),
    }
    rng = np.random.default_rng(0)
    with tempfile.TemporaryDirectory() as directory:
        target = Path(directory) / "sample.png"
        for folder, has_face in ((arguments.faces, True), (arguments.no_faces, False)):
            totals = dict.fromkeys(engines, 0)
            count = 0
            for source in sorted(folder.iterdir()):
                if source.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
                    continue
                image = decode_opencv_image(cv2, np, source)
                for level in (1.0, 0.3, 0.15, 0.08, 0.05, 0.03):
                    for noise in (0, 3, 7):
                        for edge in (640, 320, 160, 96):
                            scale = edge / max(image.shape[:2])
                            small = cv2.resize(image, None, fx=scale, fy=scale)
                            dark = (small / 255.0) ** 1.6 * level * 255
                            dark = dark + rng.normal(0, noise, dark.shape)
                            sample = np.clip(dark, 0, 255).astype(np.uint8)
                            if not measure_lighting(cv2, np, sample).low_light:
                                continue
                            cv2.imencode(".png", sample)[1].tofile(target)
                            count += 1
                            for name, engine in engines.items():
                                found = bool(engine.analyse(target))
                                totals[name] += found != has_face
            label = "missed faces" if has_face else "false positives"
            for name, total in totals.items():
                print(f"{label}, {name}: {total}/{count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
