"""Measure rolling score traffic and cumulative component latency for external collection."""

from bisect import bisect_left
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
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
COMPONENT_BOUNDS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 4, 8,
                    16, 32, 64, 100, 150, 200, 300, 500, 1000, 2000, 5000)
COMPONENTS = ("http_request", "http_score_read", "http_bracket_submit", "http_score_publish",
              "cache_lock_wait", "cache_hit", "db_connect", "sqlite_game_read", "game_materialize",
              "sqlite_writer_wait", "sqlite_write_transaction", "bracket_submit", "score_publish")
COUNTERS = ("cacheHits", "cacheMisses", "cacheBypasses", "httpSuccess", "httpRejected", "httpFaults")
HTTP_COMPONENTS = {("GET", "/api/games/<gameId>"): "http_score_read",
                   ("POST", "/api/pools/<code>/entries"): "http_bracket_submit",
                   ("POST", "/api/admin/games/<gameId>"): "http_score_publish"}
requestTrace = ContextVar("requestTrace", default=None)


class Trace:
    """Stage a single request's fixed-name samples for one atomic metrics update."""

    def __init__(self):
        """Allocate small buffers local to this request's thread and context."""
        self.samples = []
        self.counters = []


@contextmanager
def timed(component):
    """Measure a named operation when called inside an instrumented application request."""
    trace = requestTrace.get()
    if trace is None:
        yield
        return
    started = monotonic()
    status = 200
    try:
        yield
    except Exception as error:
        status = getattr(error, "status", 500)
        raise
    finally:
        trace.samples.append((component, (monotonic() - started) * 1000, status))


def countEvent(name):
    """Add a fixed cache outcome to the current request, if one is measured."""
    trace = requestTrace.get()
    if trace is not None:
        trace.counters.append(name)


@dataclass
class ComponentHistogram:
    """Keep disjoint inclusive-upper-bound bins for one component since process startup."""

    count: int = 0
    totalMs: float = 0.0
    maxMs: float = 0.0
    errors: int = 0
    rejected: int = 0
    bins: list[int] = field(default_factory=lambda: [0] * (len(COMPONENT_BOUNDS) + 1))

    def record(self, durationMs, status):
        """Count duration and distinguish expected 4xx rejections from faults."""
        self.count += 1
        self.totalMs += durationMs
        self.maxMs = max(self.maxMs, durationMs)
        self.errors += int(status >= 500)
        self.rejected += int(400 <= status < 500)
        self.bins[bisect_left(COMPONENT_BOUNDS, durationMs)] += 1

    def snapshot(self):
        """Copy the bounded histogram while its owner holds the process metrics lock."""
        return {"count": self.count, "totalMs": self.totalMs, "maxMs": self.maxMs,
                "errors": self.errors, "rejected": self.rejected, "bins": self.bins.copy()}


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
        self.instanceId = uuid4().hex
        self.components = {name: ComponentHistogram() for name in COMPONENTS}
        self.counters = dict.fromkeys(COUNTERS, 0)

    def beginRead(self) -> None:
        """Count score reads currently being processed by an application thread."""
        with self.lock:
            self.inFlight += 1

    def finish(self, entry: dict, isScoreRead: bool, isScoreWrite: bool, trace=None) -> bool:
        """Record a response and decide whether to emit a structured request log."""
        with self.lock:
            now = monotonic()
            if trace is not None:
                for component, elapsed, status in trace.samples:
                    self.components[component].record(elapsed, status)
                for name in trace.counters:
                    self.counters[name] += 1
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

    def telemetry(self):
        """Export cumulative process counters for a collector that differences consecutive scrapes."""
        with self.lock:
            return {"schemaVersion": 1, "instanceId": self.instanceId, "processId": os.getpid(),
                    "startedAt": utcText(self.clockOrigin + self.started), "observedAt": utcText(time()),
                    "boundsMs": COMPONENT_BOUNDS, "counters": self.counters.copy(),
                    "components": {name: histogram.snapshot()
                                   for name, histogram in self.components.items()}}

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
        if rule == "/healthz":
            g.probeStarted = monotonic()
            return
        if request.endpoint == "static" or rule in {"/api/metrics", "/api/telemetry", "/ops", "/"}:
            return
        g.measuredRoute = rule
        g.requestStarted = monotonic()
        g.trace = Trace()
        g.traceToken = requestTrace.set(g.trace)
        g.telemetryId = uuid4().hex[:16]
        g.isScoreRead = request.method == "GET" and rule.startswith("/api/games/")
        if g.isScoreRead:
            metrics.beginRead()

    @app.teardown_request
    def releaseTrace(error):
        """Release the request-local recorder even when Flask propagates an exception."""
        token = g.pop("traceToken", None)
        if token is not None:
            requestTrace.reset(token)

    @app.after_request
    def finishMeasurement(response):
        """Publish per-response timing after application work has completed."""
        if hasattr(g, "probeStarted"):
            elapsedMs = (monotonic() - g.probeStarted) * 1000
            response.headers["Server-Timing"] = f"app;dur={elapsedMs:.3f}, db;dur={g.get('probeDbMs', 0):.3f}"
            return response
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
        status = response.status_code
        trace = g.trace
        trace.samples.append(("http_request", durationMs, status))
        component = HTTP_COMPONENTS.get((request.method, g.measuredRoute))
        if component:
            trace.samples.append((component, durationMs, status))
        if status >= 500:
            outcome = "httpFaults"
        elif status >= 400:
            outcome = "httpRejected"
        else:
            outcome = "httpSuccess"
        trace.counters.append(outcome)
        if metrics.finish(entry, g.isScoreRead, isScoreWrite, trace):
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

    @app.get("/api/telemetry")
    def getTelemetry():
        """Serve the external collector without counting the scrape as application traffic."""
        response = jsonify(metrics.telemetry())
        response.headers["Cache-Control"] = "no-store"
        return response
