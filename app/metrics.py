"""Measure score traffic in a bounded, process-local window and expose it to /ops."""

from bisect import bisect_left
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import logging
from math import ceil
import os
from threading import Lock
from time import monotonic, time
from uuid import uuid4

from flask import Flask, g, jsonify, request


WINDOW_SECONDS = 60
# Histogram upper bounds, in milliseconds. The last bin retains its observed max.
LATENCY_BOUNDS = (1, 2, 4, 8, 12, 16, 24, 32, 48, 64, 96, 128, 160,
                  200, 256, 384, 512, 750, 1000, 2000, 5000)


def utcText(timestamp: float) -> str:
    """Format a Unix timestamp consistently for browser clients and logs."""
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat(timespec="seconds")


@dataclass
class ScoreBucket:
    """Aggregate one second of score reads in fixed-size latency bins."""

    second: int
    requests: int = 0
    errors: int = 0
    peakInFlight: int = 0
    maxMs: float = 0
    counts: list[int] = field(default_factory=lambda: [0] * (len(LATENCY_BOUNDS) + 1))

    def record(self, durationMs: float, status: int, inFlight: int) -> None:
        """Add a completed response, including client and server HTTP errors."""
        self.requests += 1
        self.errors += int(status >= 400)
        self.maxMs = max(self.maxMs, durationMs)
        self.peakInFlight = max(self.peakInFlight, inFlight)
        self.counts[bisect_left(LATENCY_BOUNDS, durationMs)] += 1


def percentile95(buckets: list[ScoreBucket]) -> float:
    """Return the p95 upper bin edge, or the observed maximum in the overflow bin."""
    total = sum(bucket.requests for bucket in buckets)
    if total == 0:
        return 0
    rank = ceil(0.95 * total)
    cumulative = 0
    for index, upperBound in enumerate(LATENCY_BOUNDS):
        cumulative += sum(bucket.counts[index] for bucket in buckets)
        if cumulative >= rank:
            return upperBound
    return round(max(bucket.maxMs for bucket in buckets), 2)


class RequestMetrics:
    """Keep one minute of score traffic and a redacted tail of application requests."""

    def __init__(self) -> None:
        """Allocate the process-local counters once at startup."""
        self.started = monotonic()
        self.clockOrigin = time() - self.started
        self.lock = Lock()
        self.buckets = deque(maxlen=WINDOW_SECONDS)
        self.recent = deque(maxlen=20)
        self.inFlight = 0
        self.lastUpdate = None
        self.total = 0

    def beginRead(self) -> None:
        """Count score reads currently being processed by an application thread."""
        with self.lock:
            self.inFlight += 1

    def finish(self, entry: dict, isScoreRead: bool, isScoreWrite: bool) -> bool:
        """Record a response and decide whether to emit a structured request log."""
        with self.lock:
            now = monotonic()
            if isScoreRead:
                second = int(now)
                if not self.buckets or self.buckets[-1].second != second:
                    self.buckets.append(ScoreBucket(second))
                self.buckets[-1].record(entry["durationMs"], entry["status"], self.inFlight)
                self.inFlight -= 1
            if isScoreWrite and 200 <= entry["status"] < 300:
                self.lastUpdate = now
            self.total += 1
            self.recent.appendleft(entry)
            # Always retain failures, slow requests and writes. Sample routine reads.
            return (entry["status"] >= 400 or entry["durationMs"] >= 200
                    or entry["method"] != "GET" or self.total % 100 == 1)

    def snapshot(self) -> dict:
        """Summarize the trailing window and produce six ten-second chart buckets."""
        with self.lock:
            now = monotonic()
            firstSecond = int(now) - WINDOW_SECONDS + 1
            active = [bucket for bucket in self.buckets if bucket.second >= firstSecond]
            requests = sum(bucket.requests for bucket in active)
            errors = sum(bucket.errors for bucket in active)
            uptime = max(0, now - self.started)
            chart = []
            for offset in range(0, WINDOW_SECONDS, 10):
                first = firstSecond + offset
                group = [bucket for bucket in active if first <= bucket.second < first + 10]
                chart.append({
                    "timeUtc": utcText(self.clockOrigin + first),
                    "requests": sum(bucket.requests for bucket in group),
                    "errors": sum(bucket.errors for bucket in group),
                    "p95Ms": percentile95(group),
                })
            age = None if self.lastUpdate is None else round(now - self.lastUpdate, 1)
            return {
                "windowSeconds": WINDOW_SECONDS,
                "processId": os.getpid(),
                "uptimeSeconds": int(uptime),
                "scoreAgeSeconds": age,
                "scoreReads": {
                    "requests": requests,
                    "requestsPerSecond": round(requests / min(WINDOW_SECONDS, max(1, uptime)), 2),
                    "p95Ms": percentile95(active),
                    "errors": errors,
                    "errorRatePercent": round(100 * errors / requests, 2) if requests else 0,
                    "inFlight": self.inFlight,
                    "peakInFlight": max([self.inFlight] + [bucket.peakInFlight for bucket in active]),
                },
                "recent": list(self.recent),
                "buckets": chart,
            }


def installMetrics(app: Flask) -> None:
    """Attach metrics middleware and a read-only dashboard endpoint to a Flask app."""
    metrics = RequestMetrics()
    logger = logging.getLogger("bracket.requests")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        logger.addHandler(logging.StreamHandler())
        logger.propagate = False

    @app.before_request
    def startMeasurement() -> None:
        """Classify the route using its template to keep invite codes out of telemetry."""
        rule = request.url_rule.rule if request.url_rule else "unmatched"
        if request.endpoint == "static" or rule in {"/api/metrics", "/healthz", "/ops", "/"}:
            return
        g.measuredRoute = rule
        g.requestStarted = monotonic()
        g.telemetryId = uuid4().hex[:16]
        g.isScoreRead = request.method == "GET" and rule.startswith("/api/games/")
        if g.isScoreRead:
            metrics.beginRead()

    @app.after_request
    def finishMeasurement(response):
        """Publish per-response timing after application work has completed."""
        if not hasattr(g, "measuredRoute"):
            return response
        durationMs = round((monotonic() - g.requestStarted) * 1000, 3)
        entry = {
            "requestId": g.telemetryId,
            "timeUtc": utcText(time()),
            "method": request.method,
            "route": g.measuredRoute,
            "status": response.status_code,
            "durationMs": durationMs,
        }
        isScoreWrite = request.method == "POST" and g.measuredRoute.startswith("/api/admin/games/")
        if metrics.finish(entry, g.isScoreRead, isScoreWrite):
            logger.info(json.dumps(entry, separators=(",", ":")))
        response.headers["X-Request-ID"] = g.telemetryId
        response.headers["Server-Timing"] = f"app;dur={durationMs}"
        return response

    @app.get("/api/metrics")
    def getMetrics():
        """Return the process-local measurements used by the operations dashboard."""
        response = jsonify(metrics.snapshot())
        response.headers["Cache-Control"] = "no-store"
        return response
