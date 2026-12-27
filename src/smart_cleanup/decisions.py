from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from smart_cleanup.database import ScanDatabase, connect_database
from smart_cleanup.models import ImageRecord


UserDecision = Literal["keep", "review", "delete"]


@dataclass(frozen=True, slots=True)
class FileDecision:
    path: Path
    content_hash: str
    decision: UserDecision


class DecisionStore:
    def __init__(self, database_path: str | Path) -> None:
        self.database = ScanDatabase(database_path)
        self.database.initialize()

    def set(self, image: ImageRecord, decision: UserDecision) -> None:
        self.set_many((image,), decision)

    def set_many(self, images: Iterable[ImageRecord], decision: UserDecision) -> None:
        if decision not in {"keep", "review", "delete"}:
            raise ValueError(f"unsupported decision: {decision}")
        records = [(str(image.path), image.content_hash, decision) for image in images]
        if not records:
            return
        with connect_database(self.database.path) as connection:
            connection.executemany(
                """
                INSERT INTO file_decisions(absolute_path, content_hash, decision)
                VALUES (?, ?, ?)
                ON CONFLICT(absolute_path, content_hash) DO UPDATE SET
                    decision=excluded.decision,
                    updated_at=CURRENT_TIMESTAMP
                """,
                records,
            )

    def clear(self, image: ImageRecord) -> None:
        self.clear_many((image,))

    def clear_many(self, images: Iterable[ImageRecord]) -> None:
        records = [(str(image.path), image.content_hash) for image in images]
        if not records:
            return
        with connect_database(self.database.path) as connection:
            connection.executemany(
                """
                DELETE FROM file_decisions
                WHERE absolute_path = ? AND content_hash = ?
                """,
                records,
            )

    def get(self, image: ImageRecord) -> UserDecision | None:
        with connect_database(self.database.path) as connection:
            row = connection.execute(
                "SELECT decision FROM file_decisions WHERE absolute_path = ? AND content_hash = ?",
                (str(image.path), image.content_hash),
            ).fetchone()
        return row[0] if row else None

    def load(self, images: Iterable[ImageRecord]) -> dict[Path, UserDecision]:
        requested = tuple({(str(item.path), item.content_hash) for item in images})
        decisions: dict[Path, UserDecision] = {}
        if not requested:
            return decisions
        batch_size = 400  # Two parameters per row, below SQLite's legacy limit.
        with connect_database(self.database.path) as connection:
            connection.execute("BEGIN")
            for start in range(0, len(requested), batch_size):
                batch = requested[start:start + batch_size]
                values = ", ".join("(?, ?)" for _ in batch)
                rows = connection.execute(
                    f"""
                    WITH requested(path, hash) AS (VALUES {values})
                    SELECT d.absolute_path, d.decision
                    FROM requested AS r CROSS JOIN file_decisions AS d
                    WHERE d.absolute_path = r.path AND d.content_hash = r.hash
                    """,
                    [value for key in batch for value in key],
                )
                decisions.update((Path(path), decision) for path, decision in rows)
        return decisions

    def selected_for_deletion(
        self, images: Iterable[ImageRecord]
    ) -> tuple[ImageRecord, ...]:
        image_list = tuple(images)
        decisions = self.load(image_list)
        return tuple(
            image for image in image_list if decisions.get(image.path) == "delete"
        )

