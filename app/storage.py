"""Manage SQLite connections, schema, fixture initialization and write transactions."""

import json
import os
import secrets
import sqlite3
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path

from .metrics import timed


class RequestError(Exception):
    """A validation or authorization failure safe to report to a client."""

    def __init__(self, message, status=400):
        """Store a human-readable message and its HTTP status."""
        super().__init__(message)
        self.status = status


def utcNow():
    """Return the current UTC timestamp in the persisted sortable format."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def normalizeDeadline(value):
    """Require an explicit timezone and normalize to sortable UTC."""
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("The deadline must include a UTC offset.")
    return parsed.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def connect(dbPath):
    """Open an independent connection for the current request or initialization."""
    db = sqlite3.connect(dbPath, timeout=3, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


@contextmanager
def transaction(db, *, write=False):
    """Hold a consistent snapshot, reserving the writer before dependent checks."""
    if write:
        with timed("sqlite_writer_wait"):
            db.execute("BEGIN IMMEDIATE")
    else:
        db.execute("BEGIN")
    with timed("sqlite_write_transaction") if write else nullcontext():
        try:
            yield
            db.commit()
        except BaseException:
            db.rollback()
            raise


def resolveAdminKey(dbPath, suppliedKey):
    """Resolve an explicit key or create a local one while holding the DB write lock."""
    if suppliedKey:
        return suppliedKey
    keyPath = Path(str(dbPath) + ".admin-key")
    if keyPath.exists():
        key = keyPath.read_text(encoding="utf-8").strip()
        if not key:
            raise ValueError("Local scorekeeper key file is empty.")
        return key
    key = secrets.token_urlsafe(32)
    with os.fdopen(os.open(keyPath, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
        handle.write(key + "\n")
    return key


def initialize(dbPath, deadline, adminKey):
    """Seed a fresh database and return the persisted session key and scorekeeper key."""
    dbPath = Path(dbPath)
    dbPath.parent.mkdir(parents=True, exist_ok=True)
    baseDir = Path(__file__).resolve().parent
    fixtures = json.loads((baseDir.parent / "fixtures/finalFour2026.json").read_text())
    db = connect(dbPath)
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript((baseDir / "schema.sql").read_text())
        with transaction(db, write=True):
            entryDeadline = normalizeDeadline(deadline or fixtures["games"][0]["scheduledAt"])
            db.execute("INSERT OR IGNORE INTO tournament(id,deadline,secretKey) VALUES(1,?,?)",
                       (entryDeadline, secrets.token_hex(32)))
            db.executemany("INSERT OR IGNORE INTO games(id,home,away,scheduledAt) "
                           "VALUES(:id,:home,:away,:scheduledAt)", fixtures["games"])
            signingKey = db.execute("SELECT secretKey FROM tournament WHERE id=1").fetchone()[0]
            operatorKey = resolveAdminKey(dbPath, adminKey)
        return signingKey, operatorKey
    finally:
        db.close()
