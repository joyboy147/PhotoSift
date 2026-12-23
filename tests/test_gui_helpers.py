from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from smart_cleanup.faces import FaceMatch
from smart_cleanup.gui import (
    PhotoSiftApp,
    adaptive_window_size,
    folder_display_name,
    format_bytes,
    move_queue_selection,
    recommendation_values,
)
from smart_cleanup.cleanup import ImageRecommendation
from smart_cleanup.models import ImageRecord


class GuiHelperTests(unittest.TestCase):
    def test_all_skipped_folders_do_not_fall_back_to_the_selected_folder(self) -> None:
        app = Mock()
        folder = Path("skipped")
        app._cleanup_folders = [folder]
        app._skipped_cleanup_folders = {folder}
        app.cleanup_var.get.return_value = str(folder)
        with patch("smart_cleanup.gui.messagebox.showwarning") as warning:
            PhotoSiftApp._start_cleanup(app)
        warning.assert_called_once()
        app.cleanup_var.get.assert_not_called()
        app._run_with_progress.assert_not_called()

    def test_gui_source_uses_ascii_text_to_avoid_missing_glyphs(self) -> None:
        gui_source = (
            Path(__file__).resolve().parents[1]
            / "src"
            / "smart_cleanup"
            / "gui.py"
        ).read_text(encoding="utf-8")
        self.assertTrue(gui_source.isascii())

    def test_folder_display_name_hides_an_empty_technical_path(self) -> None:
        self.assertEqual(folder_display_name(""), "No folder selected")
        self.assertEqual(
            folder_display_name("Pictures/WhatsApp Images"),
            "WhatsApp Images",
        )

    def test_formats_recommendation_for_table(self) -> None:
        image = ImageRecord(
            path=Path("/tmp/photo.jpg"),
            root=Path("/tmp"),
            role="cleanup",
            size_bytes=2048,
            modified_ns=0,
            width=20,
            height=20,
            image_format="JPEG",
            content_hash="abc",
        )
        recommendation = ImageRecommendation(
            image=image,
            category="important",
            face_count=1,
            best_match=FaceMatch("Family", 0.8765, True),
            reasons=("Protected person match",),
        )

        values = recommendation_values(recommendation)

        self.assertEqual(values[0], "Important")
        self.assertEqual(values[1], "Photo-like")
        self.assertEqual(values[2], "photo.jpg")
        self.assertEqual(values[4], "Family (0.876)")
        self.assertEqual(values[5], "2.0 KB")

    def test_formats_bytes(self) -> None:
        self.assertEqual(format_bytes(0), "0.0 B")
        self.assertEqual(format_bytes(1_000_000), "1.0 MB")

    def test_window_size_adapts_to_small_and_large_screens(self) -> None:
        self.assertEqual(adaptive_window_size(1366, 768), (1180, 668))
        self.assertEqual(adaptive_window_size(800, 600), (720, 500))

    def test_moves_multiple_queue_rows_without_reordering_the_selection(self) -> None:
        folders = [Path(name) for name in ("a", "b", "c", "d")]

        moved_up, selected_up = move_queue_selection(folders, (1, 2), -1)
        moved_down, selected_down = move_queue_selection(folders, (1, 2), 1)

        self.assertEqual([item.name for item in moved_up], ["b", "c", "a", "d"])
        self.assertEqual(selected_up, (0, 1))
        self.assertEqual([item.name for item in moved_down], ["a", "d", "b", "c"])
        self.assertEqual(selected_down, (2, 3))


if __name__ == "__main__":
    unittest.main()
