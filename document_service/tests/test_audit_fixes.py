"""Regression tests for the document_service audit fixes (AUDIT_REPORT.md).

Covers: valid packaging, OCR->VLM flow (never VLM-direct), HTML/PNG/text/CSV
validator fixes, metadata-surface redaction, deterministic chunk ids, tabular
spans, parallel router execution + budgets, security temp-file cleanup, and
config validation. DB/R2/network-free.
"""

import os
import struct
import tempfile
import tomllib
import types
import unittest
import uuid
import zlib
from pathlib import Path
from unittest import mock

SERVICE_DIR = Path(__file__).resolve().parents[1]


def _write_temp(suffix: str, data: bytes) -> str:
    fd, path = tempfile.mkstemp(suffix=suffix)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    return path


def _png_bytes(width=10, height=10, trailing=b"", with_idat=True) -> bytes:
    def chunk(ctype: bytes, payload: bytes) -> bytes:
        body = struct.pack(">I", len(payload)) + ctype + payload
        return body + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    parts = [b"\x89PNG\r\n\x1a\n", chunk(b"IHDR", ihdr)]
    if with_idat:
        parts.append(chunk(b"IDAT", b"\x78\x9c\x63\x60\x00\x00\x00\x02\x00\x01"))
    parts.append(chunk(b"IEND", b""))
    return b"".join(parts) + trailing


class TestPackagingAndConfig(unittest.TestCase):
    def test_pyproject_is_valid_and_lists_pytesseract(self):
        with open(SERVICE_DIR / "pyproject.toml", "rb") as fh:
            data = tomllib.load(fh)
        deps = data["project"]["dependencies"]
        self.assertTrue(any(d.startswith("pytesseract") for d in deps), deps)
        self.assertTrue(any(d.startswith("PyMuPDF") for d in deps), deps)

    def test_invalid_env_value_is_validation_error_not_import_crash(self):
        from document_service.config import Settings
        from pydantic import ValidationError

        with mock.patch.dict(os.environ, {"WORKER_BATCH_SIZE": "abc"}):
            with self.assertRaises(ValidationError):
                Settings()


class TestHtmlValidator(unittest.TestCase):
    def _check(self, html: str):
        from document_service.security.config import SecurityConfig
        from document_service.security.validators.html import HtmlSecurityCheck

        path = _write_temp(".html", html.encode())
        try:
            return HtmlSecurityCheck(SecurityConfig()).check(
                path, "text/html", os.path.getsize(path)
            )
        finally:
            os.unlink(path)

    def test_void_elements_do_not_inflate_nesting_depth(self):
        html = "<html><body>" + "<br><img src='x.png'>" * 600 + "</body></html>"
        self.assertEqual(str(self._check(html).result), "SecurityCheckResult.PASS")

    def test_meta_refresh_javascript_rejected(self):
        html = '<html><head><meta http-equiv="refresh" content="0;url=javascript:alert(1)"></head><body>x</body></html>'
        self.assertFalse(self._check(html).checks["dangerous_urls"])

    def test_tab_inside_scheme_rejected(self):
        html = '<html><body><a href="java\tscript:alert(1)">x</a></body></html>'
        self.assertFalse(self._check(html).checks["dangerous_urls"])

    def test_style_element_javascript_rejected(self):
        html = '<html><head><style>@import "javascript:alert(1)";</style></head><body>x</body></html>'
        self.assertFalse(self._check(html).checks["styles"])


class TestPngValidator(unittest.TestCase):
    def _check(self, data: bytes):
        from document_service.security.config import SecurityConfig
        from document_service.security.validators.png import PngSecurityCheck

        path = _write_temp(".png", data)
        try:
            return PngSecurityCheck(SecurityConfig()).check(path, "image/png", len(data))
        finally:
            os.unlink(path)

    def test_valid_png_passes(self):
        self.assertEqual(str(self._check(_png_bytes()).result), "SecurityCheckResult.PASS")

    def test_trailing_payload_after_iend_rejected(self):
        report = self._check(_png_bytes(trailing=b"PK\x03\x04MALICIOUS"))
        self.assertNotEqual(str(report.result), "SecurityCheckResult.PASS")
        self.assertFalse(report.checks["trailing_data"])

    def test_zero_dimensions_rejected(self):
        report = self._check(_png_bytes(width=0, height=0))
        self.assertFalse(report.checks["dimensions"])


