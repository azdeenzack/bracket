"""Send a short, read-only traffic ramp to the Touchline instance shown by the live monitor."""

import argparse
import asyncio
import json
from http.client import HTTPConnection, HTTPException
from time import perf_counter

from benchClient import runStep


def verifyTarget(port):
    """Check for the local Touchline score and bracket telemetry series before sending reads."""
    connection = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request("GET", "/api/telemetry")
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"Telemetry returned HTTP {response.status}.")
        snapshot = json.loads(response.read(65536))
        expected = {"http_score_read", "bracket_submit", "score_publish"}
        if not (isinstance(snapshot, dict) and snapshot.get("schemaVersion") == 1
                and isinstance(snapshot.get("instanceId"), str)
                and expected.issubset(snapshot.get("components", {}))):
            raise ValueError("Expected the Touchline v1 component telemetry response.")
    finally:
        connection.close()


async def sendTraffic(port):
    """Offer exactly 2,400 score reads across two six-second stages, with quiet periods for comparison."""
    started = perf_counter()
    print(f"Touchline 127.0.0.1:{port} verified. Watching GET /api/games/sf1. Quiet for 5 s.", flush=True)
    await asyncio.sleep(5)
    for rate in (100, 300):
        print(f"Offering {rate} reads/s for 6 s.", flush=True)
        row = await runStep([port], rate, seconds=6, clients=24)
        p95 = f"{row['p95Ms']:.2f} ms" if row["p95Ms"] is not None else "unavailable"
        print(f"Offered {row['offered']}, sent {row['sent']}, successful {row['ok']} "
              f"({row['completedRps']:.1f}/s), client p95 {p95}. "
              f"Unsent {row['clientDrops']}, HTTP errors {row['httpErrors']}, "
              f"timeouts {row['timeouts']}, transport errors {row['transportErrors']}.", flush=True)
    print("Quiet for 5 s.", flush=True)
    await asyncio.sleep(5)
    print(f"Finished in {perf_counter() - started:.1f} s.", flush=True)


def main():
    """Validate the optional loopback port and run the fixed workload against the current service."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000, help="Local Touchline app port (default 8000)")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535.")
    try:
        verifyTarget(args.port)
    except (OSError, HTTPException, ValueError, TypeError) as error:
        parser.exit(1, f"Could not verify Touchline at 127.0.0.1:{args.port}. {error}\n")
    asyncio.run(sendTraffic(args.port))


if __name__ == "__main__":
    main()
