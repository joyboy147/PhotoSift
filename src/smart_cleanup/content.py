from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from smart_cleanup.image_io import decode_opencv_image


@dataclass(frozen=True, slots=True)
class ContentSignals:
    text_region_count: int
    text_area_ratio: float
    white_ratio: float
    mean_text_score: float
    likely_text_graphic: bool
    document_risk: bool


VisualType = Literal[
    "photo_like", "document_like", "forwarded_graphic", "uncertain"
]


def plausible_text_layout(region_count: int, text_area_ratio: float) -> bool:
    """Reject dense clouds of tiny OCR boxes commonly caused by photo texture."""
    if region_count <= 0:
        return False
    average_region_area = text_area_ratio / region_count
    return region_count <= 30 or average_region_area >= 0.003


def classify_visual_type(signals: ContentSignals | None) -> VisualType:
    """Describe visual structure without claiming to know personal value."""
    if signals is None:
        return "uncertain"
    if signals.likely_text_graphic:
        return "forwarded_graphic"
    if signals.document_risk:
        return "document_like"
    # Borderline OCR is not strong enough to call a document or disposable
    # graphic. A single tiny timestamp, watermark, or sign remains photo-like.
    if signals.mean_text_score >= 0.60 and (
        signals.text_region_count >= 2 or signals.text_area_ratio >= 0.04
    ):
        return "uncertain"
    return "photo_like"


class ContentEngine(Protocol):
    @property
    def model_key(self) -> str: ...

    def analyse(self, image_path: str | Path) -> ContentSignals: ...


class OpenCvTextGraphicEngine:
    """CPU-only text-layout analysis for quote and meme recommendations."""

    def __init__(
        self,
        model_path: str | Path,
        *,
        input_size: int = 736,
        binary_threshold: float = 0.3,
        polygon_threshold: float = 0.5,
        dnn_backend: int | None = None,
        dnn_target: int | None = None,
        runtime_label: str = "cpu",
    ) -> None:
        self.model_path = Path(model_path).expanduser().resolve()
        if not self.model_path.is_file():
            raise FileNotFoundError(f"text model does not exist: {self.model_path}")
        try:
            import cv2
            import numpy as np
        except ImportError as error:
            raise RuntimeError("OpenCV and NumPy are required for text analysis") from error
        self._cv2 = cv2
        self._np = np
        self._input_size = input_size
        network = cv2.dnn.readNet(str(self.model_path))
        if dnn_backend is not None and dnn_target is not None:
            network.setPreferableBackend(dnn_backend)
            network.setPreferableTarget(dnn_target)
        self._model = cv2.dnn_TextDetectionModel_DB(network)
        self._model.setBinaryThreshold(binary_threshold)
        self._model.setPolygonThreshold(polygon_threshold)
        self._model.setUnclipRatio(2.0)
        self._model.setMaxCandidates(200)
        self._model.setInputSize((input_size, input_size))
        self._model.setInputMean((123.675, 116.28, 103.53))
        self._model.setInputScale(
            1.0 / 255.0 / np.array([0.229, 0.224, 0.225])
        )
        digest = hashlib.sha256(self.model_path.read_bytes())
        settings = (
            f"size={input_size};binary={binary_threshold};"
            f"polygon={polygon_threshold};classifier=visual-v7;opencv={cv2.__version__}"
        )
        if runtime_label not in {"cpu", "opencv-cpu"}:
            settings += f";runtime={runtime_label}"
        digest.update(settings.encode())
        self._model_key = f"opencv-ppocr-text:{digest.hexdigest()}"

    @property
    def model_key(self) -> str:
        return self._model_key

    def analyse(self, image_path: str | Path) -> ContentSignals:
        image = decode_opencv_image(self._cv2, self._np, image_path)
        return self.analyse_image(image)

    def analyse_image(self, image: object) -> ContentSignals:
        """Analyse an already-decoded BGR image for shared CPU pipelines."""
        cv2 = self._cv2
        np = self._np
        resized = cv2.resize(image, (self._input_size, self._input_size))
        boxes, scores = self._model.detect(resized)
        region_count = len(boxes)
        image_area = float(self._input_size * self._input_size)
        text_area = sum(
            abs(cv2.contourArea(np.asarray(box, dtype=np.float32))) for box in boxes
        )
        text_area_ratio = min(1.0, text_area / image_area)
        mean_score = float(np.mean(scores)) if len(scores) else 0.0
        white_ratio = float(np.mean(np.all(resized >= 235, axis=2)))
        gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)
        light_background_ratio = float(np.mean(gray >= 205))
        lines = []
        for box in boxes:
            points = np.asarray(box, dtype=np.float32)
            width, height = np.ptp(points, axis=0)
            if height > 0 and width >= 2 * height:
                center_x = (points[:, 0].min() + points[:, 0].max()) / 2
                lines.append((center_x / self._input_size, width / self._input_size, height / self._input_size))
        line_regions = len(lines)

        # Dense textures, railings, frames, leaves, and patterned clothing can
        # produce dozens of tiny OCR candidates. Do not treat that evidence as
        # a forwarded graphic unless the candidates occupy plausible text-sized
        # regions. Light document-like pages remain Review via document_risk.
        enough_text = (
            line_regions >= 3 and text_area_ratio >= 0.025
        ) and mean_score >= 0.78 and plausible_text_layout(
            region_count, text_area_ratio
        )
        # Display text can be centered on a plain card or placed over artwork.
        # Dense pages must still go through the document rule.
        display_layout = False
        if enough_text and 4 <= line_regions <= region_count <= 12:
            centers, widths, heights = np.asarray(lines).T
            large_text = (widths >= 0.28) & (heights >= 0.045)
            multiple_large_lines = np.count_nonzero(large_text) >= 4
            centered = np.mean(np.abs(centers - 0.5) <= 0.08) >= 0.8
            # Strong color only counts as supporting evidence for artwork.
            color_span = np.ptp(resized, axis=2)
            colorful_artwork = np.mean(color_span >= 65) >= 0.15
            display_layout = multiple_large_lines and (
                (centered and np.median(widths) >= 0.38)
                or (colorful_artwork and np.mean(large_text) >= 0.6)
            )
        dense_small_text = (
            line_regions >= 16 and np.median(np.asarray(lines)[:, 2]) <= 0.045
        )
        # Display typography can outweigh a bright background. A dense stack
        # of small lines still counts as page evidence on colored backgrounds.
        document_risk = mean_score >= 0.70 and (
            # Notes, receipts, forms, certificates and white/light slides.
            (
                light_background_ratio >= 0.55
                and region_count >= 3
                and text_area_ratio >= 0.025
            )
            # Dense slides, boards and article-like layouts on other colours.
            or (region_count >= 7 and text_area_ratio >= 0.09)
            # A photographed page can have a darker background outside the paper.
            or (light_background_ratio >= 0.25 and line_regions >= 5)
            or dense_small_text
        ) and (not display_layout or dense_small_text)
        return ContentSignals(
            text_region_count=region_count,
            text_area_ratio=text_area_ratio,
            white_ratio=white_ratio,
            mean_text_score=mean_score,
            # The visual label helps batch review; document risk still blocks
            # text-based Deletion when both signals are present.
            likely_text_graphic=enough_text and (not document_risk or display_layout),
            document_risk=document_risk,
        )

