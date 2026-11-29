from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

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

    def test_rejects_unknown_decision(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = DecisionStore(root / "state.sqlite3")
            with self.assertRaises(ValueError):
                store.set(image(root / "photo.jpg"), "remove")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
