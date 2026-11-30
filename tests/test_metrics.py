"""Verify operational counters, bounded history, privacy, and fresh-window semantics."""

import json
import unittest
from unittest.mock import patch

from flask import Flask

from app.metrics import RequestMetrics, installMetrics


class OperationsTests(unittest.TestCase):
    """Exercise the score-read dashboard through actual Flask middleware."""

    def testDashboardTracksSuccessAndFailure(self):
        """Count both responses, redact URL identifiers and exclude self-scrapes."""
        app = Flask(__name__)
        installMetrics(app)

        @app.get("/api/games/<gameId>")
        def score(gameId):
            """Emulate a valid and a missing game behind the measured route."""
            return {"id": gameId}, 200 if gameId == "sf1" else 404

        client = app.test_client()
        result = client.get("/api/games/sf1")
        self.assertIn("X-Request-ID", result.headers)
        self.assertRegex(result.headers["Server-Timing"], r"^app;dur=[0-9.]+$")
        client.get("/api/games/private-example")
        client.get("/api/metrics")
        dashboard = client.get("/api/metrics").json
        self.assertEqual(2, dashboard["scoreReads"]["requests"])
        self.assertEqual(1, dashboard["scoreReads"]["errors"])
        self.assertEqual(0, dashboard["scoreReads"]["inFlight"])
        self.assertEqual(2, sum(bucket["requests"] for bucket in dashboard["buckets"]))
        self.assertNotIn("private-example", json.dumps(dashboard))

    def testExpiredSamplesAndRecentWrites(self):
        """Expire old traffic while retaining the age of the process's last score update."""
        with patch("app.metrics.monotonic", return_value=100):
            metrics = RequestMetrics()
            metrics.beginRead()
            entry = {"status": 200, "method": "GET", "durationMs": 1.7}
            metrics.finish(entry, True, False)
            self.assertEqual(2, metrics.snapshot()["scoreReads"]["p95Ms"])
            self.assertIsNone(metrics.snapshot()["scoreAgeSeconds"])
            metrics.finish(dict(entry, method="POST"), False, True)
        with patch("app.metrics.monotonic", return_value=162):
            result = metrics.snapshot()
            self.assertEqual(0, result["scoreReads"]["requests"])
            self.assertEqual(62, result["scoreAgeSeconds"])
