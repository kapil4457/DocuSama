"""Health endpoint contract: /live (no I/O), /ready (secret-guarded,
timeout-bounded), /health (compat, never blocking the event loop)."""

from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("JWT_SECRET_KEY", "unit-test-secret")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from api.base_controller import router as health_router  # noqa: E402


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(health_router)
    return TestClient(app)


class TestHealthEndpoints(unittest.TestCase):
    def test_live_performs_no_dependency_io(self):
        client = _client()

        def _explode():
            raise AssertionError("liveness must not touch dependencies")

        with patch("api.base_controller.run_all_health_checks", _explode):
            response = client.get("/live")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "alive")

    def test_health_reports_unhealthy_checks_as_503(self):
        client = _client()
        with patch(
            "api.base_controller.run_all_health_checks",
            lambda: (False, {"database": None}),
        ):
            response = client.get("/health")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["status"], "unhealthy")

    def test_health_times_out_instead_of_hanging(self):
        """A stalled dependency degrades to a bounded 503 — the endpoint
        must never hang the caller (or the event loop)."""
        client = _client()

        def _stalled():
            time.sleep(1.0)
            return True, {}

        with patch("api.base_controller.run_all_health_checks", _stalled), \
                patch("api.base_controller._health_timeout_seconds", return_value=0.05):
            response = client.get("/health")
        self.assertEqual(response.status_code, 503)
        self.assertIn("health timeout", response.json()["detail"])

    def test_ready_open_without_configured_secret(self):
        client = _client()
        with patch.dict(os.environ, {}, clear=False), \
                patch("api.base_controller.run_all_health_checks", lambda: (True, {})):
            saved = os.environ.pop("READINESS_SECRET", None)
            try:
                response = client.get("/ready")
            finally:
                if saved is not None:
                    os.environ["READINESS_SECRET"] = saved
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "healthy")

    def test_ready_requires_secret_when_configured(self):
        client = _client()
        with patch.dict(os.environ, {"READINESS_SECRET": "ops-secret"}), \
                patch("api.base_controller.run_all_health_checks", lambda: (True, {})):
            unauthorized = client.get("/ready")
            self.assertEqual(unauthorized.status_code, 401)

            ok = client.get(
                "/ready", headers={"X-Readiness-Secret": "ops-secret"}
            )
            self.assertEqual(ok.status_code, 200)
            self.assertEqual(ok.json()["status"], "healthy")

            wrong = client.get(
                "/ready", headers={"X-Readiness-Secret": "not-the-secret"}
            )
            self.assertEqual(wrong.status_code, 401)


if __name__ == "__main__":
    unittest.main()
