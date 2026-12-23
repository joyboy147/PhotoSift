from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from smart_cleanup.service import AnalysisSummary, analyse_folder
from smart_cleanup.runtime import recommended_profile
from smart_cleanup.enrollment import EnrollmentSummary, enroll_reference_folder
from smart_cleanup.faces import DEFAULT_FACE_CONFIDENCE, OpenCvFaceEngine
from smart_cleanup.people_store import PeopleStore
from smart_cleanup.cleanup import CleanupSummary, analyse_cleanup_folder
from smart_cleanup.paths import DEFAULT_DETECTOR_MODEL, DEFAULT_RECOGNIZER_MODEL
from smart_cleanup.deletion import build_deletion_plan, record_dry_run
from smart_cleanup.content import OpenCvTextGraphicEngine
from smart_cleanup.paths import DEFAULT_TEXT_MODEL
from smart_cleanup.benchmark import benchmark_scan


DEFAULT_DATABASE = Path("photosift.sqlite3")


def _format_bytes(value: int) -> str:
    amount = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if amount < 1024 or unit == "TiB":
            return f"{amount:.1f} {unit}"
        amount /= 1024
    raise AssertionError("unreachable")


def _as_dict(summary: AnalysisSummary) -> dict[str, Any]:
    return {
        "scan_id": summary.scan_id,
        "root": str(summary.result.root),
        "role": summary.result.role,
        "image_count": len(summary.result.images),
        "failure_count": len(summary.result.failures),
        "total_bytes": summary.total_bytes,
        "recoverable_duplicate_bytes": summary.recoverable_duplicate_bytes,
        "duplicate_groups": [
            {
                "content_hash": group.content_hash,
                "recoverable_bytes": group.recoverable_bytes,
                "files": [str(image.path) for image in group.files],
            }
            for group in summary.duplicates
        ],
        "failures": [
            {"path": str(failure.path), "reason": failure.reason}
            for failure in summary.result.failures
        ],
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="photosift")
    commands = parser.add_subparsers(dest="command", required=True)

    scan = commands.add_parser("scan", help="scan a folder without modifying it")
    scan.add_argument("folder", type=Path)
    scan.add_argument(
        "--role", choices=("cleanup", "reference"), default="cleanup"
    )
    scan.add_argument(
        "--database",
        type=Path,
        default=DEFAULT_DATABASE,
        help="SQLite result path (default: ./photosift.sqlite3)",
    )
    scan.add_argument("--json", action="store_true", help="emit JSON")
    enroll = commands.add_parser(
        "enroll", help="detect and cluster people in a reference folder"
    )
    enroll.add_argument("folder", type=Path)
    enroll.add_argument(
        "--database", type=Path, default=DEFAULT_DATABASE
    )
    enroll.add_argument(
        "--detector-model",
        type=Path,
        default=DEFAULT_DETECTOR_MODEL,
    )
    enroll.add_argument(
        "--recognizer-model",
        type=Path,
        default=DEFAULT_RECOGNIZER_MODEL,
    )
    enroll.add_argument(
        "--similarity-threshold", type=float, default=0.45
    )
    enroll.add_argument("--face-threshold", type=float, default=DEFAULT_FACE_CONFIDENCE)
    enroll.add_argument("--min-face-size", type=int, default=16)
    enroll.add_argument("--json", action="store_true", help="emit JSON")
    clusters = commands.add_parser(
        "clusters", help="list or confirm clusters from the latest enrolment"
    )
    clusters.add_argument(
        "action", choices=("list", "protect", "ignore")
    )
    clusters.add_argument("cluster_ids", nargs="*")
    clusters.add_argument(
        "--database", type=Path, default=DEFAULT_DATABASE
    )
    clusters.add_argument("--run-id", type=int)
    clusters.add_argument(
        "--label", help="optional label when protecting one or more clusters"
    )
    clusters.add_argument("--json", action="store_true", help="emit JSON")
    cleanup = commands.add_parser(
        "cleanup", help="match a cleanup folder against protected people"
    )
    cleanup.add_argument("folder", type=Path)
    cleanup.add_argument(
        "--database", type=Path, default=DEFAULT_DATABASE
    )
    cleanup.add_argument(
        "--detector-model",
        type=Path,
        default=DEFAULT_DETECTOR_MODEL,
    )
    cleanup.add_argument(
        "--recognizer-model",
        type=Path,
        default=DEFAULT_RECOGNIZER_MODEL,
    )
    cleanup.add_argument("--match-threshold", type=float, default=0.45)
    cleanup.add_argument("--face-threshold", type=float, default=DEFAULT_FACE_CONFIDENCE)
    cleanup.add_argument("--min-face-size", type=int, default=16)
    cleanup.add_argument("--text-model", type=Path, default=DEFAULT_TEXT_MODEL)
    cleanup.add_argument("--json", action="store_true", help="emit JSON")
    deletion_plan = commands.add_parser(
        "deletion-plan", help="audit selected files without deleting them"
    )
    deletion_plan.add_argument("folder", type=Path)
    deletion_plan.add_argument(
        "--database", type=Path, default=DEFAULT_DATABASE
    )
    deletion_plan.add_argument("--json", action="store_true", help="emit JSON")
    benchmark = commands.add_parser(
        "benchmark", help="measure bounded local scan throughput without modifying files"
    )
    benchmark.add_argument("folder", type=Path)
    benchmark.add_argument("--workers", type=int)
    benchmark.add_argument("--max-in-flight", type=int)
    benchmark.add_argument("--iterations", type=int, default=3)
    benchmark.add_argument("--json", action="store_true", help="emit JSON")
    commands.add_parser("doctor", help="show the CPU-first runtime configuration")
    return parser


