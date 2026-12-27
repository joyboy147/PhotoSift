from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from photosift.database import ScanDatabase, connect_database
from photosift.decisions import DecisionStore
from photosift.deletion import (
    build_deletion_plan,
    confirmation_matches,
    confirmation_phrase,
    move_plan_to_trash,
    record_dry_run,
)
from photosift.scanner import scan_folder


def seed_recommendations(root: Path, database: Path, category_by_name: dict[str, str]) -> None:
    result = scan_folder(root, role="cleanup")
    scan_id = ScanDatabase(database).save_scan(
        result.root, result.role, result.images, result.failures
    )
    with connect_database(database) as connection:
        cursor = connection.execute(
            """
            INSERT INTO cleanup_analysis_runs(scan_id, model_key, match_threshold)
            VALUES (?, 'test-model', 0.45)
            """,
            (scan_id,),
        )
        run_id = int(cursor.lastrowid)
        connection.executemany(
            """
            INSERT INTO cleanup_recommendations(
                run_id, absolute_path, content_hash, category, face_count,
                reasons_json
            ) VALUES (?, ?, ?, ?, 0, '[]')
            """,
            (
                (
                    run_id,
                    str(image.path),
                    image.content_hash,
                    category_by_name[image.path.name],
                )
                for image in result.images
            ),
        )


