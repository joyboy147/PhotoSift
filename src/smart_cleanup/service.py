from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from smart_cleanup.database import ScanDatabase
from smart_cleanup.duplicates import find_exact_duplicates
from smart_cleanup.models import DuplicateGroup, FolderRole, ScanResult
from smart_cleanup.scanner import scan_folder


@dataclass(frozen=True, slots=True)
class AnalysisSummary:
    scan_id: int
    result: ScanResult
    duplicates: tuple[DuplicateGroup, ...]

    @property
    def total_bytes(self) -> int:
        return sum(image.size_bytes for image in self.result.images)

    @property
    def recoverable_duplicate_bytes(self) -> int:
        return sum(group.recoverable_bytes for group in self.duplicates)


def analyse_folder(
    folder: str | Path,
    database_path: str | Path,
    role: FolderRole = "cleanup",
) -> AnalysisSummary:
    result = scan_folder(folder, role=role)
    duplicates = find_exact_duplicates(result.images)
    scan_id = ScanDatabase(database_path).save_scan(
        result.root,
        result.role,
        result.images,
        result.failures,
    )
    return AnalysisSummary(scan_id=scan_id, result=result, duplicates=duplicates)

