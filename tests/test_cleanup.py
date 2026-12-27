from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from photosift.backends import AutomaticFallbackBackend, OpenCvCpuBackend
from photosift.lighting_store import LightingCache
from photosift.cleanup import CleanupPolicy, analyse_cleanup_folder
from photosift.database import connect_database
from photosift.enrollment import enroll_reference_folder
from photosift.face_store import FaceCache
from photosift.content_store import ContentCache
from photosift.faces import FaceObservation
from photosift.scanner import sha256_file
from photosift.people_store import PeopleStore
from photosift.content import ContentSignals
from photosift.progress import OperationCancelled
from photosift.lighting import LightingSignals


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
        if name == "dark-card":
            return ContentSignals(8, 0.29, 0.05, 0.99, False, True)
        if name == "ambiguous-card":
            return ContentSignals(6, 0.1, 0.8, 0.98, True, True)
        if "quote" in name:
            return ContentSignals(4, 0.1, 0.1, 0.98, True, False)
        if "dense-document" in name:
            return ContentSignals(7, 0.22, 0.6, 0.98, False, True)
        if "document" in name:
            return ContentSignals(5, 0.14, 0.9, 0.98, False, True)
        return ContentSignals(0, 0.0, 0.0, 0.0, False, False)


class FailingFaceEngine(ColorFaceEngine):
    def analyse(self, image_path: str | Path) -> tuple[FaceObservation, ...]:
        if Path(image_path).name == "broken.png":
            raise ValueError("simulated decoder failure")
        return super().analyse(image_path)


