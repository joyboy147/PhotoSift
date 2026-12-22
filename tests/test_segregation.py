from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from PIL import Image

from smart_cleanup.cleanup import ImageRecommendation
from smart_cleanup.models import ImageRecord
from smart_cleanup.scanner import inspect_image
from smart_cleanup.segregation import (
    _copy_verified,
    bucket_for,
    segregate_recommendations,
)


def recommendation(
    path: Path, root: Path, category: str, visual_type: str = "photo_like"
) -> ImageRecommendation:
    image = inspect_image(path, root, "cleanup")
    return ImageRecommendation(
        image=image,
        category=category,  # type: ignore[arg-type]
        face_count=0,
        best_match=None,
        reasons=("test",),
        visual_type=visual_type,  # type: ignore[arg-type]
    )


class SegregationTests(unittest.TestCase):
    def test_user_decision_overrides_recommendation(self) -> None:
        image = ImageRecord(
            path=Path("/tmp/image.png"),
            root=Path("/tmp"),
            role="cleanup",
            size_bytes=1,
            modified_ns=1,
            width=1,
            height=1,
            image_format="PNG",
            content_hash="abc",
        )
        item = ImageRecommendation(image, "important", 0, None, ("test",))

        self.assertEqual(bucket_for(item, None), "safe")
        self.assertEqual(bucket_for(item, "review"), "review")
        self.assertEqual(bucket_for(item, "delete"), "delete")

    def test_copy_preserves_sources_and_reuses_existing_folders(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            nested = root / "album"
            nested.mkdir()
            important = nested / "family.png"
            review = root / "unknown.png"
            delete = root / "meme.png"
            for path, colour in (
                (important, "green"),
                (review, "blue"),
                (delete, "red"),
            ):
                Image.new("RGB", (20, 20), colour).save(path)
            (root / "safe").mkdir()
            items = (
                recommendation(important, root, "important"),
                recommendation(review, root, "review"),
                recommendation(delete, root, "suggested_for_deletion"),
            )

            result = segregate_recommendations(
                root, items, {review.resolve(): "keep"}, mode="copy"
            )

            self.assertEqual(len(result.completed), 3)
            self.assertFalse(result.failed)
            self.assertTrue(important.exists())
            self.assertTrue(review.exists())
            self.assertTrue(delete.exists())
            self.assertTrue((root / "album" / "safe" / "family.png").exists())
            self.assertTrue((root / "safe" / "unknown.png").exists())
            self.assertTrue((root / "delete" / "meme.png").exists())

            repeated = segregate_recommendations(root, items, {}, mode="copy")
            self.assertEqual(len(repeated.completed), 1)
            self.assertEqual(len(repeated.skipped), 2)

    def test_root_layout_remains_available(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            album = root / "album"
            album.mkdir()
            photo = album / "photo.png"
            Image.new("RGB", (20, 20), "green").save(photo)
            item = recommendation(photo, root, "important")

            result = segregate_recommendations(
                root, (item,), {}, mode="copy", layout="root"
            )

            self.assertFalse(result.failed)
            self.assertTrue((root / "safe" / "album" / "photo.png").exists())

    def test_external_layout_preserves_source_structure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            root = workspace / "source"
            destination = workspace / "organized"
            album = root / "album"
            album.mkdir(parents=True)
            photo = album / "photo.png"
            Image.new("RGB", (20, 20), "green").save(photo)
            item = recommendation(photo, root, "important")

            result = segregate_recommendations(
                root,
                (item,),
                {},
                mode="copy",
                layout="external",
                destination_root=destination,
            )

            self.assertFalse(result.failed)
            self.assertTrue(photo.exists())
            self.assertTrue((destination / "safe" / "album" / "photo.png").exists())

    def test_external_layout_rejects_destination_inside_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            photo = root / "photo.png"
            Image.new("RGB", (20, 20), "green").save(photo)
            item = recommendation(photo, root, "important")

            with self.assertRaisesRegex(ValueError, "must not be inside"):
                segregate_recommendations(
                    root,
                    (item,),
                    {},
                    layout="external",
                    destination_root=root / "organized",
                )

    def test_external_layout_can_namespace_queued_sources(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            root = workspace / "source"
            root.mkdir()
            photo = root / "photo.png"
            Image.new("RGB", (20, 20), "green").save(photo)
            item = recommendation(photo, root, "important")

            result = segregate_recommendations(
                root,
                (item,),
                {},
                layout="external",
                destination_root=workspace / "organized",
                source_prefix="source-2",
            )

            self.assertFalse(result.failed)
            self.assertTrue(
                (workspace / "organized" / "safe" / "source-2" / "photo.png").exists()
            )

    def test_optional_visual_type_subfolders_preserve_primary_decisions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cases = (
                ("family.png", "important", "photo_like", "safe", "photo-like"),
                ("notes.png", "review", "document_like", "review", "document-like"),
                (
                    "meme.png",
                    "suggested_for_deletion",
                    "forwarded_graphic",
                    "delete",
                    "forwarded-graphics",
                ),
                ("blurred.png", "review", "uncertain", "review", "uncertain"),
            )
            items = []
            for name, category, visual_type, _bucket, _visual_folder in cases:
                path = root / name
                Image.new("RGB", (20, 20), "green").save(path)
                items.append(recommendation(path, root, category, visual_type))

            result = segregate_recommendations(
                root,
                tuple(items),
                {},
                mode="copy",
                visual_subfolders=True,
            )

            self.assertFalse(result.failed)
            for name, _category, _visual_type, bucket, visual_folder in cases:
                self.assertTrue((root / bucket / visual_folder / name).exists())

    def test_bucket_symlink_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            outside = root / "outside"
            outside.mkdir()
            photo = root / "photo.png"
            Image.new("RGB", (20, 20), "green").save(photo)
            (root / "safe").symlink_to(outside, target_is_directory=True)
            item = recommendation(photo, root, "important")

            result = segregate_recommendations(root, (item,), {}, mode="copy")

            self.assertEqual(len(result.failed), 1)
            self.assertFalse((outside / "photo.png").exists())

    def test_visual_type_symlink_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            outside = root / "outside"
            outside.mkdir()
            photo = root / "photo.png"
            Image.new("RGB", (20, 20), "green").save(photo)
            (root / "safe").mkdir()
            (root / "safe" / "photo-like").symlink_to(
                outside, target_is_directory=True
            )
            item = recommendation(photo, root, "important")

            result = segregate_recommendations(
                root, (item,), {}, mode="copy", visual_subfolders=True
            )

            self.assertEqual(len(result.failed), 1)
            self.assertFalse((outside / "photo.png").exists())

    def test_move_avoids_overwrite_and_rejects_changed_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "photo.png"
            Image.new("RGB", (20, 20), "red").save(first)
            item = recommendation(first, root, "review")
            target = root / "review" / "photo.png"
            target.parent.mkdir()
            Image.new("RGB", (20, 20), "blue").save(target)

            result = segregate_recommendations(root, (item,), {}, mode="move")

            self.assertFalse(first.exists())
            self.assertTrue(target.exists())
            self.assertTrue((root / "review" / "photo (1).png").exists())
            self.assertEqual(len(result.completed), 1)

            changed = root / "changed.png"
            Image.new("RGB", (20, 20), "yellow").save(changed)
            changed_item = recommendation(changed, root, "review")
            Image.new("RGB", (20, 20), "black").save(changed)
            failed = segregate_recommendations(root, (changed_item,), {}, mode="move")
            self.assertTrue(changed.exists())
            self.assertEqual(len(failed.failed), 1)

    def test_verified_copy_refuses_to_overwrite_existing_destination(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.png"
            destination = root / "destination.png"
            Image.new("RGB", (20, 20), "red").save(source)
            Image.new("RGB", (20, 20), "blue").save(destination)
            original = destination.read_bytes()
            item = recommendation(source, root, "review")

            with self.assertRaises(FileExistsError):
                _copy_verified(source, destination, item.image.content_hash)

            self.assertEqual(destination.read_bytes(), original)

    def test_reports_progress_and_cancels_safely_between_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            items = []
            for index in range(3):
                path = root / f"photo-{index}.png"
                Image.new("RGB", (20, 20), "green").save(path)
                items.append(recommendation(path, root, "important"))
            cancel_event = threading.Event()
            updates = []

            def progress(update: object) -> None:
                updates.append(update)
                if (
                    getattr(update, "stage", "") == "Organizing files"
                    and getattr(update, "completed", 0) == 1
                ):
                    cancel_event.set()

            result = segregate_recommendations(
                root,
                tuple(items),
                {},
                progress=progress,
                cancel_event=cancel_event,
            )

            self.assertTrue(result.cancelled)
            self.assertEqual(len(result.completed), 1)
            self.assertEqual(updates[-1].stage, "Organization cancelled")
            self.assertEqual(updates[-1].completed, 1)
            self.assertTrue((root / "safe" / "photo-0.png").exists())
            self.assertFalse((root / "safe" / "photo-1.png").exists())


if __name__ == "__main__":
    unittest.main()
