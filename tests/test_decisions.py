from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from smart_cleanup.database import connect_database
from smart_cleanup.decisions import DecisionStore
from smart_cleanup.models import ImageRecord


def image(path: Path, content_hash: str = "hash-v1") -> ImageRecord:
    return ImageRecord(
        path=path,
        root=path.parent,
        role="cleanup",
        size_bytes=100,
        modified_ns=0,
        width=10,
        height=10,
        image_format="JPEG",
        content_hash=content_hash,
    )


class DecisionStoreTests(unittest.TestCase):
    def test_decisions_persist_and_changed_content_does_not_inherit_them(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = DecisionStore(root / "state.sqlite3")
            original = image(root / "photo.jpg")
            changed = image(root / "photo.jpg", "hash-v2")

            store.set(original, "delete")

            self.assertEqual(store.load([original]), {original.path: "delete"})
            self.assertEqual(store.selected_for_deletion([original]), (original,))
            self.assertEqual(store.load([changed]), {})

            store.set(original, "keep")
            self.assertEqual(store.load([original])[original.path], "keep")
            store.clear(original)
            self.assertEqual(store.load([original]), {})

    def test_bulk_write_and_clear_roll_back_the_entire_batch_on_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "state.sqlite3"
            store = DecisionStore(database)
            keep, second = image(root / "keep.jpg"), image(root / "other.jpg")
            store.set_many((keep, second), "keep")
            expected = {keep.path: "keep", second.path: "keep"}
            for event, operation in (
                ("UPDATE", lambda: store.set_many((keep, second), "delete")),
                ("DELETE", lambda: store.clear_many((keep, second))),
            ):
                with self.subTest(event=event):
                    with connect_database(database) as connection:
                        connection.execute(
                            f"CREATE TRIGGER fail_{event} BEFORE {event} ON file_decisions "
                            "WHEN OLD.absolute_path LIKE '%other.jpg' "
                            "BEGIN SELECT RAISE(ABORT, 'simulated write failure'); END"
                        )
                    with self.assertRaisesRegex(sqlite3.IntegrityError, "simulated write failure"):
                        operation()
                    self.assertEqual(store.load((keep, second)), expected)

    def test_rejects_unknown_decision(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = DecisionStore(root / "state.sqlite3")
            with self.assertRaises(ValueError):
                store.set(image(root / "photo.jpg"), "remove")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