class TestTextEncodingValidators(unittest.TestCase):
    def test_utf16_text_passes_security(self):
        from document_service.security.config import SecurityConfig
        from document_service.security.validators.text import TextSecurityCheck

        data = "Hello world, this is a UTF-16 text file with enough content.\n".encode("utf-16")
        path = _write_temp(".txt", data)
        try:
            report = TextSecurityCheck(SecurityConfig()).check(path, "text/plain", len(data))
            self.assertEqual(str(report.result), "SecurityCheckResult.PASS")
        finally:
            os.unlink(path)

    def test_cp1252_csv_and_ragged_rows_tolerated(self):
        from document_service.security.config import SecurityConfig
        from document_service.security.validators.csv import CsvSecurityCheck

        text = "name,city\nJosé,São Paulo\nAna\n"  # ragged second row
        data = text.encode("cp1252")
        path = _write_temp(".csv", data)
        try:
            report = CsvSecurityCheck(SecurityConfig()).check(path, "text/csv", len(data))
            self.assertEqual(str(report.result), "SecurityCheckResult.PASS", report.reason)
        finally:
            os.unlink(path)


class TestOcrFirstFlow(unittest.TestCase):
    """OCR -> VLM, never directly VLM (both router seams)."""

    def _settings(self):
        return types.SimpleNamespace(
            ocr_provider="none", tesseract_cmd="", ocr_min_chars=40,
            ocr_min_alpha_ratio=0.55, ocr_escalate_to_vlm=True,
        )

    def _provider(self):
        calls = []

        class FakeProvider:
            model = "fake-vlm"

            def describe_image(self, image_path, prompt, action=None):
                calls.append(action)
                return "VLM transcription that is sufficiently long and alphanumeric for quality"

        return FakeProvider(), calls

    def test_good_ocr_never_calls_vlm(self):
        from document_service.intelligence.routing import ocr as ocr_mod

        class GoodTesseract:
            def ocr(self, path):
                return "This is a perfectly good OCR transcription of the full page content today."

        provider, calls = self._provider()
        with mock.patch.object(ocr_mod, "_probe_tesseract", return_value=GoodTesseract()):
            ocr_processor, vision_processor = ocr_mod.build_fallback_processors(provider, self._settings())
        self.assertEqual(ocr_processor(Path("page.png"))[:4], "This")
        self.assertEqual(vision_processor(Path("page.png"))[:4], "This")
        self.assertEqual(calls, [], "VLM must not be called when OCR output is good")

    def test_poor_ocr_escalates_to_vlm_with_explicit_action(self):
        from document_service.intelligence.routing import ocr as ocr_mod

        class PoorTesseract:
            def ocr(self, path):
                return "x"

        provider, calls = self._provider()
        with mock.patch.object(ocr_mod, "_probe_tesseract", return_value=PoorTesseract()):
            ocr_processor, vision_processor = ocr_mod.build_fallback_processors(provider, self._settings())
        self.assertTrue(ocr_processor(Path("page.png")).startswith("VLM"))
        self.assertTrue(vision_processor(Path("page.png")).startswith("VLM"))
        self.assertEqual(calls, ["ocr_retry", "vision_review"])

    def test_no_ocr_engine_still_flows_through_tiered_wrapper(self):
        from document_service.intelligence.routing.ocr import build_fallback_processors

        provider, calls = self._provider()
        ocr_processor, _vision = build_fallback_processors(provider, self._settings())
        self.assertIsNotNone(ocr_processor)
        self.assertTrue(ocr_processor(Path("page.png")).startswith("VLM"))
        self.assertEqual(calls, ["ocr_retry"])

    def test_unicode_ocr_text_passes_quality(self):
        from document_service.intelligence.routing.ocr import text_quality

        text = "这是中文文本内容用于测试光学字符识别质量判断的完整句子。"
        self.assertTrue(text_quality(text, min_chars=10, min_alpha_ratio=0.55))


class TestRouterParallelAndBudget(unittest.TestCase):
    def _setup(self, tmp: Path, n_pages: int):
        from document_service.intelligence.classification.page_classifier import (
            DocumentClassification,
            PageClassification,
            PageProcessingDecision,
        )

        # Duck-typed image result (router only needs assets/output_directory);
        # avoids importing the docling-backed image processor in unit tests.
        assets = []
        pages_dir = tmp / "pages"
        pages_dir.mkdir(parents=True, exist_ok=True)
        for i in range(1, n_pages + 1):
            rel = f"pages/page_{i:06d}.png"
            (tmp / rel).write_bytes(b"png")
            assets.append(types.SimpleNamespace(
                asset_id=f"page_{i:06d}", asset_type="page", relative_path=rel,
                page_numbers=[i],
            ))
        classification = DocumentClassification(
            file_name="doc.pdf", media_type="application/pdf", total_pages=n_pages,
            classifications=[
                PageClassification(page_no=i, decision=PageProcessingDecision.OCR_RETRY)
                for i in range(1, n_pages + 1)
            ],
            requires_fallback=True, page_level_classification_available=True,
        )
        return classification, types.SimpleNamespace(output_directory=str(tmp), assets=assets)

    def test_parallel_execution_preserves_order(self):
        import time

        from document_service.intelligence.routing.extraction_router import ExtractionRouter

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            classification, images = self._setup(tmp, 4)

            def slow_processor(path: Path) -> str:
                idx = int(path.stem.split("_")[1])
                time.sleep(0.01 * (5 - idx))  # earlier pages finish last
                return f"text-page-{idx}"

            router = ExtractionRouter(ocr_processor=slow_processor, parallel_workers=4)
            result = router.route(tmp / "doc.pdf", classification, image_result=images)
            self.assertEqual([o.page_no for o in result.fallback_outputs], [1, 2, 3, 4])
            self.assertEqual(
                [o.text for o in result.fallback_outputs],
                ["text-page-1", "text-page-2", "text-page-3", "text-page-4"],
            )

    def test_page_call_budget_queues_overflow(self):
        from document_service.intelligence.routing.extraction_router import ExtractionRouter

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            classification, images = self._setup(tmp, 4)
            router = ExtractionRouter(
                ocr_processor=lambda p: "some sufficiently long ocr output text here",
                parallel_workers=2, max_page_calls=2,
            )
            result = router.route(tmp / "doc.pdf", classification, image_result=images)
            self.assertEqual(len(result.fallback_outputs), 2)
            exhausted = [a for a in result.pending_actions if a.get("status") == "call_budget_exhausted"]
            self.assertEqual(len(exhausted), 2)


