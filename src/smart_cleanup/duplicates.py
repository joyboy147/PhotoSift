from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from smart_cleanup.models import DuplicateGroup, ImageRecord


def find_exact_duplicates(images: Iterable[ImageRecord]) -> tuple[DuplicateGroup, ...]:
    by_hash: dict[str, list[ImageRecord]] = defaultdict(list)
    for image in images:
        by_hash[image.content_hash].append(image)

    groups = [
        DuplicateGroup(
            content_hash=content_hash,
            files=tuple(sorted(files, key=lambda item: str(item.path))),
        )
        for content_hash, files in by_hash.items()
        if len(files) > 1
    ]
    return tuple(sorted(groups, key=lambda group: group.content_hash))