def _enrollment_dict(summary: EnrollmentSummary) -> dict[str, Any]:
    return {
        "scan_id": summary.scan_id,
        "enrollment_run_id": summary.enrollment_run_id,
        "root": str(summary.result.root),
        "image_count": len(summary.result.images),
        "face_count": summary.face_count,
        "images_with_faces": summary.images_with_faces,
        "cluster_count": len(summary.clusters),
        "analysed_images": summary.analysed_images,
        "cached_images": summary.cached_images,
        "backend": summary.backend_id,
        "performance": None
        if summary.performance is None
        else summary.performance.as_dict(),
        "clusters": [
            {
                "cluster_id": cluster.cluster_id,
                "face_count": len(cluster.samples),
                "representative_image": str(cluster.representative.image.path),
                "members": [
                    {
                        "image": str(sample.image.path),
                        "face_index": sample.face_index,
                        "confidence": sample.observation.confidence,
                    }
                    for sample in cluster.samples
                ],
            }
            for cluster in summary.clusters
        ],
        "failures": [
            {"path": str(failure.path), "reason": failure.reason}
            for failure in summary.result.failures
        ],
    }


def _cleanup_dict(summary: CleanupSummary) -> dict[str, Any]:
    return {
        "scan_id": summary.scan_id,
        "cleanup_run_id": summary.cleanup_run_id,
        "root": str(summary.result.root),
        "image_count": len(summary.result.images),
        "important_count": summary.count("important"),
        "review_count": summary.count("review"),
        "suggested_for_deletion_count": summary.count("suggested_for_deletion"),
        "suggested_deletion_bytes": summary.suggested_deletion_bytes,
        "analysed_images": summary.analysed_images,
        "cached_images": summary.cached_images,
        "recommendations": [
            {
                "path": str(item.image.path),
                "category": item.category,
                "visual_type": item.visual_type,
                "size_bytes": item.image.size_bytes,
                "face_count": item.face_count,
                "face_boxes": [list(box) for box in item.face_boxes],
                "duplicate_of": None
                if item.duplicate_of is None
                else str(item.duplicate_of),
                "best_match": None
                if item.best_match is None
                else {
                    "person": item.best_match.cluster_id,
                    "similarity": item.best_match.similarity,
                    "confident": item.best_match.is_confident,
                },
                "reasons": list(item.reasons),
            }
            for item in summary.recommendations
        ],
        "failures": [
            {"path": str(item.path), "reason": item.reason}
            for item in summary.result.failures
        ],
    }


