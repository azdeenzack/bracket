# Working on the bracket pool

Start with the [README](README.md) to run the Python server and join a pool from two browsers. The [architecture guide](docs/ARCHITECTURE.md) maps the code, fixtures and game rules. The [load report](docs/PERFORMANCE.md) records the experiment on the same HTTP endpoint the browser polls.

## Code style

- Use Python for the servers, storage, instrumentation and load driver. The bracket app serves its HTML, CSS and JavaScript from `app/static/`. The independent monitor serves its own assets from `monitor/static/` so a target outage leaves its dashboard usable. Run the full suite with `python -m unittest discover -s tests -v` in the project's virtual environment.
- Begin each Python file with a module docstring explaining what it owns. Begin each function with a short docstring that describes its contract. Include side effects, return values and failure conditions when callers need to know them.
- Use descriptive camelCase names for project-defined functions, parameters and local variables, such as `submitBracket`, `entryDeadlineUtc` and `expectedGameRevision`. Use PascalCase for classes. Preserve framework-defined names and Python special methods.
- Give related operations their own lines. Name intermediate results when a reader would otherwise need to unpack a compound condition. Use comments to explain decisions such as why the lock check shares a transaction with the entry write.
- Check keyboard focus when opening and closing a dialog. Keep ordinary text contrast at least 4.5:1 and give small controls enough target area or space to avoid accidental taps. Verify the primary flow at phone and desktop widths. [W3C contrast guidance](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html) · [W3C target size guidance](https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum.html)

## Project rules

- Keep HTTP handling in the web layer and apply tournament rules in the bracket and score modules. The load driver should exercise the same endpoint a fan uses.
- The independent monitor lives in `monitor/` and runs with `python -m monitor`. It probes the app over HTTP and keeps its own bounded history. Exercise outage scenarios on isolated ports and databases. Keep readiness checks and telemetry scrapes out of application traffic counters.
- Pool ownership belongs to the creator's browser session. Possession of a six-letter invitation code grants access to the pool. Only the separately authenticated tournament scorekeeper can lock entries or publish results.
- Use a separate database for each test or rehearsal. Preserve the user's saved pools when preparing a new demo.
- Changes to entry ownership, deadline enforcement, game finalization or score revisions should include a test of the affected rule.
- Update the [architecture](docs/ARCHITECTURE.md) when boundaries or tradeoffs change and the [observability guide](docs/OBSERVABILITY.md) when measurement boundaries change. Keep raw measurements in [docs/benchmarks/](docs/benchmarks/) and record the command, workload and interpretation in the [performance report](docs/PERFORMANCE.md).
