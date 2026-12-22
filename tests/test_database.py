from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from smart_cleanup.database import ScanDatabase, connect_database


class DatabaseConnectionTests(unittest.TestCase):
    def test_existing_cleanup_table_gains_visual_type_column(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.sqlite3"
            connection = sqlite3.connect(path)
            connection.execute(
                """
                CREATE TABLE cleanup_recommendations (
                    run_id INTEGER NOT NULL,
                    absolute_path TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    category TEXT NOT NULL,
                    face_count INTEGER NOT NULL,
                    best_person TEXT,
                    best_similarity REAL,
                    reasons_json TEXT NOT NULL,
                    PRIMARY KEY (run_id, absolute_path)
                )
                """
            )
            connection.commit()
            connection.close()

            ScanDatabase(path).initialize()

            upgraded = sqlite3.connect(path)
            try:
                columns = {
                    str(row[1])
                    for row in upgraded.execute(
                        "PRAGMA table_info(cleanup_recommendations)"
                    )
                }
            finally:
                upgraded.close()
            self.assertIn("visual_type", columns)

    def test_connection_is_committed_and_closed(self) -> None:
        connection = MagicMock()
        connection.__enter__.return_value = connection
        connection.__exit__.return_value = False

        with patch("smart_cleanup.database.sqlite3.connect", return_value=connection):
            with connect_database("state.sqlite3") as opened:
                self.assertIs(opened, connection)

        connection.__enter__.assert_called_once_with()
        connection.__exit__.assert_called_once_with(None, None, None)
        connection.close.assert_called_once_with()

    def test_connection_is_closed_after_an_error(self) -> None:
        connection = MagicMock()
        connection.__enter__.return_value = connection
        connection.__exit__.return_value = False

        with self.assertRaisesRegex(RuntimeError, "failure"):
            with patch("smart_cleanup.database.sqlite3.connect", return_value=connection):
                with connect_database("state.sqlite3"):
                    raise RuntimeError("failure")

        connection.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
