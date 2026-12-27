import os
import sys
import tempfile
import unittest
from importlib import metadata
from pathlib import Path
from unittest.mock import Mock, patch

import photosift
from photosift.desktop import desktop_environment
from photosift.gui import PhotoSiftApp
from photosift.paths import DEFAULT_APP_ICON, DEFAULT_WINDOWS_ICON
from photosift.segregation import SegregationResult


class DesktopTests(unittest.TestCase):
    def test_installed_launchers_and_icons(self):
        dist = metadata.distribution("photosift")
        self.assertEqual(dist.version, photosift.__version__)
        commands = {entry.name: entry for entry in dist.entry_points}
        for name in ("photosift", "photosift-gui"):
            self.assertTrue(callable(commands[name].load()))
        for icon in (DEFAULT_APP_ICON, DEFAULT_WINDOWS_ICON):
            self.assertTrue(icon.is_file(), icon)

    def test_external_helpers_restore_linux_library_path_only_in_child(self):
        with (
            patch.object(sys, "platform", "linux"),
            patch.object(sys, "frozen", True, create=True),
            patch.dict(os.environ, {"LD_LIBRARY_PATH": "/bundle"}, clear=True),
        ):
            self.assertNotIn("LD_LIBRARY_PATH", desktop_environment())
            os.environ["LD_LIBRARY_PATH_ORIG"] = "/system"
            self.assertEqual(desktop_environment()["LD_LIBRARY_PATH"], "/system")
            self.assertEqual(os.environ["LD_LIBRARY_PATH"], "/bundle")

    @unittest.skipIf(os.name == "nt", "Trailing spaces require a POSIX filesystem")
    def test_open_folder_preserves_exact_path(self):
        with tempfile.TemporaryDirectory() as tmp, patch("photosift.gui.subprocess.Popen") as launch:
            folder = Path(tmp) / "Album with spaces "
            folder.mkdir()
            folder.with_name("Album with spaces").mkdir()
            value = Mock()
            value.get.return_value = str(folder)
            PhotoSiftApp._open_selected_folder(Mock(), value, "output folder")
            self.assertEqual(launch.call_args.args[0][-1], str(folder))

    @patch("photosift.gui.messagebox.showerror")
    def test_failed_opener_reports_location_without_blocking(self, show):
        app, process = Mock(), Mock()
        process.poll.side_effect = [None, 3]
        PhotoSiftApp._watch_opener(app, process, "Album")
        app.root.after.assert_called_once()
        show.assert_not_called()
        PhotoSiftApp._watch_opener(app, process, "Album")
        self.assertIn("Album", show.call_args.args[1])

    @patch("photosift.gui.messagebox.showinfo")
    def test_no_common_output_still_clears_moved_files(self, show):
        app = Mock()
        app._output_folders.return_value = [Path("a/safe"), Path("b/review")]
        with patch("photosift.gui.os.path.commonpath", side_effect=ValueError):
            PhotoSiftApp._segregation_finished(app, SegregationResult("move", (), (), ()))
        show.assert_called_once()
        app._open_selected_folder.assert_not_called()
        app._recommendations.clear.assert_called_once()
        app._restored.clear.assert_called_once()
