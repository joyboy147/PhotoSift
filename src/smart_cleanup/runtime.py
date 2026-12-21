from __future__ import annotations

import os
import platform
from dataclasses import asdict, dataclass
from importlib import metadata


@dataclass(frozen=True, slots=True)
class RuntimeProfile:
    processor: str
    logical_cpus: int
    inference_workers: int
    scan_workers: int
    max_in_flight_files: int
    max_inference_edge: int
    execution_device: str
    opencv_version: str | None
    numpy_version: str | None
    available_backends: tuple[str, ...]
    available_memory_bytes: int | None
    memory_tier: str

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def _package_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def _available_memory_bytes() -> int | None:
    try:
        page_size = os.sysconf("SC_PAGE_SIZE")
        available_pages = os.sysconf("SC_AVPHYS_PAGES")
    except (AttributeError, OSError, ValueError):
        return None
    return int(page_size * available_pages)


def recommended_profile() -> RuntimeProfile:
    """Return conservative defaults suitable for ordinary laptops.

    Face inference is CPU-first. A small worker bound avoids saturating the
    computer or multiplying model memory use on machines with many cores.
    """
    logical_cpus = os.cpu_count() or 1
    available_memory = _available_memory_bytes()
    if available_memory is not None and available_memory < 2 * 1024**3:
        memory_tier = "low"
        worker_limit = 1
    elif available_memory is not None and available_memory < 4 * 1024**3:
        memory_tier = "constrained"
        worker_limit = 2
    else:
        memory_tier = "normal"
        worker_limit = 4
    workers = max(1, min(worker_limit, logical_cpus // 2))
    # Four validation/hash workers is a safer default for slow disks than the
    # previous cap of eight; users can still override it in benchmarks.
    scan_workers = max(1, min(worker_limit, logical_cpus // 2))
    from smart_cleanup.backends import available_backends

    backends = tuple(
        item.backend_id for item in available_backends() if item.available
    )
    return RuntimeProfile(
        processor=platform.processor() or platform.machine() or "unknown",
        logical_cpus=logical_cpus,
        inference_workers=workers,
        scan_workers=scan_workers,
        max_in_flight_files=max(2, scan_workers * 2),
        max_inference_edge=1280,
        execution_device=(
            "gpu"
            if any(item.device == "gpu" and item.available for item in available_backends())
            else "cpu"
        ),
        opencv_version=_package_version("opencv-python-headless"),
        numpy_version=_package_version("numpy"),
        available_backends=backends,
        available_memory_bytes=available_memory,
        memory_tier=memory_tier,
    )

