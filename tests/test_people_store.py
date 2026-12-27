from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image

from photosift.enrollment import enroll_reference_folder
from photosift.faces import FaceObservation
from photosift.people_store import PeopleStore


class FakeEngine:
    model_key = "people-store-test-v1"

    def analyse(self, image_path: str | Path) -> tuple[FaceObservation, ...]:
        path = Path(image_path)
        embedding = (1.0, 0.0) if path.stem.startswith("one") else (0.0, 1.0)
        return (FaceObservation((0.0, 0.0, 8.0, 8.0), 0.99, embedding),)


class PeopleStoreTests(unittest.TestCase):
    def test_rename_and_merge_keep_examples_and_reference_links(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            Image.new("RGB", (32, 32), "red").save(root / "one.jpg")
            Image.new("RGB", (32, 32), "blue").save(root / "two.jpg")
            database = root / "state.sqlite3"
            engine = FakeEngine()
            run = enroll_reference_folder(root, database, engine).enrollment_run_id
            store = PeopleStore(database)
            keep = store.protect_clusters(["person-001"], run_id=run, label="Original")
            other = store.protect_clusters(["person-002"], run_id=run, label="Extra")
            store.rename_person(keep, "  Dad  ")
            with self.assertRaisesRegex(ValueError, "no longer exists"):
                store.merge_people(keep, other + 100)
            self.assertEqual(len(store.list_protected_people()), 2)

            store.merge_people(keep, other)

            person, = store.list_protected_people()
            self.assertEqual((person.person_id, person.label, person.example_count), (keep, "Dad", 2))
            self.assertEqual({group.person_id for group in store.list_clusters(run)}, {keep})
            self.assertEqual(len(store.load_protected_embeddings(
                engine.model_key, person_ids=frozenset({keep})
            )[f"Dad [person-{keep:03d}]"]), 2)
            self.assertFalse(store.load_protected_embeddings(person_ids=frozenset({other})))

    def test_repeated_reference_photo_reuses_saved_person(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            first, repeat = root / "first", root / "repeat"
            first.mkdir()
            repeat.mkdir()
            photo = first / "one.jpg"
            Image.new("RGB", (32, 32), "red").save(photo)
            (repeat / "one-renamed.jpg").write_bytes(photo.read_bytes())
            db = root / "state.sqlite3"
            store = PeopleStore(db)
            original = enroll_reference_folder(first, db, FakeEngine())
            person = store.protect_clusters(["person-001"], run_id=original.enrollment_run_id)
            again = enroll_reference_folder(repeat, db, FakeEngine())
            self.assertEqual(store.repeated_clusters(again.enrollment_run_id), {"person-001": person})
            self.assertEqual(store.protect_clusters(["person-001"], run_id=again.enrollment_run_id), person)
            self.assertEqual(len(store.list_protected_people()), 1)
            self.assertEqual(store.list_protected_people()[0].example_count, 1)

            Image.new("RGB", (34, 34), "red").save(repeat / "one-new.jpg")
            mixed = enroll_reference_folder(repeat, db, FakeEngine())
            self.assertEqual(store.repeated_clusters(mixed.enrollment_run_id), {"person-001": None})
            with self.assertRaisesRegex(ValueError, "already saved"):
                store.protect_clusters(["person-001"], run_id=mixed.enrollment_run_id)
            store.protect_clusters(["person-001"], run_id=mixed.enrollment_run_id, person_id=person)
            self.assertEqual(len(store.list_protected_people()), 1)
            self.assertEqual(store.list_protected_people()[0].example_count, 2)

    def test_ignoring_later_group_preserves_shared_reference(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            db = root / "state.sqlite3"
            store = PeopleStore(db)
            Image.new("RGB", (32, 32), "red").save(root / "one.jpg")
            first = enroll_reference_folder(root, db, FakeEngine()).enrollment_run_id
            person = store.protect_clusters(["person-001"], run_id=first)
            Image.new("RGB", (34, 34), "red").save(root / "one-new.jpg")
            later = enroll_reference_folder(root, db, FakeEngine()).enrollment_run_id
            store.protect_clusters(["person-001"], run_id=later, person_id=person)
            store.ignore_clusters(["person-001"], run_id=later)

            self.assertEqual(store.list_clusters(first)[0].person_id, person)
            self.assertEqual(store.list_protected_people()[0].example_count, 1)
            self.assertEqual(store.list_clusters(later)[0].decision, "ignored")

    def test_protect_merge_and_ignore_clusters(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            Image.new("RGB", (16, 16), "red").save(root / "one.jpg")
            Image.new("RGB", (16, 16), "blue").save(root / "two.jpg")
            database = root / "state.sqlite3"
            summary = enroll_reference_folder(root, database, FakeEngine())
            store = PeopleStore(database)

            clusters = store.list_clusters()
            self.assertEqual(len(clusters), 2)
            self.assertTrue(all(cluster.decision is None for cluster in clusters))
            by_path = {cluster.representative_path: cluster for cluster in clusters}
            for name in ("one.jpg", "two.jpg"):
                path = root / name
                self.assertEqual(
                    store.cluster_face_examples(by_path[path]),
                    ((path, (0.0, 0.0, 8.0, 8.0)),),
                )


            person_id = store.protect_clusters(
                ["person-001", "person-002"], label="Family member"
            )
            self.assertGreater(person_id, 0)
            protected = store.list_protected_people()
            self.assertEqual(len(protected), 1)
            self.assertEqual(protected[0].example_count, 2)
            embeddings = store.load_protected_embeddings()
            family_key = next(key for key in embeddings if key.startswith("Family member ["))
            self.assertEqual(len(embeddings[family_key]), 2)
            self.assertTrue(
                all(
                    cluster.decision == "protected"
                    for cluster in store.list_clusters(summary.enrollment_run_id)
                )
            )

            store.ignore_clusters(["person-002"])
            updated = {item.cluster_id: item for item in store.list_clusters()}
            self.assertEqual(updated["person-002"].decision, "ignored")
            self.assertEqual(store.list_protected_people()[0].example_count, 1)

            replacement_id = store.protect_clusters(
                ["person-001"], label="Updated person"
            )
            self.assertNotEqual(replacement_id, person_id)
            people = store.list_protected_people()
            self.assertEqual(len(people), 1)
            self.assertEqual(people[0].label, "Updated person")
            self.assertEqual(people[0].example_count, 1)

    def test_unknown_cluster_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory).resolve() / "state.sqlite3"
            store = PeopleStore(database)
            with self.assertRaises(ValueError):
                store.protect_clusters(["missing"])

    def test_people_with_the_same_label_remain_separate_identities(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            Image.new("RGB", (16, 16), "red").save(root / "one.jpg")
            Image.new("RGB", (16, 16), "blue").save(root / "two.jpg")
            database = root / "state.sqlite3"
            enroll_reference_folder(root, database, FakeEngine())
            store = PeopleStore(database)
            store.protect_clusters(["person-001"], label="Family")
            store.protect_clusters(["person-002"], label="Family")

            protected = store.load_protected_embeddings()

            self.assertEqual(len(protected), 2)
            self.assertTrue(all(key.startswith("Family [person-") for key in protected))


if __name__ == "__main__":
    unittest.main()
