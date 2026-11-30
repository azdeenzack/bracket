"""Run bounded, open-loop HTTP reads against benchmark-owned loopback servers."""

import asyncio
from collections import Counter
from contextlib import suppress
from math import ceil
from time import perf_counter


def percentile(samples, fraction):
    """Return a nearest-rank percentile rounded to two decimal places."""
    if not samples:
        return None
    ordered = sorted(samples)
    return round(ordered[max(0, ceil(len(ordered) * fraction) - 1)], 2)


class ScoreConnection:
    """Reuse a loopback HTTP connection for one simulated live-score reader."""

    def __init__(self, port):
        """Bind this reader to one process in the benchmark."""
        self.port = port
        self.reader = None
        self.writer = None

    async def close(self):
        """Release the socket after a failure or after the workload ends."""
        if self.writer:
            self.writer.close()
            with suppress(OSError):
                await self.writer.wait_closed()
        self.reader = self.writer = None

    async def readScore(self):
        """Fetch the fixed score endpoint and consume the complete HTTP response."""
        if self.writer is None:
            self.reader, self.writer = await asyncio.open_connection("127.0.0.1", self.port)
        self.writer.write(b"GET /api/games/sf1 HTTP/1.1\r\nHost: localhost\r\n"
                          b"Connection: keep-alive\r\n\r\n")
        await self.writer.drain()
        headerBytes = await self.reader.readuntil(b"\r\n\r\n")
        lines = headerBytes.decode("iso-8859-1").split("\r\n")
        status = int(lines[0].split()[1])
        headers = {}
        for line in lines[1:]:
            if line:
                name, value = line.split(":", 1)
                headers[name.lower()] = value.strip()
        await self.reader.readexactly(int(headers["content-length"]))
        if headers.get("connection", "").lower() == "close":
            await self.close()
        appTiming = headers.get("server-timing", "").removeprefix("app;dur=")
        appMs = float(appTiming) if appTiming else None
        return status, headers.get("x-score-source", "unknown"), appMs


async def simulateReader(port, queue, measurements):
    """Process scheduled reads and retain client latency measured from intended arrival."""
    connection = ScoreConnection(port)
    try:
        while True:
            scheduled = await queue.get()
            try:
                if scheduled is None:
                    return
                measurements["sent"] += 1
                dispatched = perf_counter()
                async with asyncio.timeout(2):
                    status, source, appMs = await connection.readScore()
                if status == 200:
                    arrived = perf_counter()
                    measurements["ok"] += 1
                    measurements["latencies"].append((arrived - scheduled) * 1000)
                    measurements["beforeDispatch"].append((dispatched - scheduled) * 1000)
                    measurements["afterDispatch"].append((arrived - dispatched) * 1000)
                    if appMs is not None:
                        measurements["appTimings"].append(appMs)
                    measurements["sources"][source] += 1
                else:
                    measurements["httpErrors"] += 1
            except TimeoutError:
                measurements["timeouts"] += 1
                await connection.close()
            except (OSError, EOFError, ValueError, KeyError, asyncio.LimitOverrunError):
                measurements["transportErrors"] += 1
                await connection.close()
            finally:
                queue.task_done()
    finally:
        await connection.close()


async def runStep(ports, rate, seconds, clients):
    """Offer a fixed arrival rate to a bounded number of readers and report all outcomes."""
    measurements = {
        "sent": 0, "ok": 0, "httpErrors": 0, "timeouts": 0, "transportErrors": 0,
        "latencies": [], "beforeDispatch": [], "afterDispatch": [],
        "appTimings": [], "sources": Counter(),
    }
    queues = [asyncio.Queue(maxsize=clients // len(ports)) for _ in ports]
    readers = []
    for index in range(clients):
        target = index % len(ports)
        readers.append(asyncio.create_task(simulateReader(ports[target], queues[target], measurements)))
    offered = round(rate * seconds)
    start = perf_counter()
    scheduleLag = []
    drops = 0
    for index in range(offered):
        scheduled = start + index / rate
        delay = scheduled - perf_counter()
        if delay > 0:
            await asyncio.sleep(delay)
        elif index % 16 == 0:
            await asyncio.sleep(0)
        scheduleLag.append(max(0, perf_counter() - scheduled) * 1000)
        try:
            queues[index % len(ports)].put_nowait(scheduled)
        except asyncio.QueueFull:
            drops += 1
    await asyncio.gather(*(queue.join() for queue in queues))
    elapsed = max(seconds, perf_counter() - start)
    for index in range(clients):
        await queues[index % len(ports)].put(None)
    await asyncio.gather(*readers)
    successPercent = measurements["ok"] * 100 / offered
    latency = percentile(measurements["latencies"], 0.95)
    return {
        "offeredRps": rate, "offered": offered, "sent": measurements["sent"],
        "ok": measurements["ok"], "successPercent": round(successPercent, 2),
        "completedRps": round(measurements["ok"] / elapsed, 1),
        "p95Ms": latency, "scheduleLagP95Ms": percentile(scheduleLag, 0.95),
        "beforeDispatchP95Ms": percentile(measurements["beforeDispatch"], 0.95),
        "afterDispatchP95Ms": percentile(measurements["afterDispatch"], 0.95),
        "appP95Ms": percentile(measurements["appTimings"], 0.95),
        "clientDrops": drops, "httpErrors": measurements["httpErrors"],
        "timeouts": measurements["timeouts"], "transportErrors": measurements["transportErrors"],
        "scoreSources": dict(measurements["sources"]),
        "passed": successPercent >= 99 and latency is not None and latency <= 200,
    }
