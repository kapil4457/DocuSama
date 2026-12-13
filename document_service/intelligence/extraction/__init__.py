"""Extraction package.

Heavyweight members (Docling, PIL-backed image processing) are imported
lazily via module ``__getattr__`` so lightweight parsers (text/csv) stay
usable without docling installed.
"""

from .base import BaseDocumentParser, DocumentExtractionError, ExtractionResult

__all__ = [
    "BaseDocumentParser",
    "DocumentExtractionError",
    "ExtractionResult",
    "DoclingParser",
    "ImageProcessor",
    "ImageProcessingResult",
]


def __getattr__(name):
    if name == "DoclingParser":
        from .docling_parser import DoclingParser

        return DoclingParser
    if name in ("ImageProcessor", "ImageProcessingResult"):
        from . import image_processor as _ip

        return getattr(_ip, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
