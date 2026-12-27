from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from smart_cleanup.database import ScanDatabase, connect_database
from smart_cleanup.decisions import DecisionStore
from smart_cleanup.models import ImageRecord
from smart_cleanup.scanner import scan_folder, sha256_file


IssueSeverity = Literal["warning", "blocker"]


@dataclass(frozen=True, slots=True)
class PlanIssue:
    severity: IssueSeverity
    message: str


@dataclass(frozen=True, slots=True)
class DeletionPlanItem:
    image: ImageRecord
    recommendation_category: str | None
    issues: tuple[PlanIssue, ...]
    retained_copies: tuple[Path, ...] = ()

    @property
    def has_blocker(self) -> bool:
        return any(issue.severity == "blocker" for issue in self.issues)


@dataclass(frozen=True, slots=True)
class DeletionPlan:
    cleanup_root: Path
    items: tuple[DeletionPlanItem, ...]
    scope: frozenset[tuple[Path, str]] | None = None

    @property
    def total_bytes(self) -> int:
        return sum(item.image.size_bytes for item in self.items)

    @property
    def blocker_count(self) -> int:
        return sum(item.has_blocker for item in self.items)

    @property
    def warning_count(self) -> int:
        return sum(
            issue.severity == "warning"
            for item in self.items
            for issue in item.issues
        )

    @property
    def can_execute(self) -> bool:
        return bool(self.items) and self.blocker_count == 0


@dataclass(frozen=True, slots=True)
class TrashResult:
    operation_id: int
    trashed: tuple[Path, ...]
    failed: tuple[tuple[Path, str], ...]


def confirmation_phrase(file_count: int) -> str:
    if file_count < 1:
        raise ValueError("confirmation requires at least one file")
    noun = "FILE" if file_count == 1 else "FILES"
    return f"MOVE {file_count} {noun}"


def confirmation_matches(value: str, file_count: int) -> bool:
    return value == confirmation_phrase(file_count)


def _latest_recommendations(
    database_path: str | Path, root: Path
) -> dict[tuple[Path, str], tuple[str, tuple[str, ...]]]:
    import json

    database = ScanDatabase(database_path)
    database.initialize()
    with connect_database(database.path) as connection:
        run = connection.execute(
            """
            SELECT r.id
            FROM cleanup_analysis_runs AS r
            JOIN scans AS s ON s.id = r.scan_id
            WHERE s.root_path = ?
            ORDER BY r.id DESC
            LIMIT 1
            """,
            (str(root),),
        ).fetchone()
        if run is None:
            return {}
        rows = connection.execute(
            """
            SELECT absolute_path, content_hash, category, reasons_json
            FROM cleanup_recommendations
            WHERE run_id = ?
            """,
            (int(run[0]),),
        ).fetchall()
    return {
        (Path(path), str(content_hash)): (
            str(category),
            tuple(str(reason) for reason in json.loads(reasons_json)),
        )
        for path, content_hash, category, reasons_json in rows
    }


def build_deletion_plan(
    cleanup_folder: str | Path, database_path: str | Path,
    *, scope: frozenset[tuple[Path, str]] | None = None,
) -> DeletionPlan:
    result = scan_folder(cleanup_folder, role="cleanup")
    decisions = DecisionStore(database_path)
    selected = decisions.selected_for_deletion(result.images)
    if scope is not None:
        selected = tuple(item for item in selected if (item.path, item.content_hash) in scope)
    selected_keys = {(item.path, item.content_hash) for item in selected}
    recommendations = _latest_recommendations(database_path, result.root)

    by_hash: dict[str, list[ImageRecord]] = defaultdict(list)
    for image in result.images:
        by_hash[image.content_hash].append(image)
    selected_hash_counts = Counter(item.content_hash for item in selected)

    kept_by_hash = {
        content_hash: tuple(
            copy.path for copy in by_hash[content_hash]
            if (copy.path, copy.content_hash) not in selected_keys
        )
        for content_hash in selected_hash_counts
    }

    items: list[DeletionPlanItem] = []
    for image in sorted(selected, key=lambda item: str(item.path)):
        recommendation = recommendations.get((image.path, image.content_hash))
        category = None if recommendation is None else recommendation[0]
        reasons = () if recommendation is None else recommendation[1]
        issues: list[PlanIssue] = []
        if category is None:
            issues.append(
                PlanIssue(
                    "blocker",
                    "No recommendation from the latest cleanup analysis matches this file",
                )
            )
        elif any(
            reason.startswith("Protected person match:") for reason in reasons
        ):
            issues.append(
                PlanIssue(
                    "warning",
                    "Image contains a confident protected-person match",
                )
            )
        elif category == "important":
            issues.append(
                PlanIssue("warning", "PhotoSift recommended keeping this image"),
            )
        elif category != "suggested_for_deletion":
            issues.append(
                PlanIssue(
                    "warning",
                    "User selected this file even though it was recommended for Review",
                )
            )

        identical = by_hash[image.content_hash]
        if len(identical) > 1 and selected_hash_counts[image.content_hash] >= len(identical):
            issues.append(
                PlanIssue(
                    "blocker",
                    "Every identical copy is selected; at least one copy must remain",
                )
            )
        elif (
            "Exact duplicate" in reasons and len(identical) < 2
        ):
            issues.append(
                PlanIssue(
                    "blocker",
                    "The retained exact copy is no longer present in the cleanup folder",
                )
            )

        elif "Exact duplicate" in reasons:
            retained = next(
                (
                    Path(reason.removeprefix("Retained copy: "))
                    for reason in reasons
                    if reason.startswith("Retained copy: ")
                ),
                None,
            )
            if retained is not None:
                kept_paths = kept_by_hash[image.content_hash]
                if retained not in kept_paths:
                    issues.append(
                        PlanIssue(
                            "warning",
                            f"The designated retained copy ({retained.name}) is missing, "
                            f"changed, or marked for removal. Another identical copy will remain: "
                            f"{min(kept_paths)}",
                        )
                    )

        if (image.path, image.content_hash) not in selected_keys:
            issues.append(PlanIssue("blocker", "Selection changed while building the plan"))
        items.append(
            DeletionPlanItem(
                image=image,
                recommendation_category=category,
                issues=tuple(issues),
                retained_copies=kept_by_hash[image.content_hash],
            )
        )

    return DeletionPlan(cleanup_root=result.root, items=tuple(items), scope=scope)


