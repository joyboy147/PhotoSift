#!/usr/bin/env python3
"""Create a temporary synthetic collection and benchmark bounded scanning."""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from PIL import Image

from smart_cleanup.benchmark import benchmark_scan


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--images", type=int, default=1_000)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--iterations", type=int, default=3)
    arguments = parser.parse_args()
    if arguments.images < 1:
        parser.error("--images must be at least 1")

    with tempfile.TemporaryDirectory(prefix="photosift-benchmark-") as directory:
        root = Path(directory)
        for index in range(arguments.images):
            folder = root / f"album-{index % 20:02d}"
            folder.mkdir(exist_ok=True)
            colour = (index % 256, (index * 7) % 256, (index * 13) % 256)
            Image.new("RGB", (64, 48), colour).save(folder / f"image-{index:06d}.png")
        result = benchmark_scan(
            root,
            workers=arguments.workers,
            iterations=arguments.iterations,
        )
        print(json.dumps(result.as_dict(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
