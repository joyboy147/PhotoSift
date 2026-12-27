from __future__ import annotations

import struct
from collections.abc import Sequence
from pathlib import Path

from smart_cleanup.database import ScanDatabase, connect_database
from smart_cleanup.faces import FaceObservation


def _encode_embedding(embedding: Sequence[float]) -> bytes:
    if not embedding:
        raise ValueError("cannot store an empty face embedding")
    return struct.pack(f"<{len(embedding)}f", *embedding)


def _decode_embedding(data: bytes, dimensions: int) -> tuple[float, ...]:
    expected_size = dimensions * 4
    if dimensions <= 0 or len(data) != expected_size:
        raise ValueError("stored face embedding has invalid dimensions")
    return tuple(struct.unpack(f"<{dimensions}f", data))


class FaceCache:
    def __init__(self, database_path: str | Path) -> None:
        self.database = ScanDatabase(database_path)
        self.database.initialize()

    def load(
        self, content_hash: str, model_key: str
    ) -> tuple[FaceObservation, ...] | None:
        with connect_database(self.database.path) as connection:
            analysis = connection.execute(
                """
                SELECT face_count FROM face_analyses
                WHERE content_hash = ? AND model_key = ?
                """,
                (content_hash, model_key),
            ).fetchone()
            if analysis is None:
                return None

            rows = connection.execute(
                """
                SELECT face_index, box_x, box_y, box_width, box_height, confidence,
                       embedding_dimensions, embedding
                FROM face_observations
                WHERE content_hash = ? AND model_key = ?
                ORDER BY face_index
                """,
                (content_hash, model_key),
            ).fetchall()
            if len(rows) != int(analysis[0]) or any(
                row[0] != index for index, row in enumerate(rows)
            ):
                return None
            try:
                return tuple(
                    FaceObservation(
                        box=(float(row[1]), float(row[2]), float(row[3]), float(row[4])),
                        confidence=float(row[5]),
                        embedding=_decode_embedding(row[7], int(row[6])),
                    )
                    for row in rows
                )

            except (ValueError, TypeError, struct.error):
                return None

    def save(
        self,
        content_hash: str,
        model_key: str,
        observations: Sequence[FaceObservation],
    ) -> None:
        with connect_database(self.database.path) as connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute(
                """
                INSERT INTO face_analyses(content_hash, model_key, face_count)
                VALUES (?, ?, ?)
                ON CONFLICT(content_hash, model_key) DO UPDATE SET
                    face_count=excluded.face_count,
                    analysed_at=CURRENT_TIMESTAMP
                """,
                (content_hash, model_key, len(observations)),
            )
            connection.execute(
                """
                DELETE FROM face_observations
                WHERE content_hash = ? AND model_key = ? AND face_index >= ?
                """,
                (content_hash, model_key, len(observations)),
            )
            connection.executemany(
                """
                INSERT INTO face_observations(
                    content_hash, model_key, face_index,
                    box_x, box_y, box_width, box_height, confidence,
                    embedding_dimensions, embedding
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(content_hash, model_key, face_index) DO UPDATE SET
                    box_x=excluded.box_x, box_y=excluded.box_y,
                    box_width=excluded.box_width, box_height=excluded.box_height,
                    confidence=excluded.confidence,
                    embedding_dimensions=excluded.embedding_dimensions, embedding=excluded.embedding
                """,
                (
                    (
                        content_hash,
                        model_key,
                        index,
                        observation.box[0],
                        observation.box[1],
                        observation.box[2],
                        observation.box[3],
                        observation.confidence,
                        len(observation.embedding),
                        _encode_embedding(observation.embedding),
                    )
                    for index, observation in enumerate(observations)
                ),
            )

