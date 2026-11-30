CREATE TABLE IF NOT EXISTS tournament (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    deadline TEXT NOT NULL,
    locked INTEGER NOT NULL DEFAULT 0,
    secretKey TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS games (
    id TEXT PRIMARY KEY,
    home TEXT,
    away TEXT,
    scheduledAt TEXT NOT NULL,
    homeScore INTEGER NOT NULL DEFAULT 0 CHECK (homeScore BETWEEN 0 AND 99),
    awayScore INTEGER NOT NULL DEFAULT 0 CHECK (awayScore BETWEEN 0 AND 99),
    status TEXT NOT NULL DEFAULT 'scheduled' CHECK (status IN ('scheduled','live','final')),
    winner TEXT,
    version INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS scoreEvents (
    id INTEGER PRIMARY KEY,
    gameId TEXT NOT NULL REFERENCES games(id),
    at TEXT NOT NULL,
    message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS gameEvents ON scoreEvents(gameId,id DESC);
CREATE TABLE IF NOT EXISTS pools (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    owner TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS entries (
    poolCode TEXT NOT NULL REFERENCES pools(code),
    member TEXT NOT NULL,
    name TEXT NOT NULL,
    sf1 TEXT NOT NULL,
    sf2 TEXT NOT NULL,
    final TEXT NOT NULL,
    PRIMARY KEY (poolCode,member)
);
CREATE INDEX IF NOT EXISTS poolsByOwner ON pools(owner);
CREATE INDEX IF NOT EXISTS entriesByMember ON entries(member, poolCode);
