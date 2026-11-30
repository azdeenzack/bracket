"""Read tournament fixtures and serialize score changes, finals and advancement."""

from .metrics import timed
from .storage import RequestError, transaction, utcNow


GAME_IDS = ("sf1", "sf2", "final")


def readGame(db, gameId):
    """Return a game and its 50 most recent updates, newest first, from one snapshot."""
    with timed("sqlite_game_read"):
        row = db.execute("SELECT * FROM games WHERE id=?", (gameId,)).fetchone()
        if row is None:
            raise RequestError("Game not found.", 404)
        events = db.execute("SELECT at,message FROM scoreEvents WHERE gameId=? ORDER BY id DESC LIMIT 50",
                            (gameId,)).fetchall()
    with timed("game_materialize"):
        game = dict(row)
        game["events"] = [dict(event) for event in events]
    return game


def readScore(payload, key):
    """Validate and return an integer game score."""
    value = payload.get(key)
    if type(value) is not int or not 0 <= value <= 99:
        raise RequestError("Scores must be whole numbers from 0 to 99.")
    return value


def finalWinner(game, homeScore, awayScore, choice):
    """Resolve the winner from scores, requiring an explicit shootout winner on a tie."""
    teams = (game["home"], game["away"])
    if homeScore == awayScore:
        if choice not in teams:
            raise RequestError("For a tied final score, select the shootout winner.")
        return choice
    winner = teams[0] if homeScore > awayScore else teams[1]
    if choice is not None and choice != winner:
        raise RequestError("The winner must match the final score.")
    return winner


def updateGame(db, gameId, payload):
    """Apply an absolute score at the submitted revision and advance semifinal winners."""
    status = payload.get("status")
    if status not in ("live", "final"):
        raise RequestError("Set the game to live or final.")
    version = payload.get("version")
    if type(version) is not int or version < 0:
        raise RequestError("A valid game version is required.")
    homeScore = readScore(payload, "homeScore")
    awayScore = readScore(payload, "awayScore")
    message = payload.get("message", "")
    if not isinstance(message, str) or len(message) > 200:
        raise RequestError("Score updates may contain at most 200 characters.")
    with transaction(db, write=True):
        game = readGame(db, gameId)
        if game["version"] != version:
            raise RequestError("This game changed. Refresh before sending a new update.", 409)
        if game["status"] == "final":
            raise RequestError("This game has already finished.", 409)
        if not game["home"] or not game["away"]:
            raise RequestError("Finalize both semifinals before starting the final.", 409)
        winner = None
        if status == "final":
            winner = finalWinner(game, homeScore, awayScore, payload.get("winner"))
        db.execute("UPDATE tournament SET locked=1 WHERE id=1")
        db.execute("UPDATE games SET homeScore=?,awayScore=?,status=?,winner=?,version=version+1 "
                   "WHERE id=?", (homeScore, awayScore, status, winner, gameId))
        if status == "final" and gameId in ("sf1", "sf2"):
            slot = "home" if gameId == "sf1" else "away"
            db.execute(f"UPDATE games SET {slot}=?,version=version+1 WHERE id='final'", (winner,))
        description = message.strip() or f"{status.title()}: {game['home']} {homeScore}–{awayScore} {game['away']}"
        if winner:
            description += f" · {winner} wins"
        db.execute("INSERT INTO scoreEvents(gameId,at,message) VALUES(?,?,?)",
                   (gameId, utcNow(), description))
        return readGame(db, gameId)
