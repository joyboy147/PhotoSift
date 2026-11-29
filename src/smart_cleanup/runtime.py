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
    max_inference_edge: int
    execution_device: str
    opencv_version: str | None
    numpy_version: str | None

    def as_dict(self) -> dict[str, str | int | None]:
        return asdict(self)


def _package_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def recommended_profile() -> RuntimeProfile:
    """Return conservative defaults suitable for ordinary laptops.

    Face inference is CPU-first. A small worker bound avoids saturating the
    computer or multiplying model memory use on machines with many cores.
    """
    logical_cpus = os.cpu_count() or 1
    workers = max(1, min(4, logical_cpus // 2))
    return RuntimeProfile(
        processor=platform.processor() or platform.machine() or "unknown",
        logical_cpus=logical_cpus,
        inference_workers=workers,
        max_inference_edge=1280,
        execution_device="cpu",
        opencv_version=_package_version("opencv-python-headless"),
        numpy_version=_package_version("numpy"),
    )

