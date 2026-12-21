from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image

from smart_cleanup.cleanup import analyse_cleanup_folder
from smart_cleanup.database import connect_database
from smart_cleanup.enrollment import enroll_reference_folder
from smart_cleanup.faces import FaceObservation
from smart_cleanup.people_store import PeopleStore
from smart_cleanup.content import ContentSignals


class ColorFaceEngine:
    model_key = "color-face-engine-v1"

    def __init__(self) -> None:
        self.calls: list[Path] = []

    def analyse(self, image_path: str | Path) -> tuple[FaceObservation, ...]:
        path = Path(image_path)
        self.calls.append(path)
        color = Image.open(path).convert("RGB").getpixel((0, 0))
        if color[0] > 200 and color[1] < 50:
            embedding = (1.0, 0.0, 0.0)
        elif color[2] > 200 and color[0] < 50:
            embedding = (0.0, 1.0, 0.0)
        else:
            return ()
        return (FaceObservation((1.0, 1.0, 10.0, 10.0), 0.98, embedding),)


class FakeContentEngine:
    model_key = "fake-content-v1"

    def analyse(self, image_path: str | Path) -> ContentSignals:
        name = Path(image_path).stem
        if "quote" in name:
            return ContentSignals(4, 0.1, 0.1, 0.98, True, False)
        if "document" in name:
            return ContentSignals(5, 0.14, 0.9, 0.98, False, True)
        return ContentSignals(0, 0.0, 0.0, 0.0, False, False)


class FailingFaceEngine(ColorFaceEngine):
    def analyse(self, image_path: str | Path) -> tuple[FaceObservation, ...]:
        if Path(image_path).name == "broken.png":
            raise ValueError("simulated decoder failure")
        return super().analyse(image_path)


