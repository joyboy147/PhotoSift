from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from PIL import Image

from smart_cleanup.enrollment import enroll_reference_folder
from smart_cleanup.faces import FaceObservation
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
