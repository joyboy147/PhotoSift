from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from smart_cleanup.database import connect_database


class DatabaseConnectionTests(unittest.TestCase):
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
