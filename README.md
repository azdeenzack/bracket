# Touchline · Final Four bracket pool

Run a men's Division III soccer pool on one laptop. One fan creates a pool and shares a six-letter code. Friends predict two semifinal winners and a champion. A scorekeeper posts updates, and each finalized game awards one point for a correct prediction. The 2026 pairings follow the championship host's schedule. Match results come from the local scorekeeper. [Championship schedule](https://www.columbussports.org/d3soccer/)

## Run on Windows

From the repository root in PowerShell, use Python 3.11 or newer and a local filesystem for SQLite. The first install needs internet access.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m app
```

Open the [bracket pool](http://127.0.0.1:8000/) or the [operations dashboard](http://127.0.0.1:8000/ops). The service binds to loopback by default. Press `Ctrl+C` to stop it. Starting the app with the same database restores pools, picks and game state.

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
.\.venv\Scripts\python.exe -m app --db $poolDb --deadline $lockTime
```

The deadline is set when the database is created. Reuse the printed database path to resume that tournament. Its generated scorekeeper key lives beside it.

## Operate and extend

- Open **Operations** for throughput, p95 latency, HTTP errors, concurrent reads and a recent request log. **Simulate 20 fans** generates 100 local game reads over ten seconds. The separate load driver runs against its own servers and temporary database. [Performance report](docs/PERFORMANCE.md)
- Read about storage, key handling, entry deadlines, score versions and the effect of a second app process. [Architecture notes](docs/ARCHITECTURE.md) · [System diagrams (PDF)](docs/architecture.pdf)
- Use the contributor map to locate the files, tests and project conventions. The site credits its images, team marks and font in the footer. [Agent guide](AGENTS.md) · [Asset credits](app/static/ATTRIBUTION.md)

Run the tests from the repository root.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
