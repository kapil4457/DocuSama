"""Detect common credential/secret patterns and optionally redact them."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from document_service.intelligence.canonical.document import CanonicalDocument


@dataclass(slots=True)
class SecretFinding:
    category: str
    element_id: str
    start: int
    end: int
    replacement: str = "[REDACTED_SECRET]"


@dataclass(slots=True)
class SecretScanReport:
    finding_count: int
    counts_by_category: dict[str, int]
    findings: list[SecretFinding] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "finding_count": self.finding_count,
            "counts_by_category": self.counts_by_category,
            "findings": [asdict(f) for f in self.findings],
        }


def _non_overlapping(findings: list[SecretFinding]) -> list[SecretFinding]:
    """Greedily keep the earliest (then longest) match per span; see PIIDetector."""
    ordered = sorted(findings, key=lambda f: (f.start, -(f.end - f.start)))
    accepted: list[SecretFinding] = []
    last_end = -1
    for finding in ordered:
        if finding.start >= last_end:
            accepted.append(finding)
            last_end = finding.end
    return accepted


class SecretsScanner:
    """Detect common API keys and private-key material using patterns."""

    PATTERNS = {
        "private_key": re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----[\s\S]*?-----END (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----|-----BEGIN PGP PRIVATE KEY BLOCK-----[\s\S]*?-----END PGP PRIVATE KEY BLOCK-----"),
        "aws_access_key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
        "github_token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
        "github_fine_grained": re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}\b"),
        "openai_key": re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b"),
        "google_api_key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
        "slack_token": re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
        "jwt": re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
        "bearer_token": re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{16,}", re.I),
        "credential_assignment": re.compile(r"(?i)\b(api[_-]?key|access[_-]?token|client[_-]?secret|password|secret|auth[_-]?token|token)\s*[:=]\s*['\"]?[^\s'\"]{8,}"),
    }

    def scan_document(self, document: CanonicalDocument, redact: bool = True) -> SecretScanReport:
        findings: list[SecretFinding] = []
        counts: dict[str, int] = {}

        def scan_value(value: str, element_id: str) -> str:
            nonlocal findings, counts
            raw: list[SecretFinding] = []
            for category, pattern in self.PATTERNS.items():
                for match in pattern.finditer(value):
                    raw.append(SecretFinding(category, element_id, match.start(), match.end()))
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
            # contain secrets that element.text redacted — scan it too.
            original = element.metadata.get("original_text")
            if isinstance(original, str) and original:
                element.metadata["original_text"] = scan_value(
                    original, f"{element.element_id}:original_text"
                )
            for key in list(element.metadata.keys()):
                if key == "original_text":
                    continue
                element.metadata[key] = scan_obj(
                    element.metadata[key], f"{element.element_id}:meta:{key}"
                )

        for key in list(document.metadata.keys()):
            if key in ("pii_detection", "secret_scan", "normalization"):
                continue
            document.metadata[key] = scan_obj(
                document.metadata[key], f"<document>:metadata:{key}"
            )

        # Same surface as the PII detector: the display name is serialized
        # into every artifact, so a secret pasted into a filename must not
        # survive into canonical_document.json / ingestion_summary.json.
        if document.file_name:
            document.file_name = scan_value(document.file_name, "<document>:file_name")

        document.metadata["secret_scan"] = {
            "finding_count": len(findings),
            "counts_by_category": counts,
            "redacted": redact,
        }
        return SecretScanReport(len(findings), counts, findings)
