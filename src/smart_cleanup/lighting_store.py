from pathlib import Path

from smart_cleanup.database import ScanDatabase, connect_database
from smart_cleanup.lighting import LightingSignals


class LightingCache:
    def __init__(self, database_path: str | Path) -> None:
        self.database = ScanDatabase(database_path)
        self.database.initialize()

    def load(self, content_hash: str, key: str) -> LightingSignals | None:
        with connect_database(self.database.path) as connection:
            row = connection.execute(
                """
                SELECT median_luma, shadow_ratio, highlight_ratio
                FROM lighting_analyses WHERE content_hash = ? AND analyser_key = ?
                """,
                (content_hash, key),
            ).fetchone()
        return LightingSignals(*row) if row is not None else None

    def save(self, content_hash: str, key: str, signals: LightingSignals) -> None:
        with connect_database(self.database.path) as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO lighting_analyses(
                    content_hash, analyser_key, median_luma, shadow_ratio, highlight_ratio
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (content_hash, key, signals.median_luma, signals.shadow_ratio, signals.highlight_ratio),
            )
