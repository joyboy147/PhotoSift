from __future__ import annotations

from pathlib import Path

from smart_cleanup.content import ContentSignals
from smart_cleanup.database import ScanDatabase, connect_database


class ContentCache:
    def __init__(self, database_path: str | Path) -> None:
        self.database = ScanDatabase(database_path)
        self.database.initialize()

    def load(self, content_hash: str, model_key: str) -> ContentSignals | None:
        with connect_database(self.database.path) as connection:
            row = connection.execute(
                """
                SELECT text_region_count, text_area_ratio, white_ratio,
                       mean_text_score, likely_text_graphic, document_risk
                FROM content_analyses
                WHERE content_hash = ? AND model_key = ?
                """,
                (content_hash, model_key),
            ).fetchone()
        if row is None:
            return None
        return ContentSignals(
            text_region_count=int(row[0]),
            text_area_ratio=float(row[1]),
            white_ratio=float(row[2]),
            mean_text_score=float(row[3]),
            likely_text_graphic=bool(row[4]),
            document_risk=bool(row[5]),
        )

    def save(
        self, content_hash: str, model_key: str, signals: ContentSignals
    ) -> None:
        with connect_database(self.database.path) as connection:
            connection.execute(
                """
                INSERT INTO content_analyses(
                    content_hash, model_key, text_region_count, text_area_ratio,
                    white_ratio, mean_text_score, likely_text_graphic, document_risk
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(content_hash, model_key) DO UPDATE SET
                    text_region_count=excluded.text_region_count,
                    text_area_ratio=excluded.text_area_ratio,
                    white_ratio=excluded.white_ratio,
                    mean_text_score=excluded.mean_text_score,
                    likely_text_graphic=excluded.likely_text_graphic,
                    document_risk=excluded.document_risk,
                    analysed_at=CURRENT_TIMESTAMP
                """,
                (
                    content_hash,
                    model_key,
                    signals.text_region_count,
                    signals.text_area_ratio,
                    signals.white_ratio,
                    signals.mean_text_score,
                    int(signals.likely_text_graphic),
                    int(signals.document_risk),
                ),
            )