class TestScannerMetadataSurfaces(unittest.TestCase):
    def _doc(self, metadata):
        from document_service.intelligence.canonical.document import CanonicalDocument
        from document_service.intelligence.canonical.elements import CanonicalElement, ElementType

        doc = CanonicalDocument(
            document_id="d-1", version_id="v-1", file_name="f.pdf",
            media_type="application/pdf", parser_name="docling",
        )
        doc.elements.append(CanonicalElement(
            element_id="e-1", element_type=ElementType.TEXT,
            text="clean text", order=0,
        ))
        doc.metadata.update(metadata)
        return doc

    def test_pii_in_document_metadata_is_redacted(self):
        from document_service.preprocessing.pii_detector import PIIDetector

        doc = self._doc({"routing": {"fallback_outputs": [{"text": "mail jane@example.com"}]}})
        PIIDetector().scan_document(doc, redact=True)
        self.assertNotIn("jane@example.com", str(doc.metadata))

    def test_secret_in_document_metadata_is_redacted(self):
        from document_service.preprocessing.secrets_scanner import SecretsScanner

        doc = self._doc({"routing": {"fallback_outputs": [{"text": "api_key: supersecretvalue12345"}]}})
        SecretsScanner().scan_document(doc, redact=True)
        self.assertNotIn("supersecretvalue12345", str(doc.metadata))

    def test_overlapping_findings_are_not_double_counted(self):
        from document_service.preprocessing.pii_detector import PIIFinding, _non_overlapping

        findings = [
            PIIFinding("a", "e", 0, 10, "x"),
            PIIFinding("b", "e", 5, 15, "x"),
            PIIFinding("c", "e", 10, 20, "x"),
        ]
        accepted = _non_overlapping(findings)
        self.assertEqual([f.category for f in accepted], ["a", "c"])


