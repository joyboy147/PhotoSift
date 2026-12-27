"""Regression tests for problems reported while testing the desktop app."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from smart_cleanup.cleanup import ImageRecommendation
from smart_cleanup.database import connect_database
from smart_cleanup.face_store import FaceCache
from smart_cleanup.faces import FaceObservation
from smart_cleanup.people_store import PeopleStore
from smart_cleanup.scanner import describe_unreadable, scan_folder
from smart_cleanup.segregation import review_group, segregate_recommendations


def _item(faces=0, visual="photo_like", reasons=("No face detected",)):
    return SimpleNamespace(face_count=faces, visual_type=visual, reasons=reasons)


class UnreadableFileTests(unittest.TestCase):
    def test_reason_is_plain_language(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "empty.jpg").write_bytes(b"")
            (root / "doc.png").write_bytes(b"PK\x03\x04 not an image")
            reasons = {f.path.name: f.reason for f in scan_folder(root).failures}
        self.assertIn("empty", reasons["empty.jpg"])
        self.assertIn("Office", reasons["doc.png"])
        self.assertNotIn("BufferedReader", " ".join(reasons.values()))

    def test_blank_file(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "blank.jpg"
            path.write_bytes(bytes(64))
            self.assertIn("blank", describe_unreadable(path))


class ReviewGroupTests(unittest.TestCase):
    def test_groups(self) -> None:
        self.assertEqual(review_group(_item(visual="document_like")), "likely-remove")
        self.assertEqual(review_group(_item(faces=1)), "likely-keep")
        self.assertEqual(review_group(_item(faces=1, visual="document_like")), "unsure")
        self.assertEqual(review_group(_item()), "unsure")
        self.assertEqual(
            review_group(_item(faces=1, reasons=("Low-light image; manual review recommended",))),
            "unsure",
        )

    def test_review_files_are_split_into_subfolders(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / "page.jpg").write_bytes(b"synthetic page")
            from smart_cleanup.scanner import sha256_file
            from smart_cleanup.models import ImageRecord
            path = root / "page.jpg"
            image = ImageRecord(path, root, "cleanup", 14, 0, 1, 1, "JPEG", sha256_file(path))
            item = ImageRecommendation(
                image, "review", 0, None, ("Text-heavy",), visual_type="document_like",
            )
            result = segregate_recommendations(root, (item,), {}, review_subfolders=True)
            self.assertFalse(result.failed)
            self.assertTrue((root / "review" / "likely-remove" / "page.jpg").is_file())


class ProtectedPeopleTests(unittest.TestCase):
    def test_person_from_an_earlier_run_can_be_removed(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder) / "test.db"
            store = PeopleStore(database)
            FaceCache(database).save(
                "hash", "model", (FaceObservation((0, 0, 10, 10), 0.9, (1.0, 0.0)),),
            )
            with connect_database(database) as connection:
                connection.execute("INSERT INTO protected_people(id, label) VALUES (1, 'old')")
                connection.execute(
                    "INSERT INTO protected_face_examples VALUES (1, 'hash', 'model', 0)"
                )
            self.assertTrue(store.load_protected_embeddings("model"))
            store.remove_person(1)
            self.assertEqual(store.load_protected_embeddings("model"), {})
            self.assertEqual(store.list_protected_people(), ())


if __name__ == "__main__":
    unittest.main()


class FaceExampleTests(unittest.TestCase):
    def test_moved_reference_photo_is_found_through_another_copy(self) -> None:
        from smart_cleanup.scanner import scan_folder as scan
        from smart_cleanup.database import ScanDatabase
        from smart_cleanup.enrollment import enroll_reference_folder

        class Engine:
            model_key = "model"

            def analyse(self, path):
                return (FaceObservation((0, 0, 4, 4), 0.9, (1.0, 0.0)),)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            reference, other = root / "reference", root / "other"
            reference.mkdir()
            other.mkdir()
            from PIL import Image
            Image.new("RGB", (8, 8)).save(reference / "me.png")
            (other / "copy.png").write_bytes((reference / "me.png").read_bytes())
            database = root / "test.db"
            run = enroll_reference_folder(reference, database, Engine())
            store = PeopleStore(database)
            person = store.protect_clusters([run.clusters[0].cluster_id])
            result = scan(other)
            ScanDatabase(database).save_scan(result.root, result.role, result.images, ())
            (reference / "me.png").unlink()
            examples = store.person_face_examples(person)
        self.assertEqual([path.name for path, _ in examples], ["copy.png"])
