"""Serve the monitor UI and read-only sample history from the independent process."""

from flask import Flask, jsonify, request

from .collector import RETENTION_SECONDS


def createMonitor(collector):
    """Expose an existing collector without starting extra sampler threads during requests."""
    app = Flask(__name__, static_folder="static")

    @app.get("/")
    def dashboard():
        """Serve the locally packaged shell even when the target app cannot be reached."""
        return app.send_static_file("index.html")

    @app.get("/api/history")
    def history():
        """Return a bounded time window, optionally restricted to a browser's session start."""
        try:
            seconds = int(request.args.get("seconds", "300"))
            since = int(request.args.get("since", "0"))
        except ValueError:
            return jsonify(error="Use integer seconds and a Unix millisecond session start."), 400
        if not 1 <= seconds <= RETENTION_SECONDS or since < 0:
            return jsonify(error=f"Choose a window between 1 and {RETENTION_SECONDS} seconds."), 400
        return jsonify(collector.history(seconds, since))

    @app.after_request
    def responseHeaders(response):
        """Keep the dashboard local, prevent embedding and bypass cached monitoring responses."""
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; "
            "object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        )
        return response

    return app
