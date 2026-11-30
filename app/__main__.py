"""Run the tournament locally using a configurable Waitress thread pool."""

import argparse
import os
from pathlib import Path

from waitress import serve

from .web import DEFAULT_SCORE_CACHE_SECONDS, createApp


def main():
    """Parse runtime options, initialize storage and serve loopback HTTP by default."""
    parser = argparse.ArgumentParser(description="Local NCAA DIII soccer bracket pool")
    parser.add_argument("--db", default="instance/brackets.sqlite3")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument(
        "--score-cache-seconds",
        type=float,
        default=DEFAULT_SCORE_CACHE_SECONDS,
        help="Score snapshot lifetime in seconds (default: %(default)s). Use 0 for uncached comparisons.",
    )
    parser.add_argument("--deadline", help="ISO-8601 entry deadline for a newly created database")
    args = parser.parse_args()
    if args.threads < 1:
        parser.error("--threads must be positive")
    app = createApp(args.db, scoreCacheSeconds=args.score_cache_seconds, deadline=args.deadline)
    print(f"Bracket pool: http://{args.host}:{args.port} · database: {Path(args.db).resolve()}", flush=True)
    if not os.getenv("BRACKET_ADMIN_KEY"):
        print(f"Local scorekeeper key file: {Path(args.db).resolve()}.admin-key", flush=True)
    serve(app, host=args.host, port=args.port, threads=args.threads, max_request_body_size=8192)


if __name__ == "__main__":
    main()
