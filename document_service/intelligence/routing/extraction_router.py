"""Choose selective fallbacks after the first Docling conversion."""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from document_service.intelligence.classification.page_classifier import (
    DocumentClassification,
    PageProcessingDecision,
)
from document_service.intelligence.extraction.csv_parser import CSVParser, CSVParseResult
from document_service.intelligence.extraction.text_parser import TextParser, TextParseResult

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class FallbackOutput:
    page_no: int | None
    kind: str
    text: str
    source_asset: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ExtractionRoutingResult:
    """Routing plan and any content supplied by configured fallbacks."""

    file_extension: str
    fallback_outputs: list[FallbackOutput] = field(default_factory=list)
    pending_actions: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    csv_data: CSVParseResult | None = None
    text_data: TextParseResult | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_extension": self.file_extension,
            "fallback_outputs": [asdict(v) for v in self.fallback_outputs],
            "pending_actions": self.pending_actions,
            "warnings": self.warnings,
            "csv_data": ({
                "source_file": self.csv_data.source_file,
                "row_count": self.csv_data.row_count,
                "column_count": self.csv_data.column_count,
                "delimiter": self.csv_data.delimiter,
                "encoding": self.csv_data.encoding,
                "warnings": self.csv_data.warnings,
            } if self.csv_data else None),
            "text_data": ({
                "encoding": self.text_data.encoding,
                "block_count": len(self.text_data.blocks),
                "character_count": len(self.text_data.full_text),
            } if self.text_data else None),
        }


