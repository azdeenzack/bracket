"""Probe the bracket service and keep bounded interval observations independently of Flask traffic."""

from collections import deque
from http.client import HTTPConnection, HTTPException
from ipaddress import ip_address
import json
from math import ceil, isfinite
from threading import Event, Lock, Thread
from time import monotonic, time
from urllib.parse import urlsplit


INTERVAL_SECONDS = 2
RETENTION_SECONDS = 900
PROBE_TIMEOUT = 0.8
MAX_BODY_BYTES = 128 * 1024
COMPONENTS = {
    "http_request": ("Application HTTP", "Flask request handling across measured application routes."),
    "http_score_read": ("Game read HTTP", "A fan's game request from Flask entry through response creation."),
    "http_bracket_submit": ("Bracket submission HTTP", "Full application handling of a player's submission."),
    "http_score_publish": ("Score publication HTTP", "Full application handling of a scorekeeper's update."),
    "cache_lock_wait": ("Cache lock wait", "Time spent acquiring the process-local score cache lock."),
    "cache_hit": ("Cached score", "Time to serve a reusable game snapshot on a cache hit."),
    "db_connect": ("Database connection", "Open SQLite and apply the per-connection settings."),
    "sqlite_game_read": ("Game SQL reads", "Fetch the game and its event history from SQLite."),
    "game_materialize": ("Build game snapshot", "Convert fetched rows into the game response structure."),
    "sqlite_writer_wait": ("SQLite writer wait", "Wait for BEGIN IMMEDIATE before modifying tournament state."),
    "sqlite_write_transaction": ("SQLite write transaction", "Work after the writer lock is acquired through commit or rollback."),
    "bracket_submit": ("Save bracket", "Validate and store a player's entry in the domain operation."),
    "score_publish": ("Publish score", "Apply a revision-checked result and advance the winner when final."),
}
COUNTER_NAMES = ("httpSuccess", "httpRejected", "httpFaults", "cacheHits", "cacheMisses", "cacheBypasses")


def localTarget(address):
    """Accept a fixed loopback origin from the operator when starting the monitor."""
    parsed = urlsplit(address)
    host = parsed.hostname or ""
    local = host == "localhost"
    if not local:
        try:
            local = ip_address(host).is_loopback
        except ValueError:
            local = False
    if (not local or parsed.scheme != "http" or parsed.username is not None
            or parsed.password is not None or parsed.path not in ("", "/")
            or parsed.query or parsed.fragment or parsed.port == 0):
        raise ValueError("Use a loopback HTTP origin, for example http://127.0.0.1:8000.")
    return parsed.geturl().rstrip("/")


def serverTiming(header):
    """Read the application's readiness and DB timings when supplied for this request."""
    timings = {}
    for field in header.split(","):
        name, _, value = field.strip().partition(";dur=")
        if name in {"app", "db"}:
            try:
                duration = float(value)
                if duration >= 0 and isfinite(duration):
                    timings[name] = duration
            except ValueError:
                continue
    return timings


def probe(target, path):
    """Read one fixed route without redirects and preserve HTTP vs transport failures."""
    parsed = urlsplit(target)
    connection = HTTPConnection(parsed.hostname, parsed.port or 80, timeout=PROBE_TIMEOUT)
    started = monotonic()
    result = {"ok": False, "httpStatus": None, "ms": None, "detail": "",
              "appMs": None, "dbMs": None}
    payload = None
    try:
        connection.request("GET", path, headers={"Accept": "application/json"})
        response = connection.getresponse()
        result["httpStatus"] = response.status
        timings = serverTiming(response.getheader("Server-Timing", ""))
        result.update(appMs=timings.get("app"), dbMs=timings.get("db"))
        if response.status != 200:
            result["detail"] = f"HTTP {response.status}"
        else:
            body = response.read(MAX_BODY_BYTES + 1)
            if len(body) <= MAX_BODY_BYTES:
                payload = json.loads(body)
            if not isinstance(payload, dict):
                raise ValueError("Expected a JSON object")
            result.update(ok=True, detail="OK")
    except TimeoutError:
        result["detail"] = "Timed out"
    except (OSError, HTTPException):
        result["detail"] = "Connection failed"
    except (ValueError, UnicodeError):
        result["detail"] = "Invalid JSON response"
    finally:
        result["ms"] = round((monotonic() - started) * 1000, 2)
        connection.close()
    return result, payload


def validExport(data):
    """Check the exporter schema before using cumulative counts in a rate calculation."""
    def natural(value):
        """Accept nonnegative integers for cumulative counters."""
        return type(value) is int and value >= 0

    def duration(value):
        """Accept a finite nonnegative numeric duration in milliseconds."""
        return type(value) in (int, float) and isfinite(value) and value >= 0

    try:
        if not (data["schemaVersion"] == 1 and isinstance(data["instanceId"], str)
                and data["instanceId"] and natural(data["processId"])):
            return False
        bounds = data["boundsMs"]
        if not (isinstance(bounds, list) and 1 <= len(bounds) <= 128
                and all(duration(limit) and limit > 0 for limit in bounds)
                and all(a < b for a, b in zip(bounds, bounds[1:]))):
            return False
        if not all(natural(data["counters"][key]) for key in COUNTER_NAMES):
            return False
        for key in COMPONENTS:
            item = data["components"][key]
            bins = item["bins"]
            if not (isinstance(bins, list) and len(bins) == len(bounds) + 1
                    and all(natural(value) for value in bins)
                    and all(natural(item[name]) for name in ("count", "errors", "rejected"))
                    and sum(bins) == item["count"] and duration(item["totalMs"])):
                return False
    except (KeyError, TypeError, OverflowError):
        return False
    return True


