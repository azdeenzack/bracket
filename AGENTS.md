# Working on the bracket pool

Start with [the proposed architecture](docs/ARCHITECTURE.md) for the directory map, fixtures and game rules. The project is in design. Add verified startup, test and rehearsal commands to the root README as the implementation lands.

## Code style

- Use Python for the server, storage, instrumentation and load driver. Use HTML and CSS for pages and small JavaScript functions for browser interactions.
- Begin each Python file with a module docstring explaining what it owns. Begin each function with a short docstring that describes its contract. Include side effects, return values and failure conditions when callers need to know them.
- Use descriptive camelCase names for project-defined functions, parameters and local variables, such as `submitBracket`, `entryDeadlineUtc` and `expectedGameRevision`. Use PascalCase for classes. Preserve framework-defined names and Python special methods.
- Give related operations their own lines. Name intermediate results when a reader would otherwise need to unpack a compound condition. Use comments to explain decisions such as why the lock check shares a transaction with the entry write.

## Project rules

- Keep HTTP handling in the web layer and apply tournament rules in the bracket and score modules. The load driver should exercise the same endpoint a fan uses.
- Use a separate database for each test or rehearsal. Preserve the user's saved pools when preparing a new demo.
- Changes to entry ownership, deadline enforcement, game finalization or score revisions should include a test of the affected rule.
- Update the architecture when boundaries or tradeoffs change. Record measured performance with the command and workload that produced it.