class DeletionPlanTests(unittest.TestCase):
    def test_explicit_plan_scope_excludes_older_removal_marks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            first, second = root / "current.png", root / "earlier.png"
            Image.new("RGB", (20, 20), "red").save(first)
            Image.new("RGB", (20, 20), "blue").save(second)
            db = root / "state.sqlite3"
            seed_recommendations(root, db, {
                first.name: "suggested_for_deletion",
                second.name: "suggested_for_deletion",
            })
            images = {image.path: image for image in scan_folder(root).images}
            store = DecisionStore(db)
            store.set_many(images.values(), "delete")
            scope = frozenset({(first, images[first].content_hash)})
            plan = build_deletion_plan(root, db, scope=scope)
            moved = []
            move_plan_to_trash(plan, db, trash=moved.append)
            self.assertEqual(moved, [str(first)])
            self.assertEqual(store.get(images[second]), "delete")

    def test_exact_duplicate_plan_retains_one_copy_and_records_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            first = root / "a.png"
            second = root / "b.png"
            Image.new("RGB", (20, 20), "red").save(first)
            second.write_bytes(first.read_bytes())
            database = root / "state.sqlite3"
            seed_recommendations(
                root,
                database,
                {"a.png": "important", "b.png": "suggested_for_deletion"},
            )
            images = {item.path.name: item for item in scan_folder(root).images}
            DecisionStore(database).set(images["b.png"], "delete")

            plan = build_deletion_plan(root, database)

            self.assertTrue(plan.can_execute)
            self.assertEqual(len(plan.items), 1)
            self.assertEqual(plan.blocker_count, 0)
            operation_id = record_dry_run(plan, database)
            self.assertGreater(operation_id, 0)
            self.assertTrue(first.exists())
            self.assertTrue(second.exists())

    def test_selecting_every_duplicate_copy_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            first = root / "a.png"
            second = root / "b.png"
            Image.new("RGB", (20, 20), "red").save(first)
            second.write_bytes(first.read_bytes())
            database = root / "state.sqlite3"
            seed_recommendations(
                root,
                database,
                {"a.png": "important", "b.png": "suggested_for_deletion"},
            )
            images = scan_folder(root).images
            store = DecisionStore(database)
            for item in images:
                store.set(item, "delete")

            plan = build_deletion_plan(root, database)

            self.assertFalse(plan.can_execute)
            self.assertGreaterEqual(plan.blocker_count, 2)

    def test_duplicate_plan_flags_designated_copy_selected_with_an_alternative(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            first, second, third = (root / name for name in ("a.png", "b.png", "c.png"))
            Image.new("RGB", (20, 20), "red").save(first)
            second.write_bytes(first.read_bytes())
            third.write_bytes(first.read_bytes())
            database = root / "state.sqlite3"
            seed_recommendations(
                root, database,
                {"a.png": "important", "b.png": "suggested_for_deletion", "c.png": "important"},
            )
            with connect_database(database) as connection:
                connection.execute(
                    "UPDATE cleanup_recommendations SET reasons_json = ? WHERE absolute_path = ?",
                    (json.dumps(["Exact duplicate", f"Retained copy: {first}"]), str(second)),
                )
            images = {image.path: image for image in scan_folder(root).images}
            store = DecisionStore(database)
            store.set(images[first], "delete")
            store.set(images[second], "delete")

            plan = build_deletion_plan(root, database)

            duplicate = next(item for item in plan.items if item.image.path == second)
            self.assertTrue(plan.can_execute)
            self.assertTrue(any(
                issue.severity == "warning" and str(third) in issue.message
                for issue in duplicate.issues
            ))

    def test_trash_execution_revalidates_hash_and_is_audited(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            first = root / "a.png"
            second = root / "b.png"
            Image.new("RGB", (20, 20), "red").save(first)
            second.write_bytes(first.read_bytes())
            database = root / "state.sqlite3"
            seed_recommendations(
                root,
                database,
                {"a.png": "important", "b.png": "suggested_for_deletion"},
            )
            selected = next(
                item for item in scan_folder(root).images if item.path.name == "b.png"
            )
            DecisionStore(database).set(selected, "delete")
            plan = build_deletion_plan(root, database)
            moved: list[str] = []

            result = move_plan_to_trash(plan, database, trash=moved.append)

            self.assertEqual([Path(path).resolve() for path in moved], [second.resolve()])
            self.assertEqual(len(result.trashed), 1)
            self.assertTrue(result.trashed[0].samefile(second))
            with connect_database(database) as connection:
                mode, status = connection.execute(
                    "SELECT mode, status FROM deletion_operations WHERE id = ?",
                    (result.operation_id,),
                ).fetchone()
            self.assertEqual((mode, status), ("trash", "completed"))
            self.assertEqual(DecisionStore(database).load([selected]), {})

    def test_trash_stops_if_retained_copy_changes_during_batch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            keep, first, second = (root / name for name in ("a.png", "b.png", "c.png"))
            Image.new("RGB", (20, 20), "red").save(keep)
            for item in (first, second):
                item.write_bytes(keep.read_bytes())
            database = root / "state.sqlite3"
            seed_recommendations(
                root, database,
                {"a.png": "important", "b.png": "suggested_for_deletion", "c.png": "suggested_for_deletion"},
            )
            store = DecisionStore(database)
            for item in scan_folder(root).images:
                if item.path != keep:
                    store.set(item, "delete")
            plan = build_deletion_plan(root, database)

            def trash(path):
                Path(path).unlink()
                Image.new("RGB", (20, 20), "blue").save(keep)

            result = move_plan_to_trash(plan, database, trash=trash)

            self.assertEqual(result.trashed, (first,))
            self.assertEqual(len(result.failed), 1)
            self.assertTrue(second.is_file())
            self.assertEqual(store.load(scan_folder(root).images), {second: "delete"})

    def test_later_file_is_skipped_if_keep_is_saved_during_batch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            first = root / "a.png"
            second = root / "b.png"
            Image.new("RGB", (20, 20), "red").save(first)
            Image.new("RGB", (20, 20), "blue").save(second)
            database = root / "state.sqlite3"
            seed_recommendations(
                root, database, {name: "suggested_for_deletion" for name in ("a.png", "b.png")},
            )
            images = scan_folder(root).images
            store = DecisionStore(database)
            store.set_many(images, "delete")
            plan = build_deletion_plan(root, database)

            def simulated_trash(path: str) -> None:
                self.assertEqual(Path(path), first)
                store.set(images[1], "keep")

            result = move_plan_to_trash(plan, database, trash=simulated_trash)

            self.assertEqual(result.trashed, (first,))
            self.assertEqual(result.failed, ((second, "file is no longer marked for removal"),))
            self.assertEqual(store.get(images[1]), "keep")

    def test_important_without_protected_match_has_generic_warning(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            photo = root / "a.png"
            Image.new("RGB", (20, 20), "red").save(photo)
            database = root / "state.sqlite3"
            seed_recommendations(root, database, {"a.png": "important"})
            record = scan_folder(root).images[0]
            DecisionStore(database).set(record, "delete")

            plan = build_deletion_plan(root, database)

            self.assertEqual(plan.warning_count, 1)
            self.assertIn("recommended keeping", plan.items[0].issues[0].message)
            self.assertNotIn("protected-person", plan.items[0].issues[0].message)

    def test_confirmation_phrase_is_exact_and_counted(self) -> None:
        self.assertEqual(confirmation_phrase(1), "MOVE 1 FILE")
        self.assertEqual(confirmation_phrase(3), "MOVE 3 FILES")
        self.assertTrue(confirmation_matches("MOVE 3 FILES", 3))
        self.assertFalse(confirmation_matches("move 3 files", 3))
        with self.assertRaises(ValueError):
            confirmation_phrase(0)

    def test_execution_rejects_selection_changed_after_plan(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            first = root / "a.png"
            second = root / "b.png"
            Image.new("RGB", (20, 20), "red").save(first)
            second.write_bytes(first.read_bytes())
            database = root / "state.sqlite3"
            seed_recommendations(
                root,
                database,
                {"a.png": "important", "b.png": "suggested_for_deletion"},
            )
            images = {item.path.name: item for item in scan_folder(root).images}
            store = DecisionStore(database)
            store.set(images["b.png"], "delete")
            plan = build_deletion_plan(root, database)
            store.clear(images["b.png"])

            with self.assertRaisesRegex(ValueError, "selected files changed"):
                move_plan_to_trash(plan, database, trash=lambda _path: None)


if __name__ == "__main__":
    unittest.main()
