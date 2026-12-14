"""Tiered OCR: local OCR FIRST, VLM only as escalation. Never VLM-direct.

Industry-standard shape (enforced for every page/picture fallback):
  Tier 1 — Tesseract (local, free, milliseconds per page) runs FIRST on
           every image routed to a fallback processor.
  Tier 2 — the VLM escalates ONLY when Tier-1 output is missing/poor
           (too little text, or mostly non-textual characters) — the cases
           where classical OCR fails: handwriting, stamps, complex layouts.

Both router seams (``ocr_processor`` for OCR_RETRY pages and
``vision_processor`` for VISION_REVIEW pages/pictures) are built through
``build_fallback_processors`` so neither path can call the VLM directly:
the VLM callable is only ever invoked inside the tiered wrapper after an
OCR attempt has produced poor output (or OCR is unavailable, which is
itself logged loudly at build time so operators install the binary).

Graceful degradation: when pytesseract or the tesseract binary is not
installed, ``build_fallback_processors`` still returns tiered callables
whose Tier-1 attempt yields "" and therefore escalates — functionally the
old VLM behaviour, but through the OCR-first flow, and it upgrades to
free local OCR automatically once tesseract is installed. When no VLM is
configured either, the tiered callables are pure OCR (no VLM exists to
escalate to). ``(None, None)`` is returned only when neither OCR nor VLM
is available.
"""

from __future__ import annotations

import inspect
import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

logger = logging.getLogger("app.ocr.tiered")

# Serialises tesseract subprocess calls when a custom binary path is set,
# because pytesseract's binary path is process-global state.
_TESSERACT_LOCK = threading.Lock()


def text_quality(text: str, *, min_chars: int, min_alpha_ratio: float) -> bool:
    """Cheap deterministic OCR-quality check.

    Returns True when the transcription plausibly captures real document
    text: enough characters, and the majority of them alphanumeric
    (classical OCR failures — handwriting, heavy stamps — produce short
    or garbled output dominated by punctuation). The alphanumeric test is
    Unicode-aware (``str.isalnum``) so Indic/CJK/Arabic OCR output is not
    misjudged as garbage the way an ASCII-only check would.
    """
    stripped = (text or "").strip()
    if len(stripped) < min_chars:
        return False
    good = sum(1 for ch in stripped if ch.isalnum() or ch.isspace())
    alpha_ratio = good / max(len(stripped), 1)
    return alpha_ratio >= min_alpha_ratio


class TesseractOcr:
    """Thin wrapper over the local tesseract binary."""

    def __init__(self, tesseract_cmd: str | None = None) -> None:
        import pytesseract  # imported lazily so a missing package degrades gracefully

        if tesseract_cmd:
            pytesseract.pytesseract.tesseract_cmd = tesseract_cmd
        self._pytesseract = pytesseract
        self._custom_cmd = bool(tesseract_cmd)

    def probe(self) -> str:
        """Actually verify the binary exists/runs (returns its version)."""
        with _TESSERACT_LOCK:
            return self._pytesseract.get_tesseract_version()

    def ocr(self, image_path: Path) -> str:
        if self._custom_cmd:
            with _TESSERACT_LOCK:
                return self._pytesseract.image_to_string(str(image_path)) or ""
        return self._pytesseract.image_to_string(str(image_path)) or ""


def _probe_tesseract(settings: Any) -> TesseractOcr | None:
    """Build + really probe a TesseractOcr, or None when unavailable."""
    provider_name = (getattr(settings, "ocr_provider", "") or "").strip().lower()
    if provider_name not in {"tesseract", "auto"}:
        return None
    try:
        import pytesseract  # noqa: F401 — availability probe
    except ImportError:
        logger.warning(
            "OCR_PROVIDER=tesseract but pytesseract is not installed; "
            "OCR tier will escalate every page to the VLM. "
            "Install with: pip install pytesseract (and the tesseract binary)."
        )
        return None
    cmd = (getattr(settings, "tesseract_cmd", "") or "").strip()
    try:
        # Only an EXPLICIT binary path mutates pytesseract's process-global
        # command (and then every call takes _TESSERACT_LOCK). With no
        # explicit path, rely on pytesseract's default PATH resolution:
        # the probe below still verifies the binary really runs, and the
        # router's parallel workers keep working (no global lock).
        tesseract = TesseractOcr(cmd or None)
        version = str(tesseract.probe())  # real probe, not a discarded attribute
        logger.info("Tesseract OCR tier ready (version: %s)", version)
        return tesseract
    except Exception as exc:  # noqa: BLE001 — degrade to escalation-only tier
        logger.warning(
            "Tesseract unavailable (%s); OCR tier will escalate every page "
            "to the VLM. Install the tesseract binary and/or set TESSERACT_CMD.", exc,
        )
        return None