class TestChunkingFixes(unittest.TestCase):
    def _doc(self, elements):
        from document_service.intelligence.canonical.document import CanonicalDocument

        doc = CanonicalDocument(
            document_id="d-1", version_id="v-1", file_name="test.md",
            media_type="text/markdown", parser_name="docling",
        )
        doc.elements = elements
        return doc

    def test_lead_in_survives_when_table_has_no_data(self):
        from document_service.chunking.structural import StructuralChunker
        from document_service.intelligence.canonical.elements import CanonicalElement, ElementType

        els = [
            CanonicalElement(element_id="p1", element_type=ElementType.TEXT,
                             text="Short lead-in sentence for the table.", order=0, metadata={}),
            CanonicalElement(element_id="t1", element_type=ElementType.TABLE,
                             text="", order=1, table_data=None, metadata={}),
        ]
        chunks = StructuralChunker(min_chunk_chars=80).chunk_document(self._doc(els))
        self.assertTrue(any("Short lead-in" in c.text for c in chunks))

    def test_chunk_ids_are_deterministic(self):
        from document_service.chunking.structural import StructuralChunker
        from document_service.intelligence.canonical.elements import CanonicalElement, ElementType

        def build():
            return self._doc([
                CanonicalElement(element_id="p1", element_type=ElementType.TEXT,
                                 text="A substantial paragraph of body text for chunking.", order=0, metadata={}),
            ])

        ids1 = [c.chunk_id for c in StructuralChunker().chunk_document(build())]
        ids2 = [c.chunk_id for c in StructuralChunker().chunk_document(build())]
        self.assertEqual(ids1, ids2)

    def test_tabular_rowspan_is_forward_filled(self):
        from document_service.chunking.tabular import TabularChunker

        cells = [
            {"row": 0, "column": 0, "text": "H1", "column_header": True},
            {"row": 0, "column": 1, "text": "H2", "column_header": True},
            {"row": 1, "column": 0, "text": "SPAN", "row_span": 2},
            {"row": 1, "column": 1, "text": "a"},
            {"row": 2, "column": 1, "text": "b"},
        ]
        chunks = TabularChunker().chunk_table({"num_rows": 3, "num_cols": 2, "cells": cells})
        self.assertEqual(chunks[0].text.count("SPAN"), 2)

    def test_token_estimate_counts_non_ascii_honestly(self):
        from document_service.chunking.base import estimate_tokens

        self.assertGreaterEqual(estimate_tokens("你好世界这是一个测试文本"), 10)
        english = "hello world this is a plain english sentence for tokens"
        self.assertAlmostEqual(estimate_tokens(english), -(-len(english) // 4))


class TestSecurityTempCleanup(unittest.TestCase):
    def test_download_failure_leaves_no_temp_file(self):
        from document_service import main as svc
        from document_service.models import MediaType

        version = types.SimpleNamespace(
            storage_path="unprocessed/x/y.txt",
            mediaType=MediaType.TXT,
            versionId=uuid.uuid4(), documentId=uuid.uuid4(),
            security_worker_id=None, retry_count=0,
        )
        with tempfile.TemporaryDirectory() as td:
            try:
                svc.settings.security_scan_dir = td
            except Exception:
                object.__setattr__(svc.settings, "security_scan_dir", td)
            with mock.patch("document_service.utils.object_storage.object_exists", return_value=True), \
                 mock.patch.object(svc, "download_file_from_r2", return_value=False):
                result = svc.run_security_checks_on_version(version, object())
            self.assertEqual(result["status"], "RETRY")
            self.assertEqual(os.listdir(td), [], "temp file leaked on RETRY path")

    def test_missing_object_is_permanent_fail_without_download(self):
        from document_service import main as svc
        from document_service.models import MediaType

        version = types.SimpleNamespace(
            storage_path="unprocessed/x/y.txt",
            mediaType=MediaType.TXT,
            versionId=uuid.uuid4(), documentId=uuid.uuid4(),
            security_worker_id=None, retry_count=0,
        )
        with tempfile.TemporaryDirectory() as td:
            try:
                svc.settings.security_scan_dir = td
            except Exception:
                object.__setattr__(svc.settings, "security_scan_dir", td)
            with mock.patch("document_service.utils.object_storage.object_exists", return_value=False), \
                 mock.patch.object(svc, "download_file_from_r2") as dl:
                result = svc.run_security_checks_on_version(version, object())
            self.assertEqual(result["status"], "FAIL")
            dl.assert_not_called()
            self.assertEqual(os.listdir(td), [])

    def test_unsupported_media_type_leaves_no_temp_file(self):
        from document_service import main as svc

        version = types.SimpleNamespace(
            storage_path="x/y.bin", mediaType=None,
            versionId=uuid.uuid4(), documentId=uuid.uuid4(),
            security_worker_id=None, retry_count=0,
        )
        with tempfile.TemporaryDirectory() as td:
            try:
                svc.settings.security_scan_dir = td
            except Exception:
                object.__setattr__(svc.settings, "security_scan_dir", td)
            result = svc.run_security_checks_on_version(version, object())
            self.assertEqual(result["status"], "FAIL")
            self.assertEqual(os.listdir(td), [])


class TestObjectExists(unittest.TestCase):
    def test_definite_404_is_false_other_errors_inconclusive(self):
        from botocore.exceptions import ClientError
        from document_service.utils import object_storage as os_mod

        class _OkClient:
            def head_object(self, **kw):
                return {"ContentLength": 3}

        class _404Client:
            def head_object(self, **kw):
                raise ClientError({"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject")

        class _BoomClient:
            def head_object(self, **kw):
                raise ClientError({"Error": {"Code": "500", "Message": "boom"}}, "HeadObject")

        with mock.patch.object(os_mod, "_get_client", return_value=_OkClient()):
            self.assertIs(os_mod.object_exists("k"), True)
        with mock.patch.object(os_mod, "_get_client", return_value=_404Client()):
            self.assertIs(os_mod.object_exists("k"), False)
        with mock.patch.object(os_mod, "_get_client", return_value=_BoomClient()):
            self.assertIsNone(os_mod.object_exists("k"))


class TestObjectKeyValidation(unittest.TestCase):
    def test_traversal_in_key_segments_rejected(self):
        from document_service.utils.object_storage import build_object_key

        with self.assertRaises(ValueError):
            build_object_key("../evil", "doc", "ver", "uploaded")
        with self.assertRaises(ValueError):
            build_object_key("org", "doc", "ver", "../evil")

    def test_unknown_status_is_rejected_not_silently_defaulted(self):
        from document_service.utils.object_storage import build_object_key, get_storage_folder

        with self.assertRaises(ValueError):
            get_storage_folder("availabe")  # typo'd status must be loud
        with self.assertRaises(ValueError):
            build_object_key("org", "doc", "ver", "availabe")


class TestSecurityBackoff(unittest.TestCase):
    def test_retry_delay_bounds_and_jitter(self):
        from document_service.main import _security_retry_delay

        first = _security_retry_delay(0).total_seconds()
        self.assertGreaterEqual(first, 15.0)   # half of base 30 fixed…
        self.assertLessEqual(first, 30.0)      # …half uniform jitter
        capped = _security_retry_delay(20).total_seconds()
        self.assertLessEqual(capped, 1800.0)   # exponential cap
        self.assertGreaterEqual(capped, 900.0)


class TestPngAdditionalStructure(unittest.TestCase):
    def _chunk(self, ctype: bytes, payload: bytes) -> bytes:
        body = struct.pack(">I", len(payload)) + ctype + payload
        return body + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF)

    def _png(self, *chunks: bytes) -> bytes:
        return b"".join([b"\x89PNG\r\n\x1a\n", *chunks])

    def _ihdr(self, width=10, height=10) -> bytes:
        return self._chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))

    def _check(self, data: bytes):
        from document_service.security.config import SecurityConfig
        from document_service.security.validators.png import PngSecurityCheck

        path = _write_temp(".png", data)
        try:
            return PngSecurityCheck(SecurityConfig()).check(path, "image/png", len(data))
        finally:
            os.unlink(path)

    def test_duplicate_ihdr_rejected(self):
        report = self._check(self._png(
            self._ihdr(), self._ihdr(),
            self._chunk(b"IDAT", b"\x78\x9c\x63\x60\x00\x00\x00\x02\x00\x01"),
            self._chunk(b"IEND", b""),
        ))
        self.assertNotEqual(str(report.result), "SecurityCheckResult.PASS", report.reason)
        self.assertFalse(report.checks.get("png_structure", True))

    def test_iend_with_payload_rejected(self):
        report = self._check(self._png(
            self._ihdr(),
            self._chunk(b"IDAT", b"\x78\x9c\x63\x60\x00\x00\x00\x02\x00\x01"),
            self._chunk(b"IEND", b"HIDDEN-PAYLOAD"),
        ))
        self.assertNotEqual(str(report.result), "SecurityCheckResult.PASS", report.reason)
        self.assertFalse(report.checks.get("png_structure", True))

    def test_normal_png_still_passes(self):
        report = self._check(self._png(
            self._ihdr(),
            self._chunk(b"IDAT", b"\x78\x9c\x63\x60\x00\x00\x00\x02\x00\x01"),
            self._chunk(b"IEND", b""),
        ))
        self.assertEqual(str(report.result), "SecurityCheckResult.PASS", report.reason)


