"""Run the independent monitoring site on loopback and sample the local bracket service."""

import argparse

from waitress import serve

from .collector import Collector
from .web import createMonitor


def main():
    """Start one shared sampler and serve the dashboard until the operator stops it."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8001)
    parser.add_argument("--target", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Choose a monitor port from 1 to 65535.")
    try:
        collector = Collector(args.target)
    except ValueError as error:
        parser.error(str(error))
    thread = collector.start()
    try:
        print(f"Monitor http://127.0.0.1:{args.port}/ watching {collector.target}", flush=True)
        serve(createMonitor(collector), host="127.0.0.1", port=args.port, threads=4)
    finally:
        collector.stopping.set()
        thread.join(timeout=3)


if __name__ == "__main__":
    main()
