"""Build docs/architecture.pdf with ReportLab and the project's bundled headline font.

From the repository root, install the authoring dependency in a separate environment
with `python -m pip install reportlab==4.4.9`, then run
`python docs/diagrams/buildArchitecture.py`. The application does not import this file.
"""

from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas


PROJECT = Path(__file__).resolve().parents[2]
INK = "#1C201D"
MUTED = "#48504B"
LINE = "#D3D6CE"
PANEL = "#F2F3ED"
ACCENT = "#F4CA47"
ARROW = "#536044"
WHITE = "#FFFFFF"
LEFT = 42
WIDTH, HEIGHT = letter
RIGHT = WIDTH - LEFT


class Diagram:
    """Draw three letter-size pages using coordinates measured down from the top."""

    def __init__(self, path):
        """Prepare a deterministic vector PDF with built-in body and bundled display fonts."""
        font = PROJECT / "app/static/fonts/BarlowCondensed-Bold.ttf"
        pdfmetrics.registerFont(TTFont("TouchlineHeadline", str(font)))
        self.canvas = Canvas(str(path), pagesize=letter, pageCompression=1, invariant=1)
        self.canvas.setTitle("Touchline | System architecture")
        self.canvas.setSubject("Bracket pools, score caching, scaling and independent monitoring")
        self.canvas.setAuthor("Touchline")

    def text(self, x, top, value, size=11.5, font="Helvetica", color=INK):
        """Draw one line with its baseline at the top-relative coordinate."""
        self.canvas.setFillColor(HexColor(color))
        self.canvas.setFont(font, size)
        self.canvas.drawString(x, HEIGHT - top, value)

    def paragraph(self, x, top, value, width, size=11, leading=15, color=MUTED):
        """Wrap prose to the available width and return the next usable text baseline."""
        lines = simpleSplit(value, "Helvetica", size, width)
        for line in lines:
            self.text(x, top, line, size, color=color)
            top += leading
        return top

    def box(self, x, top, width, height, fill, stroke=None):
        """Draw a filled panel with an optional border."""
        self.canvas.setFillColor(HexColor(fill))
        self.canvas.setStrokeColor(HexColor(stroke or fill))
        radius = min(4, width / 2, height / 2)
        self.canvas.roundRect(x, HEIGHT - top - height, width, height, radius,
                              fill=1, stroke=bool(stroke))

    def line(self, x1, top1, x2, top2, color=LINE):
        """Connect two top-relative points with a straight line."""
        self.canvas.setStrokeColor(HexColor(color))
        self.canvas.setLineWidth(1)
        self.canvas.line(x1, HEIGHT - top1, x2, HEIGHT - top2)

    def arrow(self, x1, x2, top):
        """Draw a horizontal right-pointing connector."""
        self.line(x1, top, x2, top, ARROW)
        self.line(x2 - 4, top - 3, x2, top, ARROW)
        self.line(x2 - 4, top + 3, x2, top, ARROW)

    def node(self, x, top, width, height, title, detail, dark=False):
        """Draw a component and a wrapped description inside its own box."""
        self.box(x, top, width, height, INK if dark else WHITE, None if dark else LINE)
        self.text(x + 8, top + 17, title, 10.8, "Helvetica-Bold", WHITE if dark else INK)
        self.paragraph(x + 8, top + 33, detail, width - 16, 9.6, 12,
                       "#E9ECE7" if dark else MUTED)

    def heading(self, top, title):
        """Mark the start of a diagram or an explanatory section."""
        self.box(LEFT, top - 6, 13, 3, ACCENT)
        self.text(LEFT + 20, top, title.upper(), 9, "Helvetica-Bold", ARROW)

    def page(self, number, topic, title, summary):
        """Draw the running header, title, introduction and footer for one page."""
        self.box(0, 0, WIDTH, 8, INK)
        self.box(LEFT, 30, 7, 10, ACCENT)
        self.text(LEFT + 14, 39, "TOUCHLINE", 13, "TouchlineHeadline")
        self.text(RIGHT - pdfmetrics.stringWidth(topic, "Helvetica-Bold", 9), 39, topic,
                  9, "Helvetica-Bold", MUTED)
        self.line(LEFT, 50, RIGHT, 50)
        self.text(LEFT, 99, title, 35, "TouchlineHeadline")
        self.paragraph(LEFT, 126, summary, RIGHT - LEFT, 11.3, 16)
        self.line(LEFT, 747, RIGHT, 747)
        self.text(LEFT, 767, "System architecture  /  Local bracket pool", 9, color=MUTED)
        self.text(RIGHT - 24, 767, f"{number} / 3", 9, "Helvetica-Bold", MUTED)

    def note(self, top, title, body):
        """Draw one titled explanation beneath a diagram."""
        self.text(LEFT, top, title, 12.5, "Helvetica-Bold")
        self.paragraph(LEFT, top + 18, body, RIGHT - LEFT)


