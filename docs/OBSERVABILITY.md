# Observability and incident triage

Use the app on port 8000 to generate traffic and the independent monitor on port 8001 to observe it. Select **Start fresh** for a new session, then inspect the same two-second interval across components. [Start the services](../README.md#run-on-windows) · [Generate traffic](../README.md#observe-live-traffic)

## Dashboards and sampling

**The app dashboard on port 8000** uses `/api/metrics` for a trailing minute of game-read traffic. It shows read rate, p95 latency, HTTP errors, concurrent reads and time since a successful score write observed by that process. An old score alone can mean a quiet match. The page shows up to 12 recent requests from an in-memory tail of 20. Separately, the structured process log samples routine reads and records slow requests, writes and HTTP errors with route templates and request IDs. **Simulate 20 fans** sends 100 real reads over ten seconds so an operator can see the effect of traffic.

**The monitor on port 8001** runs in its own process. One sampler for all viewers checks `/healthz` and separately reads `/api/telemetry` on a two-second cadence, even with no browser open. Each request uses a 0.8-second socket timeout. Readiness exercises the HTTP path and a read from SQLite. The exporter supplies cumulative counts and latency histograms from the target process's memory. Its own scrapes and readiness checks do not add fan traffic. Configure one loopback target per monitor. To cover both processes of a scaled service, collect from each independently.

**History and gaps.** `GET /api/history?seconds=300` returns recent observations from the monitor's 15-minute in-memory history. Add `since=<Unix milliseconds>` to start a view at a specific time. **Start fresh** resets the current tab's viewing boundary. It preserves other viewers and the collected history. The collector calculates rates and latency bins only across valid, consecutive exports from the same app instance. A fresh view excludes intervals that began before its boundary. Failed scrapes and restarts break the series. A healthy interval with zero calls has a measured zero count and no latency sample. An interval with no usable scrape has unknown traffic and latency. Restarting the monitor clears its history.

**State labels.** **Up** requires successful readiness and a compatible telemetry export. **Degraded** means some HTTP response arrived, but at least one check failed. Valid telemetry can still describe application work during a readiness failure. **Down** means neither probe received HTTP response headers. The dashboard itself remains accessible while its target is down.

## Where latency is measured

| Observation | Clock boundaries | What it helps explain |
| --- | --- | --- |
| Readiness, outside the app | Monitor starts just before issuing `GET /healthz`. On success it reads and decodes the response body. An HTTP error is timed through receipt of the status and headers. The endpoint reports its app and SQLite time in `Server-Timing`. | A probe measures whether this host can reach the app and read its database. Its external time includes connection setup, scheduling and work waiting for an app thread. The DB span opens a connection and fetches the tournament row. |
| HTTP handlers | App hooks measure elapsed time around an instrumented request. Operation groups distinguish score reads, bracket submissions and score publication. | Shows which path gets slow. The app timer begins after Waitress dispatches to Flask. `Server-Timing` on game responses lets the load driver compare an individual request across boundaries. |
| Score and entry internals | Timers surround connection setup, the game and event queries, row conversion, cache lock/hit work and `BEGIN IMMEDIATE`. A separate timer runs after the write lock is acquired through commit or rollback. The bracket and score operations have their own spans. | Distinguishes database waits, Python work and cache reuse. Some spans contain others. Histograms report the p95 bin's upper edge or an overflow lower bound. Adding their p95 values cannot reconstruct a request. |
| Load-driver end to end | For a successful read, the driver measures intended arrival to completed body and records time before and after dispatch. It counts offered arrivals dropped before dispatch separately. | Measures the driver's waiting time and request latency together. A passed readiness check can coexist with poor game-read p95 or missed arrivals under heavy load. |

## Follow a symptom to evidence

A component count represents operations. A pool-page request can fetch three games and contribute three SQLite game reads. A cached game response records the cache-lock acquisition separately from converting the cached snapshot to JSON, and skips the game SQL query.

The two viewpoints answer different operational questions. An external probe shows the symptoms a client can observe. Internal timings help locate the work that contributed to those symptoms. The monitor also shows the count behind each p95 so the operator can distinguish a single slow save from a sustained pattern. [Google SRE on monitoring distributed systems](https://sre.google/sre-book/monitoring-distributed-systems/) · [Prometheus on interpreting histogram quantiles](https://prometheus.io/docs/practices/histograms/)

| Signal | First checks |
| --- | --- |
| Both probes receive no HTTP response | Inspect the target URL, port and app terminal. The independent monitor can report an unreachable target. This observation alone cannot identify a process crash, a host/network failure or a sufficiently long stall. |
| Telemetry replies, but readiness fails | Inspect the readiness HTTP status, app log and database path. The process can export counters while its SQLite query fails. Readiness only checks a read, so a healthy probe can coexist with blocked writes. |
| Submissions or score publications slow | Compare writer acquisition time with time in the write transaction and the relevant handler. A long acquisition suggests another writer holds SQLite. HTTP 409 can be expected for a locked bracket or stale revision. HTTP 5xx faults and HTTP 4xx rejections are counted separately. |
| Game reads slow | Compare cache hits/misses, connection time, SQLite read time and row-conversion time. A short SQLite span alongside high cache-lock wait points to serialized work in the app. Check sample counts as well as p95 during light traffic. |
| Clients slow while app spans stay short | Compare the load driver's before-dispatch and after-dispatch times. Rising before-dispatch time or drops identifies waiting in the driver. A large gap after dispatch can include network, Waitress queueing and response transfer. This service does not time each of those separately. |
| Readiness succeeds while telemetry fails | The readiness route is responding. Inspect the exporter status, payload compatibility and next scrape. The monitor marks the sample degraded and app measurements for the gap are unknown. |

An integration check against a disposable database exercised those distinctions. All 24 game reads appeared in the collector, with observations for both SQLite reads and cache hits. Holding a SQLite write lock delayed a pool creation while the readiness read continued to pass. Making the tournament table unavailable yielded HTTP 500 on readiness alongside a valid telemetry export. Stopping the target produced **Down** while the monitor still served its page. A restarted target began a fresh counter series and resumed reporting rates after the next sample.

The load driver uses the same game endpoint as a fan. Compare client-side latency and completions with what each worker observed. The performance report records the workload, service-level thresholds, scaling result and experiment limits. [Performance report](PERFORMANCE.md) · [Recorded benchmark data](benchmarks/benchmark-results.json)