def _make_tiered_processor(
    tesseract: Any,
    vlm_callable: Callable[[Path], str] | None,
    *,
    min_chars: int,
    min_alpha_ratio: float,
    escalate: bool,
) -> Callable[[Path], str]:
    """Wrap a VLM callable so it runs ONLY after a poor Tier-1 OCR attempt."""

    def tiered_processor(image_path: Path) -> str:
        image_path = Path(image_path)
        ocr_text = ""
        if tesseract is not None:
            try:
                ocr_text = tesseract.ocr(image_path) or ""
            except Exception as exc:  # noqa: BLE001 — escalate below
                logger.warning("Tesseract OCR failed (%s); escalating to VLM", exc)
                ocr_text = ""

        if text_quality(ocr_text, min_chars=min_chars, min_alpha_ratio=min_alpha_ratio):
            return ocr_text

        if not escalate or vlm_callable is None:
            return ocr_text  # poor, but real OCR text beats nothing

        try:
            vlm_text = vlm_callable(image_path)
        except Exception as exc:  # noqa: BLE001 — both tiers failed; keep OCR
            logger.warning("VLM escalation failed (%s); using tesseract output", exc)
            return ocr_text
        if vlm_text and (
            text_quality(vlm_text, min_chars=min_chars, min_alpha_ratio=min_alpha_ratio)
            or len(vlm_text.strip()) > len(ocr_text.strip())
        ):
            return vlm_text
        return ocr_text or vlm_text or ""

    return tiered_processor


def _describe_with_action(provider: Any, image_path: Path, prompt: str, action: str) -> str:
    """Call describe_image with an explicit action when it accepts one."""
    try:
        params = inspect.signature(provider.describe_image).parameters
        accepts_action = "action" in params or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
    except (TypeError, ValueError):
        accepts_action = False
    if accepts_action:
        return provider.describe_image(Path(image_path), prompt, action=action)
    return provider.describe_image(Path(image_path), prompt)


def _call_provider_vlm(provider: Any, image_path: Path, kind: str) -> str:
    """Invoke a provider's VLM seam (escalation only; see module docstring)."""
    if hasattr(provider, "describe_image"):
        if kind == "ocr":
            return _describe_with_action(provider, Path(image_path), _ocr_prompt(), "ocr_retry")
        return _describe_with_action(provider, Path(image_path), _vision_prompt(), "vision_review")
    method = provider.ocr_processor if kind == "ocr" else provider.vision_processor
    return method(Path(image_path))


def build_fallback_processors(
    vision_provider: Any,
    settings: Any,
) -> tuple[Callable[[Path], str] | None, Callable[[Path], str] | None]:
    """Build (ocr_processor, vision_processor) — both OCR-first, VLM-escalation-only.

    Returns:
      - tiered callables when either tesseract or a VLM provider exists,
      - ``(None, None)`` only when neither is available (router then queues
        manual-review pending actions).
    """
    if settings is None:
        from types import SimpleNamespace

        settings = SimpleNamespace(
            ocr_provider="tesseract",
            tesseract_cmd="",
            ocr_min_chars=40,
            ocr_min_alpha_ratio=0.55,
            ocr_escalate_to_vlm=True,
        )

    tesseract = _probe_tesseract(settings)

    vlm_ocr: Callable[[Path], str] | None = None
    vlm_vision: Callable[[Path], str] | None = None
    if vision_provider is not None:
        # Bind via helpers that attach an explicit action for metrics.
        # (The VLM callables themselves are only invoked by the tiered
        # wrapper after a poor OCR attempt — never directly by the router.)
        def _vlm_ocr(image_path: Path, _p=vision_provider) -> str:
            return _call_provider_vlm(_p, Path(image_path), "ocr")

        def _vlm_vision(image_path: Path, _p=vision_provider) -> str:
            return _call_provider_vlm(_p, Path(image_path), "vision")

        vlm_ocr = _vlm_ocr
        vlm_vision = _vlm_vision

    if tesseract is None and vision_provider is None:
        return None, None

    min_chars = int(getattr(settings, "ocr_min_chars", 40) or 40)
    min_alpha_ratio = float(getattr(settings, "ocr_min_alpha_ratio", 0.55))
    escalate = bool(getattr(settings, "ocr_escalate_to_vlm", True))

    ocr_processor = _make_tiered_processor(
        tesseract, vlm_ocr,
        min_chars=min_chars, min_alpha_ratio=min_alpha_ratio, escalate=escalate,
    )
    vision_processor = _make_tiered_processor(
        tesseract, vlm_vision,
        min_chars=min_chars, min_alpha_ratio=min_alpha_ratio, escalate=escalate,
    )
    return ocr_processor, vision_processor


def _ocr_prompt() -> str:
    from document_service.intelligence.routing.vision_providers import OCR_PROMPT

    return OCR_PROMPT


def _vision_prompt() -> str:
    from document_service.intelligence.routing.vision_providers import VISION_PROMPT

    return VISION_PROMPT


def build_ocr_processor(
    vision_provider: Any,  # BaseVisionProvider | None
    settings: Any,
) -> Callable[[Path], str] | None:
    """Legacy single-processor builder; now always OCR-first (see module docstring)."""
    ocr_processor, _vision = build_fallback_processors(vision_provider, settings)
    return ocr_processor
