from dataclasses import dataclass, field
from enum import Enum


class SecurityCheckResult(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    QUARANTINE = "quarantine"


@dataclass
class SecurityReport:

    result: SecurityCheckResult

    checks: dict[str, bool] = field(default_factory=dict)

    reason: str | None = None
    # Validators/orchestrator attach structured dict details; some legacy
    # callers pass a plain string. Both are supported by main.py.
    details: object = None

    file_path: str | None = None
    mime_type: str | None = None
    file_size: int | None = None
    sha256: str | None = None

    @property
    def passed(self):
        return self.result == SecurityCheckResult.PASS

    @property
    def failed_checks(self):
        return [
            key
            for key, value in self.checks.items()
            if not value
        ]