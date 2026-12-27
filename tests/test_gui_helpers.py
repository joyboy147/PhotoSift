from __future__ import annotations

import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from smart_cleanup.faces import FaceMatch
from smart_cleanup.gui import (
    PhotoSiftApp,
    adaptive_window_size,
    folder_display_name,
    format_bytes,
    recommendation_values,
)
from smart_cleanup.cleanup import ImageRecommendation
from smart_cleanup.models import ImageRecord
from smart_cleanup.deletion import DeletionPlan
from smart_cleanup.progress import OperationCancelled, PauseController


class GuiHelperTests(unittest.TestCase):
    def test_worker_poll_survives_progress_display_error(self) -> None:
        app = Mock()
        app._drain_worker_updates.side_effect = RuntimeError("progress display failed")
        with self.assertRaisesRegex(RuntimeError, "progress display"):
            PhotoSiftApp._poll_workers(app)
        app.root.after.assert_called_once_with(100, app._poll_workers)

    def test_decision_updates_only_selected_rows_unless_filter_changes(self) -> None:
        app = Mock()
        item = SimpleNamespace(image=SimpleNamespace(path=Path("photo.jpg")))
        app._decisions = {item.image.path: "keep"}
        app.unmarked_only_var.get.return_value = False
        PhotoSiftApp._refresh_decisions(app, [item])
        app.cleanup_tree.set.assert_called_once_with("photo.jpg", "decision", "Keep")
        app._render_cleanup.assert_not_called()
        app._show_cleanup_preview.assert_called_once()

        app.unmarked_only_var.get.return_value = True
        PhotoSiftApp._refresh_decisions(app, [item])
        app._render_cleanup.assert_called_once()

    def test_empty_folder_list_does_not_scan_a_stale_selection(self) -> None:
        app = Mock()
        app._cleanup_folders = []
        app.cleanup_var.get.return_value = "previous-folder"
        with patch("smart_cleanup.gui.messagebox.showwarning") as warning:
            PhotoSiftApp._start_cleanup(app)
        warning.assert_called_once()
        app.cleanup_var.get.assert_not_called()
        app._run_with_progress.assert_not_called()

    def test_cancellation_between_folders_is_not_reported_as_success(self) -> None:
        app = Mock()
        app._busy = False
        app._session_person_ids = {1}
        app._cleanup_folders = [Path("first"), Path("second")]
        app._face_settings.return_value = (0.9, 16)
        backend = SimpleNamespace(face_model_key="test", capabilities=SimpleNamespace(label="CPU"))
        app._cleanup_backend.return_value = (Mock(), Mock(), backend)
        with patch("smart_cleanup.gui.PeopleStore"):
            PhotoSiftApp._start_cleanup(app)
        run = app._run_with_progress.call_args.args[0]
        cancel = Event()

        def analyze(*args, **kwargs):
            cancel.set()
            return Mock()

        with patch("smart_cleanup.gui.analyse_cleanup_folder", side_effect=analyze) as worker:
            with self.assertRaises(OperationCancelled):
                run(Mock(), cancel, PauseController())
        worker.assert_called_once()
        self.assertEqual(worker.call_args.kwargs["protected_person_ids"], frozenset({1}))

    def test_removed_source_invalidates_open_recycle_bin_plan(self) -> None:
        app = Mock()
        app.deletion_source = {}
        app._marked_for_removal.return_value = set()
        app.deletion_source["values"] = ()
        plan = DeletionPlan(Path("removed"), ())
        window = Mock()
        window.winfo_exists.return_value = True

        with patch("smart_cleanup.gui.messagebox.showwarning") as warning:
            PhotoSiftApp._refresh_plan_for_trash(app, plan, window)

        warning.assert_called_once()
        app._run_background.assert_not_called()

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



if __name__ == "__main__":
    unittest.main()