class CleanupTests(unittest.TestCase):
    def test_matches_protected_faces_and_only_suggests_exact_duplicate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference"
            cleanup = root / "cleanup"
            reference.mkdir()
            cleanup.mkdir()
            family = reference / "family.png"
            Image.new("RGB", (20, 20), "red").save(family)
            family_copy = cleanup / "family-copy.png"
            family_copy.write_bytes(family.read_bytes())
            family_copy_2 = cleanup / "family-copy-2.png"
            family_copy_2.write_bytes(family.read_bytes())
            Image.new("RGB", (20, 20), "blue").save(cleanup / "stranger.png")
            Image.new("RGB", (20, 20), "white").save(cleanup / "no-face.png")
            database = root / "state.sqlite3"

            enrollment = enroll_reference_folder(reference, database, ColorFaceEngine())
            PeopleStore(database).protect_clusters(
                [enrollment.clusters[0].cluster_id], label="Protected family"
            )
            engine = ColorFaceEngine()
            updates = []

            summary = analyse_cleanup_folder(
                cleanup,
                database,
                engine,
                progress=updates.append,
            )

            self.assertEqual(summary.count("important"), 1)
            self.assertEqual(summary.count("review"), 2)
            self.assertEqual(summary.count("suggested_for_deletion"), 1)
            self.assertGreater(summary.suggested_deletion_bytes, 0)
            by_name = {item.image.path.name: item for item in summary.recommendations}
            duplicate_categories = {
                by_name["family-copy.png"].category,
                by_name["family-copy-2.png"].category,
            }
            self.assertEqual(
                duplicate_categories, {"important", "suggested_for_deletion"}
            )
            suggested = next(
                item
                for item in summary.recommendations
                if item.category == "suggested_for_deletion"
            )
            self.assertIsNotNone(suggested.duplicate_of)
            self.assertTrue(suggested.duplicate_of.is_file())
            self.assertEqual(by_name["stranger.png"].category, "review")
            self.assertEqual(by_name["no-face.png"].category, "review")
            self.assertEqual(summary.analysed_images, 2)
            self.assertEqual(summary.cached_images, 2)
            self.assertIn(
                "Analyzing faces and content",
                {update.stage for update in updates},
            )
            self.assertEqual(updates[-1].stage, "Analysis complete")
            self.assertEqual(updates[-1].completed, 4)

            with connect_database(database) as connection:
                persisted = connection.execute(
                    "SELECT COUNT(*) FROM cleanup_recommendations WHERE run_id = ?",
                    (summary.cleanup_run_id,),
                ).fetchone()[0]
            self.assertEqual(persisted, 4)

    def test_requires_at_least_one_protected_person(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, "no protected people"):
                analyse_cleanup_folder(root, root / "state.sqlite3", ColorFaceEngine())

    def test_rejects_protected_examples_from_a_different_model(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference"
            cleanup = root / "cleanup"
            reference.mkdir()
            cleanup.mkdir()
            Image.new("RGB", (20, 20), "red").save(reference / "family.png")
            database = root / "state.sqlite3"
            enrollment = enroll_reference_folder(reference, database, ColorFaceEngine())
            PeopleStore(database).protect_clusters([enrollment.clusters[0].cluster_id])
            different_engine = ColorFaceEngine()
            different_engine.model_key = "different-model-v2"

            with self.assertRaisesRegex(ValueError, "no protected people"):
                analyse_cleanup_folder(cleanup, database, different_engine)

    def test_text_graphics_are_suggested_but_documents_remain_review(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference"
            cleanup = root / "cleanup"
            reference.mkdir()
            cleanup.mkdir()
            Image.new("RGB", (20, 20), "red").save(reference / "family.png")
            Image.new("RGB", (20, 20), "green").save(cleanup / "quote.png")
            Image.new("RGB", (20, 20), "white").save(cleanup / "document.png")
            database = root / "state.sqlite3"
            enrollment = enroll_reference_folder(reference, database, ColorFaceEngine())
            PeopleStore(database).protect_clusters([enrollment.clusters[0].cluster_id])

            summary = analyse_cleanup_folder(
                cleanup,
                database,
                ColorFaceEngine(),
                content_engine=FakeContentEngine(),
            )

            by_name = {item.image.path.name: item for item in summary.recommendations}
            self.assertEqual(by_name["quote.png"].category, "suggested_for_deletion")
            self.assertEqual(by_name["document.png"].category, "review")

    def test_one_inference_failure_becomes_review_without_stopping_run(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference"
            cleanup = root / "cleanup"
            reference.mkdir()
            cleanup.mkdir()
            Image.new("RGB", (20, 20), "red").save(reference / "family.png")
            Image.new("RGB", (20, 20), "green").save(cleanup / "broken.png")
            Image.new("RGB", (20, 20), "white").save(cleanup / "okay.png")
            database = root / "state.sqlite3"
            enrollment = enroll_reference_folder(reference, database, ColorFaceEngine())
            PeopleStore(database).protect_clusters([enrollment.clusters[0].cluster_id])

            summary = analyse_cleanup_folder(cleanup, database, FailingFaceEngine())

            by_name = {item.image.path.name: item for item in summary.recommendations}
            self.assertEqual(by_name["broken.png"].category, "review")
            self.assertIn("Face analysis failed", by_name["broken.png"].reasons[0])
            self.assertEqual(by_name["okay.png"].category, "review")

    def test_exact_duplicate_keeps_original_analysis_reasons(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference"
            cleanup = root / "cleanup"
            reference.mkdir()
            cleanup.mkdir()
            Image.new("RGB", (20, 20), "red").save(reference / "family.png")
            quote = cleanup / "quote-a.png"
            Image.new("RGB", (20, 20), "green").save(quote)
            (cleanup / "quote-b.png").write_bytes(quote.read_bytes())
            database = root / "state.sqlite3"
            enrollment = enroll_reference_folder(reference, database, ColorFaceEngine())
            PeopleStore(database).protect_clusters([enrollment.clusters[0].cluster_id])

            summary = analyse_cleanup_folder(
                cleanup, database, ColorFaceEngine(), content_engine=FakeContentEngine()
            )

            duplicate = next(
                item for item in summary.recommendations if item.duplicate_of is not None
            )
            self.assertIn(
                "Likely quotation or meme based on high-confidence text layout",
                duplicate.reasons,
            )
            self.assertIn("Exact duplicate", duplicate.reasons)


if __name__ == "__main__":
    unittest.main()