class TestPdfUriNormalization(unittest.TestCase):
    def test_normalize_uri_strips_interior_controls(self):
        from document_service.security.validators.pdf import normalize_uri

        self.assertEqual(normalize_uri("java\tscript:alert(1)"), "javascript:alert(1)")
        self.assertEqual(normalize_uri(" \x00\x01javascript:x "), "javascript:x")
        self.assertEqual(normalize_uri("https://ok.example.com/a"), "https://ok.example.com/a")

    def test_link_uri_with_tab_in_scheme_rejected(self):
        import pymupdf as fitz
        from document_service.security.config import SecurityConfig
        from document_service.security.validators.pdf import PDFSecurityCheck

        doc = fitz.open()
        page = doc.new_page()
        page.insert_link({
            "kind": fitz.LINK_URI,
            "from": fitz.Rect(10, 10, 100, 40),
            "uri": "java\tscript:alert(1)",
        })
        path = _write_temp(".pdf", doc.tobytes())
        doc.close()
        try:
            report = PDFSecurityCheck(SecurityConfig()).check(path, "application/pdf", os.path.getsize(path))
        finally:
            os.unlink(path)
        self.assertFalse(report.checks.get("page_actions", True), report.reason)


class TestFileNameRedaction(unittest.TestCase):
    def _doc(self, file_name):
        from document_service.intelligence.canonical.document import CanonicalDocument

        return CanonicalDocument(
            document_id="d-1", version_id="v-1", file_name=file_name,
            media_type="application/pdf", parser_name="docling",
        )

    def test_pii_in_file_name_is_redacted(self):
        from document_service.preprocessing.pii_detector import PIIDetector

        doc = self._doc("contact jane@example.com.txt")
        PIIDetector().scan_document(doc, redact=True)
        self.assertNotIn("jane@example.com", doc.file_name)

    def test_secret_in_file_name_is_redacted(self):
        from document_service.preprocessing.secrets_scanner import SecretsScanner

        doc = self._doc("api_key=sk-proj-abc123def456ghi789jklm.txt")
        SecretsScanner().scan_document(doc, redact=True)
        self.assertNotIn("sk-proj-abc123def456ghi789jklm", doc.file_name)


