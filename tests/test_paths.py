import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from photosift.paths import desktop_database_path


class DatabasePathTests(unittest.TestCase):
    def test_desktop_can_open_an_explicit_legacy_database(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve() / "legacy.sqlite3"
            with patch.dict(os.environ, {"PHOTOSIFT_DATABASE": str(path)}):
                self.assertEqual(desktop_database_path(), path)
                self.assertFalse(path.exists())
    def test_desktop_migrates_legacy_database_and_keeps_path_across_launches(self):
        previous = Path.cwd()
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory).resolve()
            legacy = folder / "photosift.sqlite3"
            with closing(sqlite3.connect(legacy)) as owner:
                owner.execute("PRAGMA journal_mode=WAL")
                owner.execute("CREATE TABLE saved_people(name TEXT)")
                owner.execute("INSERT INTO saved_people VALUES ('Person')")
                owner.commit()
                with patch("photosift.paths.sys.platform", "linux"), patch.dict(
                    os.environ, {"XDG_STATE_HOME": str(folder / "state"), "PHOTOSIFT_DATABASE": ""}
                ):
                    try:
                        os.chdir(folder)
                        migrated = desktop_database_path()
                        another = folder / "another"
                        another.mkdir()
                        os.chdir(another)
                        self.assertEqual(desktop_database_path(), migrated)
                    finally:
                        os.chdir(previous)
                with closing(sqlite3.connect(migrated)) as saved:
                    self.assertEqual(saved.execute("SELECT name FROM saved_people").fetchone(), ("Person",))
                self.assertTrue(legacy.is_file())
