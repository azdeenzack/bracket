# Touchline · Final Four bracket pool

Run a men's Division III soccer pool on one laptop. One fan creates a pool and shares a six-letter code. Friends predict two semifinal winners and a champion. A scorekeeper posts updates, and each finalized game awards one point for a correct prediction. The 2026 pairings follow the championship host's schedule. Match results come from the local scorekeeper. [Championship schedule](https://www.columbussports.org/d3soccer/)

The seeded bracket closes on **December 4, 2026 at 3 p.m. Eastern**. If entries are already closed, use a new database with a future deadline. [Start a new local tournament](#start-a-new-local-tournament)

## Run on Windows

From the repository root in PowerShell, use Python 3.11 or newer and a local filesystem for SQLite. The first install needs internet access.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m app --score-cache-seconds 1
```

Open the [bracket pool](http://127.0.0.1:8000/) or the app's [game traffic dashboard](http://127.0.0.1:8000/ops). Both use the same application process. In a second PowerShell terminal at the repository root, start the independent monitor.

```powershell
.\.venv\Scripts\python.exe -m monitor --target http://127.0.0.1:8000
```

Open the [monitor on port 8001](http://127.0.0.1:8001/). It samples the target every two seconds and can show a failed check even after the application stops. Both services bind to loopback by default. Press `Ctrl+C` in each terminal to stop its process. Starting the app with the same database restores pools, picks and game state.

## Project layout

| Directory | What lives there |
| --- | --- |
| [app/](app/) | Flask routes, pool and scoring rules, SQLite schema, and the fan and scorekeeper interface. |
| [monitor/](monitor/) | Independent HTTP probes, sample history, and a dashboard that stays available during an app outage. |
| [fixtures/](fixtures/) | The tournament pairings and kickoff times used to seed a new database. |
| [scripts/](scripts/) and [tests/](tests/) | Live traffic generation, isolated benchmarks, and automated tests. |
| [docs/](docs/) | Architecture, monitoring, performance results, diagrams, and the original benchmark measurements. |

## Play with a friend

1. Select **Create a pool**, enter a pool name, then select **Make my picks**. Enter the name you want in the standings, select two finalists and a champion, then select **Save bracket**.
2. Select **Share pool** to copy the invitation link or read the six-letter code. Open the link in a separate browser profile or private window on the same laptop. A friend can also select **Join a pool** on the home page and enter the code.
3. Return to **Your pools** on the home page to reopen a pool that this browser created or entered. Each browser session can submit one entry per pool. Other fans' picks become visible when entries lock. Ordinary tabs in the same profile share an identity. Clearing cookies loses access to that identity.
4. Open a game in **Match center** to see its score and recent updates. An open, visible match refreshes every two seconds. The pool table awards one point for each correctly picked winner of a finalized match. Ties share a rank.

## Record scores

Open **Scorekeeper** and enter the key generated at startup. The server prints the path to its key file. For the default database, copy it from a second PowerShell terminal with the command below. If you supplied `BRACKET_ADMIN_KEY` in the environment, use that value instead.

```powershell
Get-Content -LiteralPath 'instance/brackets.sqlite3.admin-key' | Set-Clipboard
```

Choose a game, enter both absolute scores and select **Live** or **Final**, then **Publish update**. Recording the first score locks entries across every pool. Finalizing a semifinal advances its winner to the championship. A tied final score requires a shootout winner. Finalized games are closed to further edits. A scorekeeper can also choose **Lock entries** before play begins.

### Start a new local tournament

The default deadline is the first semifinal kickoff on **December 4, 2026 at 3 p.m. Eastern**. To play after that date or start fresh once games are finalized, use a new database path and a future deadline. This example preserves existing pools. Stop any process already serving port 8000 first.

```powershell
$poolDb = Join-Path 'instance' ('tournament-' + [guid]::NewGuid().ToString('N') + '.sqlite3')
$lockTime = (Get-Date).ToUniversalTime().AddHours(1).ToString('yyyy-MM-ddTHH:mm:ssZ')
.\.venv\Scripts\python.exe -m app --db $poolDb --deadline $lockTime --score-cache-seconds 1
```

The deadline is set when the database is created. Reuse the printed database path to resume that tournament. Its generated scorekeeper key lives beside it.

## Observe live traffic

From **Operations** on port 8000, choose **Open live monitor**, then **Start fresh**. The shortcut opens port 8001. If you started the monitor with a custom `--port`, use the URL printed in its terminal. For a small pulse, **Simulate 20 fans** on the app generates 100 game reads in ten seconds. To see two distinct traffic levels on the current app, run this from a third PowerShell terminal at the repository root.

```powershell
.\.venv\Scripts\python.exe scripts/liveTraffic.py
```

The script targets port 8000 by default. It waits five seconds, offers 100 game reads/s for six seconds, offers 300/s for six seconds, and finishes with five idle seconds. All 2,400 offered reads target the first semifinal. The script makes no tournament writes. Compare **Game read HTTP** with **Game SQL reads** or **Cached score** in the monitor. For capacity measurements, `scripts/benchmark.py` starts its own isolated servers and database. [Performance report](docs/PERFORMANCE.md)

## Operate and extend

- Stop the app while leaving the monitor running to see the target go down. Restart against the same database to see a new process baseline.
- To investigate slow reads, failed readiness, or blocked writes, follow the [observability guide](docs/OBSERVABILITY.md).
- Read about storage, key handling, entry deadlines, score versions and the effect of a second app process. [Architecture notes](docs/ARCHITECTURE.md) · [System diagrams (PDF)](docs/architecture.pdf)
- Use the contributor map to locate the files, tests and project conventions. The site credits its images, team marks and font in the footer. [Agent guide](AGENTS.md) · [Asset credits](app/static/ATTRIBUTION.md)

Run the tests from the repository root.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
