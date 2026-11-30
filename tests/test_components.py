"""Check component telemetry against actual requests, including contention and probe failures."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.metrics import COMPONENT_BOUNDS, COMPONENTS, ComponentHistogram
from app.storage import connect
from app.web import createApp


class ComponentTests(unittest.TestCase):
    """Use an isolated tournament and compare cumulative snapshots across real requests."""

    def setUp(self):
        """Create a fresh instance with caching enabled and an unexpired deadline."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "tournament.sqlite3"
        self.app = createApp(self.path, adminKey="private-test-key",
                             deadline="2099-01-01T00:00:00Z")
        self.client = self.app.test_client()

    def snapshot(self):
        """Read and validate shape and invariants on every exported histogram."""
        exported = self.client.get("/api/telemetry").json
        self.assertEqual(exported["schemaVersion"], 1)
        self.assertEqual(exported["boundsMs"], list(COMPONENT_BOUNDS))
        self.assertEqual(set(exported["components"]), set(COMPONENTS))
        for histogram in exported["components"].values():
            self.assertEqual(len(histogram["bins"]), len(COMPONENT_BOUNDS) + 1)
            self.assertEqual(sum(histogram["bins"]), histogram["count"])
            self.assertLessEqual(histogram["errors"] + histogram["rejected"], histogram["count"])
            self.assertLessEqual(histogram["maxMs"], histogram["totalMs"])
        return exported

    def testCachePathsAndIncarnation(self):
        """A miss and hit take distinct paths, scraping leaves counters alone, and restarts reset them."""
        started = self.snapshot()
        for path in ("/api/telemetry", "/api/metrics", "/healthz", "/", "/ops", "/static/icon.svg"):
            reply = self.client.get(path)
            self.assertEqual(reply.status_code, 200)
            reply.close()
        self.assertEqual(started["components"], self.snapshot()["components"])
        self.assertEqual(self.app.config["SCORE_CACHE_SECONDS"], 1)
        with patch("app.web.monotonic", return_value=10.0):
            self.assertEqual(self.client.get("/api/games/sf1").headers["X-Score-Source"], "sqlite")
            self.assertEqual(self.client.get("/api/games/sf1").headers["X-Score-Source"], "cache")
        self.assertEqual(self.client.get("/api/games/private-id").status_code, 404)
        snapshot = self.snapshot()
        self.assertEqual(started["instanceId"], snapshot["instanceId"])
        self.assertNotIn("private-id", json.dumps(snapshot))
        histograms = snapshot["components"]
        for key in ("db_connect", "cache_hit", "sqlite_game_read", "game_materialize"):
            self.assertEqual(histograms[key]["count"], 1)
        self.assertEqual(histograms["cache_lock_wait"]["count"], 2)
        self.assertEqual(histograms["http_score_read"]["count"], 3)
        self.assertEqual(histograms["http_score_read"]["rejected"], 1)
        self.assertEqual(histograms["http_score_read"]["errors"], 0)
        self.assertEqual(snapshot["counters"],
                         dict(cacheHits=1, cacheMisses=1, cacheBypasses=0,
                              httpSuccess=2, httpRejected=1, httpFaults=0))
        uncached = createApp(self.path, adminKey="private-test-key", scoreCacheSeconds=0).test_client()
        self.assertEqual(uncached.get("/api/games/sf2").status_code, 200)
        restarted = uncached.get("/api/telemetry").json
        self.assertNotEqual(snapshot["instanceId"], restarted["instanceId"])
        self.assertEqual(restarted["counters"]["cacheBypasses"], 1)
        self.assertEqual(restarted["components"]["cache_lock_wait"]["count"], 0)
        self.assertEqual(restarted["components"]["db_connect"]["count"], 1)

    def testHistogramBoundariesAndOverflow(self):
        """An exact upper bound stays in its bin while larger values use the next or overflow bin."""
        histogram = ComponentHistogram()
        histogram.record(COMPONENT_BOUNDS[0], 200)
        histogram.record(COMPONENT_BOUNDS[0] + 0.001, 409)
        histogram.record(COMPONENT_BOUNDS[-1] + 500, 503)
        snapshot = histogram.snapshot()
        self.assertEqual((snapshot["bins"][0], snapshot["bins"][1], snapshot["bins"][-1]), (1, 1, 1))
        self.assertEqual((snapshot["count"], snapshot["errors"], snapshot["rejected"]), (3, 1, 1))
        self.assertEqual(snapshot["maxMs"], COMPONENT_BOUNDS[-1] + 500)

    def testWriterSpansAndRejections(self):
        """Measure authorized business operations, successful writes and expected stale revisions."""
        token = self.client.get("/api/state").json["csrfToken"]
        headers = {"X-CSRF-Token": token}
        code = self.client.post("/api/pools", json={"name": "Private pool"}, headers=headers).json["code"]
        picks = {"sf1": "Amherst", "sf2": "Carnegie Mellon", "final": "Amherst"}
        entry = {"name": "Private member", "picks": picks}
        entryPath = f"/api/pools/{code}/entries"
        self.assertEqual(self.client.post(entryPath, json=entry, headers=headers).status_code, 200)
        self.assertEqual(self.client.post(entryPath, json=entry).status_code, 403)
        game = {"status": "live", "homeScore": 1, "awayScore": 0, "version": 0, "message": "Private note"}
        self.assertEqual(self.client.post("/api/admin/games/sf1", headers=headers, json=game).status_code, 403)
        self.client.post("/api/admin/login", headers=headers, json={"key": "private-test-key"})
        self.assertEqual(self.client.post("/api/admin/games/sf1", headers=headers, json=game).status_code, 200)
        self.assertEqual(self.client.post("/api/admin/games/sf1", headers=headers, json=game).status_code, 409)
        self.assertEqual(self.client.post(entryPath, json=entry, headers=headers).status_code, 409)
        snapshot = self.snapshot()
        data = snapshot["components"]
        for component, count, rejected in (("http_score_publish", 3, 2), ("score_publish", 2, 1),
                                            ("http_bracket_submit", 3, 2), ("bracket_submit", 2, 1),
                                            ("sqlite_writer_wait", 5, 0), ("sqlite_write_transaction", 5, 2)):
            self.assertEqual((data[component]["count"], data[component]["rejected"]), (count, rejected))
            self.assertEqual(data[component]["errors"], 0)
        for secret in (code, token, "Private member", "Private pool", "Private note", "private-test-key"):
            self.assertNotIn(secret, json.dumps(snapshot))

    def testBusyWriterAndReadinessFailure(self):
        """An unsuccessful BEGIN and a read failure identify the affected boundary, even under error."""
        token = self.client.get("/api/state").json["csrfToken"]

        def impatientConnect(path):
            """Preserve production transaction behavior with a short contention timeout for the test."""
            db = connect(path)
            db.execute("PRAGMA busy_timeout=20")
            return db

        blocker = connect(self.path)
        try:
            blocker.execute("BEGIN IMMEDIATE")
            with patch("app.web.connect", side_effect=impatientConnect):
                result = self.client.post("/api/pools", json={"name": "Blocked"},
                                          headers={"X-CSRF-Token": token})
            self.assertEqual(result.status_code, 503)
        finally:
            blocker.close()
        before = self.snapshot()
        self.assertEqual(before["counters"]["httpFaults"], 1)
        self.assertEqual(before["components"]["sqlite_writer_wait"]["errors"], 1)
        self.assertEqual(before["components"]["sqlite_write_transaction"]["count"], 0)
        self.assertGreaterEqual(before["components"]["sqlite_writer_wait"]["maxMs"], 10)
        health = self.client.get("/healthz")
        self.assertRegex(health.headers["Server-Timing"], r"^app;dur=[0-9.]+, db;dur=[0-9.]+$")
        with patch("app.web.connect", side_effect=sqlite3.OperationalError("test read failure")):
            failure = self.client.get("/healthz")
            self.assertEqual(failure.status_code, 500)
            self.assertRegex(failure.headers["Server-Timing"], r"^app;dur=[0-9.]+, db;dur=[0-9.]+$")
            self.assertEqual(self.snapshot()["components"], before["components"])
            self.assertEqual(self.client.get("/api/games/sf1").status_code, 500)
        failed = self.snapshot()
        self.assertEqual(failed["components"]["db_connect"]["errors"], 1)
        self.assertEqual(failed["components"]["http_score_read"]["errors"], 1)
        db = connect(self.path)
        try:
            db.execute("DELETE FROM tournament")
        finally:
            db.close()
        self.assertEqual(self.client.get("/healthz").status_code, 503)
        self.assertEqual(self.snapshot()["counters"], failed["counters"])
