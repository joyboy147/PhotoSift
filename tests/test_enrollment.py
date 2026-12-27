from __future__ import annotations

import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from smart_cleanup.enrollment import FaceSample, cluster_face_samples, enroll_reference_folder
from smart_cleanup.face_store import FaceCache
from smart_cleanup.faces import FaceObservation, cosine_similarity
from smart_cleanup.scanner import inspect_image, sha256_file
from smart_cleanup.progress import OperationCancelled


class FakeFaceEngine:
    model_key = "fake-face-engine-v1"

    def __init__(self) -> None:
        self.calls: list[Path] = []

    def analyse(self, image_path: str | Path) -> tuple[FaceObservation, ...]:
        path = Path(image_path)
        self.calls.append(path)
        if path.stem.startswith("alice"):
            embedding = (1.0, 0.0, 0.0)
        elif path.stem.startswith("bob"):
            embedding = (0.0, 1.0, 0.0)
        else:
            return ()
        return (
            FaceObservation(
                box=(1.0, 2.0, 10.0, 10.0),
                confidence=0.95,
                embedding=embedding,
            ),
        )


class EnrollmentTests(unittest.TestCase):
    def test_reports_face_progress_and_cancels_between_images(self) -> None:
        stop = threading.Event()
        engine = FakeFaceEngine()

        def on_progress(update):
            if update.stage == "Finding faces" and update.completed == 1:
                self.assertEqual(update.total, 4)
                stop.set()

        with self.assertRaises(OperationCancelled):
            enroll_reference_folder(
                self.root, self.database, engine, progress=on_progress,
                cancel_event=stop,
            )
        self.assertEqual(len(engine.calls), 1)

    def test_face_analysis_failure_does_not_abort_enrollment(self) -> None:
        engine = FakeFaceEngine()
        analyse = engine.analyse

        def fail_one(path):
            if path.name == "alice-one.jpg":
                raise ValueError("could not decode")
            return analyse(path)

        with patch.object(engine, "analyse", side_effect=fail_one):
            summary = enroll_reference_folder(self.root, self.database, engine)

        self.assertEqual(summary.face_count, 2)
        self.assertEqual(summary.analysed_images, 3)
        self.assertEqual([failure.path.name for failure in summary.result.failures], ["alice-one.jpg"])
        self.assertIn("could not decode", summary.result.failures[0].reason)

    def test_input_changed_after_scan_cannot_populate_original_cache(self) -> None:
        path = self.root / "alice-one.jpg"
        original = path.read_bytes()
        identity = path.stat()
        original_hash = sha256_file(path)
        engine = FakeFaceEngine()

        def change_input(update):
            if update.stage == "Finding faces" and update.completed == 0:
                path.write_bytes(bytes(original[:-1]) + bytes((original[-1] ^ 1,)))
                os.utime(path, ns=(identity.st_atime_ns, identity.st_mtime_ns))

        summary = enroll_reference_folder(self.root, self.database, engine, progress=change_input)

        self.assertIn(path, [failure.path for failure in summary.result.failures])
        self.assertIsNone(FaceCache(self.database).load(original_hash, engine.model_key))
        path.write_bytes(original)
        rerun = enroll_reference_folder(self.root, self.database, engine)
        self.assertEqual(rerun.analysed_images, 1)
        self.assertEqual(rerun.face_count, 3)

    def test_grouping_checks_cancellation_during_similarity_calculation(self) -> None:
        stop = threading.Event()

        def compare(left, right):
            stop.set()
            return cosine_similarity(left, right)

        with patch("smart_cleanup.enrollment.cosine_similarity", side_effect=compare) as similarity:
            with self.assertRaises(OperationCancelled):
                enroll_reference_folder(self.root, self.database, FakeFaceEngine(), cancel_event=stop)
        similarity.assert_called_once()

    def test_grouping_can_cancel_partway_through_a_large_candidate_list(self) -> None:
        image = inspect_image(self.root / "alice-one.jpg", self.root, "reference")
        observation = FaceObservation((0, 0, 20, 20), 0.99, (1.0, 0.0))
        samples = tuple(FaceSample(image, index, observation) for index in range(129))
        earlier_comparisons = 128 * 127 // 2
        comparisons = 0

        def compare(*_args):
            nonlocal comparisons
            comparisons += 1
            return 0.0

        def checkpoint():
            if comparisons > earlier_comparisons:
                raise OperationCancelled("Grouping cancelled")

        with patch("smart_cleanup.enrollment.cosine_similarity", new=compare):
            with self.assertRaises(OperationCancelled):
                cluster_face_samples(samples, checkpoint=checkpoint)
        self.assertLess(comparisons, earlier_comparisons + 128)

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.database = self.root / "state.sqlite3"
        for name, color in (
            ("alice-one.jpg", "red"),
            ("alice-two.jpg", "blue"),
            ("bob.jpg", "green"),
            ("landscape.jpg", "white"),
        ):
            Image.new("RGB", (24, 24), color).save(self.root / name)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_clusters_reference_faces_and_caches_every_image(self) -> None:
        first_engine = FakeFaceEngine()

        first = enroll_reference_folder(self.root, self.database, first_engine)

        self.assertEqual(first.analysed_images, 4)
        self.assertEqual(first.cached_images, 0)
        self.assertEqual(first.face_count, 3)
        self.assertEqual(first.images_with_faces, 3)
        self.assertEqual(len(first.clusters), 2)
        self.assertEqual(sorted(len(cluster.samples) for cluster in first.clusters), [1, 2])

        second_engine = FakeFaceEngine()
        second = enroll_reference_folder(self.root, self.database, second_engine)

        self.assertEqual(second.analysed_images, 0)
        self.assertEqual(second.cached_images, 4)
        self.assertEqual(second_engine.calls, [])
        self.assertEqual(len(second.clusters), 2)

    def test_model_key_change_invalidates_cache(self) -> None:
        first_engine = FakeFaceEngine()
        enroll_reference_folder(self.root, self.database, first_engine)
        second_engine = FakeFaceEngine()
        second_engine.model_key = "fake-face-engine-v2"

        result = enroll_reference_folder(self.root, self.database, second_engine)

        self.assertEqual(result.analysed_images, 4)
        self.assertEqual(len(second_engine.calls), 4)

    def test_identical_reference_files_do_not_duplicate_face_members(self) -> None:
        duplicate = self.root / "alice-duplicate.jpg"
        duplicate.write_bytes((self.root / "alice-one.jpg").read_bytes())

        result = enroll_reference_folder(self.root, self.database, FakeFaceEngine())

        self.assertEqual(result.face_count, 3)
        self.assertEqual(len(result.clusters), 2)


if __name__ == "__main__":
    unittest.main()
