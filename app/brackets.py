"""Create pools, validate submissions and calculate one-point-per-winner standings."""

import secrets
import string

from .storage import RequestError, transaction, utcNow


def readName(value):
    """Require a nonempty pool or member display name of at most 48 characters."""
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 48:
        raise RequestError("Enter a name between 1 and 48 characters.")
    return value.strip()


def tournamentState(db):
    """Read the deadline and effective lock in the caller's transaction."""
    row = db.execute("SELECT deadline, locked FROM tournament WHERE id=1").fetchone()
    return {"deadline": row["deadline"], "locked": bool(row["locked"]) or utcNow() >= row["deadline"]}


def createPool(db, name, owner):
    """Reserve an invitation code and save the pool owner atomically."""
    name = readName(name)
    with transaction(db, write=True):
        for _ in range(10):
            code = "".join(secrets.choice(string.ascii_uppercase) for _ in range(6))
            created = db.execute("INSERT OR IGNORE INTO pools(code,name,owner) VALUES(?,?,?)",
                                 (code, name, owner))
            if created.rowcount == 1:
                return code
    raise RequestError("Could not allocate an invitation code. Try again.", 503)


def lookupPool(db, code):
    """Find a pool by its invitation code, raising 404 for an unknown code."""
    pool = db.execute("SELECT code,name,owner FROM pools WHERE code=?", (code,)).fetchone()
    if pool is None:
        raise RequestError("Pool not found. Check the six-letter invitation code.", 404)
    return pool


def listMyPools(db, member):
    """Find pools this browser created or entered without revealing other invitation codes."""
    pools = db.execute(
        """
        SELECT pools.code, pools.name, pools.owner = :member AS isOwner,
               entries.member IS NOT NULL AS hasEntry
          FROM pools
          LEFT JOIN entries ON entries.poolCode = pools.code AND entries.member = :member
         WHERE pools.code IN (
             SELECT code FROM pools WHERE owner = :member
             UNION
             SELECT poolCode FROM entries WHERE member = :member
         )
         ORDER BY pools.rowid DESC
        """,
        {"member": member},
    )
    return [
        {"code": row["code"], "name": row["name"],
         "isOwner": bool(row["isOwner"]), "hasEntry": bool(row["hasEntry"])}
        for row in pools
    ]


def submitBracket(db, code, owner, name, picks):
    """Save one complete prediction per browser and pool before the tournament locks."""
    name = readName(name)
    if not isinstance(picks, dict) or set(picks) != {"sf1", "sf2", "final"}:
        raise RequestError("Pick both semifinal winners and a champion.")
    with transaction(db, write=True):
        lookupPool(db, code)
        # Taking the write lock first prevents a scorekeeper lock racing past this check.
        if tournamentState(db)["locked"]:
            raise RequestError("Entries are locked for this tournament.", 409)
        teams = db.execute("SELECT id, home, away FROM games WHERE id IN ('sf1','sf2')")
        for game in teams:
            if picks[game["id"]] not in (game["home"], game["away"]):
                raise RequestError("Choose a participating team in each semifinal.")
        if picks["final"] not in (picks["sf1"], picks["sf2"]):
            raise RequestError("Your champion must be one of your semifinal winners.")
        db.execute(
            "INSERT INTO entries(poolCode,member,name,sf1,sf2,final) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(poolCode,member) DO UPDATE SET name=excluded.name,sf1=excluded.sf1,"
            "sf2=excluded.sf2,final=excluded.final",
            (code, owner, name, picks["sf1"], picks["sf2"], picks["final"]),
        )


def readPool(db, code, member, locked, games):
    """Return the pool and caller's bracket, hiding other picks until the lock."""
    pool = lookupPool(db, code)
    winners = {game["id"]: game["winner"] for game in games if game["status"] == "final"}
    entries = []
    myEntry = None
    for row in db.execute("SELECT * FROM entries WHERE poolCode=? ORDER BY name, rowid", (code,)):
        isMine = row["member"] == member
        picks = {gameId: row[gameId] for gameId in ("sf1", "sf2", "final")}
        points = sum(picks[gameId] == winner for gameId, winner in winners.items())
        entry = {"name": row["name"], "points": points, "isMine": isMine,
                 "picks": picks if isMine or locked else None}
        entries.append(entry)
        if isMine:
            myEntry = entry
    entries.sort(key=lambda entry: -entry["points"])
    previousPoints = None
    for position, entry in enumerate(entries, 1):
        if entry["points"] != previousPoints:
            rank = position
            previousPoints = entry["points"]
        entry["rank"] = rank
    return {"code": pool["code"], "name": pool["name"], "isOwner": pool["owner"] == member,
            "entries": entries}, myEntry
