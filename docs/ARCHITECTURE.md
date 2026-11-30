# Architecture and operating notes

A pool holds friends' predictions for one tournament. All pools follow the same three games, so a single scorekeeper update can affect many independent standings. Each fan predicts two semifinal winners and chooses a champion from those two teams.

## Tournament

| 2026 men's Division III fixture | Kickoff in Columbus, Ohio |
| --- | --- |
| Amherst vs. St. Olaf | December 4 at 3 p.m. Eastern |
| SUNY Cortland vs. Carnegie Mellon | December 4 at 6:30 p.m. Eastern |
| Semifinal winners at Historic Crew Stadium | December 6 at noon Eastern |

The fixture seed uses the host's published schedule. The tournament scorekeeper enters scores manually. [Championship host schedule](https://www.columbussports.org/d3soccer/)

A printable technical overview covers the runtime, transactions and read-scaling configuration. [System diagrams (PDF)](architecture.pdf)

## Request paths

```mermaid
flowchart LR
    Fan["Fan + friend browsers"] -->|"Invite, join, submit picks"| App["Waitress + Flask"]
    Fan -->|"Open game polls every 2 s"| App
    Keeper["Scorekeeper browser"] -->|"Authenticated score + revision"| App
    Ops["Operator browser"] -->|"Traffic demo on :8000/ops"| App
    Ops -->|"Read independent dashboard on :8001"| Monitor["Monitor process"]
    Monitor -->|"Poll target over loopback HTTP"| App
    App -->|"Transactional state"| Db[("Local SQLite")]
    App -->|"Route, status, time, request ID"| Log["Process log"]
```

Waitress serves a Flask application and the static browser UI on port 8000. A second process on port 8001 observes the configured app target over HTTP. The monitor has its own lifecycle and can serve its dashboard during an app outage. Both processes share the laptop's power and network, so host failure takes out both. The app's database persists pool ownership, submitted entries, the tournament lock and game revisions. Opening an invite loads the pool. Saving a bracket adds the fan to its standings. Keep the database on a local disk. The benchmark can place two app processes on the same host and distribute reads between them. Both use the same database.

## From picks to points

1. **Join.** A fan creates a pool and shares its six-letter uppercase code or invitation URL. A friend joins from a separate browser session. Pool membership confers access to the pool. The code grants no scorekeeper privileges.
2. **Submit.** The server checks the submitting member, the effective tournament deadline and the validity of all three picks within one write transaction. A competing lock or submission must acquire the SQLite writer lock before it can change state. Each member has one entry per pool and can revise it until lock.
3. **Lock.** Entries close at the first semifinal kickoff, when the scorekeeper explicitly locks the tournament, or when a game starts. Entry writes check the effective lock on the server. A browser with an old form cannot extend the deadline. Members can compare others' picks after lock.
4. **Publish.** The scorekeeper sends absolute goals, match status and the revision they viewed. An accepted update changes the score and revision together. A stale editor must reload. A tied final score requires a shootout winner. Finalizing a semifinal advances the winning team to the championship in the same transaction.
5. **Score.** Every finalized game is worth one point for a correct winner. A live lead awards no point. Standings are derived from saved picks and official demo finals. A wrong prediction stays visible as part of the original entry.

## Observing the app and its dependencies

An open match polls a read-only game endpoint every two seconds. The viewer shows the latest successful fetch and flags refresh failures. A reopened match reads the current snapshot. The default cache TTL is zero. With `--score-cache-seconds 1`, the writer clears its own cache on a successful update. Another process can serve its preceding snapshot for up to one second, followed by the browser's next poll. This trades a bounded delay for fewer database reads during a popular match.

**The app dashboard on port 8000** uses `/api/metrics` for a trailing minute of game-read traffic. It shows read rate, p95 latency, HTTP errors, concurrent reads and time since a successful score write observed by that process. An old score alone can mean a quiet match. The request log samples routine reads and records slow requests, writes and HTTP errors with route templates and request IDs. **Simulate 20 fans** sends 100 real reads over ten seconds so an operator can see the effect of traffic.

**The monitor on port 8001** runs in its own process. One sampler for all viewers checks `/healthz` and separately reads `/api/telemetry` on a two-second cadence, even with no browser open. Each request uses a 0.8-second socket timeout. Readiness exercises the HTTP path and a read from SQLite. The exporter supplies cumulative counts and latency histograms from the target process's memory. Its own scrapes and readiness checks do not add fan traffic. Configure one loopback target per monitor. To cover both processes of a scaled service, collect from each independently.

**History and gaps.** `GET /api/history?seconds=300` returns recent observations from the monitor's 15-minute in-memory history. Add `since=<Unix milliseconds>` to start a view at a specific time. **Start fresh** resets the current tab's viewing boundary. It preserves other viewers and the collected history. The collector calculates rates and latency bins only across valid, consecutive exports from the same app instance. A fresh view excludes intervals that began before its boundary. Failed scrapes and restarts break the series. A healthy interval with zero calls has a measured zero count and no latency sample. An interval with no usable scrape has unknown traffic and latency. Restarting the monitor clears its history.

**State labels.** **Up** requires successful readiness and a compatible telemetry export. **Degraded** means some HTTP response arrived, but at least one check failed. Valid telemetry can still describe application work during a readiness failure. **Down** means neither probe received HTTP response headers. The dashboard itself remains accessible while its target is down.

### Where latency is measured

