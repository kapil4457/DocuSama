import os
import threading
from dataclasses import dataclass
from enum import Enum

import clamd
from document_service.security.config import DEFAULT_CONFIG, SecurityConfig


class AntivirusStatus(str, Enum):

    CLEAN = "clean"
    INFECTED = "infected"
    ERROR = "error"


@dataclass
class AntivirusReport:

    status: AntivirusStatus

    signature: str | None = None

    reason: str | None = None

    @property
    def signature_version(self) -> str | None:
        """Alias kept for orchestrator/metrics compatibility."""
        return self.signature


class ClamAVScanner:

    def __init__(
        self,
        config: SecurityConfig = DEFAULT_CONFIG,
        host: str = "127.0.0.1",
        port: int = 3310,
        timeout: int = 120,
        shared_mount_host: str | None = None,
        shared_mount_container: str = "/shared",
    ):

        self.config = config
        self.host = host
        self.port = port
        self.timeout = timeout
        # Host-side staging dir; when None, no path translation is done
        # (correct for a natively-installed ClamAV daemon).
        self.shared_mount_host = shared_mount_host
        self.shared_mount_container = shared_mount_container
        # One socket per thread (ClamdNetworkSocket is not shareable across
        # concurrent scans); ping/version run once per connection instead of
        # three round-trips per file.
        self._local = threading.local()

    def _get_client(self):
        client = getattr(self._local, "client", None)
        if client is None:
            client = clamd.ClamdNetworkSocket(
                host=self.host,
                port=self.port,
                timeout=self.timeout,
            )
            client.ping()
            version = client.version()
            if not version:
                raise RuntimeError("ClamAV version unavailable")
            self._local.client = client
            self._local.version = version
        return client

    def _discard_client(self) -> None:
        self._local.client = None
        self._local.version = None

    @property
    def daemon_version(self) -> str | None:
        return getattr(self._local, "version", None)

    def ensure_ready(self) -> str:
        """Boot-time readiness probe; raises RuntimeError when unavailable."""
        client = self._get_client()
        return self._local.version or client.version()

    def _translate_path(self, host_path: str) -> str:
        """Translate a host staging path to its in-container equivalent.

        Uses normalised absolute paths with a real path-boundary check (the
        previous raw ``startswith`` missed case/slash differences and could
        match sibling prefixes like ``/scan2`` under ``/scan``).
        """
        if not self.shared_mount_host:
            return host_path
        host_root = os.path.normcase(os.path.abspath(self.shared_mount_host))
        candidate = os.path.normcase(os.path.abspath(host_path))
        if candidate == host_root or candidate.startswith(host_root + os.sep):
            rel_path = os.path.relpath(candidate, host_root)
            return os.path.join(self.shared_mount_container, rel_path).replace("\\", "/")
        return host_path

    def scan(self, file_path: str) -> AntivirusReport:

        # Translate path for ClamAV in Docker
        container_path = self._translate_path(file_path)

        try:

            client = self._get_client()

            # Scan file using container path.
            result = client.scan(container_path)

            if not result:
                raise RuntimeError("No scan result returned")

            file_result = result.get(container_path)

            if not file_result:
                raise RuntimeError(
                    "File missing from antivirus scan response"
                )

            status, signature = file_result

            if status == "OK":

                return AntivirusReport(
                    status=AntivirusStatus.CLEAN,
                )

            if status == "FOUND":

                return AntivirusReport(
                    status=AntivirusStatus.INFECTED,
                    signature=signature,
                    reason="Malware detected",
                )

            return AntivirusReport(
                status=AntivirusStatus.ERROR,
                reason=f"Unexpected scanner response: {status}",
            )

        except Exception as exc:

            # Drop the (possibly wedged) per-thread socket so the next scan
            # in this thread reconnects cleanly.
            self._discard_client()
            return AntivirusReport(
                status=AntivirusStatus.ERROR,
                reason=str(exc),
            )