class TestSummaryRedactionInvariant(unittest.TestCase):
    """ingestion_summary.json must serialise POST-redaction state only."""

    def test_ingestion_summary_uses_redacted_metadata_copies(self):
        from document_service.ingestion.pipeline import IngestionPipeline
        from document_service.intelligence.canonical.document import CanonicalDocument
        from document_service.preprocessing.pii_detector import PIIDetector
        from document_service.preprocessing.quality_checker import ExtractionQualityChecker
        from document_service.preprocessing.secrets_scanner import SecretsScanner

        doc = CanonicalDocument(
            document_id="d-1", version_id="v-1", file_name="notes.txt",
            media_type="application/pdf", parser_name="docling",
        )
        doc.metadata["document_profile"] = {"file_name": "uploaded by jane@example.com"}
        doc.metadata["classification"] = {"file_name": "jane@example.com"}
        doc.metadata["routing"] = {"fallback_outputs": [{"text": "api_key: supersecretvalue12345"}]}

        pii_report = PIIDetector().scan_document(doc, redact=True)
        secrets_report = SecretsScanner().scan_document(doc, redact=True)
        quality_report = ExtractionQualityChecker().check(doc)

        summary = IngestionPipeline._ingestion_summary(
            doc, None, quality_report, pii_report, secrets_report,
            {"totals": {"chunks_created": 0}}, 0,
        )
        import json as _json

        blob = _json.dumps(summary)
        self.assertNotIn("jane@example.com", blob)
        self.assertNotIn("supersecretvalue12345", blob)

    def test_process_file_artifacts_contain_no_planted_pii(self):
        from document_service.ingestion.pipeline import IngestionPipeline

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            source = tmp / "source.txt"
            source.write_text(
                "Reach out to jane@example.com for the quarterly report "
                "details, pricing tables and the appendices referenced below.",
                encoding="utf-8",
            )
            pipeline = IngestionPipeline(
                parser=object(),  # .txt never touches the docling parser
                embedding_manager=None,
                vector_repository=None,
                artifact_root=tmp / "derived",
            )
            version_id = uuid.uuid4()
            with mock.patch("document_service.utils.object_storage.upload_object", return_value=False):
                pipeline.process_file(
                    source,
                    document_id=uuid.uuid4(),
                    version_id=version_id,
                    organization_id=None,
                    display_name="contact jane@example.com.txt",
                )
            artifact_dir = tmp / "derived" / str(version_id)
            canonical_bytes = (artifact_dir / "canonical_document.json").read_bytes()
            summary_bytes = (artifact_dir / "ingestion_summary.json").read_bytes()
            self.assertNotIn(b"jane@example.com", canonical_bytes)
            self.assertNotIn(b"jane@example.com", summary_bytes)


class TestFallbackProvenance(unittest.TestCase):
    def _pipeline(self):
        from document_service.ingestion.pipeline import IngestionPipeline

        fake_router = types.SimpleNamespace(
            vision_provider=types.SimpleNamespace(model="fake-vlm"),
            ocr_processor=lambda p: "ocr text",
            vision_processor=None,
        )
        return IngestionPipeline(
            parser=object(),
            router=fake_router,
            embedding_manager=None,
            vector_repository=None,
        )

    def test_good_ocr_without_vlm_call_is_labelled_tesseract(self):
        pipeline = self._pipeline()
        output = types.SimpleNamespace(
            kind="ocr_text",
            metadata={"fallback_processor": "ocr_retry"},
            source_asset="/tmp/pages/page_000001.png",
        )
        self.assertEqual(pipeline._fallback_provenance(output, set()), {"engine": "tesseract"})

    def test_vlm_escalated_output_is_labelled_vlm(self):
        pipeline = self._pipeline()
        output = types.SimpleNamespace(
            kind="ocr_text",
            metadata={"fallback_processor": "ocr_retry"},
            source_asset="/tmp/pages/page_000001.png",
        )
        provenance = pipeline._fallback_provenance(output, {"/tmp/pages/page_000001.png"})
        self.assertEqual(provenance["engine"], "nebius_vlm")
        self.assertEqual(provenance["model"], "fake-vlm")


class TestIngestionFailureClassification(unittest.TestCase):
    def test_deterministic_docling_parse_failure_is_permanent(self):
        try:
            from document_service.ingestion.pipeline import IngestionPipeline
        except ImportError:
            self.skipTest("docling not installed in this environment")
        from document_service.intelligence.extraction.base import DocumentExtractionError

        self.assertTrue(IngestionPipeline._is_permanent_error(
            DocumentExtractionError("Failed to extract bad.pdf: conversion crashed")))
        self.assertTrue(IngestionPipeline._is_permanent_error(
            DocumentExtractionError("Docling returned no document for bad.pdf")))