| Observation | Clock boundaries | What it helps explain |
| --- | --- | --- |
| Readiness, outside the app | Monitor starts just before issuing `GET /healthz`. On success it reads and decodes the response body. An HTTP error is timed through receipt of the status and headers. The endpoint reports its app and SQLite time in `Server-Timing`. | A probe measures whether this host can reach the app and read its database. Its external time includes connection setup, scheduling and work waiting for an app thread. The DB span opens a connection and fetches the tournament row. |
| HTTP handlers | App hooks measure elapsed time around an instrumented request. Operation groups distinguish score reads, bracket submissions and score publication. | Shows which path gets slow. The app timer begins after Waitress dispatches to Flask. `Server-Timing` on game responses lets the load driver compare an individual request across boundaries. |
| Score and entry internals | Timers surround connection setup, the game and event queries, row conversion, cache lock/hit work and `BEGIN IMMEDIATE`. A separate timer runs after the write lock is acquired through commit or rollback. The bracket and score operations have their own spans. | Distinguishes database waits, Python work and cache reuse. Some spans contain others. Histograms report the p95 bin's upper edge or an overflow lower bound. Adding their p95 values cannot reconstruct a request. |
| Load-driver end to end | For a successful read, the driver measures intended arrival to completed body and records time before and after dispatch. It counts offered arrivals dropped before dispatch separately. | Measures the driver's waiting time and request latency together. A passed readiness check can coexist with poor game-read p95 or missed arrivals under heavy load. |

### Follow a symptom to evidence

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

The load driver uses the same game endpoint as a fan. Compare client-side latency and completions with what each worker observed. The performance report records the workload, service-level thresholds, scaling result and experiment limits. [Performance report](PERFORMANCE.md) · [Recorded benchmark data](benchmark-results.json)

## Implemented files and entry points

| Source | Responsibility |
| --- | --- |
| [CLI](../app/__main__.py) and [HTTP routes](../app/web.py) | `main` starts Waitress. `createApp` builds Flask routes, session and CSRF checks, game cache, readiness and response headers. |
| [Storage](../app/storage.py), [schema](../app/schema.sql) and [fixture seed](../fixtures/finalFour2026.json) | `initialize` prepares SQLite, durable keys, constraints and the three games. `transaction` manages a consistent read or a serialized write. |
| [Bracket rules](../app/brackets.py) and [scores](../app/scores.py) | `submitBracket` validates entries, `readPool` calculates standings, and `updateGame` checks revisions, records events and advances winners. |
| [Browser app](../app/static/) | `main.js` coordinates page navigation, requests and refreshes. `pool.js`, `game.js` and `operations.js` render each view. |
| [Telemetry](../app/metrics.py), [benchmark](../scripts/benchmark.py) and [load client](../scripts/benchClient.py) | `installMetrics` instruments requests. The runner starts isolated services and the client measures offered traffic and latency. |
| [Standalone monitor](../monitor/) | Samples readiness and app histograms, retains recent intervals and serves its own dashboard and history API. |
| [Tests](../tests/) | HTTP workflows, concurrency, correctness and telemetry. |
| [Runbook](../README.md), [agent guide](../AGENTS.md) and [technical documentation](./) | Setup, contributor orientation, architecture diagrams and load evidence. |

`GET /api/state` bootstraps a session and lists the pools that browser created or entered. `GET /api/state?code=ABCDEF` reads the tournament and selected pool in one database snapshot. `POST /api/pools` creates a pool, and `POST /api/pools/<code>/entries` saves its member's entry. `GET /api/games/<gameId>` returns the score and up to 50 newest events for `sf1`, `sf2` or `final`. The scorekeeper signs in at `POST /api/admin/login`, can close the tournament at `POST /api/admin/lock` and updates games at `POST /api/admin/games/<gameId>`.

## Security and failure boundaries

| Boundary | Control and remaining tradeoff |
| --- | --- |
| Fan identity | A signed, HttpOnly, SameSite=Lax cookie binds a browser session to its entry. Someone who clears cookies can submit a second entry while picks remain open. There is no account recovery. Each POST requires a session-bound CSRF token. The server validates names, pick combinations and scores and limits request bodies to 8 KiB. |
| Pool invitations | Anyone who receives the code can join the pool. Treat the code and invitation URL as shared secrets. A public launch would need invite controls, throttling and abuse monitoring. |
| Score authority | A separate key grants scorekeeper privileges across the tournament. An ordinary pool creator has the same score privileges as a friend. Store the key outside the source bundle and replace the shared key with named operator accounts before public deployment. |
| Concurrent writes | SQLite transactions serialize score changes, locks and entry updates. Write-ahead logging allows a reader to keep its snapshot while a writer commits. SQLite admits one writer at a time. A three-second lock timeout returns HTTP 503 with a one-second retry hint. |
| Host failure | Restarting the service against the same database preserves committed data. Losing the host or database file loses the tournament without a recoverable backup. A restore drill and separate backup destination would address this. |

The default bind address is `127.0.0.1`. Any browser on this host can view the operations dashboard and public games. Specify `BRACKET_ADMIN_KEY` to supply an operator secret, or let startup create a random key next to the database. The default signing key is generated once and persists inside the database. `BRACKET_SECRET_KEY` overrides it and should match across replicas. Treat database copies as sensitive and exclude local keys and runtime state when sharing the repository.

## Proposed work beyond the local demo

- **Add a feed adapter.** A licensed sports feed or supported provider API could send the same validated operation as the manual scorekeeper. Track upstream event time, ingestion lag, failed deliveries and corrections. Manual entry keeps local operation independent of external sites and the live match schedule.
- **Add asynchronous consumers when needed.** Persist an outbox event alongside the score transaction. A relay can publish to Kafka using game ID as the partition key. Notification and history consumers can replay events and deduplicate by game ID and revision. That avoids a score commit succeeding while its notification is lost.
- **Run across hosts.** Introduce a load balancer, shared transactional database, HTTPS and centrally managed keys. Aggregate metrics and logs and add authenticated operator access, restore testing and alerting. Measurements on one laptop guide the next experiment.