def record_dry_run(plan: DeletionPlan, database_path: str | Path) -> int:
    database = ScanDatabase(database_path)
    database.initialize()
    status = "completed" if plan.can_execute else "failed"
    with connect_database(database.path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        cursor = connection.execute(
            """
            INSERT INTO deletion_operations(cleanup_root, mode, status)
            VALUES (?, 'dry_run', ?)
            """,
            (str(plan.cleanup_root), status),
        )
        operation_id = int(cursor.lastrowid)
        connection.executemany(
            """
            INSERT INTO deletion_operation_items(
                operation_id, absolute_path, content_hash, size_bytes,
                outcome, message
            ) VALUES (?, ?, ?, ?, 'planned', ?)
            """,
            (
                (
                    operation_id,
                    str(item.image.path),
                    item.image.content_hash,
                    item.image.size_bytes,
                    "; ".join(issue.message for issue in item.issues) or None,
                )
                for item in plan.items
            ),
        )
        return operation_id


def _still_matches(path: Path, content_hash: str) -> bool:
    try:
        return path.resolve() == path and path.is_file() and sha256_file(path) == content_hash
    except (OSError, RuntimeError):
        return False


def move_plan_to_trash(
    plan: DeletionPlan,
    database_path: str | Path,
    *,
    allow_warnings: bool = False,
    trash: Callable[[str], None] | None = None,
) -> TrashResult:
    fresh_plan = build_deletion_plan(plan.cleanup_root, database_path, scope=plan.scope)
    expected = {(item.image.path, item.image.content_hash) for item in plan.items}
    current = {(item.image.path, item.image.content_hash) for item in fresh_plan.items}
    if current != expected:
        raise ValueError("selected files changed; review a fresh deletion plan")
    acknowledged_issues = {item.image.path: item.issues for item in plan.items}
    if any(item.issues != acknowledged_issues[item.image.path] for item in fresh_plan.items):
        raise ValueError("safety findings changed; review a fresh deletion plan")
    plan = fresh_plan
    if not plan.can_execute:
        raise ValueError("deletion plan has blockers or contains no files")
    if plan.warning_count and not allow_warnings:
        raise ValueError("deletion plan has warnings that require explicit acknowledgement")
    if trash is None:
        try:
            from send2trash import send2trash
        except ImportError as error:
            raise RuntimeError("Send2Trash is required for recycle-bin operations") from error
        trash = send2trash

    database = ScanDatabase(database_path)
    database.initialize()
    with connect_database(database.path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        cursor = connection.execute(
            """
            INSERT INTO deletion_operations(cleanup_root, mode, status)
            VALUES (?, 'trash', 'failed')
            """,
            (str(plan.cleanup_root),),
        )
        operation_id = int(cursor.lastrowid)
        connection.executemany(
            """
            INSERT INTO deletion_operation_items(
                operation_id, absolute_path, content_hash, size_bytes,
                outcome, message
            ) VALUES (?, ?, ?, ?, 'planned', 'Awaiting recycle-bin operation')
            """,
            (
                (
                    operation_id,
                    str(item.image.path),
                    item.image.content_hash,
                    item.image.size_bytes,
                )
                for item in plan.items
            ),
        )

    decisions = DecisionStore(database_path)
    trashed: list[Path] = []
    failed: list[tuple[Path, str]] = []
    for item in plan.items:
        path = item.image.path
        try:
            if path.resolve() != path:
                raise ValueError("file location changed after the plan was created")
            if not path.is_file():
                raise FileNotFoundError("file no longer exists")
            current_hash = sha256_file(path)
            if current_hash != item.image.content_hash:
                raise ValueError("file content changed after the plan was created")
            if item.retained_copies and not any(
                _still_matches(copy, item.image.content_hash) for copy in item.retained_copies
            ):
                raise ValueError("no identical retained copy is still available")
            if decisions.get(item.image) != "delete":
                raise ValueError("file is no longer marked for removal")
            trash(str(path))
        except Exception as error:
            message = str(error)
            failed.append((path, message))
            outcome = "failed"
        else:
            trashed.append(path)
            outcome = "trashed"
            message = None
        with connect_database(database.path) as connection:
            connection.execute(
                """
                UPDATE deletion_operation_items
                SET outcome = ?, message = ?
                WHERE operation_id = ? AND absolute_path = ?
                """,
                (outcome, message, operation_id, str(path)),
            )
            if outcome == "trashed":
                connection.execute(
                    """
                    DELETE FROM file_decisions
                    WHERE absolute_path = ? AND content_hash = ? AND decision = 'delete'
                    """,
                    (str(path), item.image.content_hash),
                )

    status = "completed" if not failed else "partial" if trashed else "failed"
    with connect_database(database.path) as connection:
        connection.execute(
            "UPDATE deletion_operations SET status = ? WHERE id = ?",
            (status, operation_id),
        )
    return TrashResult(
        operation_id=operation_id,
        trashed=tuple(trashed),
        failed=tuple(failed),
    )

