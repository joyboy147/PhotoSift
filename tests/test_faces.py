from __future__ import annotations

import unittest

from smart_cleanup.faces import OpenCvFaceEngine, best_protected_match, cosine_similarity


class FaceMatchingTests(unittest.TestCase):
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