def intervalTiming(previous, current, bounds):
    """Difference two histograms and report the upper bound of the interval's p95 bin."""
    counts = [end - start for start, end in zip(previous["bins"], current["bins"])]
    count = sum(counts)
    totalMs = current["totalMs"] - previous["totalMs"]
    errors = current["errors"] - previous["errors"]
    rejected = current["rejected"] - previous["rejected"]
    if min(counts) < 0 or min(totalMs, errors, rejected) < 0:
        raise ValueError("Component counters reset")
    p95 = None
    overflow = False
    if count:
        rank = ceil(count * 0.95)
        cumulative = 0
        for index, hits in enumerate(counts):
            cumulative += hits
            if cumulative >= rank:
                overflow = index == len(bounds)
                p95 = bounds[-1] if overflow else bounds[index]
                break
    return {"count": count, "errors": errors, "rejected": rejected,
            "p95Ms": p95, "meanMs": round(totalMs / count, 4) if count else None,
            "overflow": overflow}


def intervalStats(previous, current, elapsed):
    """Compute the traffic and component timings for a consecutive pair of valid scrapes."""
    if elapsed <= 0 or previous["boundsMs"] != current["boundsMs"]:
        raise ValueError("The histogram layout or time interval changed")
    counts = {name: current["counters"][name] - previous["counters"][name] for name in COUNTER_NAMES}
    if any(value < 0 for value in counts.values()):
        raise ValueError("Application counters reset")
    timings = {
        name: intervalTiming(previous["components"][name], current["components"][name], current["boundsMs"])
        for name in COMPONENTS
    }
    requests = counts.pop("httpSuccess") + counts["httpRejected"] + counts["httpFaults"]
    rates = {
        "requestsPerSecond": round(requests / elapsed, 2),
        "scoreReadsPerSecond": round(timings["http_score_read"]["count"] / elapsed, 2),
        **counts,
    }
    return rates, timings


class Collector:
    """Retain application and readiness evidence even while the target process is offline."""

    def __init__(self, target):
        """Set up a bounded history for one fixed local application."""
        self.target = localTarget(target)
        self.samples = deque(maxlen=RETENTION_SECONDS // INTERVAL_SECONDS + 1)
        self.previous = None
        self.lastSuccess = None
        self.lastInstance = None
        self.lock = Lock()
        self.stopping = Event()

    def collect(self):
        """Probe readiness and the cumulative telemetry endpoint independently."""
        readiness, health = probe(self.target, "/healthz")
        if readiness["ok"] and health.get("status") != "ok":
            readiness.update(ok=False, detail="Readiness check failed")
        scrape, data = probe(self.target, "/api/telemetry")
        if scrape["ok"] and not validExport(data):
            scrape.update(ok=False, detail="Unsupported telemetry response")
        self.record(readiness, scrape, data, int(time() * 1000), monotonic())

    def record(self, readiness, scrape, data, at, tick):
        """Append one observation. A missed scrape or a new process starts a fresh baseline."""
        if readiness["ok"] and scrape["ok"]:
            state = "up"
        elif readiness["httpStatus"] is None and scrape["httpStatus"] is None:
            state = "down"
        else:
            state = "degraded"
        sample = {"at": at, "state": state, "readiness": readiness, "scrape": scrape,
                  "event": None, "pid": None, "instanceId": None, "rates": None,
                  "timings": {}, "intervalStart": None}
        with self.lock:
            if scrape["ok"]:
                instance = data["instanceId"]
                sample.update(pid=data["processId"], instanceId=instance)
                if self.lastInstance is not None and instance != self.lastInstance:
                    sample["event"] = "restarted"
                elif self.previous is None:
                    sample["event"] = "recovered" if self.samples else "baseline"
                else:
                    oldAt, oldTick, oldData = self.previous
                    elapsed = tick - oldTick
                    if elapsed > 2 * INTERVAL_SECONDS or at <= oldAt:
                        sample["event"] = "gap"
                    else:
                        try:
                            sample["rates"], sample["timings"] = intervalStats(oldData, data, elapsed)
                            sample["intervalStart"] = oldAt
                        except ValueError:
                            sample["event"] = "gap"
                self.previous = (at, tick, data)
                self.lastInstance = instance
                self.lastSuccess = at
            else:
                if self.previous or not self.samples:
                    sample["event"] = "gap"
                self.previous = None
            self.samples.append(sample)

    def history(self, seconds, since=0):
        """Provide a consistent view, omitting observations that predate the selected session."""
        now = int(time() * 1000)
        cutoff = max(now - seconds * 1000, since)
        with self.lock:
            samples = []
            for row in self.samples:
                if row["at"] < cutoff:
                    continue
                if row["intervalStart"] is not None and row["intervalStart"] < since:
                    row = dict(row, rates=None, timings={}, intervalStart=None)
                samples.append(row)
            lastSuccess = self.lastSuccess
        return {
            "now": now, "target": self.target, "intervalSeconds": INTERVAL_SECONDS,
            "retentionSeconds": RETENTION_SECONDS, "samples": samples,
            "lastSuccess": lastSuccess if lastSuccess is not None and lastSuccess >= since else None,
            "components": {name: {"label": label, "detail": detail}
                           for name, (label, detail) in COMPONENTS.items()},
        }

    def start(self):
        """Start one sampler for all viewers and return its thread for clean shutdown."""
        def run():
            """Poll on a monotonic cadence, even if no browser currently has the monitor open."""
            while not self.stopping.is_set():
                start = monotonic()
                self.collect()
                self.stopping.wait(max(0, INTERVAL_SECONDS - (monotonic() - start)))

        thread = Thread(target=run, name="touchline-monitor", daemon=True)
        thread.start()
        return thread
