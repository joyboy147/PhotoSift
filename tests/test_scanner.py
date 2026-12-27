from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from photosift.buckets import BUCKET_MARKER, is_generated_bucket
from photosift.duplicates import find_exact_duplicates
from photosift.scanner import _candidate_files, inspect_image, require_unchanged_image, scan_folder
from photosift.progress import OperationCancelled


class ScannerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _image(self, relative_path: str, color: str = "red") -> Path:
        path = self.root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (16, 12), color=color).save(path)
        return path

    def test_handle_metadata_difference_requires_matching_content_on_windows(self):
        path = self._image("sample.png")
        from photosift.scanner import _file_identity

        snapshot = _file_identity(path.lstat())
        handle = replace(snapshot, changed_ns=snapshot.changed_ns + 1)
        with (
            patch("photosift.scanner.os.name", "nt"),
            patch("photosift.scanner._file_identity", side_effect=[snapshot, handle, handle, snapshot]),
        ):
            self.assertEqual(inspect_image(path, self.root, "cleanup").identity, snapshot)
        with (
            patch("photosift.scanner.os.name", "nt"),
            patch("photosift.scanner._file_identity", side_effect=[snapshot, handle, handle]),
            patch("photosift.scanner.sha256_file", return_value="different"),
            self.assertRaisesRegex(ValueError, "content changed"),
        ):
            inspect_image(path, self.root, "cleanup")

    def test_scans_supported_formats_recursively_and_ignores_others(self) -> None:
        self._image("one.jpg")
        self._image("nested/two.PNG", color="blue")
        (self.root / "notes.txt").write_text("not an image", encoding="utf-8")

        result = scan_folder(self.root)

        self.assertEqual(len(result.images), 2)
        self.assertEqual({item.image_format for item in result.images}, {"JPEG", "PNG"})
        self.assertEqual(result.failures, ())

    @unittest.skipUnless(hasattr(os, "mkfifo"), "Named pipes are unavailable")
    def test_ignores_named_pipe_with_a_photo_extension(self) -> None:
        photo = self._image("photo.png")
        os.mkfifo(self.root / "pipe.png")
        self.assertEqual(list(_candidate_files(self.root)), [photo])

    def test_inaccessible_output_marker_does_not_abort_scan(self) -> None:
        photo = self._image("family/photo.png")
        original = Path.lstat

        def lstat(path):
            if path.name == BUCKET_MARKER:
                raise PermissionError("Cannot inspect marker")
            return original(path)

        with patch.object(Path, "lstat", lstat):
            self.assertFalse(is_generated_bucket(photo.parent))
            result = scan_folder(self.root)
        self.assertEqual([item.path for item in result.images], [photo])

    def test_reports_unreadable_directory_and_keeps_other_results(self) -> None:
        photo = self._image("photo.png")
        blocked = self.root / "blocked"

        def walk(root, *, onerror, followlinks):
            yield str(root), [], [photo.name]
            onerror(PermissionError(13, "Permission denied", str(blocked)))

        with patch("photosift.scanner.os.walk", side_effect=walk):
            result = scan_folder(self.root)

        self.assertEqual([item.path for item in result.images], [photo])
        self.assertEqual([item.path for item in result.failures], [blocked])
        self.assertEqual(result.failures[0].reason, "Permission denied")

    def test_legacy_record_without_file_identity_rechecks_content_hash(self) -> None:
        path = self._image("photo.png")
        original = replace(scan_folder(self.root).images[0], identity=None)
        require_unchanged_image(original)
        Image.new("RGB", (16, 12), "blue").save(path)

        with self.assertRaisesRegex(ValueError, "content changed"):
            require_unchanged_image(original)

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
        self._image("user/Safe/hand-picked.png")
        (self.root / "album" / "safe" / BUCKET_MARKER).touch()
        (self.root / "review" / BUCKET_MARKER).touch()

        cleanup = scan_folder(self.root, role="cleanup")
        reference = scan_folder(self.root, role="reference")

        self.assertEqual([item.path.name for item in cleanup.images], ["photo.png", "hand-picked.png"])
        self.assertEqual(len(reference.images), 4)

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
                workers=1,
                max_in_flight=3,
            )

        self.assertEqual(updates[0].stage, "Discovering images")
        self.assertEqual(updates[-1].completed, 1)
        self.assertEqual(updates[-1].total, 2)

    def test_parallel_scan_is_bounded_and_streams_before_total_is_known(self) -> None:
        for index in range(8):
            self._image(f"image-{index}.png", color="blue")
        from photosift import scanner

        original = scanner.inspect_image
        lock = threading.Lock()
        active = 0
        maximum_active = 0

        def tracked(*args: object) -> object:
            nonlocal active, maximum_active
            with lock:
                active += 1
                maximum_active = max(maximum_active, active)
            try:
                time.sleep(0.01)
                return original(*args)  # type: ignore[arg-type]
            finally:
                with lock:
                    active -= 1

        updates = []
        with patch("photosift.scanner.inspect_image", side_effect=tracked):
            result = scan_folder(
                self.root,
                workers=2,
                max_in_flight=3,
                progress=updates.append,
            )

        self.assertEqual(len(result.images), 8)
        self.assertLessEqual(maximum_active, 2)
        scan_updates = [item for item in updates if item.completed]
        self.assertTrue(any(item.total is None for item in scan_updates[:-1]))
        self.assertEqual(scan_updates[-1].total, 8)


if __name__ == "__main__":
    unittest.main()

