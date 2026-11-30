# Architecture and operating notes

A pool holds friends' predictions for one tournament. All pools follow the same three games, so a single scorekeeper update can affect many independent standings. Each fan predicts two semifinal winners and chooses a champion from those two teams.

## Tournament

| 2026 men's Division III fixture | Kickoff in Columbus, Ohio |
| --- | --- |
| Amherst vs. St. Olaf | December 4 at 3 p.m. Eastern |
| SUNY Cortland vs. Carnegie Mellon | December 4 at 6:30 p.m. Eastern |
| Semifinal winners at Historic Crew Stadium | December 6 at noon Eastern |

The fixture seed uses the host's published schedule. The tournament scorekeeper enters scores manually. [Championship host schedule](https://www.columbussports.org/d3soccer/)

A printable technical overview covers the runtime, transactions and read-scaling configuration. [System diagrams (PDF)](architecture.pdf) · [Editable diagram source](diagrams/buildArchitecture.py)

## Request paths

```mermaid
flowchart LR
    Fan["Fan + friend browsers"] -->|"Invite, join, submit picks"| App["Waitress + Flask"]
    Fan -->|"Open game polls every 2 s"| App
    Keeper["Scorekeeper browser"] -->|"Authenticated score + revision"| App
    Ops["Operator browser"] -->|"Traffic demo on :8000/ops"| App
    Ops -->|"Read independent dashboard on :8001"| Monitor["Monitor process"]
    Monitor -->|"Poll target over loopback HTTP"| App
    App -->|"Check game snapshot on score GET"| Cache["In-process score cache · 1 second"]
    App -->|"Transactional state"| Db[("Local SQLite")]
    App -->|"Route, status, time, request ID"| Log["Process log"]
```

Waitress serves a Flask application and the static browser UI on port 8000. A second process on port 8001 observes the configured app target over HTTP. The monitor has its own lifecycle and can serve its dashboard during an app outage. Both processes share the laptop's power and network, so host failure takes out both. The app's database persists pool ownership, submitted entries, the tournament lock and game revisions. Opening an invite loads the pool. Saving a bracket adds the fan to its standings. Keep the database on a local disk. The benchmark can place two app processes on the same host and distribute reads between them. Both use the same database.

## From picks to points

1. **Join.** A fan creates a pool and shares its six-letter uppercase code or invitation URL. A friend joins from a separate browser session. Possession of the code lets a browser view the pool and submit its own entry while entries are open. Scorekeeper access requires a separate credential.
2. **Submit.** The signed session supplies the member ID. In one SQLite write transaction, the server looks up the pool, checks the deadline and validates the three chosen teams before saving. A competing lock or submission must acquire the SQLite writer lock before it can change state. Each member has one entry per pool and can revise it until lock.
3. **Lock.** Entries close at the first semifinal kickoff, when the scorekeeper explicitly locks the tournament, or when a game starts. Entry writes check the effective lock on the server. A browser with an old form cannot extend the deadline. Members can compare others' picks after lock.
4. **Publish.** The scorekeeper sends absolute goals, match status and the revision they viewed. An accepted update changes the score and revision together. A stale edit returns HTTP 409. The browser reloads the current score so the scorekeeper can review it before resubmitting. A tied final score requires a shootout winner. Finalizing a semifinal advances the winning team to the championship in the same transaction.
5. **Score.** Every finalized game is worth one point for a correct winner. A live lead awards no point. Standings are derived from saved picks and official demo finals. A wrong prediction stays visible as part of the original entry.

## Score cache

The default score-cache lifetime is one second. On a miss, the game endpoint loads the score and up to 50 recent events from SQLite. One lock covers all three games, including refills and JSON conversion on a hit. If many different games make cache-lock wait grow, measure per-game locks before introducing a network cache.

**Scope.** The cache holds only public game snapshots, keyed by game ID. The Final Four fixture bounds it to three keys per process. Pool views and standings read SQLite. Deadline checks and score writes use database transactions. Authorization is checked on each protected request. The browser receives `Cache-Control: no-store` on API responses.

**Expiry and invalidation.** Expiry is checked on the next read. After a successful score write, the writer clears all three local keys because a semifinal result can also change the final. The one-second lifetime starts when a process finishes loading a snapshot. Another process can serve that copy until it expires. A visible browser normally polls every two seconds. Scheduling, load and connection delays also affect when the fan sees a goal.

**Decision.** The demo uses `--score-cache-seconds 1`. At 400 offered reads/s, each cached run answered 3,192 of 3,200 reads from memory. Use `X-Score-Source` on an individual game response or the monitor's cache hit and miss counts to check the behavior. A shared cache becomes worth testing when many replicas repeatedly refill the same hot games, or a shorter cross-host freshness target makes independent expiry insufficient. [Cache experiment](PERFORMANCE.md#why-the-cache-helped)

## Observing the app and its dependencies

The monitor probes database readiness and fetches application telemetry every two seconds. The app records HTTP, cache and SQLite timings at their respective boundaries. If the target stops, the monitor can still serve the last 15 minutes of observations. [Measurement boundaries and incident triage](OBSERVABILITY.md) · [Performance results](PERFORMANCE.md)

