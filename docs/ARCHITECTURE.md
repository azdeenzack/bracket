# Architecture and operating notes

A pool holds friends' predictions for one tournament. All pools follow the same three games, so a single scorekeeper update can affect many independent standings. Each fan predicts two semifinal winners and chooses a champion from those two teams.

## Tournament

| 2026 men's Division III fixture | Kickoff in Columbus, Ohio |
| --- | --- |
| Amherst vs. St. Olaf | December 4 at 3 p.m. Eastern |
| SUNY Cortland vs. Carnegie Mellon | December 4 at 6:30 p.m. Eastern |
| Semifinal winners at Historic Crew Stadium | December 6 at noon Eastern |

The fixture seed uses the host's published schedule. Scores are entered manually during rehearsal. [Championship host schedule](https://www.columbussports.org/d3soccer/)

## Request paths

```mermaid
flowchart LR
    Fan["Fan + friend browsers"] -->|"Invite, join, submit picks"| App["Waitress + Flask"]
    Fan -->|"Open game polls every 2 s"| App
    Keeper["Scorekeeper browser"] -->|"Authenticated score + revision"| App
    Ops["Operator browser"] -->|"Read /ops and metrics"| App
    App -->|"Transactional state"| Db[("Local SQLite")]
    App -->|"Route, status, time, request ID"| Log["Process log"]
```

Waitress serves a Flask application and the static browser UI. Browser sessions identify fans. The database persists membership, entries, the tournament lock and game revisions. Keep the database on a local disk. The benchmark can place two app processes on the same host and distribute reads between them. Both use the same database. The dashboard reports from the process you visit.

## From picks to points

1. **Join.** A fan creates a pool and shares its six-letter uppercase code or invitation URL. A friend joins from a separate browser session. Pool membership confers access to the pool. The code grants no scorekeeper privileges.
2. **Submit.** The server checks the submitting member, the effective tournament deadline and the validity of all three picks within one write transaction. A competing lock or submission must acquire the SQLite writer lock before it can change state. Each member has one entry per pool and can revise it until lock.
3. **Lock.** Entries close at the first semifinal kickoff, when the scorekeeper explicitly locks the tournament, or when a game starts. Entry writes check the effective lock on the server. A browser with an old form cannot extend the deadline. Members can compare others' picks after lock.
4. **Publish.** The scorekeeper sends absolute goals, match status and the revision they viewed. An accepted update changes the score and revision together. A stale editor must reload. A tied final score requires a shootout winner. Finalizing a semifinal advances the winning team to the championship in the same transaction.
5. **Score.** Every finalized game is worth one point for a correct winner. A live lead awards no point. Standings are derived from saved picks and official demo finals. A wrong prediction stays visible as part of the original entry.

## What the operator can see

An open match polls a read-only game endpoint every two seconds. The viewer shows the latest successful fetch and flags refresh failures. A reopened match can read the current committed snapshot directly. With score caching enabled, a worker can serve its cached snapshot until the configured TTL expires.

Open `/healthz` for readiness, `/ops` for the local dashboard, and `/api/metrics` for the underlying data. Inspect the request rate and p95 for game reads, errors and time since the last score write observed by this process. An old score alone cannot distinguish an uneventful match from a broken feed. Keep a match viewer open when explaining normal polling traffic. Each app process maintains its own metrics in memory, so a restart starts a fresh measurement window.

The load driver uses the same game endpoint as a fan. Compare client-side latency and completions with what each worker observed. The [performance report](PERFORMANCE.md) records the workload, service-level thresholds, scaling result and experiment limits.

## Security and failure boundaries

| Boundary | Control and remaining tradeoff |
| --- | --- |
| Fan identity | A signed browser session binds a member to their entry. A display name identifies someone to friends. A cleared cookie loses that browser's identity. There is no account recovery. |
| Pool invitations | Anyone who receives the code can join the pool. Treat the code and invitation URL as shared secrets. A public launch would need invite controls, throttling and abuse monitoring. |
| Score authority | A separate key grants scorekeeper privileges across the tournament. An ordinary pool creator has the same score privileges as a friend. Store the key outside the source bundle and replace the shared key with named operator accounts before public deployment. |
| Concurrent writes | SQLite transactions serialize score changes, locks and entry updates. Write-ahead logging allows readers to keep serving while a writer commits. SQLite still admits one writer at a time, and a busy timeout puts a bound on waiting. |
| Host failure | Restarting the service against the same database preserves committed data. Losing the host or database file loses the tournament without a recoverable backup. A restore drill and separate backup destination would address this. |

## With more time

- **Add a feed adapter.** A licensed sports feed or supported provider API could send the same validated operation as the manual scorekeeper. Track upstream event time, ingestion lag, failed deliveries and corrections. Manual entry keeps the interview independent of external sites and a real match schedule.
- **Add asynchronous consumers when needed.** Persist an outbox event alongside the score transaction. A relay can publish to Kafka using game ID as the partition key. Notification and history consumers can replay events and deduplicate by game ID and revision. That avoids a score commit succeeding while its notification is lost.
- **Run across hosts.** Introduce a load balancer, shared transactional database, HTTPS and centrally managed keys. Aggregate metrics and logs and add authenticated operator access, restore testing and alerting. Measurements on one laptop guide the next experiment.