class ExtractionRouter:
    """Coordinate optional OCR/VLM fallback processors without owning them.

    Docling remains the primary parser. Optional processors are injected as
    callables so DocuSama is not tied to one OCR or VLM vendor. In
    production both processors are OCR-first tiered callables built by
    ``build_fallback_processors`` — the VLM is invoked only as an escalation
    after a poor OCR attempt, never directly by this router.

    OCR callable signature: ``ocr_processor(image_path: Path) -> str``
    Vision callable signature: ``vision_processor(image_path: Path) -> str``
    """

    def __init__(
        self,
        text_parser: TextParser | None = None,
        csv_parser: CSVParser | None = None,
        ocr_processor: Callable[[Path], str] | None = None,
        vision_processor: Callable[[Path], str] | None = None,
        vision_provider: Any | None = None,
        parallel_workers: int = 1,
        max_page_calls: int | None = None,
        max_picture_calls: int = 10,
    ) -> None:
        self.text_parser = text_parser or TextParser()
        self.csv_parser = csv_parser or CSVParser()
        self.ocr_processor = ocr_processor
        self.vision_processor = vision_processor
        # Explicit provider reference for per-call metrics attribution.
        # Falls back (for legacy wiring) to a bound processor's __self__.
        self.vision_provider = (
            vision_provider
            or getattr(ocr_processor, "__self__", None)
            or getattr(vision_processor, "__self__", None)
        )
        self.parallel_workers = max(1, int(parallel_workers or 1))
        self.max_page_calls = (
            max(0, int(max_page_calls)) if max_page_calls is not None else None
        )
        self.max_picture_calls = max(0, int(max_picture_calls))

    def _run_processor_tasks(self, tasks: list[tuple[Any, Path]]) -> list[tuple[str | None, Exception | None]]:
        """Run (processor, image_path) tasks, preserving submission order.

        Processors are network/subprocess-bound (tiered OCR -> VLM
        escalation), so a bounded thread pool is safe once providers use
        per-thread sessions. Results align 1:1 with ``tasks``.
        """
        if not tasks:
            return []

        def _call(task):
            processor, image_path = task
            try:
                return processor(image_path), None
            except Exception as exc:  # noqa: BLE001 — surfaced by caller as warning
                return None, exc

        if self.parallel_workers > 1 and len(tasks) > 1:
            with ThreadPoolExecutor(max_workers=self.parallel_workers) as pool:
                return list(pool.map(_call, tasks))
        return [_call(task) for task in tasks]

    def route(
        self,
        source_path: Path | str,
        classification: DocumentClassification,
        image_result: Any | None = None,
        docling_document: Any | None = None,
    ) -> ExtractionRoutingResult:
        path = Path(source_path)
        extension = path.suffix.lower()
        result = ExtractionRoutingResult(file_extension=extension)

        # Text/Markdown source parsing is used as an exact-content fallback
        # and for auditing Docling's output. Docling remains the main parse.
        if extension in {".txt", ".md", ".markdown"}:
            result.text_data = self.text_parser.parse(path)
            has_docling_text = bool(getattr(docling_document, "texts", None))
            if not has_docling_text and result.text_data.full_text.strip():
                for block in result.text_data.blocks:
                    result.fallback_outputs.append(FallbackOutput(
                        page_no=None,
                        kind=block.block_type,
                        text=block.text,
                        metadata={
                            "line_start": block.line_start,
                            "line_end": block.line_end,
                            "heading_level": block.heading_level,
                            "source": "text_parser_fallback",
                        },
                    ))

        elif extension == ".csv":
            result.csv_data = self.csv_parser.parse(path)
            has_docling_table = bool(getattr(docling_document, "tables", None))
            if not has_docling_table and result.csv_data.headers:
                result.warnings.append(
                    "Docling produced no table; exact CSV rows are available from CSVParser fallback."
                )

        # Execute only requested page-level fallbacks.
        asset_by_page: dict[int, Path] = {}
        if image_result is not None:
            root = Path(image_result.output_directory)
            for asset in image_result.assets:
                if asset.asset_type == "page":
                    for page_no in asset.page_numbers:
                        asset_by_page[page_no] = root / asset.relative_path

        # Office/HTML documents may contain standalone figures without a
        # stable PDF-style page image. Route their picture assets individually,
        # capped: a DOCX with dozens of decorative images must not trigger
        # dozens of external VLM calls (cost + sending business imagery to a
        # third-party API). Overflow becomes manual-review pending actions.
        MAX_PICTURE_VISION_CALLS = self.max_picture_calls
        page_based = path.suffix.lower() in {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
        if not page_based and image_result is not None:
            picture_tasks: list[tuple[Any, Path, Any]] = []
            for asset in image_result.assets:
                if asset.asset_type != "picture":
                    continue
                image_path = Path(image_result.output_directory) / asset.relative_path
                page_no = asset.page_numbers[0] if asset.page_numbers else None
                if self.vision_processor is None:
                    result.pending_actions.append({
                        "page_no": page_no,
                        "asset_id": asset.asset_id,
                        "action": "vision_review",
                        "status": "processor_not_configured",
                        "image_path": str(image_path),
                    })
                    continue
                if len(picture_tasks) >= MAX_PICTURE_VISION_CALLS:
                    result.pending_actions.append({
                        "page_no": page_no,
                        "asset_id": asset.asset_id,
                        "action": "vision_review",
                        "status": "call_budget_exhausted",
                        "image_path": str(image_path),
                        "reasons": [f"Picture vision-call budget ({MAX_PICTURE_VISION_CALLS}) exhausted; queued for manual review."],
                    })
                    continue
                picture_tasks.append((asset, image_path, page_no))

            picture_results = self._run_processor_tasks(
                [(self.vision_processor, image_path) for _asset, image_path, _page_no in picture_tasks]
            )
            for (asset, image_path, page_no), (description, exc) in zip(picture_tasks, picture_results, strict=True):
                if exc is not None:
                    logger.error(
                        "Picture visual processing failed for %s: %s",
                        asset.asset_id, exc,
                        exc_info=(type(exc), exc, exc.__traceback__),
                    )
                    result.warnings.append(f"Picture {asset.asset_id}: vision processing failed: {exc}")
                elif description and description.strip():
                    result.fallback_outputs.append(FallbackOutput(
                        page_no=page_no,
                        kind="vision_description",
                        text=description.strip(),
                        source_asset=str(image_path),
                        metadata={"fallback_processor": "vision_review", "asset_id": asset.asset_id},
                    ))

        # Plan first (deterministic budget accounting), then execute the
        # OCR-first processors — possibly in parallel, order preserved.
        page_tasks: list[tuple[Any, Any, Path, str]] = []
        for page in classification.classifications:
            if page.decision == PageProcessingDecision.NORMAL:
                continue

            if page.decision == PageProcessingDecision.MANUAL_REVIEW:
                result.pending_actions.append({
                    "page_no": page.page_no,
                    "action": "manual_review",
                    "reasons": page.reasons,
                })
                continue

            image_path = asset_by_page.get(page.page_no)
            processor = (
                self.ocr_processor
                if page.decision == PageProcessingDecision.OCR_RETRY
                else self.vision_processor
            )
            action = page.decision.value

            if image_path is None or not image_path.is_file():
                result.pending_actions.append({
                    "page_no": page.page_no,
                    "action": action,
                    "status": "missing_page_image",
                    "reasons": page.reasons,
                })
                result.warnings.append(
                    f"Page {page.page_no}: {action} requested but page image is unavailable."
                )
                continue

            if processor is None:
                result.pending_actions.append({
                    "page_no": page.page_no,
                    "action": action,
                    "status": "processor_not_configured",
                    "image_path": str(image_path),
                    "reasons": page.reasons,
                })
                continue

            if self.max_page_calls is not None and len(page_tasks) >= self.max_page_calls:
                result.pending_actions.append({
                    "page_no": page.page_no,
                    "action": action,
                    "status": "call_budget_exhausted",
                    "image_path": str(image_path),
                    "reasons": [f"Page fallback-call budget ({self.max_page_calls}) exhausted; queued for manual review."],
                })
                continue

            page_tasks.append((page, processor, image_path, action))

        page_results = self._run_processor_tasks(
            [(processor, image_path) for _page, processor, image_path, _action in page_tasks]
        )
        for (page, _processor, image_path, action), (output_text, exc) in zip(page_tasks, page_results, strict=True):
            if exc is not None:
                logger.error(
                    "Fallback processing failed on page %s: %s",
                    page.page_no, exc,
                    exc_info=(type(exc), exc, exc.__traceback__),
                )
                result.warnings.append(
                    f"Page {page.page_no}: {action} processor failed: {exc}"
                )
            elif output_text and output_text.strip():
                result.fallback_outputs.append(FallbackOutput(
                    page_no=page.page_no,
                    kind="ocr_text" if action == "ocr_retry" else "vision_description",
                    text=output_text.strip(),
                    source_asset=str(image_path),
                    metadata={"fallback_processor": action},
                ))
            else:
                result.warnings.append(
                    f"Page {page.page_no}: {action} processor returned empty output."
                )

        return result
