import subprocess
import tempfile
import unittest
from unittest.mock import patch

from smart_cleanup import folder_picker


class FolderPickerTests(unittest.TestCase):
    @patch.object(folder_picker.filedialog, "askdirectory")
    @patch.object(folder_picker.subprocess, "run")
    def test_linux_selection_and_cancel(self, run, fallback):
        with (
            tempfile.TemporaryDirectory(prefix="Photo Sift ") as folder,
            patch.object(folder_picker.sys, "platform", "linux"),
            patch.object(folder_picker.shutil, "which", side_effect=lambda name: name if name == "zenity" else None),
        ):
            run.return_value = subprocess.CompletedProcess([], 0, folder + "\n", "")
            self.assertEqual(folder_picker.choose_folder(title="Choose", initialdir=folder), folder)
            self.assertIn("--directory", run.call_args.args[0])
            run.return_value = subprocess.CompletedProcess([], 1, "", "GTK warning")
            self.assertEqual(folder_picker.choose_folder(title="Choose"), "")
            fallback.assert_not_called()

    @patch.object(folder_picker.filedialog, "askdirectory", return_value="/chosen")
    @patch.object(folder_picker.subprocess, "run")
    def test_windows_and_linux_without_helper(self, run, dialog):
        for platform in ("win32", "linux"):
            with (
                patch.object(folder_picker.sys, "platform", platform),
                patch.object(folder_picker.shutil, "which", return_value=None),
            ):
                self.assertEqual(folder_picker.choose_folder(title="Choose"), "/chosen")
        self.assertTrue(dialog.call_args.kwargs["mustexist"])
        run.assert_not_called()
