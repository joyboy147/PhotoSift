from __future__ import annotations

import unittest
from unittest.mock import Mock

import cv2
import numpy as np

from smart_cleanup.faces import OpenCvFaceEngine, best_protected_match, cosine_similarity
from smart_cleanup.paths import DEFAULT_DETECTOR_MODEL, DEFAULT_RECOGNIZER_MODEL


class FaceMatchingTests(unittest.TestCase):
    def test_rotation_retry_maps_landmarks_and_box_back_to_source(self) -> None:
        engine = OpenCvFaceEngine.__new__(OpenCvFaceEngine)
        engine._cv2 = cv2
        engine._np = np
        engine._max_edge = 1280
        engine._min_face_size = 16
        engine._detector = Mock()
        face = np.array(
            [83.5, 83.5, 52, 52, *([109.5, 109.5] * 5), 0.95],
            dtype=np.float32,
        )
        engine._detector.detect.return_value = (1, np.array([face]))
        recovered = engine._detect_rotated(np.zeros((160, 160, 3), dtype=np.uint8))
        self.assertEqual(len(recovered), 1)
        np.testing.assert_allclose(recovered[0][4:14], [80] * 10, atol=0.5)
        np.testing.assert_allclose(
            recovered[0][:2] + recovered[0][2:4] / 2, [80, 80], atol=0.5
        )
        engine._detector.detect.assert_called_once()

    def test_extremely_thin_image_skips_face_inference(self) -> None:
        engine = OpenCvFaceEngine.__new__(OpenCvFaceEngine)
        engine._cv2 = cv2
        engine._max_edge = 1280
        engine._min_face_size = 16
        engine._detector = Mock()
        self.assertEqual(engine.analyse_image(np.zeros((2, 12000, 3), dtype=np.uint8)), ())
        engine._detector.detect.assert_not_called()

    @unittest.skipUnless(
        DEFAULT_DETECTOR_MODEL.is_file() and DEFAULT_RECOGNIZER_MODEL.is_file(),
        "local face models unavailable",
    )
    def test_cpu_runtime_preserves_existing_model_cache_identity(self) -> None:
        historical = OpenCvFaceEngine(DEFAULT_DETECTOR_MODEL, DEFAULT_RECOGNIZER_MODEL)
        selected_cpu = OpenCvFaceEngine(
            DEFAULT_DETECTOR_MODEL,
            DEFAULT_RECOGNIZER_MODEL,
            runtime_label="opencv-cpu",
        )
        accelerated = OpenCvFaceEngine(
            DEFAULT_DETECTOR_MODEL,
            DEFAULT_RECOGNIZER_MODEL,
            runtime_label="opencv-cuda",
        )

        self.assertEqual(historical.model_key, selected_cpu.model_key)
        self.assertIn(historical.model_key, selected_cpu.compatible_model_keys)
        self.assertGreaterEqual(len(selected_cpu.compatible_model_keys), 2)
        self.assertNotEqual(historical.model_key, accelerated.model_key)

    def test_cosine_similarity(self) -> None:
        self.assertAlmostEqual(cosine_similarity((1.0, 0.0), (1.0, 0.0)), 1.0)
        self.assertAlmostEqual(cosine_similarity((1.0, 0.0), (0.0, 1.0)), 0.0)

    def test_finds_best_protected_cluster(self) -> None:
        protected = {
            "person-a": [(1.0, 0.0, 0.0), (0.9, 0.1, 0.0)],
            "person-b": [(0.0, 1.0, 0.0)],
        }

        match = best_protected_match((0.95, 0.05, 0.0), protected, threshold=0.8)

        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.cluster_id, "person-a")
        self.assertTrue(match.is_confident)

    def test_returns_uncertain_match_below_threshold(self) -> None:
        match = best_protected_match(
            (1.0, 1.0), {"person-a": [(1.0, 0.0)]}, threshold=0.9
        )

        self.assertIsNotNone(match)
        assert match is not None
        self.assertFalse(match.is_confident)

    def test_no_clusters_returns_no_match(self) -> None:
        self.assertIsNone(best_protected_match((1.0,), {}, threshold=0.5))

    def test_rejects_invalid_embeddings(self) -> None:
        with self.assertRaises(ValueError):
            cosine_similarity((1.0,), (1.0, 2.0))

    def test_filters_small_and_overlapping_face_detections(self) -> None:
        engine = object.__new__(OpenCvFaceEngine)
        engine._min_face_size = 24
        strong = [10, 10, 80, 80, *([0] * 10), 0.99]
        overlapping = [12, 12, 78, 78, *([0] * 10), 0.97]
        small = [200, 200, 12, 12, *([0] * 10), 0.99]
        separate = [300, 300, 60, 60, *([0] * 10), 0.96]

        filtered = engine._filter_detections(
            [overlapping, small, separate, strong]
        )

        self.assertEqual(filtered, [strong, separate])


if __name__ == "__main__":
    unittest.main()

