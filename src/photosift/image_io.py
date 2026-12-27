from __future__ import annotations

from pathlib import Path
from typing import Any


def decode_opencv_image(cv2: Any, np: Any, image_path: str | Path) -> Any:
    """Decode an image without relying on OpenCV's Unicode-sensitive imread."""
    path = Path(image_path)
    try:
        encoded = np.fromfile(path, dtype=np.uint8)
    except OSError as error:
        raise ValueError(f"could not read image: {path}") from error
    if encoded.size == 0:
        raise ValueError(f"image is empty: {path}")
    image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"could not decode image: {path}")
    return image
