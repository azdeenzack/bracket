"""Verify session isolation, outage gaps and interval statistics for the external monitor."""

from copy import deepcopy
import unittest
from unittest.mock import patch

from app.metrics import RequestMetrics
from monitor.collector import Collector, intervalTiming, localTarget, serverTiming, validExport
from monitor.web import createMonitor


class CollectorTests(unittest.TestCase):
    """Use the real export schema with controlled observations and clocks."""

    def setUp(self):
        """Begin with a target at zero traffic and a successful independent readiness probe."""
        self.collector = Collector("http://127.0.0.1:8000")
        self.export = RequestMetrics().telemetry()
        self.export["boundsMs"] = list(self.export["boundsMs"])
        self.healthy = {"ok": True, "httpStatus": 200, "ms": 3.4, "detail": "OK",
                        "appMs": 1.2, "dbMs": 0.9}
        self.offline = dict(self.healthy, ok=False, httpStatus=None, detail="Connection failed",
                            appMs=None, dbMs=None)
        self.client = createMonitor(self.collector).test_client()

    def add(self, second, data, *, readiness=None, scrape=None):
        """Append a sample at a fixed wall and monotonic time and retain an immutable snapshot."""
        self.collector.record(readiness or self.healthy, scrape or self.healthy,
                              deepcopy(data), second * 1000, float(second))

    def history(self, path="/api/history"):
        """Read the history through the same HTTP surface used by the browser."""
        with patch("monitor.collector.time", return_value=1014):
            return self.client.get(path).get_json()

    def testIntervalAndFreshSession(self):
        """Old traffic, partially overlapping intervals and idle periods have different meanings."""
        self.add(1000, self.export)
        stats = self.export["components"]["http_score_read"]
        stats["bins"][1] = 10
        stats["count"] = 10
        stats["totalMs"] = 0.09
        self.export["counters"]["httpSuccess"] = 10
        self.add(1002, self.export)
        self.add(1004, self.export)
        first, busy, idle = self.history()["samples"]
        self.assertIsNone(first["rates"])
        self.assertEqual(5, busy["rates"]["scoreReadsPerSecond"])
        self.assertEqual(0.01, busy["timings"]["http_score_read"]["p95Ms"])
        self.assertEqual(0, idle["rates"]["scoreReadsPerSecond"])
        self.assertIsNone(idle["timings"]["http_score_read"]["p95Ms"])
        fresh = self.history("/api/history?since=1001000")["samples"]
        self.assertEqual(2, len(fresh))
        self.assertIsNone(fresh[0]["rates"])
        self.assertEqual({}, fresh[0]["timings"])

    def testOutageAndCounterReset(self):
        """A healthy exporter can reveal a DB issue. Restarted counters never bridge the outage."""
        self.add(1000, self.export)
        self.add(1002, self.export, readiness=dict(self.healthy, ok=False, httpStatus=503))
        self.add(1004, None, readiness=self.offline, scrape=self.offline)
        self.export["instanceId"] = "another-process"
        self.add(1006, self.export)
        self.add(1008, self.export)
        samples = self.history()["samples"]
        self.assertEqual(["up", "degraded", "down", "up", "up"], [row["state"] for row in samples])
        self.assertIsNone(samples[2]["rates"])
        self.assertEqual("restarted", samples[3]["event"])
        self.assertIsNone(samples[3]["intervalStart"])
        self.assertEqual(0, samples[4]["rates"]["requestsPerSecond"])
        self.assertEqual(1008000, self.history()["lastSuccess"])

    def testScrapeFailuresAndRestoredHistory(self):
        """An invalid export degrades telemetry while the readiness check still succeeds."""
        with patch("monitor.collector.time", return_value=1000), patch(
            "monitor.collector.probe",
            side_effect=[(self.healthy.copy(), {"status": "ok"}), (self.healthy.copy(), {"schemaVersion": 42})],
        ):
            self.collector.collect()
        row = self.history()["samples"][0]
        self.assertEqual("degraded", row["state"])
        self.assertTrue(row["readiness"]["ok"])
        self.assertFalse(row["scrape"]["ok"])
        self.assertIsNone(self.history()["lastSuccess"])

    def testInputBoundaryAndHistogramOverflow(self):
        """Reject malformed input, keep overflow as a lower bound, and parse matching probe timings."""
        self.assertTrue(validExport(self.export))
        bad = deepcopy(self.export)
        bad["components"]["db_connect"]["count"] = 1
        self.assertFalse(validExport(bad))
        self.assertEqual({"app": 2, "db": 1}, serverTiming("app;dur=2, db;dur=1"))
        old = {"bins": [0, 0], "errors": 0, "rejected": 0, "totalMs": 0}
        new = dict(old, bins=[0, 1], totalMs=12)
        self.assertTrue(intervalTiming(old, new, [10])["overflow"])
        for path in ("?seconds=0", "?seconds=9999", "?since=no"):
            self.assertEqual(400, self.client.get("/api/history" + path).status_code)
        for origin in ("http://example.com", "http://user@localhost", "http://localhost/path"):
            with self.assertRaises(ValueError):
                localTarget(origin)