def runtimePage(view):
    """Show request routes, the demo's process-local score cache and state ownership."""
    view.page(1, "RUNTIME AND DATA", "The bracket pool runtime",
              "One tournament supplies three games to every friend pool. Browser sessions own "
              "entries. A scorekeeper publishes the shared match results.")
    view.heading(177, "Application components")
    view.box(LEFT, 188, 528, 233, PANEL)
    view.node(53, 201, 134, 58, "Fan browser", "Submit picks and follow an open match")
    view.node(53, 274, 134, 58, "Scorekeeper", "Publish goals and final results")
    view.node(53, 347, 134, 58, "Monitor on :8001", "Poll readiness and telemetry")
    for top in (230, 303, 376):
        view.line(187, top, 201, top, ARROW)
    view.line(201, 230, 201, 376, ARROW)
    view.arrow(201, 220, 303)
    view.node(222, 270, 139, 69, "App on :8000", "Waitress, Flask and JSON routes", dark=True)
    view.line(361, 303, 380, 303, ARROW)
    view.line(380, 250, 380, 354, ARROW)
    view.arrow(380, 398, 250)
    view.arrow(380, 398, 354)
    view.node(400, 216, 157, 70, "In-process cache", "Game GET checks a snapshot with a 1-second demo TTL.")
    view.node(400, 319, 157, 74, "SQLite / WAL", "Cache misses and bypasses read here. Pool state and writes use SQLite.")
    view.heading(459, "Tournament operations")
    view.note(488, "Submit three picks",
              "Inside one SQLite write transaction, the app checks the deadline, validates the "
              "three winners and saves one entry for the browser session and pool. The six-letter "
              "invitation code lets friends open the pool. Other fans' picks appear after lock.")
    view.note(570, "Publish a result",
              "Each update carries absolute scores and the game revision the scorekeeper saw. A "
              "stale revision returns HTTP 409. The first update locks all entries. Finalizing a "
              "semifinal advances its winner in the same transaction.")
    view.note(652, "Read the standings",
              "Correct winners earn one point per finalized game. Tied point totals share a rank. "
              "An open, visible game polls for its score and event history every two seconds.")
    view.canvas.showPage()


