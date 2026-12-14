"""Conservative regex-based PII detection and optional redaction."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from document_service.intelligence.canonical.document import CanonicalDocument


@dataclass(slots=True)
class PIIFinding:
    category: str
    element_id: str
    start: int
    end: int
    replacement: str


@dataclass(slots=True)
class PIIDetectionReport:
    finding_count: int
    counts_by_category: dict[str, int]
    findings: list[PIIFinding] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "finding_count": self.finding_count,
            "counts_by_category": self.counts_by_category,
            "findings": [asdict(f) for f in self.findings],
        }


def _non_overlapping(findings: list[PIIFinding]) -> list[PIIFinding]:
    """Greedily keep the earliest (then longest) match per span.

    Independent per-pattern matches can overlap (e.g. an e-mail also matched
    by a broader pattern); applying all of them would splice replacements
    inside already-replaced text and double-count. Finding offsets are
    relative to the *original* scanned string.
    """
    ordered = sorted(findings, key=lambda f: (f.start, -(f.end - f.start)))
    accepted: list[PIIFinding] = []
    last_end = -1
    for finding in ordered:
        if finding.start >= last_end:
            accepted.append(finding)
            last_end = finding.end
    return accepted


class PIIDetector:
    """Detect common identifiers; detection is heuristic, not exhaustive."""

    PATTERNS = {
        "email": re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I),
        "phone": re.compile(r"(?<!\w)(?:\+?\d{1,3}[ .-]?)?(?:\(?\d{2,4}\)?[ .-]?)\d{3,4}[ .-]?\d{3,4}(?!\w)"),
        "pan_india": re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b", re.I),
        "gstin_india": re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b", re.I),
        "aadhaar_india": re.compile(r"(?<!\d)(?:\d{4}[ -]?){2}\d{4}(?!\d)"),
        "iban": re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b", re.I),
        # Grouped card numbers only (4-4-4-4 / Amex 4-6-5) to limit false
        # positives on order/amount numbers.
        "credit_card": re.compile(r"\b(?:\d{4}[ -]){3}\d{4}\b|\b\d{4}[ -]\d{6}[ -]\d{5}\b"),
    }

    def scan_document(self, document: CanonicalDocument, redact: bool = True) -> PIIDetectionReport:
        findings: list[PIIFinding] = []
        counts: dict[str, int] = {}

        def scan_value(value: str, element_id: str) -> str:
            nonlocal findings, counts
            raw: list[PIIFinding] = []
            for category, pattern in self.PATTERNS.items():
                for match in pattern.finditer(value):
                    raw.append(PIIFinding(
                        category, element_id, match.start(), match.end(),
                        f"[REDACTED_{category.upper()}]",
                    ))
            local = _non_overlapping(raw)
            for finding in local:
                counts[finding.category] = counts.get(finding.category, 0) + 1
            findings.extend(local)
            if redact and local:
                for finding in sorted(local, key=lambda f: f.start, reverse=True):
                    value = value[:finding.start] + finding.replacement + value[finding.end:]
            return value

        def scan_obj(obj, element_id: str):
            """Recursively scan/redact every string inside metadata values."""
            if isinstance(obj, str):
                return scan_value(obj, element_id)
            if isinstance(obj, list):
                return [scan_obj(item, element_id) for item in obj]
            if isinstance(obj, dict):
                for key in list(obj.keys()):
                    obj[key] = scan_obj(obj[key], f"{element_id}:{key}")
                return obj
            return obj

        for element in document.elements:
            if element.text:
                element.text = scan_value(element.text, element.element_id)
            if element.table_data:
                for cell_index, cell in enumerate(element.table_data.get("cells", [])):
                    cell_text = str(cell.get("text", ""))
                    cell["text"] = scan_value(cell_text, f"{element.element_id}:cell:{cell_index}")
            # original_text (raw docling item.orig copied by from_docling) can
            # contain PII that element.text redacted — scan and redact it too,
            # otherwise redacted content leaks back via canonical JSON.
            original = element.metadata.get("original_text")
            if isinstance(original, str) and original:
                element.metadata["original_text"] = scan_value(
                    original, f"{element.element_id}:original_text"
                )
            # Every other metadata string surface (labels, provenance, asset
            # paths) gets the same treatment.
            for key in list(element.metadata.keys()):
                if key == "original_text":
                    continue
                element.metadata[key] = scan_obj(
                    element.metadata[key], f"{element.element_id}:meta:{key}"
                )

        # Document-level metadata is written into canonical_document.json —
        # routing/profile copies included. Scan it too so no surface leaks.
        for key in list(document.metadata.keys()):
            if key in ("pii_detection", "secret_scan", "normalization"):
                continue
            document.metadata[key] = scan_obj(
                document.metadata[key], f"<document>:metadata:{key}"
            )

        # The display name is serialized into every artifact (canonical JSON,
        # ingestion summary, chunk metadata source_file) and users do name
        # files after people/addresses — redact it like any other surface.
        if document.file_name:
            document.file_name = scan_value(document.file_name, "<document>:file_name")

        document.metadata["pii_detection"] = {
            "finding_count": len(findings),
            "counts_by_category": counts,
            "redacted": redact,
        }
        return PIIDetectionReport(len(findings), counts, findings)
