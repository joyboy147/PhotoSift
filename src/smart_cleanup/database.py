from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from contextlib import contextmanager
from pathlib import Path

from smart_cleanup.models import ImageRecord, ScanFailure


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY,
    root_path TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('reference', 'cleanup')),
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY,
    absolute_path TEXT NOT NULL UNIQUE,
    root_path TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('reference', 'cleanup')),
    size_bytes INTEGER NOT NULL,
    modified_ns INTEGER NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    image_format TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    last_scan_id INTEGER NOT NULL REFERENCES scans(id)
);

CREATE INDEX IF NOT EXISTS files_content_hash_idx ON files(content_hash);
CREATE INDEX IF NOT EXISTS files_root_path_idx ON files(root_path);

CREATE TABLE IF NOT EXISTS scan_failures (
    id INTEGER PRIMARY KEY,
    scan_id INTEGER NOT NULL REFERENCES scans(id),
    absolute_path TEXT NOT NULL,
    reason TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS face_analyses (
    content_hash TEXT NOT NULL,
    model_key TEXT NOT NULL,
    face_count INTEGER NOT NULL,
    analysed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (content_hash, model_key)
);

CREATE TABLE IF NOT EXISTS face_observations (
    content_hash TEXT NOT NULL,
    model_key TEXT NOT NULL,
    face_index INTEGER NOT NULL,
    box_x REAL NOT NULL,
    box_y REAL NOT NULL,
    box_width REAL NOT NULL,
    box_height REAL NOT NULL,
    confidence REAL NOT NULL,
    embedding_dimensions INTEGER NOT NULL,
    embedding BLOB NOT NULL,
    PRIMARY KEY (content_hash, model_key, face_index),
    FOREIGN KEY (content_hash, model_key)
        REFERENCES face_analyses(content_hash, model_key)
        ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS face_observations_hash_idx
    ON face_observations(content_hash, model_key);

CREATE TABLE IF NOT EXISTS content_analyses (
    content_hash TEXT NOT NULL,
    model_key TEXT NOT NULL,
    text_region_count INTEGER NOT NULL,
    text_area_ratio REAL NOT NULL,
    white_ratio REAL NOT NULL,
    mean_text_score REAL NOT NULL,
    likely_text_graphic INTEGER NOT NULL,
    document_risk INTEGER NOT NULL,
    analysed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (content_hash, model_key)
);

CREATE TABLE IF NOT EXISTS lighting_analyses (
    content_hash TEXT NOT NULL,
    analyser_key TEXT NOT NULL,
    median_luma REAL NOT NULL,
    shadow_ratio REAL NOT NULL,
    highlight_ratio REAL NOT NULL,
    PRIMARY KEY (content_hash, analyser_key)
);

CREATE TABLE IF NOT EXISTS enrollment_runs (
    id INTEGER PRIMARY KEY,
    scan_id INTEGER NOT NULL REFERENCES scans(id),
    model_key TEXT NOT NULL,
    similarity_threshold REAL NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS enrollment_clusters (
    run_id INTEGER NOT NULL REFERENCES enrollment_runs(id) ON DELETE CASCADE,
    cluster_id TEXT NOT NULL,
    representative_path TEXT NOT NULL,
    face_count INTEGER NOT NULL,
    PRIMARY KEY (run_id, cluster_id)
);

CREATE TABLE IF NOT EXISTS enrollment_cluster_members (
    run_id INTEGER NOT NULL,
    cluster_id TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    face_index INTEGER NOT NULL,
    absolute_path TEXT NOT NULL,
    confidence REAL NOT NULL,
    PRIMARY KEY (run_id, cluster_id, content_hash, face_index),
    FOREIGN KEY (run_id, cluster_id)
        REFERENCES enrollment_clusters(run_id, cluster_id)
        ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS protected_people (
    id INTEGER PRIMARY KEY,
    label TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS cluster_decisions (
    run_id INTEGER NOT NULL,
    cluster_id TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('protected', 'ignored')),
    person_id INTEGER REFERENCES protected_people(id) ON DELETE SET NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (run_id, cluster_id),
    FOREIGN KEY (run_id, cluster_id)
        REFERENCES enrollment_clusters(run_id, cluster_id)
        ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS protected_face_examples (
    person_id INTEGER NOT NULL REFERENCES protected_people(id) ON DELETE CASCADE,
    content_hash TEXT NOT NULL,
    model_key TEXT NOT NULL,
    face_index INTEGER NOT NULL,
    PRIMARY KEY (person_id, content_hash, model_key, face_index),
    FOREIGN KEY (content_hash, model_key, face_index)
        REFERENCES face_observations(content_hash, model_key, face_index)
        ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS cleanup_analysis_runs (
    id INTEGER PRIMARY KEY,
    scan_id INTEGER NOT NULL REFERENCES scans(id),
    model_key TEXT NOT NULL,
    match_threshold REAL NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS cleanup_recommendations (
    run_id INTEGER NOT NULL REFERENCES cleanup_analysis_runs(id) ON DELETE CASCADE,
    absolute_path TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    category TEXT NOT NULL CHECK (
        category IN ('important', 'review', 'suggested_for_deletion')
    ),
    face_count INTEGER NOT NULL,
    best_person TEXT,
    best_similarity REAL,
    visual_type TEXT NOT NULL DEFAULT 'photo_like' CHECK (
        visual_type IN ('photo_like', 'document_like', 'forwarded_graphic', 'uncertain')
    ),
    reasons_json TEXT NOT NULL,
    PRIMARY KEY (run_id, absolute_path)
);

CREATE TABLE IF NOT EXISTS file_decisions (
    absolute_path TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('keep', 'review', 'delete')),
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (absolute_path, content_hash)
);

CREATE TABLE IF NOT EXISTS deletion_operations (
    id INTEGER PRIMARY KEY,
    cleanup_root TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('dry_run', 'trash')),
    status TEXT NOT NULL CHECK (status IN ('completed', 'partial', 'failed')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS deletion_operation_items (
    operation_id INTEGER NOT NULL REFERENCES deletion_operations(id) ON DELETE CASCADE,
    absolute_path TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('planned', 'trashed', 'failed')),
    message TEXT,
    PRIMARY KEY (operation_id, absolute_path)
);
"""


@contextmanager
def connect_database(path: str | Path):
    """Yield a transactional SQLite connection and always close it."""
    connection = sqlite3.connect(path)
    try:
        with connection:
            yield connection
    finally:
        connection.close()


class ScanDatabase:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def initialize(self) -> None:
        with connect_database(self.path) as connection:
            connection.executescript(SCHEMA)
            recommendation_columns = {
                str(row[1])
                for row in connection.execute(
                    "PRAGMA table_info(cleanup_recommendations)"
                )
            }
            if "visual_type" not in recommendation_columns:
                connection.execute(
                    """
                    ALTER TABLE cleanup_recommendations
                    ADD COLUMN visual_type TEXT NOT NULL DEFAULT 'photo_like'
                    CHECK (
                        visual_type IN (
                            'photo_like', 'document_like',
                            'forwarded_graphic', 'uncertain'
                        )
                    )
                    """
                )

    def save_scan(
        self,
        root: Path,
        role: str,
        images: Iterable[ImageRecord],
        failures: Iterable[ScanFailure],
    ) -> int:
        self.initialize()
        with connect_database(self.path) as connection:
            cursor = connection.execute(
                "INSERT INTO scans(root_path, role) VALUES (?, ?)",
                (str(root), role),
            )
            scan_id = int(cursor.lastrowid)
            connection.executemany(
                """
                    INSERT INTO files(
                        absolute_path, root_path, role, size_bytes, modified_ns,
                        width, height, image_format, content_hash, last_scan_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(absolute_path) DO UPDATE SET
                        root_path=excluded.root_path,
                        role=excluded.role,
                        size_bytes=excluded.size_bytes,
                        modified_ns=excluded.modified_ns,
                        width=excluded.width,
                        height=excluded.height,
                        image_format=excluded.image_format,
                        content_hash=excluded.content_hash,
                        last_scan_id=excluded.last_scan_id
                """,
                (
                    (
                        str(image.path),
                        str(image.root),
                        image.role,
                        image.size_bytes,
                        image.modified_ns,
                        image.width,
                        image.height,
                        image.image_format,
                        image.content_hash,
                        scan_id,
                    )
                    for image in images
                ),
            )
            connection.executemany(
                "INSERT INTO scan_failures(scan_id, absolute_path, reason) VALUES (?, ?, ?)",
                ((scan_id, str(item.path), item.reason) for item in failures),
            )
            return scan_id

