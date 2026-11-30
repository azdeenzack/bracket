"""Compare one and two local bracket servers and the bounded score cache on real HTTP reads."""

import argparse
import asyncio
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen

from benchClient import runStep


PROJECT = Path(__file__).resolve().parents[1]
CONFIGURATIONS = {"one": (1, 0), "two": (2, 0), "cached": (1, 1)}


def freePort():
    """Find an available local port for a new benchmark-owned server."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextmanager
def launchServer(database, cacheSeconds, threads):
    """Start one isolated Waitress process and reap it when the measurement ends."""
    port = freePort()
    command = [
        sys.executable, "-m", "app", "--port", str(port), "--db", str(database),
        "--threads", str(threads), "--score-cache-seconds", str(cacheSeconds),
    ]
    childEnvironment = os.environ.copy()
    if os.name == "nt" and sys.prefix != sys.base_prefix:
        # As in Python's multiprocessing launcher, own the real Windows process.
        # Terminating only the venv redirector otherwise leaves Waitress listening.
        command[0] = sys._base_executable
        childEnvironment["__PYVENV_LAUNCHER__"] = sys.executable
    logPath = database.parent / f"server-{port}.log"
    with logPath.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(command, cwd=PROJECT, stdout=log, stderr=log, env=childEnvironment,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            expires = time.monotonic() + 15
            while time.monotonic() < expires:
                if process.poll() is not None:
                    detail = logPath.read_text(encoding="utf-8", errors="replace")[-2000:]
                    raise RuntimeError(f"Server exited early.\n{detail}")
                try:
                    with urlopen(f"http://127.0.0.1:{port}/healthz", timeout=0.5) as reply:
                        if reply.status == 200:
                            break
                except (URLError, TimeoutError):
                    time.sleep(0.1)
            else:
                raise RuntimeError(f"Server readiness timed out. See {logPath}")
            yield port
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def parseArguments():
    """Limit benchmark resources and accept reproducible rate and duration settings."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rates", type=int, nargs="+", default=[100, 250, 500, 1000])
    parser.add_argument("--seconds", type=int, default=8)
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--clients", type=int, default=48)
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument("--configs", nargs="+", choices=CONFIGURATIONS, default=list(CONFIGURATIONS))
    parser.add_argument("--out", type=Path, default=PROJECT / "artifacts" / "benchmark.json")
    args = parser.parse_args()
    if not (1 <= args.seconds <= 60 and 1 <= args.repeats <= 5 and 2 <= args.clients <= 128):
        parser.error("Use 1–60 seconds, 1–5 repeats and 2–128 clients.")
    if not (1 <= args.threads <= 32 and all(1 <= rate <= 4000 for rate in args.rates)):
        parser.error("Use 1–32 server threads and target rates of 1–4000 requests/s.")
    return args


def main():
    """Warm each configuration, test identical rates and save machine-readable observations."""
    args = parseArguments()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "dateUtc": datetime.now(timezone.utc).isoformat(), "platform": platform.platform(),
        "python": platform.python_version(), "logicalCpus": os.cpu_count(),
        "seconds": args.seconds, "warmupSeconds": 2, "repeats": args.repeats,
        "clients": args.clients, "threadsPerProcess": args.threads,
        "target": "GET /api/games/sf1", "runs": [],
    }
    with tempfile.TemporaryDirectory(prefix="bracket-bench-") as directory:
        database = Path(directory) / "bench.sqlite3"
        for name in args.configs:
            processes, cache = CONFIGURATIONS[name]
            with ExitStack() as servers:
                ports = [servers.enter_context(launchServer(database, cache, args.threads))
                         for _ in range(processes)]
                asyncio.run(runStep(ports, min(100, args.rates[0]), 2, args.clients))
                for repeat in range(1, args.repeats + 1):
                    for rate in args.rates:
                        row = asyncio.run(runStep(ports, rate, args.seconds, args.clients))
                        row.update(config=name, processes=processes, cacheSeconds=cache, repeat=repeat)
                        report["runs"].append(row)
                        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
                        print(f"{name:7} run {repeat} @ {rate:4}/s: {row['completedRps']:7.1f}/s, "
                              f"p95 {row['p95Ms']} ms, {row['successPercent']}% successful", flush=True)
    print(f"Results saved to {args.out}", flush=True)


if __name__ == "__main__":
    main()
