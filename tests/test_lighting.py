from __future__ import annotations

import unittest

import cv2
import numpy as np

from smart_cleanup.faces import OpenCvFaceEngine
from smart_cleanup.lighting import measure_lighting


def _solid(value: int) -> np.ndarray:
    return np.full((100, 100, 3), value, dtype=np.uint8)


class FakeDetector:
    def __init__(self, *results: object) -> None:
        self.results = list(results)
        self.thresholds: list[float] = []

    def setScoreThreshold(self, value: float) -> None:
        self.thresholds.append(value)

    def detect(self, _image: object) -> tuple[int, object]:
        return 1, self.results.pop(0)


def _engine(detector: FakeDetector) -> OpenCvFaceEngine:
    engine = object.__new__(OpenCvFaceEngine)
    engine._cv2, engine._np = cv2, np
    engine._detector = detector
    engine._min_face_size = 16
    engine._detection_threshold = 0.92
    engine._low_light_threshold = 0.85
    return engine


class LightingTests(unittest.TestCase):
    def test_low_light_boundary(self) -> None:
        self.assertTrue(measure_lighting(cv2, np, _solid(60)).low_light)
        self.assertFalse(measure_lighting(cv2, np, _solid(61)).low_light)

    def test_backlit_subject_against_bright_background(self) -> None:
        image = _solid(240)
        image[:, :40] = 30
        signals = measure_lighting(cv2, np, image)
        self.assertTrue(signals.backlit)
        self.assertFalse(signals.low_light)

    def test_evenly_lit_image_is_not_flagged(self) -> None:
        signals = measure_lighting(cv2, np, _solid(128))
        self.assertFalse(signals.low_light or signals.backlit)

    def test_dark_image_gets_second_pass_without_duplicate_boxes(self) -> None:
        first = [10, 10, 30, 30, *([0] * 10), 0.93]
        same = [11, 11, 30, 30, *([0] * 10), 0.99]
        extra = [60, 60, 30, 30, *([0] * 10), 0.86]
        detector = FakeDetector([same, extra])

        faces = _engine(detector)._add_low_light_detections(_solid(20), [first])

        self.assertEqual(faces, [first, extra])
        self.assertEqual(detector.thresholds, [0.85, 0.92])

    def test_bright_image_is_not_run_twice(self) -> None:
        detector = FakeDetector()
        self.assertEqual(
            _engine(detector)._add_low_light_detections(_solid(128), []), []
        )
        self.assertEqual(detector.thresholds, [])


if __name__ == "__main__":
    unittest.main()
