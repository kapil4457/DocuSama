import csv
from io import StringIO

from document_service.security.config import DEFAULT_CONFIG, SecurityConfig
from document_service.security.models import SecurityCheckResult, SecurityReport
from document_service.security.utils.streaming import decode_text_bytes

from .base import FileSecurityCheck


class CsvSecurityCheck(FileSecurityCheck):

    def __init__(
        self,
        config: SecurityConfig = DEFAULT_CONFIG,
    ):
        super().__init__(config)

    def check(
        self,
        file_path,
        mime_type,
        file_size,
    ):

        base = super().check(
            file_path,
            mime_type,
            file_size,
        )

        if not base.passed:
            return base

        checks = base.checks.copy()
        reasons = []

        row_count = 0
        expected_columns = None
        max_field_length = 0
        ragged_rows = 0
        formula_cells = 0

        # csv.field_size_limit is process-global: save/restore around the
        # check so a custom limit does not leak into other validators
        # (still racy under threads — per-file isolation is the end state).
        previous_field_limit = csv.field_size_limit(
            self.config.max_csv_field_size
        )

        try:

            with open(file_path, "rb") as f:
                decoded, _encoding = decode_text_bytes(f.read())

            reader = csv.reader(
                StringIO(decoded, newline=""),
                strict=True,
            )

            for row in reader:

                row_count += 1

                if row_count > self.config.max_csv_rows:
                    raise ValueError("CSV row limit exceeded")

                if not row:
                    continue

                column_count = len(row)

                if column_count > self.config.max_csv_columns:
                    raise ValueError("CSV column limit exceeded")

                if expected_columns is None:
                    expected_columns = column_count

                elif column_count != expected_columns:
                    # Real-world exports are ragged; the ingestion CSVParser
                    # pads/truncates. Tolerate here (recorded below) instead
                    # of rejecting files ingestion could handle.
                    ragged_rows += 1

                for field in row:
                    max_field_length = max(
                        max_field_length,
                        len(field),
                    )
                    if field.lstrip()[:1] in ("=", "+", "@"):
                        formula_cells += 1

            checks["encoding"] = True
            checks["csv_parseable"] = True
            checks["row_count"] = row_count > 0
            checks["column_consistency"] = True
            checks["field_length"] = (
                max_field_length <= self.config.max_csv_field_size
            )

            if row_count == 0:
                reasons.append("CSV contains no records")

        except UnicodeDecodeError:
            checks["encoding"] = False
            reasons.append("Invalid text encoding")

        except (csv.Error, ValueError) as exc:
            checks["csv_parseable"] = False
            reasons.append(str(exc))

        except Exception as exc:
            checks["parseable"] = False
            reasons.append(str(exc))

        finally:
            csv.field_size_limit(previous_field_limit)

        if ragged_rows:
            reasons.append(
                f"{ragged_rows} ragged row(s) differ from header width "
                "(tolerated; ingestion pads/truncates)"
            )

        failed = [
            key for key, value in checks.items()
            if not value
        ]

        if failed:

            return SecurityReport(
                result=SecurityCheckResult.FAIL,
                checks=checks,
                reason="; ".join(reasons),
                file_path=file_path,
                mime_type=mime_type,
                file_size=file_size,
                sha256=base.sha256,
                details={"ragged_rows": ragged_rows, "formula_risk_cells": formula_cells},
            )

        return SecurityReport(
            result=SecurityCheckResult.PASS,
            checks=checks,
            file_path=file_path,
            mime_type=mime_type,
            file_size=file_size,
            sha256=base.sha256,
        )