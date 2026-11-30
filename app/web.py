"""Serve the browser UI, authenticated tournament API and operator metrics."""

import hmac
import os
import secrets
import sqlite3
import threading
from math import isfinite
from time import monotonic

from flask import Flask, g, jsonify, request, session

from .brackets import createPool, listMyPools, readPool, submitBracket, tournamentState
from .metrics import countEvent, installMetrics, timed
from .scores import GAME_IDS, readGame, updateGame
from .storage import RequestError, connect, initialize, transaction


DEFAULT_SCORE_CACHE_SECONDS = 1.0


def createApp(dbPath, *, adminKey=None, secretKey=None,
              scoreCacheSeconds=DEFAULT_SCORE_CACHE_SECONDS, deadline=None):
    """Build a WSGI app for one local database, initializing its fixture if needed."""
    if not isfinite(scoreCacheSeconds) or scoreCacheSeconds < 0:
        raise ValueError("Score cache lifetime must be finite and nonnegative.")
    app = Flask(__name__, static_folder="static")
    persistedKey, operatorKey = initialize(dbPath, deadline, adminKey or os.getenv("BRACKET_ADMIN_KEY"))
    app.config.update(SECRET_KEY=secretKey or os.getenv("BRACKET_SECRET_KEY") or persistedKey,
                      SESSION_COOKIE_NAME="bracket_session", SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SAMESITE="Lax", MAX_CONTENT_LENGTH=8192,
                      DATABASE=str(dbPath), SCORE_CACHE_SECONDS=scoreCacheSeconds)
    cache = {}
    cacheLock = threading.Lock()
    installMetrics(app)

    def database():
        """Open a connection on first access, then reuse it for this request."""
        if "db" not in g:
            with timed("db_connect"):
                g.db = connect(dbPath)
        return g.db

    @app.teardown_appcontext
    def closeDatabase(error):
        """Release a request's connection after its response or failure."""
        db = g.pop("db", None)
        if db is not None:
            db.close()

    @app.errorhandler(RequestError)
    def reportRequestError(error):
        """Return the API's validation, authorization or conflict response."""
        return jsonify(error=str(error)), error.status

    @app.errorhandler(sqlite3.OperationalError)
    def reportStorageError(error):
        """Distinguish retryable lock contention from unexpected storage failures."""
        if getattr(error, "sqlite_errorcode", None) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return jsonify(error="Storage is busy. Retry shortly."), 503, {"Retry-After": "1"}
        app.logger.exception("Storage operation failed")
        return jsonify(error="Storage operation failed."), 500

    @app.errorhandler(413)
    def reportLargeRequest(error):
        """Give API callers a readable error for oversized payloads."""
        return jsonify(error="Request body is too large."), 413

    @app.before_request
    def protectWrites():
        """Require a session-bound token on every state-changing request."""
        if request.method == "POST":
            provided = request.headers.get("X-CSRF-Token", "")
            expected = session.get("csrf", "")
            if not expected or not hmac.compare_digest(expected.encode(), provided.encode()):
                raise RequestError("Refresh this page before submitting again.", 403)

    @app.after_request
    def securityHeaders(response):
        """Keep personal API responses private and restrict browser resource execution."""
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        return response

    def body():
        """Read a JSON object, rejecting malformed or non-object request bodies."""
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            raise RequestError("Send a JSON object.")
        return payload

    def checkAdmin():
        """Permit privileged mutations only for a scorekeeper-authenticated session."""
        if not session.get("admin"):
            raise RequestError("Sign in as scorekeeper to make this change.", 403)

    @app.get("/")
    @app.get("/ops")
    def index():
        """Serve the same static shell for the fan and operator views."""
        return app.send_static_file("index.html")

    @app.get("/healthz")
    def health():
        """Confirm the process can read an initialized tournament database."""
        started = monotonic()
        try:
            row = database().execute("SELECT id FROM tournament WHERE id=1").fetchone()
        finally:
            g.probeDbMs = (monotonic() - started) * 1000
        if row is None:
            return jsonify(status="unavailable"), 503
        return jsonify(status="ok")

    @app.get("/api/state")
    def state():
        """Bootstrap the browser session and read one consistent tournament snapshot."""
        if "member" not in session:
            session["member"] = secrets.token_urlsafe(24)
            session["csrf"] = secrets.token_urlsafe(24)
        code = request.args.get("code", "").strip().upper()
        db = database()
        with transaction(db):
            stateData = tournamentState(db)
            games = [readGame(db, gameId) for gameId in GAME_IDS]
            pool = myEntry = None
            if code:
                pool, myEntry = readPool(db, code, session["member"], stateData["locked"], games)
            else:
                stateData["myPools"] = listMyPools(db, session["member"])
        return jsonify(**stateData, games=games, pool=pool, myEntry=myEntry,
                       csrfToken=session["csrf"], isAdmin=bool(session.get("admin")))

    @app.post("/api/pools")
    def newPool():
        """Create a pool owned by the current session and return its invitation code."""
        code = createPool(database(), body().get("name"), session["member"])
        return jsonify(code=code), 201

    @app.post("/api/pools/<code>/entries")
    def saveEntry(code):
        """Upsert the current session's bracket without accepting caller-supplied ownership."""
        data = body()
        db = database()
        with timed("bracket_submit"):
            submitBracket(db, code.upper(), session["member"], data.get("name"), data.get("picks"))
        return jsonify(saved=True)

    @app.get("/api/games/<gameId>")
    def gameScore(gameId):
        """Serve the selected game through the process-local score cache."""
        if not scoreCacheSeconds:
            countEvent("cacheBypasses")
            db = database()
            with transaction(db):
                game = readGame(db, gameId)
            return jsonify(game), {"X-Score-Source": "sqlite"}
        if gameId not in GAME_IDS:
            raise RequestError("Game not found.", 404)
        with timed("cache_lock_wait"):
            cacheLock.acquire()
        try:
            cached = cache.get(gameId)
            if cached and monotonic() < cached[0]:
                countEvent("cacheHits")
                with timed("cache_hit"):
                    return jsonify(cached[1]), {"X-Score-Source": "cache"}
            countEvent("cacheMisses")
            db = database()
            with transaction(db):
                game = readGame(db, gameId)
            cache[gameId] = (monotonic() + scoreCacheSeconds, game)
        finally:
            cacheLock.release()
        return jsonify(game), {"X-Score-Source": "sqlite"}

    @app.post("/api/admin/login")
    def login():
        """Grant scorekeeper rights only after checking the configured operator key."""
        key = body().get("key")
        if not isinstance(key, str) or not hmac.compare_digest(key.encode(), operatorKey.encode()):
            raise RequestError("Incorrect scorekeeper key.", 403)
        session["admin"] = True
        return jsonify(isAdmin=True)

    @app.post("/api/admin/lock")
    def lockTournament():
        """Permanently close entries for this database's tournament."""
        checkAdmin()
        db = database()
        with transaction(db, write=True):
            db.execute("UPDATE tournament SET locked=1 WHERE id=1")
        return jsonify(locked=True)

    @app.post("/api/admin/games/<gameId>")
    def setScore(gameId):
        """Commit the score and clear all local game snapshots, including the final."""
        checkAdmin()
        data = body()
        db = database()
        with timed("score_publish"):
            game = updateGame(db, gameId, data)
        with cacheLock:
            cache.clear()
        return jsonify(game)

    return app
