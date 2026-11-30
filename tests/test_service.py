from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image

from smart_cleanup.service import analyse_folder
from smart_cleanup.database import connect_database


class ServiceTests(unittest.TestCase):
    def test_analysis_is_persisted_and_can_be_rescanned(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image_path = root / "photo.jpg"
            Image.new("RGB", (20, 10), "purple").save(image_path)
            database = root / "state.sqlite3"

            first = analyse_folder(root, database)
            second = analyse_folder(root, database)

            self.assertEqual(first.scan_id, 1)
            self.assertEqual(second.scan_id, 2)
            with connect_database(database) as connection:
                file_count = connection.execute("SELECT COUNT(*) FROM files").fetchone()[0]
                scan_count = connection.execute("SELECT COUNT(*) FROM scans").fetchone()[0]
            self.assertEqual(file_count, 1)
            self.assertEqual(scan_count, 2)


if __name__ == "__main__":
    unittest.main()