class TestTabularHeaderEdge(unittest.TestCase):
    def test_all_empty_flagged_header_row_does_not_swallow_data(self):
        from document_service.chunking.tabular import TabularChunker

        cells = [
            {"row": 0, "column": 0, "text": "", "column_header": True},
            {"row": 0, "column": 1, "text": "", "column_header": True},
            {"row": 1, "column": 0, "text": "a"},
            {"row": 1, "column": 1, "text": "b"},
        ]
        chunks = TabularChunker().chunk_table({"num_rows": 2, "num_cols": 2, "cells": cells})
        self.assertTrue(chunks, "data row vanished into the header block")
        self.assertIn("a | b", chunks[0].text)
        self.assertEqual(chunks[0].metadata["row_count"], 1)


class TestCsvPassDetails(unittest.TestCase):
    def test_passing_csv_carries_ragged_and_formula_details(self):
        from document_service.security.config import SecurityConfig
        from document_service.security.validators.csv import CsvSecurityCheck

        text = "name,city\nJosé,São Paulo\nAna\n"
        data = text.encode("cp1252")
        path = _write_temp(".csv", data)
        try:
            report = CsvSecurityCheck(SecurityConfig()).check(path, "text/csv", len(data))
        finally:
            os.unlink(path)
        self.assertEqual(str(report.result), "SecurityCheckResult.PASS", report.reason)
        self.assertIn("ragged_rows", report.details)
        self.assertIn("formula_risk_cells", report.details)


class TestVlmPayloadCap(unittest.TestCase):
    def test_noisy_oversized_image_is_brought_under_the_cap(self):
        from document_service.intelligence.routing.vision_providers import (
            MAX_IMAGE_PAYLOAD_BYTES,
            OpenAICompatibleVisionProvider,
        )
        from PIL import Image

        image = Image.effect_noise((2200, 2200), 40).convert("RGB")
        path = _write_temp(".png", b"")
        image.save(path, format="PNG")
        try:
            provider = OpenAICompatibleVisionProvider(
                base_url="https://example.invalid", api_key="k", model="m",
                max_image_dimension=2000,
            )
            data_url = provider._data_url(Path(path))
        finally:
            os.unlink(path)
        decoded_len = len(data_url) * 3 // 4  # base64 inflates by ~4/3
        self.assertLessEqual(
            decoded_len, MAX_IMAGE_PAYLOAD_BYTES + 64 * 1024,
            f"payload {decoded_len} bytes exceeded the hard cap",
        )
        self.assertTrue(data_url.startswith("data:image/jpeg;base64,"))


class TestClassifierBestCounts(unittest.TestCase):
    def test_generic_counts_win_over_zero_pdf_counts(self):
        from document_service.intelligence.classification.page_classifier import (
            PageClassifier,
            PageProcessingDecision,
        )
        from document_service.intelligence.profiling.document_profiler import (
            DocumentProfile,
            LocationProfile,
        )
        from document_service.intelligence.profiling.pdf_profiler import (
            PDFDocumentProfile,
            PDFPageProfile,
        )

        profile = DocumentProfile(
            file_name="d.pdf", file_extension=".pdf", media_type="application/pdf",
            parser_name="docling", docling_document_name=None, docling_schema_version=None,
            content_counts={}, total_elements=1, total_groups=0, text_item_count=1,
            non_empty_text_item_count=1, total_text_chars=500, total_words=80,
            total_tables=0, total_table_cells=0, total_pictures=0,
            pictures_with_image_reference=0, label_counts={}, table_dimensions=[],
            elements_with_provenance=1, elements_without_provenance=0,
            location_count=1, locations_with_page_images=0,
            locations=[LocationProfile(page_no=1, text_char_count=500, word_count=80)],
        )
        pdf_profile = PDFDocumentProfile(
            total_pages=1,
            pages=[PDFPageProfile(page_no=1, text_char_count=0)],
            total_text_chars=0, total_tables=0, total_pictures=0, total_items=0,
        )
        result = PageClassifier().classify(profile, pdf_profile)
        self.assertEqual(result.classifications[0].decision, PageProcessingDecision.NORMAL)
        self.assertEqual(result.classifications[0].text_char_count, 500)