class CleanupTests(unittest.TestCase):
    def test_session_protection_and_confirmed_new_examples(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            reference, new_examples, cleanup = (root / name for name in ("ref", "new", "photos"))
            for folder in (reference, new_examples, cleanup):
                folder.mkdir()
            Image.new("RGB", (64, 64), "red").save(reference / "dad.png")
            Image.new("RGB", (64, 64), "blue").save(reference / "friend.png")
            Image.new("RGB", (68, 68), "red").save(new_examples / "dad-again.png")
            Image.new("RGB", (64, 64), "red").save(cleanup / "dad.png")
            Image.new("RGB", (64, 64), "blue").save(cleanup / "friend.png")
            database = root / "state.db"
            engine = ColorFaceEngine()
            store = PeopleStore(database)
            enrolled = enroll_reference_folder(reference, database, engine)
            ids = {
                cluster.representative_path.stem: store.protect_clusters([cluster.cluster_id])
                for cluster in store.list_clusters(enrolled.enrollment_run_id)
            }
            new = enroll_reference_folder(new_examples, database, engine)
            group, = store.list_clusters(new.enrollment_run_id)
            dad = ids["dad"]
            self.assertEqual(store.suggest_person(group), dad)
            self.assertEqual(store.list_protected_people()[0].example_count, 1)
            store.protect_clusters([group.cluster_id], run_id=group.run_id, person_id=dad)
            self.assertEqual(len(store.list_protected_people()), 2)
            dad_record = next(person for person in store.list_protected_people() if person.person_id == dad)
            self.assertEqual(dad_record.example_count, 2)

            scan = analyse_cleanup_folder(cleanup, database, engine, protected_person_ids=frozenset({dad}))
            self.assertEqual(
                {item.image.path.name: item.category for item in scan.recommendations},
                {"dad.png": "important", "friend.png": "review"},
            )
            with self.assertRaisesRegex(ValueError, "no protected people"):
                analyse_cleanup_folder(cleanup, database, engine, protected_person_ids=frozenset())

    def test_input_changed_during_analysis_never_populates_caches_or_duplicate_bucket(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory).resolve()
            reference, cleanup = parent / "reference", parent / "cleanup"
            reference.mkdir()
            cleanup.mkdir()
            Image.new("RGB", (64, 64), "red").save(reference / "family.png")
            keeper, changed = cleanup / "a.png", cleanup / "b-quote.png"
            keep_bytes = cleanup / "seed.png"
            Image.new("RGB", (64, 64), "blue").save(keep_bytes)
            original = keep_bytes.read_bytes()
            keep_bytes.unlink()
            keeper.write_bytes(original)
            changed.write_bytes(original)
            db = parent / "state.sqlite3"
            enrol = enroll_reference_folder(reference, db, ColorFaceEngine())
            PeopleStore(db).protect_clusters([enrol.clusters[0].cluster_id])
            original_hash = sha256_file(changed)

            class ChangingEngine(ColorFaceEngine):
                def analyse(self, path):
                    if path == keeper:
                        return super().analyse(path)
                    raise AssertionError("changed duplicate should not reach face inference")

            class ChangingContent(FakeContentEngine):
                def analyse(self, path):
                    if path == keeper:
                        Image.new("RGB", (64, 64), "green").save(path)
                        Image.new("RGB", (64, 64), "red").save(changed)
                    return super().analyse(path)

            engine, content = ChangingEngine(), ChangingContent()
            result = analyse_cleanup_folder(cleanup, db, engine, content_engine=content)

            self.assertEqual([item.category for item in result.recommendations], ["review", "review"])
            self.assertTrue(all(item.duplicate_of is None for item in result.recommendations))
            self.assertIsNone(FaceCache(db).load(original_hash, engine.model_key))
            self.assertIsNone(ContentCache(db).load(original_hash, content.model_key))

    def test_changed_cache_hit_does_not_use_previous_protected_match(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory).resolve()
            reference, cleanup = parent / "reference", parent / "cleanup"
            reference.mkdir()
            cleanup.mkdir()
            reference_photo = reference / "family.png"
            Image.new("RGB", (64, 64), "red").save(reference_photo)
            candidate = cleanup / "candidate.png"
            candidate.write_bytes(reference_photo.read_bytes())
            db = parent / "state.sqlite3"
            engine = ColorFaceEngine()
            enrol = enroll_reference_folder(reference, db, engine)
            PeopleStore(db).protect_clusters([enrol.clusters[0].cluster_id])
            first = analyse_cleanup_folder(cleanup, db, engine)
            self.assertEqual(first.cached_images, 1)
            self.assertEqual(first.recommendations[0].category, "important")

            def lighting(path):
                Image.new("RGB", (64, 64), "blue").save(path)
                return LightingSignals(140, 0.0, 0.0)

            changed = analyse_cleanup_folder(cleanup, db, engine, lighting_analyser=lighting)
            self.assertEqual(changed.cached_images, 0)
            self.assertEqual(changed.recommendations[0].category, "review")
            self.assertIsNone(changed.recommendations[0].best_match)

    def test_automatic_mode_retries_primary_after_cached_cpu_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            photos = root / "photos"
            photos.mkdir()
            Image.new("RGB", (64, 64), "red").save(photos / "face.png")
            gpu_engine = ColorFaceEngine()
            gpu_engine.model_key = "test-gpu"
            gpu = OpenCvCpuBackend(gpu_engine)
            cpu = OpenCvCpuBackend(ColorFaceEngine())
            db = root / "state.sqlite3"
            with patch("photosift.cleanup.PeopleStore.load_protected_embeddings",
                       return_value={"person": [(1.0, 0.0, 0.0)]}):
                with patch.object(gpu, "analyse_faces", side_effect=RuntimeError("GPU unavailable")):
                    with patch.object(cpu, "analyse_faces", return_value=()):
                        fallback = analyse_cleanup_folder(
                            photos, db, gpu_engine, backend=AutomaticFallbackBackend(gpu, cpu),
                        )
                recovered = analyse_cleanup_folder(
                    photos, db, gpu_engine, backend=AutomaticFallbackBackend(gpu, cpu),
                )
            self.assertEqual(fallback.recommendations[0].category, "review")
            self.assertEqual(recovered.recommendations[0].category, "important")

    def test_incomplete_face_cache_is_rebuilt_without_losing_protection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            photos = root / "photos"
            photos.mkdir()
            Image.new("RGB", (64, 64), "red").save(photos / "face.png")
            db = root / "state.sqlite3"
            engine = ColorFaceEngine()
            enrolled = enroll_reference_folder(photos, db, engine)
            people = PeopleStore(db)
            people.protect_clusters([enrolled.clusters[0].cluster_id])
            with connect_database(db) as connection:
                connection.execute("UPDATE face_analyses SET face_count = 2")
            result = analyse_cleanup_folder(photos, db, engine)
            self.assertEqual(result.recommendations[0].category, "important")
            self.assertEqual(result.analysed_images, 1)
            self.assertTrue(people.load_protected_embeddings(engine.model_key))

    def test_cached_scan_skips_decode_and_still_checks_file_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            reference, cleanup = root / "reference", root / "cleanup"
            reference.mkdir()
            cleanup.mkdir()
            photo = reference / "family.png"
            Image.new("RGB", (64, 64), "red").save(photo)
            candidate = cleanup / "photo.png"
            candidate.write_bytes(photo.read_bytes())
            db = root / "state.sqlite3"
            engine = ColorFaceEngine()
            backend = OpenCvCpuBackend(engine, FakeContentEngine())
            enrollment = enroll_reference_folder(reference, db, engine)
            PeopleStore(db).protect_clusters([enrollment.clusters[0].cluster_id])
            first = analyse_cleanup_folder(cleanup, db, engine, backend=backend)
            with patch.object(backend, "decode", wraps=backend.decode) as decode:
                warm = analyse_cleanup_folder(cleanup, db, engine, backend=backend)
                decode.assert_not_called()
            self.assertEqual(first.recommendations, warm.recommendations)

            load = LightingCache.load

            def replace_during_lookup(cache, *args):
                result = load(cache, *args)
                Image.new("RGB", (64, 64), "blue").save(candidate)
                return result

            with patch.object(LightingCache, "load", replace_during_lookup):
                changed = analyse_cleanup_folder(cleanup, db, engine, backend=backend)
            self.assertEqual(changed.recommendations[0].category, "review")
            self.assertIsNone(changed.recommendations[0].best_match)

    def test_folder_text_cleanup_changes_clear_documents_only_when_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            reference = root / "reference"
            cleanup = root / "cleanup"
            reference.mkdir()
            cleanup.mkdir()
            for folder, name, color in (
                (reference, "family.png", "red"),
                (cleanup, "document.png", "white"),
                (cleanup, "protected-document.png", "red"),
                (cleanup, "face-document.png", "blue"),
                (cleanup, "no-text.png", "green"),
                (cleanup, "dark-card.png", (35, 35, 35)),
            ):
                Image.new("RGB", (80, 80), color).save(folder / name)
            Image.new("RGB", (120, 120), (0, 0, 240)).save(cleanup / "small-face-dense-document.png")
            Image.new("RGB", (80, 80), (0, 0, 245)).save(cleanup / "large-face-dense-document.png")
            Image.new("RGB", (120, 120), (245, 0, 0)).save(cleanup / "protected-dense-document.png")
            database = root / "state.sqlite3"
            engine = ColorFaceEngine()
            enrollment = enroll_reference_folder(reference, database, engine)
            PeopleStore(database).protect_clusters([enrollment.clusters[0].cluster_id])

            for enabled in (False, True):
                result = analyse_cleanup_folder(
                    cleanup, database, engine, content_engine=FakeContentEngine(),
                    lighting_analyser=lambda path: (
                        LightingSignals(35, 0.84, 0.005)
                        if path.stem == "dark-card" else LightingSignals(140, 0.0, 0.0)
                    ),
                    policy=CleanupPolicy(text_cleanup=enabled),
                )
                self.assertEqual(
                    {item.image.path.name: item.category for item in result.recommendations},
                    {
                        "document.png": "suggested_for_deletion" if enabled else "review",
                        "protected-document.png": "important",
                        "face-document.png": "review",
                        "small-face-dense-document.png": "suggested_for_deletion" if enabled else "review",
                        "large-face-dense-document.png": "review",
                        "protected-dense-document.png": "important",
                        "no-text.png": "review",
                        "dark-card.png": "suggested_for_deletion" if enabled else "review",
                    },
                )
                if enabled:
                    by_name = {item.image.path.name: item for item in result.recommendations}
                    self.assertIn("a face was detected", by_name["face-document.png"].reasons[0])

    def test_forwarded_clutter_mode_preserves_protected_and_large_faces(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            reference = root / "reference"
            cleanup = root / "cleanup"
            reference.mkdir()
            cleanup.mkdir()
            Image.new("RGB", (80, 80), "red").save(reference / "family.png")
            for name, size, color in (
                ("small-quote.png", 80, "blue"),
                ("large-quote.png", 30, "blue"),
                ("protected-quote.png", 80, "red"),
            ):
                Image.new("RGB", (size, size), color).save(cleanup / name)
            (cleanup / "protected-quote-copy.png").write_bytes(
                (cleanup / "protected-quote.png").read_bytes()
            )
            database = root / "state.sqlite3"
            engine = ColorFaceEngine()
            enrollment = enroll_reference_folder(reference, database, engine)
            PeopleStore(database).protect_clusters([enrollment.clusters[0].cluster_id])
            result = analyse_cleanup_folder(
                cleanup, database, engine, content_engine=FakeContentEngine(),
                lighting_analyser=lambda _: LightingSignals(140, 0.0, 0.0),
                policy=CleanupPolicy(clean_forwarded_clutter=True),
            )
            self.assertEqual(
                {item.image.path.name: item.category for item in result.recommendations},
                {
                    "small-quote.png": "suggested_for_deletion",
                    "large-quote.png": "review",
                    "protected-quote.png": "important",
                    "protected-quote-copy.png": "important",
                },
            )

    def test_cleanup_policy_reduces_review_on_a_labeled_collection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            reference = root / "reference"
            cleanup = root / "cleanup"
            reference.mkdir()
            cleanup.mkdir()
            Image.new("RGB", (20, 20), "red").save(reference / "family.png")
            database = root / "state.sqlite3"
            engine = ColorFaceEngine()
            enrollment = enroll_reference_folder(reference, database, engine)
            PeopleStore(database).protect_clusters([enrollment.clusters[0].cluster_id])
            for index in range(8):
                Image.new("RGB", (20, 20), (110 + index, 145, 165)).save(
                    cleanup / f"photo-{index}.png"
                )
            for name, color in (
                ("family.png", "red"),
                ("document.png", "white"),
                ("quote.png", "green"),
                ("face-quote.png", "blue"),
            ):
                Image.new("RGB", (20, 20), color).save(cleanup / name)

            def run(policy: CleanupPolicy):
                return analyse_cleanup_folder(
                    cleanup, database, engine, content_engine=FakeContentEngine(),
                    policy=policy, scan_workers=1,
                )

            baseline = run(CleanupPolicy())
            reduced = run(CleanupPolicy(keep_photo_like=True))
            self.assertEqual(baseline.count("review"), 10)
            self.assertEqual(reduced.count("review"), 2)
            unwanted = {"quote.png"}
            self.assertEqual(
                {item.image.path.name for item in reduced.recommendations
                 if item.category == "suggested_for_deletion"},
                unwanted,
            )
            (cleanup / "photo-copy.png").write_bytes(
                (cleanup / "photo-0.png").read_bytes()
            )
            conservative = run(CleanupPolicy(True, False, False))
            self.assertEqual(conservative.count("suggested_for_deletion"), 0)

    def test_cancelled_analysis_resumes_from_per_image_face_cache(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            reference = root / "reference"
            cleanup = root / "cleanup"
            reference.mkdir()
            cleanup.mkdir()
            Image.new("RGB", (20, 20), "red").save(reference / "family.png")
            for name, colour in (
                ("a.png", (0, 120, 0)),
                ("b.png", (120, 120, 0)),
                ("c.png", (240, 240, 240)),
            ):
                Image.new("RGB", (20, 20), colour).save(cleanup / name)
            database = root / "state.sqlite3"
            enrollment = enroll_reference_folder(
                reference, database, ColorFaceEngine()
            )
            PeopleStore(database).protect_clusters([enrollment.clusters[0].cluster_id])
            engine = ColorFaceEngine()
            cancel_event = threading.Event()

            def cancel_after_first(update: object) -> None:
                if (
                    getattr(update, "stage", "") == "Analyzing faces and content"
                    and getattr(update, "completed", 0) == 1
                ):
                    cancel_event.set()

            with self.assertRaises(OperationCancelled):
                analyse_cleanup_folder(
                    cleanup,
                    database,
                    engine,
                    progress=cancel_after_first,
                    cancel_event=cancel_event,
                )
            self.assertEqual(len(engine.calls), 1)

            cancel_event.clear()
            summary = analyse_cleanup_folder(cleanup, database, engine)

            self.assertEqual(len(summary.recommendations), 3)
            self.assertEqual(len(engine.calls), 3)
            self.assertEqual(summary.cached_images, 1)
            self.assertIsNotNone(summary.performance)
            self.assertEqual(summary.backend_id, "opencv-cpu")

    def test_matches_protected_faces_and_only_suggests_exact_duplicate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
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
            root = Path(directory).resolve()
            with self.assertRaisesRegex(ValueError, "no protected people"):
                analyse_cleanup_folder(root, root / "state.sqlite3", ColorFaceEngine())

    def test_rejects_protected_examples_from_a_different_model(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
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
            root = Path(directory).resolve()
            reference = root / "reference"
            cleanup = root / "cleanup"
            reference.mkdir()
            cleanup.mkdir()
            Image.new("RGB", (20, 20), "red").save(reference / "family.png")
            Image.new("RGB", (20, 20), "green").save(cleanup / "quote.png")
            Image.new("RGB", (20, 20), "white").save(cleanup / "document.png")
            Image.new("RGB", (20, 20), "red").save(cleanup / "family-quote.png")
            Image.new("RGB", (20, 20), "yellow").save(cleanup / "ambiguous-card.png")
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
            self.assertEqual(by_name["ambiguous-card.png"].category, "review")
            self.assertEqual(by_name["ambiguous-card.png"].visual_type, "forwarded_graphic")
            self.assertEqual(by_name["family-quote.png"].category, "important")
            self.assertEqual(by_name["quote.png"].visual_type, "forwarded_graphic")
            self.assertEqual(by_name["document.png"].visual_type, "document_like")
            self.assertEqual(
                by_name["family-quote.png"].visual_type, "forwarded_graphic"
            )
            self.assertIn(
                "Visual type: Document-like (dense structured text layout)",
                by_name["document.png"].reasons,
            )
            with connect_database(database) as connection:
                persisted_types = {
                    Path(str(path)).name: str(visual_type)
                    for path, visual_type in connection.execute(
                        """
                        SELECT absolute_path, visual_type
                        FROM cleanup_recommendations
                        WHERE run_id = ?
                        """,
                        (summary.cleanup_run_id,),
                    )
                }
            self.assertEqual(
                persisted_types["document.png"], "document_like"
            )

    def test_one_inference_failure_becomes_review_without_stopping_run(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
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
            root = Path(directory).resolve()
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

    def test_dark_images_stay_review_but_protection_and_duplicates_apply(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            reference = root / "reference"
            cleanup = root / "cleanup"
            reference.mkdir()
            cleanup.mkdir()
            Image.new("RGB", (20, 20), "red").save(reference / "family.png")
            # A dark, text-heavy frame such as a neon sign at night.
            Image.new("RGB", (20, 20), (10, 10, 10)).save(cleanup / "quote-night.png")
            Image.new("RGB", (20, 20), (5, 5, 5)).save(cleanup / "night-a.png")
            (cleanup / "night-b.png").write_bytes((cleanup / "night-a.png").read_bytes())
            Image.new("RGB", (20, 20), "red").save(cleanup / "family.png")
            database = root / "state.sqlite3"
            enrollment = enroll_reference_folder(reference, database, ColorFaceEngine())
            PeopleStore(database).protect_clusters([enrollment.clusters[0].cluster_id])

            summary = analyse_cleanup_folder(
                cleanup,
                database,
                ColorFaceEngine(),
                content_engine=FakeContentEngine(),
                # Force the signal for every file, including the protected one.
                lighting_analyser=lambda _path: LightingSignals(8.0, 1.0, 0.0),
            )

            by_name = {item.image.path.name: item for item in summary.recommendations}
            message = "Low-light image; manual review recommended"
            self.assertEqual(by_name["quote-night.png"].category, "review")
            self.assertEqual(by_name["quote-night.png"].reasons[0], message)
            self.assertEqual(by_name["night-a.png"].category, "review")
            self.assertEqual(by_name["family.png"].category, "important")
            self.assertEqual(by_name["night-b.png"].category, "suggested_for_deletion")
            self.assertIn(message, by_name["night-b.png"].reasons)

    def test_lighting_failure_becomes_review(self) -> None:
        def fail(_path: Path) -> LightingSignals:
            raise ValueError("simulated")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            reference = root / "reference"
            cleanup = root / "cleanup"
            reference.mkdir()
            cleanup.mkdir()
            Image.new("RGB", (20, 20), "red").save(reference / "family.png")
            Image.new("RGB", (20, 20), "green").save(cleanup / "quote.png")
            database = root / "state.sqlite3"
            enrollment = enroll_reference_folder(reference, database, ColorFaceEngine())
            PeopleStore(database).protect_clusters([enrollment.clusters[0].cluster_id])

            summary = analyse_cleanup_folder(
                cleanup,
                database,
                ColorFaceEngine(),
                content_engine=FakeContentEngine(),
                lighting_analyser=fail,
            )

            self.assertEqual(summary.recommendations[0].category, "review")

    def test_streams_completed_recommendations_during_analysis(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            reference = root / "reference"
            cleanup = root / "cleanup"
            reference.mkdir()
            cleanup.mkdir()
            Image.new("RGB", (20, 20), "red").save(reference / "family.png")
            Image.new("RGB", (20, 20), "green").save(cleanup / "first.png")
            Image.new("RGB", (20, 20), "blue").save(cleanup / "second.png")
            database = root / "state.sqlite3"
            enrollment = enroll_reference_folder(reference, database, ColorFaceEngine())
            PeopleStore(database).protect_clusters([enrollment.clusters[0].cluster_id])
            streamed = []

            summary = analyse_cleanup_folder(
                cleanup,
                database,
                ColorFaceEngine(),
                result_callback=streamed.append,
            )

            self.assertEqual(len(streamed), 2)
            self.assertEqual(
                {item.image.path.name for item in streamed},
                {item.image.path.name for item in summary.recommendations},
            )


if __name__ == "__main__":
    unittest.main()
