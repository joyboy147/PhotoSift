from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from smart_cleanup.database import ScanDatabase, connect_database
from smart_cleanup.face_store import _decode_embedding
from smart_cleanup.faces import Embedding, cosine_similarity

if TYPE_CHECKING:
    from smart_cleanup.enrollment import PersonCluster


@dataclass(frozen=True, slots=True)
class SavedCluster:
    run_id: int
    cluster_id: str
    representative_path: Path
    face_count: int
    decision: str | None
    person_id: int | None
    person_label: str | None


@dataclass(frozen=True, slots=True)
class ProtectedPerson:
    person_id: int
    label: str | None
    example_count: int


class PeopleStore:
    def __init__(self, database_path: str | Path) -> None:
        self.database = ScanDatabase(database_path)
        self.database.initialize()

    def save_enrollment(
        self,
        scan_id: int,
        model_key: str,
        similarity_threshold: float,
        clusters: Sequence[PersonCluster],
    ) -> int:
        with connect_database(self.database.path) as connection:
            connection.execute("PRAGMA foreign_keys = ON")
            cursor = connection.execute(
                """
                INSERT INTO enrollment_runs(scan_id, model_key, similarity_threshold)
                VALUES (?, ?, ?)
                """,
                (scan_id, model_key, similarity_threshold),
            )
            run_id = int(cursor.lastrowid)
            for cluster in clusters:
                connection.execute(
                    """
                    INSERT INTO enrollment_clusters(
                        run_id, cluster_id, representative_path, face_count
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        cluster.cluster_id,
                        str(cluster.representative.image.path),
                        len(cluster.samples),
                    ),
                )
                connection.executemany(
                    """
                    INSERT INTO enrollment_cluster_members(
                        run_id, cluster_id, content_hash, face_index,
                        absolute_path, confidence
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        (
                            run_id,
                            cluster.cluster_id,
                            sample.image.content_hash,
                            sample.face_index,
                            str(sample.image.path),
                            sample.observation.confidence,
                        )
                        for sample in cluster.samples
                    ),
                )
            return run_id

    def cluster_face_examples(
        self, cluster: SavedCluster,
    ) -> tuple[tuple[Path, tuple[float, float, float, float]], ...]:
        with connect_database(self.database.path) as connection:
            rows = connection.execute(
                """
                SELECT m.absolute_path, o.box_x, o.box_y, o.box_width, o.box_height
                FROM enrollment_cluster_members AS m
                JOIN enrollment_runs AS r ON r.id = m.run_id
                JOIN face_observations AS o
                  ON o.content_hash = m.content_hash
                 AND o.face_index = m.face_index
                 AND o.model_key = r.model_key
                WHERE m.run_id = ? AND m.cluster_id = ?
                ORDER BY (m.absolute_path = ?) DESC, m.confidence DESC, m.absolute_path
                LIMIT 12
                """,
                (cluster.run_id, cluster.cluster_id, str(cluster.representative_path)),
            ).fetchall()
        return tuple((Path(path), (x, y, width, height)) for path, x, y, width, height in rows)

    def latest_run_id(self) -> int | None:
        with connect_database(self.database.path) as connection:
            row = connection.execute("SELECT MAX(id) FROM enrollment_runs").fetchone()
        return None if row is None or row[0] is None else int(row[0])

    def list_clusters(self, run_id: int | None = None) -> tuple[SavedCluster, ...]:
        selected_run = run_id if run_id is not None else self.latest_run_id()
        if selected_run is None:
            return ()
        with connect_database(self.database.path) as connection:
            rows = connection.execute(
                """
                SELECT c.run_id, c.cluster_id, c.representative_path, c.face_count,
                       d.decision, d.person_id, p.label
                FROM enrollment_clusters AS c
                LEFT JOIN cluster_decisions AS d
                    ON d.run_id = c.run_id AND d.cluster_id = c.cluster_id
                LEFT JOIN protected_people AS p ON p.id = d.person_id
                WHERE c.run_id = ?
                ORDER BY c.cluster_id
                """,
                (selected_run,),
            ).fetchall()
        return tuple(
            SavedCluster(
                run_id=int(row[0]),
                cluster_id=str(row[1]),
                representative_path=Path(row[2]),
                face_count=int(row[3]),
                decision=None if row[4] is None else str(row[4]),
                person_id=None if row[5] is None else int(row[5]),
                person_label=None if row[6] is None else str(row[6]),
            )
            for row in rows
        )

    def repeated_clusters(self, run_id: int) -> dict[str, int | None]:
        """Map overlapping unconfirmed groups to their owner when every face agrees."""
        with connect_database(self.database.path) as connection:
            return self._repeated_clusters(connection, run_id)

    @staticmethod
    def _repeated_clusters(connection, run_id: int) -> dict[str, int | None]:
        rows = connection.execute(
            """
            SELECT m.cluster_id,
                   CASE WHEN COUNT(DISTINCT e.person_id) = 1
                         AND SUM(e.person_id IS NULL) = 0 THEN MIN(e.person_id) END
            FROM enrollment_cluster_members AS m
            JOIN enrollment_runs AS r ON r.id = m.run_id
            LEFT JOIN cluster_decisions AS d
              ON d.run_id = m.run_id AND d.cluster_id = m.cluster_id
            LEFT JOIN protected_face_examples AS e
              ON e.content_hash = m.content_hash AND e.face_index = m.face_index
             AND e.model_key = r.model_key
            WHERE m.run_id = ? AND d.person_id IS NULL
            GROUP BY m.cluster_id HAVING COUNT(e.person_id) > 0
            """,
            (run_id,),
        )
        return dict(rows)

    @staticmethod
    def _unlink_cluster_examples(connection, person_id, model_key, run_id, cluster_id) -> None:
        # A face can be shared by several enrolments but is stored only once.
        connection.execute(
            """
            DELETE FROM protected_face_examples AS e
            WHERE person_id = ? AND model_key = ?
              AND (content_hash, face_index) IN (
                SELECT content_hash, face_index FROM enrollment_cluster_members
                WHERE run_id = ? AND cluster_id = ?
              )
              AND NOT EXISTS (
                SELECT 1 FROM cluster_decisions AS d
                JOIN enrollment_runs AS r ON r.id = d.run_id
                JOIN enrollment_cluster_members AS m
                  ON m.run_id = d.run_id AND m.cluster_id = d.cluster_id
                WHERE d.person_id = e.person_id AND r.model_key = e.model_key
                  AND m.content_hash = e.content_hash AND m.face_index = e.face_index
                  AND (d.run_id, d.cluster_id) != (?, ?)
              )
            """,
            (person_id, model_key, run_id, cluster_id, run_id, cluster_id),
        )

    def protect_clusters(
        self,
        cluster_ids: Sequence[str],
        *,
        run_id: int | None = None,
        label: str | None = None,
        person_id: int | None = None,
    ) -> int:
        if not cluster_ids:
            raise ValueError("at least one cluster must be selected")
        selected_run = run_id if run_id is not None else self.latest_run_id()
        if selected_run is None:
            raise ValueError("no enrollment run exists")

        with connect_database(self.database.path) as connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            placeholders = ",".join("?" for _ in cluster_ids)
            rows = connection.execute(
                f"""
                SELECT cluster_id FROM enrollment_clusters
                WHERE run_id = ? AND cluster_id IN ({placeholders})
                """,
                (selected_run, *cluster_ids),
            ).fetchall()
            found = {str(row[0]) for row in rows}
            missing = sorted(set(cluster_ids) - found)
            if missing:
                raise ValueError(f"unknown clusters: {', '.join(missing)}")

            overlaps = self._repeated_clusters(connection, selected_run)
            repeated = [overlaps[key] for key in found if key in overlaps]
            if repeated and person_id is None:
                if len(repeated) == len(found) and None not in repeated and len(set(repeated)) == 1:
                    return repeated[0]
                raise ValueError("Some examples are already saved. Choose the saved person before adding examples.")
            if person_id is None:
                cursor = connection.execute(
                    "INSERT INTO protected_people(label) VALUES (?)", (label,)
                )
                person_id = int(cursor.lastrowid)
            elif not connection.execute(
                "SELECT 1 FROM protected_people WHERE id = ?", (person_id,)
            ).fetchone():
                raise ValueError("The saved person no longer exists.")
            model_key_row = connection.execute(
                "SELECT model_key FROM enrollment_runs WHERE id = ?", (selected_run,)
            ).fetchone()
            assert model_key_row is not None
            model_key = str(model_key_row[0])

            for cluster_id in dict.fromkeys(cluster_ids):
                previous = connection.execute(
                    """
                    SELECT person_id FROM cluster_decisions
                    WHERE run_id = ? AND cluster_id = ?
                    """,
                    (selected_run, cluster_id),
                ).fetchone()
                if previous is not None and previous[0] is not None and previous[0] != person_id:
                    self._unlink_cluster_examples(
                        connection, int(previous[0]), model_key, selected_run, cluster_id,
                    )
                connection.execute(
                    """
                    INSERT INTO cluster_decisions(
                        run_id, cluster_id, decision, person_id
                    ) VALUES (?, ?, 'protected', ?)
                    ON CONFLICT(run_id, cluster_id) DO UPDATE SET
                        decision='protected',
                        person_id=excluded.person_id,
                        updated_at=CURRENT_TIMESTAMP
                    """,
                    (selected_run, cluster_id, person_id),
                )
                connection.execute(
                    """
                    INSERT OR IGNORE INTO protected_face_examples(
                        person_id, content_hash, model_key, face_index
                    )
                    SELECT ?, content_hash, ?, face_index
                    FROM enrollment_cluster_members
                    WHERE run_id = ? AND cluster_id = ?
                    """,
                    (person_id, model_key, selected_run, cluster_id),
                )
            connection.execute(
                """
                DELETE FROM protected_people
                WHERE id NOT IN (
                    SELECT DISTINCT person_id FROM protected_face_examples
                )
                """
            )
            return person_id

    def ignore_clusters(
        self, cluster_ids: Sequence[str], *, run_id: int | None = None
    ) -> None:
        if not cluster_ids:
            raise ValueError("at least one cluster must be selected")
        selected_run = run_id if run_id is not None else self.latest_run_id()
        if selected_run is None:
            raise ValueError("no enrollment run exists")
        with connect_database(self.database.path) as connection:
            connection.execute("PRAGMA foreign_keys = ON")
            model_key_row = connection.execute(
                "SELECT model_key FROM enrollment_runs WHERE id = ?", (selected_run,)
            ).fetchone()
            assert model_key_row is not None
            model_key = str(model_key_row[0])
            known = {
                str(row[0])
                for row in connection.execute(
                    "SELECT cluster_id FROM enrollment_clusters WHERE run_id = ?",
                    (selected_run,),
                )
            }
            missing = sorted(set(cluster_ids) - known)
            if missing:
                raise ValueError(f"unknown clusters: {', '.join(missing)}")
            for cluster_id in dict.fromkeys(cluster_ids):
                previous = connection.execute(
                    """
                    SELECT person_id FROM cluster_decisions
                    WHERE run_id = ? AND cluster_id = ?
                    """,
                    (selected_run, cluster_id),
                ).fetchone()
                if previous is not None and previous[0] is not None:
                    self._unlink_cluster_examples(
                        connection, int(previous[0]), model_key, selected_run, cluster_id,
                    )
                connection.execute(
                    """
                    INSERT INTO cluster_decisions(run_id, cluster_id, decision, person_id)
                    VALUES (?, ?, 'ignored', NULL)
                    ON CONFLICT(run_id, cluster_id) DO UPDATE SET
                        decision='ignored',
                        person_id=NULL,
                        updated_at=CURRENT_TIMESTAMP
                    """,
                    (selected_run, cluster_id),
                )
            connection.execute(
                """
                DELETE FROM protected_people
                WHERE id NOT IN (
                    SELECT DISTINCT person_id FROM protected_face_examples
                )
                """
            )

    def list_protected_people(self) -> tuple[ProtectedPerson, ...]:
        with connect_database(self.database.path) as connection:
            rows = connection.execute(
                """
                SELECT p.id, p.label, COUNT(e.face_index)
                FROM protected_people AS p
                LEFT JOIN protected_face_examples AS e ON e.person_id = p.id
                GROUP BY p.id, p.label
                HAVING COUNT(e.face_index) > 0
                ORDER BY p.id
                """
            ).fetchall()
        return tuple(
            ProtectedPerson(
                person_id=int(row[0]),
                label=None if row[1] is None else str(row[1]),
                example_count=int(row[2]),
            )
            for row in rows
        )

    def person_face_examples(
        self, person_id: int, limit: int = 12,
    ) -> tuple[tuple[Path, tuple[float, float, float, float]], ...]:
        """Return face crops to show, preferring photos that are still on disk."""
        with connect_database(self.database.path) as connection:
            rows = connection.execute(
                """
                SELECT e.content_hash, e.face_index, m.absolute_path,
                       o.box_x, o.box_y, o.box_width, o.box_height
                FROM protected_face_examples AS e
                JOIN face_observations AS o
                  ON o.content_hash = e.content_hash
                 AND o.model_key = e.model_key
                 AND o.face_index = e.face_index
                JOIN (
                    SELECT content_hash, face_index, absolute_path
                    FROM enrollment_cluster_members
                    UNION
                    SELECT p.content_hash, p.face_index, f.absolute_path
                    FROM protected_face_examples AS p
                    JOIN files AS f ON f.content_hash = p.content_hash
                ) AS m
                  ON m.content_hash = e.content_hash AND m.face_index = e.face_index
                WHERE e.person_id = ?
                ORDER BY o.confidence DESC, m.absolute_path
                """,
                (person_id,),
            ).fetchall()
        examples: dict[tuple[str, int], tuple[bool, Path, tuple[float, float, float, float]]] = {}
        for content_hash, face_index, path, x, y, width, height in rows:
            key = (content_hash, face_index)
            if key not in examples or not examples[key][0]:
                examples[key] = (Path(path).is_file(), Path(path), (x, y, width, height))
        ordered = sorted(examples.values(), key=lambda item: not item[0])
        return tuple((path, box) for _, path, box in ordered[:limit])

    def rename_person(self, person_id: int, label: str) -> None:
        with connect_database(self.database.path) as connection:
            cursor = connection.execute(
                "UPDATE protected_people SET label = ? WHERE id = ?",
                (label.strip() or None, person_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("The saved person no longer exists.")

    def merge_people(self, keep_id: int, other_id: int) -> None:
        if keep_id == other_id:
            raise ValueError("Choose two different saved people.")
        with connect_database(self.database.path) as connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            count = connection.execute(
                "SELECT COUNT(*) FROM protected_people WHERE id IN (?, ?)",
                (keep_id, other_id),
            ).fetchone()[0]
            if count != 2:
                raise ValueError("One of the saved people no longer exists.")
            connection.execute(
                """
                INSERT OR IGNORE INTO protected_face_examples(person_id, content_hash, model_key, face_index)
                SELECT ?, content_hash, model_key, face_index
                FROM protected_face_examples WHERE person_id = ?
                """,
                (keep_id, other_id),
            )
            connection.execute(
                "UPDATE cluster_decisions SET person_id = ? WHERE person_id = ?",
                (keep_id, other_id),
            )
            connection.execute("DELETE FROM protected_people WHERE id = ?", (other_id,))

    def remove_person(self, person_id: int) -> None:
        """Stop protecting one person. Photos and face caches are not touched."""
        with connect_database(self.database.path) as connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute(
                "DELETE FROM cluster_decisions WHERE person_id = ?", (person_id,)
            )
            connection.execute("DELETE FROM protected_people WHERE id = ?", (person_id,))

    def suggest_person(self, cluster: SavedCluster) -> int | None:
        """Suggest a saved person only if all sampled faces favor one clear match."""
        with connect_database(self.database.path) as connection:
            run = connection.execute(
                "SELECT model_key FROM enrollment_runs WHERE id = ?", (cluster.run_id,)
            ).fetchone()
            if run is None:
                return None
            model_key = str(run[0])
            rows = connection.execute(
                """
                SELECT o.embedding, o.embedding_dimensions
                FROM enrollment_cluster_members AS m
                JOIN face_observations AS o
                  ON o.content_hash = m.content_hash AND o.face_index = m.face_index
                WHERE m.run_id = ? AND m.cluster_id = ? AND o.model_key = ?
                ORDER BY o.confidence DESC LIMIT 5
                """,
                (cluster.run_id, cluster.cluster_id, model_key),
            ).fetchall()
        saved = self.load_protected_embeddings(model_key.partition(";opencv=")[0])
        if not rows or not saved:
            return None
        winners = set()
        for data, dimensions in rows:
            sample = _decode_embedding(data, dimensions)
            scores = sorted(
                ((max(cosine_similarity(sample, face) for face in faces), name)
                 for name, faces in saved.items() if faces),
                reverse=True,
            )
            if not scores or scores[0][0] < 0.65:
                return None
            if len(scores) > 1 and scores[0][0] - scores[1][0] < 0.10:
                return None
            winners.add(scores[0][1])
        if len(winners) != 1:
            return None
        identity = next(iter(winners)).rsplit("person-", 1)[-1].removesuffix("]")
        return int(identity)

    def load_protected_embeddings(
        self, model_key: str | None = None, *, person_ids: frozenset[int] | None = None,
    ) -> dict[str, list[Embedding]]:
        # OpenCV versions partition derived caches. Protected examples from
        # the same recognizer and settings remain available across upgrades.
        version_pattern = (
            model_key + ";opencv=*"
            if model_key and model_key.startswith("opencv-yunet-sface:") and ";" not in model_key
            else None
        )
        with connect_database(self.database.path) as connection:
            rows = connection.execute(
                """
                SELECT p.id, p.label, o.embedding_dimensions, o.embedding
                FROM protected_people AS p
                JOIN protected_face_examples AS e ON e.person_id = p.id
                JOIN face_observations AS o
                  ON o.content_hash = e.content_hash
                 AND o.model_key = e.model_key
                 AND o.face_index = e.face_index
                WHERE (? IS NULL OR e.model_key = ? OR e.model_key GLOB ?)
                ORDER BY p.id, e.content_hash, e.face_index
                """,
                (model_key, model_key, version_pattern),
            ).fetchall()
        protected: dict[str, list[Embedding]] = {}
        for person_id, label, dimensions, data in rows:
            if person_ids is not None and person_id not in person_ids:
                continue
            identity = f"person-{int(person_id):03d}"
            key = f"{label} [{identity}]" if label else identity
            protected.setdefault(key, []).append(
                _decode_embedding(data, int(dimensions))
            )
        return protected