class TestBackendSchemaSync(unittest.TestCase):
    """Service models must mirror the backend-owned shared tables."""

    def test_audit_mixin_matches_backend_not_null(self):
        from document_service.models.document import Document

        cols = Document.__table__.columns
        for name in ("createdAt", "createdBy", "modifiedAt", "modifiedBy"):
            self.assertFalse(cols[name].nullable, f"{name} must be NOT NULL like backend AuditMixin")

    def test_document_version_columns_match_backend(self):
        from document_service.models.document import DocumentVersion, DocumentVersionStatus

        cols = DocumentVersion.__table__.columns
        for name in ("security_claimed_at", "security_lease_expires_at", "security_worker_id",
                     "security_next_retry_at",
                     "ingestion_attempt_count", "ingestion_worker_id", "ingested_at",
                     "ingestion_error", "extraction_metrics", "hash", "retry_count"):
            self.assertIn(name, cols)
        self.assertEqual(cols["storage_path"].type.length, 512)
        self.assertEqual(cols["status"].default.arg, DocumentVersionStatus.PENDING)

    def test_chunk_model_has_backend_audit_columns(self):
        from document_service.vector_store.models import DocumentChunkRecord

        cols = DocumentChunkRecord.__table__.columns
        for name in ("createdAt", "createdBy", "modifiedAt", "modifiedBy", "created_at"):
            self.assertIn(name, cols)
            self.assertFalse(cols[name].nullable, name)

    def test_repository_insert_supplies_audit_columns(self):
        from unittest.mock import MagicMock

        from document_service.vector_store import repository as repo_mod
        from document_service.vector_store.models import VECTOR_DIMENSION
        from document_service.vector_store.repository import VectorRepository
        from sqlalchemy.dialects import postgresql
        from sqlalchemy.sql.elements import TextClause

        user_id = uuid.uuid4()
        captured: list = []

        class _FakeResult:
            def first(self):
                return (user_id,)

        class _FakeSession:
            def execute(self_, stmt, params=None):
                if isinstance(stmt, TextClause):
                    return _FakeResult()
                captured.append(stmt)
                return MagicMock()

        session = _FakeSession()

        class _BeginCtx:
            def __enter__(self_):
                return session

            def __exit__(self_, *exc):
                return False

        chunk = types.SimpleNamespace(
            chunk_id="abc123", chunk_type="text", text="hello world chunk text", metadata={},
        )
        repo = VectorRepository(expected_dimension=VECTOR_DIMENSION)
        fake_factory = types.SimpleNamespace(begin=lambda: _BeginCtx())
        with mock.patch.object(repo_mod, "SessionLocal", fake_factory):
            n = repo.upsert_chunks(
                document_id=uuid.uuid4(), version_id=uuid.uuid4(),
                organization_id=uuid.uuid4(), workspace_id=None,
                chunks=[chunk], embeddings=[[0.0] * VECTOR_DIMENSION],
                source_engines=["docling"],
            )
        self.assertEqual(n, 1)
        insert_stmts = [s for s in captured if "INSERT" in type(s).__name__.upper() or hasattr(s, "_values")]
        self.assertTrue(insert_stmts, "no INSERT statement captured")
        compiled = str(insert_stmts[-1].compile(dialect=postgresql.dialect()))
        self.assertIn("createdAt", compiled)
        self.assertIn("createdBy", compiled)
        self.assertIn("modifiedAt", compiled)
        self.assertIn("modifiedBy", compiled)

    def test_permanent_error_classification(self):
        try:
            from document_service.ingestion.pipeline import IngestionPipeline
        except ImportError:
            self.skipTest("docling not installed in this environment")
        from sqlalchemy.exc import IntegrityError

        err = IntegrityError("INSERT", {}, Exception("null value in column createdAt"))
        self.assertTrue(IngestionPipeline._is_permanent_error(err))
        self.assertTrue(IngestionPipeline._is_permanent_error(
            ValueError("organization_id is required for tenant-safe vector indexing")))
        self.assertFalse(IngestionPipeline._is_permanent_error(
            RuntimeError("Could not download object x")))

    def test_credits_pricing_joins_gateway_registry(self):
        from document_service import credits

        captured: dict = {}

        class _Result:
            def fetchall(self_):
                return [("Qwen/Qwen3-Embedding-8B", "nebius", 0.4, None)]

        class _Conn:
            def execute(self_, stmt):
                captured["sql"] = str(stmt)
                return _Result()

            def __enter__(self_):
                return self_

            def __exit__(self_, *exc):
                return False

        class _Engine:
            def connect(self_):
                return _Conn()

        credits._price_cache = None
        with mock.patch.object(credits, "engine", _Engine()):
            table = credits._db_prices()
            credits._price_cache = None
        self.assertIn("ai_gateway_registry", captured["sql"])
        self.assertIn("nebius:Qwen/Qwen3-Embedding-8B", table)


class TestCreditsPricing(unittest.TestCase):
    def test_cost_micros_fallback_math(self):
        from document_service import credits

        with mock.patch.object(credits, "_db_prices", return_value={}):
            # $0.50 per 1M input tokens x 1000 tokens = 500 micro-dollars.
            self.assertEqual(credits.cost_micros("nebius", "m", 1000, 0), 500)


if __name__ == "__main__":
    unittest.main()
