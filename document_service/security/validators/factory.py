"""Factory for creating file security checkers based on MIME type.

Kept in sync with ``DocumentSecurityOrchestrator.VALIDATOR_MAP`` (the live
path). Legacy OLE formats map to ``OLESecurityCheck``, NOT the ZIP-based
Office checker.
"""

from .base import FileSecurityCheck
from .csv import CsvSecurityCheck
from .html import HtmlSecurityCheck
from .office import OfficeSecurityCheck
from .ole import OLESecurityCheck
from .pdf import PDFSecurityCheck
from .png import PngSecurityCheck
from .text import TextSecurityCheck


class SecurityCheckerFactory:
    """Factory for creating appropriate security checkers based on MIME type."""

    # MIME type to checker class mapping (mirrors orchestrator.VALIDATOR_MAP)
    _CHECKER_MAP = {
        "application/pdf": PDFSecurityCheck,
        "application/msword": OLESecurityCheck,
        "application/vnd.ms-excel": OLESecurityCheck,
        "application/vnd.ms-powerpoint": OLESecurityCheck,
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": OfficeSecurityCheck,
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": OfficeSecurityCheck,
        "application/vnd.openxmlformats-officedocument.presentationml.presentation": OfficeSecurityCheck,
        "text/plain": TextSecurityCheck,
        "text/markdown": TextSecurityCheck,
        "text/csv": CsvSecurityCheck,
        "text/html": HtmlSecurityCheck,
        "image/png": PngSecurityCheck,
    }

    @classmethod
    def get_checker(cls, mime_type: str) -> FileSecurityCheck:
        """Get the appropriate security checker for the given MIME type."""
        checker_class = cls._CHECKER_MAP.get((mime_type or "").lower())
        if checker_class is None:
            # Default to base checker for unknown types
            return FileSecurityCheck()
        return checker_class()

    @classmethod
    def get_supported_mime_types(cls) -> list[str]:
        """Get list of supported MIME types."""
        return list(cls._CHECKER_MAP.keys())

    @classmethod
    def is_supported(cls, mime_type: str) -> bool:
        """Check if MIME type is supported."""
        return (mime_type or "").lower() in cls._CHECKER_MAP


def run_security_check(file_path: str, mime_type: str, file_size: int):
    """Convenience function to run security check on a file."""
    checker = SecurityCheckerFactory.get_checker(mime_type)
    return checker.check(file_path, mime_type, file_size)