def main(argv: list[str] | None = None) -> int:
    arguments = _build_parser().parse_args(argv)
    if arguments.command == "doctor":
        print(json.dumps(recommended_profile().as_dict(), indent=2))
        return 0
    if arguments.command == "benchmark":
        profile = recommended_profile()
        workers = arguments.workers or profile.scan_workers
        try:
            result = benchmark_scan(
                arguments.folder,
                workers=workers,
                max_in_flight=arguments.max_in_flight,
                iterations=arguments.iterations,
            )
        except (FileNotFoundError, NotADirectoryError, PermissionError, ValueError) as error:
            print(f"Error: {error}")
            return 2
        data = result.as_dict()
        if arguments.json:
            print(json.dumps(data, indent=2))
        else:
            print(f"Folder: {result.folder}")
            print(f"Workers: {result.workers}")
            print(f"Bounded in-flight files: {result.max_in_flight}")
            print(f"Iterations: {len(result.runs)}")
            print(f"Median time: {result.median_seconds:.3f} seconds")
            print(
                "Observed throughput: "
                f"{result.slowest_images_per_second:.1f}-"
                f"{result.fastest_images_per_second:.1f} images/second "
                f"(median {result.median_images_per_second:.1f})"
            )
            print(f"Peak Python memory: {_format_bytes(result.peak_memory_bytes)}")
            if result.projected_10k_seconds is not None:
                assert result.projected_100k_seconds is not None
                print(
                    "Scan-only projection: "
                    f"10,000 images in {result.projected_10k_seconds:.1f}s; "
                    f"100,000 images in {result.projected_100k_seconds:.1f}s"
                )
            else:
                print("Scan-only projection unavailable: no valid images were measured.")
            print("Projections exclude face/text inference and file organization.")
        return 0
    if arguments.command == "clusters":
        store = PeopleStore(arguments.database)
        try:
            if arguments.action == "protect":
                person_id = store.protect_clusters(
                    arguments.cluster_ids,
                    run_id=arguments.run_id,
                    label=arguments.label,
                )
                print(f"Protected person #{person_id} created.")
            elif arguments.action == "ignore":
                store.ignore_clusters(
                    arguments.cluster_ids, run_id=arguments.run_id
                )
                print("Selected clusters marked ignored.")
            elif arguments.cluster_ids:
                raise ValueError("cluster IDs are not accepted with the list action")
        except ValueError as error:
            print(f"Error: {error}")
            return 2

        clusters = store.list_clusters(arguments.run_id)
        if arguments.json:
            print(
                json.dumps(
                    [
                        {
                            "run_id": item.run_id,
                            "cluster_id": item.cluster_id,
                            "representative_image": str(item.representative_path),
                            "face_count": item.face_count,
                            "decision": item.decision,
                            "person_id": item.person_id,
                            "person_label": item.person_label,
                        }
                        for item in clusters
                    ],
                    indent=2,
                )
            )
        else:
            if not clusters:
                print("No enrolment clusters found.")
            for item in clusters:
                state = item.decision or "review"
                person = f" -> person #{item.person_id}" if item.person_id else ""
                print(
                    f"{item.cluster_id}: {item.face_count} face(s), "
                    f"{state}{person}, {item.representative_path}"
                )
        return 0
    if arguments.command == "cleanup":
        try:
            engine = OpenCvFaceEngine(
                arguments.detector_model,
                arguments.recognizer_model,
                detection_threshold=arguments.face_threshold,
                min_face_size=arguments.min_face_size,
            )
            summary = analyse_cleanup_folder(
                arguments.folder,
                arguments.database,
                engine,
                match_threshold=arguments.match_threshold,
                content_engine=OpenCvTextGraphicEngine(arguments.text_model),
            )
        except (
            FileNotFoundError,
            NotADirectoryError,
            PermissionError,
            ValueError,
            RuntimeError,
        ) as error:
            print(f"Error: {error}")
            return 2
        data = _cleanup_dict(summary)
        if arguments.json:
            print(json.dumps(data, indent=2))
        else:
            print(f"Cleanup scan #{summary.cleanup_run_id}: {summary.result.root}")
            print(f"Images: {len(summary.result.images)}")
            print(f"Important: {summary.count('important')}")
            print(f"Review: {summary.count('review')}")
            print(
                "Deletion: "
                f"{summary.count('suggested_for_deletion')} "
                f"({_format_bytes(summary.suggested_deletion_bytes)})"
            )
            print(f"Newly analysed images: {summary.analysed_images}")
            print(f"Cached images: {summary.cached_images}")
            print(f"Backend: {summary.backend_id}")
            if summary.performance is not None:
                print(
                    f"Measured pipeline time: {summary.performance.total_seconds:.3f} seconds"
                )
            print("No files were moved or deleted.")
        return 0
    if arguments.command == "deletion-plan":
        try:
            plan = build_deletion_plan(arguments.folder, arguments.database)
            operation_id = record_dry_run(plan, arguments.database)
        except (FileNotFoundError, NotADirectoryError, PermissionError, ValueError) as error:
            print(f"Error: {error}")
            return 2
        data = {
            "operation_id": operation_id,
            "cleanup_root": str(plan.cleanup_root),
            "file_count": len(plan.items),
            "total_bytes": plan.total_bytes,
            "warning_count": plan.warning_count,
            "blocker_count": plan.blocker_count,
            "can_execute": plan.can_execute,
            "items": [
                {
                    "path": str(item.image.path),
                    "size_bytes": item.image.size_bytes,
                    "category": item.recommendation_category,
                    "issues": [
                        {"severity": issue.severity, "message": issue.message}
                        for issue in item.issues
                    ],
                }
                for item in plan.items
            ],
        }
        if arguments.json:
            print(json.dumps(data, indent=2))
        else:
            print(f"Dry-run operation #{operation_id}")
            print(f"Selected files: {len(plan.items)}")
            print(f"Selected size: {_format_bytes(plan.total_bytes)}")
            print(f"Warnings: {plan.warning_count}")
            print(f"Blockers: {plan.blocker_count}")
            print(f"Eligible for future trash action: {'yes' if plan.can_execute else 'no'}")
            print("Dry run only: no files were moved or deleted.")
        return 0
    if arguments.command == "enroll":
        try:
            engine = OpenCvFaceEngine(
                arguments.detector_model,
                arguments.recognizer_model,
                detection_threshold=arguments.face_threshold,
                min_face_size=arguments.min_face_size,
            )
            summary = enroll_reference_folder(
                arguments.folder,
                arguments.database,
                engine,
                similarity_threshold=arguments.similarity_threshold,
            )
        except (
            FileNotFoundError,
            NotADirectoryError,
            PermissionError,
            ValueError,
            RuntimeError,
        ) as error:
            print(f"Error: {error}")
            return 2

        data = _enrollment_dict(summary)
        if arguments.json:
            print(json.dumps(data, indent=2))
        else:
            print(f"Reference scan #{summary.scan_id}: {summary.result.root}")
            print(f"Images: {len(summary.result.images)}")
            print(f"Images with detected faces: {summary.images_with_faces}")
            print(f"Faces: {summary.face_count}")
            print(f"Anonymous person clusters: {len(summary.clusters)}")
            print(f"Newly analysed images: {summary.analysed_images}")
            print(f"Cached images: {summary.cached_images}")
            print("Review these clusters in the future confirmation interface.")
        return 0
    if arguments.command != "scan":
        raise AssertionError("unreachable")

    try:
        summary = analyse_folder(
            arguments.folder,
            arguments.database,
            role=arguments.role,
        )
    except (FileNotFoundError, NotADirectoryError, PermissionError) as error:
        print(f"Error: {error}")
        return 2

    if arguments.json:
        print(json.dumps(_as_dict(summary), indent=2))
        return 0

    print(f"Scan #{summary.scan_id}: {summary.result.root}")
    print(f"Role: {summary.result.role}")
    print(f"Images: {len(summary.result.images)} ({_format_bytes(summary.total_bytes)})")
    print(f"Unreadable/invalid: {len(summary.result.failures)}")
    print(f"Exact duplicate groups: {len(summary.duplicates)}")
    print(
        "Potential duplicate savings: "
        f"{_format_bytes(summary.recoverable_duplicate_bytes)}"
    )
    return 0