def scalingPage(view):
    """Show the measured configurations and the consistency effect of a cache hit."""
    view.page(2, "SCALING AND OPERATIONS", "Measuring the read path",
              "The load driver uses the same score endpoint as a fan. In the two-process "
              "experiment it alternates requests between two ports on one host.")
    view.heading(177, "Two-process benchmark")
    view.box(LEFT, 188, 528, 172, PANEL)
    view.node(54, 240, 137, 65, "Load driver", "Game reads at a fixed offered rate")
    view.line(191, 273, 207, 273, ARROW)
    view.line(207, 230, 207, 316, ARROW)
    view.arrow(207, 228, 230)
    view.arrow(207, 228, 316)
    view.node(230, 201, 147, 58, "Process A", "Independent worker threads and timers", dark=True)
    view.node(230, 287, 147, 58, "Process B", "Independent worker threads and timers", dark=True)
    view.line(377, 230, 392, 230, ARROW)
    view.line(377, 316, 392, 316, ARROW)
    view.line(392, 230, 392, 316, ARROW)
    view.arrow(392, 411, 273)
    view.node(413, 240, 144, 65, "Shared SQLite", "One local file and one writer at a time")
    view.heading(391, "Operating boundaries")
    view.note(420, "Demo configuration and benchmark baselines",
              "The demo sets --score-cache-seconds 1 to keep a snapshot for one second. The one- and two-process "
              "uncached benchmark configurations explicitly set --score-cache-seconds 0. That "
              "bypasses cache lookup and reads SQLite on every game request.")
    view.note(500, "Score freshness across processes",
              "A successful score update clears the writer's cache. Another process may serve its "
              "previous snapshot until its own TTL expires. The fan sees the new result on a "
              "subsequent browser poll.")
    view.note(580, "Request signals",
              "The app's /ops page shows per-process game traffic, p95, HTTP errors and concurrent "
              "reads over a rolling minute. Client measurements also include network time and "
              "queuing. Recorded workload parameters and results live in docs/PERFORMANCE.md.")
    view.note(661, "Access and recovery",
              "A signed cookie identifies each fan's entries. POST requests require a session-bound "
              "CSRF token. Reopening the same SQLite file restores committed tournament state.")
    view.canvas.showPage()


def monitoringPage(view):
    """Show the monitor's two probes and how to locate slow work."""
    view.page(3, "INDEPENDENT MONITORING", "Locating a slow request",
              "A separate process samples one target every two seconds. Its dashboard remains "
              "available when the app exits. Both processes share the same laptop.")
    view.heading(177, "HTTP observations from the monitor")
    view.box(LEFT, 188, 528, 175, PANEL)
    view.node(54, 244, 130, 65, "Monitor on :8001", "In-memory history for 15 minutes")
    view.line(184, 276, 201, 276, ARROW)
    view.line(201, 231, 201, 319, ARROW)
    view.arrow(201, 221, 231)
    view.arrow(201, 221, 319)
    view.node(223, 201, 156, 60, "GET /healthz", "Readiness and its timing", dark=True)
    view.node(223, 289, 156, 60, "GET /api/telemetry", "App counters and histograms", dark=True)
    view.arrow(379, 399, 231)
    view.arrow(379, 399, 319)
    view.node(401, 201, 157, 60, "SQLite readiness", "Read the tournament row")
    view.node(401, 289, 157, 60, "In-process counters", "Outcomes and durations")
    view.heading(393, "Read the timings by boundary")
    view.note(422, "Start with reachability",
              "Compare the monitor's readiness round trip with the app and SQLite timings returned "
              "in the response. When both endpoints stop answering, inspect the target process and "
              "connectivity. A failed telemetry scrape leaves a gap.")
    view.note(503, "Follow an operation type",
              "For game reads, compare cache reuse, cache-lock wait, SQL and row conversion. For "
              "bracket or score writes, compare SQLite writer-lock acquisition with the transaction "
              "duration. These aggregated spans can overlap.")
    view.note(583, "Compare with the caller",
              "The load driver measures intended arrival to a complete response. Check its "
              "before-dispatch delay and drops first. After-dispatch time includes transport, "
              "waiting for a server thread and the app handler.")
    view.note(663, "Readiness exercises a single database read",
              "Readiness can pass while writes wait or game reads slow down. Restarting the "
              "monitor clears its history. Restarting the target establishes a new counter baseline.")
    view.canvas.showPage()


def main():
    """Regenerate the architecture PDF next to the public architecture notes."""
    view = Diagram(PROJECT / "docs/architecture.pdf")
    runtimePage(view)
    scalingPage(view)
    monitoringPage(view)
    view.canvas.save()


if __name__ == "__main__":
    main()