## Implemented files and entry points

| Source | Responsibility |
| --- | --- |
| [CLI](../app/__main__.py) and [HTTP routes](../app/web.py) | `main` starts Waitress. `createApp` builds Flask routes, session and CSRF checks, game cache, readiness and response headers. |
| [Storage](../app/storage.py), [schema](../app/schema.sql) and [fixture seed](../fixtures/finalFour2026.json) | `initialize` prepares SQLite, durable keys, constraints and the three games. `transaction` manages a consistent read or a serialized write. |
| [Bracket rules](../app/brackets.py) and [scores](../app/scores.py) | `submitBracket` validates entries, `readPool` calculates standings, and `updateGame` checks revisions, records events and advances winners. |
| [Browser app](../app/static/) | `main.js` coordinates page navigation, requests and refreshes. `pool.js`, `game.js` and `operations.js` render each view. |
| [Telemetry](../app/metrics.py) | Instruments application requests, exports the process counters and attaches timing information to responses. |
| [Live traffic](../scripts/liveTraffic.py), [benchmark](../scripts/benchmark.py) and [load client](../scripts/benchClient.py) | The live driver exercises the running app. The benchmark starts isolated services. Both use the same score-read client. |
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

### Proposed design for many games and millions of fans

One million viewers each polling an open game every two seconds would offer 500,000 score reads/s. This estimate sizes the proposed workload. The local benchmarks measure only the current implementation. [Full-size production design diagram](scaled-architecture.png)

```mermaid
flowchart LR
    Fans["Fans"] -->|"Open game"| Edge["CDN · static files and public snapshots"]
    Edge -->|"Cache miss via load balancer"| Score["Score API replicas"]
    Feed["Authorized scorekeepers or feed"] -->|"Post an update"| Score
    Score -->|"Look up or fill game snapshot"| Redis["Redis · shared game cache"]
    Score -->|"Read on miss / commit score and event"| Games[("Games PostgreSQL")]
    Games -->|"Committed outbox rows"| Relay["Outbox relay"]
    Relay -->|"Publish in game revision order"| Bus["Kafka · key by game ID"]
    Bus --> Live["Live gateways · game subscriptions"]
    Live -->|"Push score and revision"| Fans
    Bus --> Worker["Standings workers"]
    Fans -->|"Private picks via load balancer"| Pool["Pool API replicas"]
    Pool --> Pools[("Pools PostgreSQL")]
    Worker -->|"Save updated points"| Pools
    Pool -->|"Authorized standings reads"| Board["Redis · standings by pool"]
    Worker -->|"Invalidate after points commit"| Board
```

| Owner | Durable tables | Cache placement |
| --- | --- | --- |
| Identity | `users(userId, identityProviderId)`, `scorekeeperAssignments(userId, tournamentId)` | Public edge caches only serve public content. Authorize private pool reads and score writes at the API. |
| Games | `tournaments`, `teams`, `games(gameId, tournamentId, homeTeamId, awayTeamId, status, scores, revision)`, `scoreEvents(gameId, revision, updateId, actorId, scoreSnapshot)`, `outbox(eventId, gameId, revision, payload)` | The CDN can reuse public snapshots briefly. On an edge miss, any score API replica can read Redis by game ID. A Redis miss loads PostgreSQL. Expire snapshots quickly and refresh after a committed edit using its revision to prevent older updates overwriting newer ones. |
| Pools | `entryWindows(tournamentId, deadline, locked)`, `pools(poolId, tournamentId, ownerId)`, `poolMembers(poolId, userId)`, `entries(entryId, poolId, userId)`, `picks(entryId, gameId, teamId)`, `entryGamePoints(entryId, gameId, resultRevision, points)` | Cache leaderboard pages under the pool ID after authorization. Read the authoritative entry window and write picks together in PostgreSQL. Partition by pool ID as submission volume warrants. |

**Two updates to one game.** A scorekeeper submits 1–0 with a unique update ID and the last revision they saw. The score API authenticates the caller and commits the score, event and outbox row together. A retry with the same ID and payload returns the original result. A different edit based on a stale revision receives HTTP 409 so its author can refresh before applying it. This prevents one scorekeeper silently overwriting another's goal.

The relay publishes committed updates to Kafka in revision order for each game. A later 1–1 score has a higher revision. Gateways push the new snapshot to viewers subscribed to that game. A reconnecting viewer can fetch the latest score. Standings workers receive events keyed by game and revision. They record each entry's points and the applied revision together so a retry can resume a partial update or skip an entry that is already current. Consumer offset lag shows the backlog in records. Compare the event's commit time with its gateway delivery time to measure commit-to-gateway latency. [Kafka topics and partitions](https://kafka.apache.org/intro/) · [Transactional outbox](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html)

**Fairness across databases.** The Pool API owns entry closure. For an early kickoff, the Score API waits for the Pool API to confirm entries are closed before it accepts the first live update. If pools are physically sharded, that confirmation covers every affected shard. A delayed Kafka consumer can postpone a leaderboard refresh, but it cannot extend the submission window.
