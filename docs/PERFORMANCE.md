# Live-score read capacity

At **400 offered game reads per second**, one uncached process took **291–312 ms at p95** and completed 94–95% of offered reads. Two uncached processes handled every read at **58–64 ms**. One process with a one-second cache also handled every read, at **13–16 ms**. Each range spans two sweeps using the same running processes for that configuration, before component-level instrumentation was added. [Raw results for all 30 steps](benchmarks/benchmark-results.json)

## What was tested

A fan following Amherst vs. St. Olaf polls `GET /api/games/sf1` every two seconds. The Python driver sends the same HTTP request at a fixed target rate regardless of how long prior requests take. For intuition, 400 reads/s corresponds to the polling demand of 800 continuously visible game views. The driver reuses TCP connections. Its client count measures simultaneous work and does not simulate 800 browser sessions.

| Setting | Value |
| --- | --- |
| Machine | Windows 11, Intel Core i7-1355U, 12 logical processors, Python 3.13.15 |
| Server | Flask 3.1.3 and Waitress 3.0.2, eight threads per process |
| Storage | Fresh local SQLite database in WAL mode, three real fixtures, empty score history |
| Load | 48 async readers, two-second warmup per configuration, eight seconds per step, two sweeps |
| Offered rates | 100, 250, 400, 800 and 1,600 reads/s |
| Scaling | One uncached process, two uncached processes sharing one database, one process with a one-second cache |
| Threshold fixed before testing | p95 up to 200 ms **and** at least 99% of all offered reads succeed. A rate must breach the budget in both sweeps to count as a repeatable breach. |

For two processes the driver sends alternate arrivals to the two loopback ports. Client p95 is measured from **intended arrival until the complete successful response**, so queuing is visible. Success is measured against all offered arrivals and includes requests the bounded client queue could not admit. Completed reads/s includes final drain time. The dashboard measures elapsed time inside Flask and shows a histogram estimate of p95.

## Results

| Configuration | Highest passing rate in both sweeps | First repeatable breach | Outcomes at the breach |
| --- | ---: | ---: | --- |
| One process, cache off | 250/s | 400/s | 93.97–95.28% successful, 291–312 ms p95 |
| Two processes, cache off | 400/s | 800/s | 58.69–71.41% successful, 206–319 ms p95 |
| One process, one-second cache | 400/s | 800/s | 78.91–98.81% successful, 122–237 ms p95 |

These rates bracket the first failure on the tested steps. The hardware was shared by the driver and server. All transmitted requests completed with HTTP 200 across the 30 steps. As responses slowed, the driver exhausted free readers and its bounded queue. At the baseline 400/s step it dropped 193 of 3,200 offered arrivals in one sweep and 151 in the other. A service alarm based solely on HTTP 5xx would have remained silent even as waiting times exceeded the budget.

## Why the cache helped

Most fans ask for the same score between goals. Without a cache each request opens SQLite and reads the match and its recent events. With the cache, the first read after expiry loads that snapshot and subsequent readers reuse it. At 400/s each cached run served **3,192 of 3,200 reads from memory** and fetched the other eight snapshots from SQLite. That also freed the server threads to answer more readers. Response source is visible in the `X-Score-Source` header.

The scorekeeper's process clears its cache after a write. Another process may serve its previous revision until its own one-second TTL expires. A visible browser then waits for its next two-second poll. Picks, ownership and the deadline always use the database. The [two-worker freshness test](../tests/test_brackets.py) checks this behavior. The default server now uses the one-second cache. The benchmark explicitly selects `--score-cache-seconds 0` for its uncached comparisons.

## Where the time went

A second experiment doubled the available readers to 96 and added a `Server-Timing` header. At 800 offered reads/s, one uncached process spent 32–44 ms at p95 inside Flask. Time from dispatch through the complete response, including server queuing, was 307–556 ms. The client also waited for a free reader. With the one-second cache, Flask p95 fell to 0.19–0.25 ms and the client completed all 6,400 scheduled reads in each sweep. These timings come from the same successful requests. Their separate p95 values describe different points in the distribution and cannot be added to reconstruct a request. [Raw timing breakdown](benchmarks/benchmark-diagnostic.json)

The 96-reader result shows why the 48-reader breach is a limit of that tested arrangement. Changing available client concurrency changes where the queue forms. The experiments show that avoiding repeated database access reduces application work and that tail latency can grow outside the Flask handler. They do not isolate a specific SQLite lock, CPU core or disk as the bottleneck.

## Instrumented service recheck

The original rate sweeps above predate the component-level instrumentation. With those timers enabled, we repeated the 400/s comparison on the same laptop with 48 readers and the same eight-second steps. Client p95 was 221–342 ms for one uncached process, 62–68 ms for two uncached processes, and 14.2–14.4 ms for one cached process. The cached and two-process configurations completed all 3,200 offered reads in each repeat. This single-rate recheck does not measure instrumentation overhead in isolation. [Instrumented recheck data](benchmarks/benchmark-instrumented.json)

## Reproduce

From the repository root after installing the dependencies, run the following in PowerShell. The script starts and stops isolated local app processes and leaves existing pools intact.

```powershell
.\.venv\Scripts\python.exe scripts/benchmark.py --rates 100 250 400 800 1600 --seconds 8 --repeats 2 --out artifacts/measured.json
.\.venv\Scripts\python.exe scripts/benchmark.py --rates 400 800 --seconds 8 --repeats 2 --clients 96 --configs one cached --out artifacts/diagnostic.json
.\.venv\Scripts\python.exe scripts/benchmark.py --rates 400 --seconds 8 --repeats 2 --out artifacts/instrumented-400.json
```

The report covers a hot, read-only match with the default empty event history. Score-entry bursts, large pools, a longer event feed and a separate client machine would each merit their own workload. Fine-grained steps between the tested rates and longer isolated runs would narrow the operating limit.
