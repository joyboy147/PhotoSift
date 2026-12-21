from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from PIL import Image

from smart_cleanup.duplicates import find_exact_duplicates
from smart_cleanup.scanner import scan_folder
from smart_cleanup.progress import OperationCancelled


class ScannerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _image(self, relative_path: str, color: str = "red") -> Path:
        path = self.root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (16, 12), color=color).save(path)
        return path

    def test_scans_supported_formats_recursively_and_ignores_others(self) -> None:
        self._image("one.jpg")
        self._image("nested/two.PNG", color="blue")
        (self.root / "notes.txt").write_text("not an image", encoding="utf-8")

        result = scan_folder(self.root)

        self.assertEqual(len(result.images), 2)
        self.assertEqual({item.image_format for item in result.images}, {"JPEG", "PNG"})
        self.assertEqual(result.failures, ())

    def test_records_invalid_supported_file_as_failure(self) -> None:
        (self.root / "broken.jpg").write_bytes(b"not really a jpeg")

        result = scan_folder(self.root)

        self.assertEqual(result.images, ())
        self.assertEqual(len(result.failures), 1)
        self.assertEqual(result.failures[0].path.name, "broken.jpg")

    def test_exact_duplicate_group_and_savings(self) -> None:
        original = self._image("original.png")
        duplicate = self.root / "nested" / "duplicate.png"
        duplicate.parent.mkdir()
        duplicate.write_bytes(original.read_bytes())
        self._image("different.png", color="green")

        result = scan_folder(self.root)
        groups = find_exact_duplicates(result.images)

        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0].files), 2)
        self.assertEqual(groups[0].recoverable_bytes, original.stat().st_size)

    def test_preserves_reference_role(self) -> None:
        self._image("family.webp")

        result = scan_folder(self.root, role="reference")

        self.assertEqual(result.role, "reference")
        self.assertEqual(result.images[0].role, "reference")

    def test_cleanup_scan_skips_generated_bucket_folders_at_any_depth(self) -> None:
        self._image("photo.png")
        self._image("album/safe/already-sorted.png")
        self._image("review/already-reviewed.png")

        cleanup = scan_folder(self.root, role="cleanup")
        reference = scan_folder(self.root, role="reference")

        self.assertEqual([item.path.name for item in cleanup.images], ["photo.png"])
        self.assertEqual(len(reference.images), 3)

    def test_reports_progress_and_honours_cancellation_between_images(self) -> None:
        self._image("one.png")
        self._image("two.png")
        cancel_event = threading.Event()
        updates = []

        def progress(update: object) -> None:
            updates.append(update)
            if getattr(update, "completed", 0) == 1:
                cancel_event.set()

        with self.assertRaises(OperationCancelled):
            scan_folder(
                self.root,
                progress=progress,
                cancel_event=cancel_event,
            )

        self.assertEqual(updates[0].stage, "Discovering images")
        self.assertEqual(updates[-1].completed, 1)
        self.assertEqual(updates[-1].total, 2)


if __name__ == "__main__":
    unittest.main()

