"""Exercise the bracket and scorekeeper contracts through independent HTTP sessions."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from app.web import createApp


class TournamentTests(unittest.TestCase):
    """Verify transaction boundaries, credentials and public results on isolated databases."""

    def setUp(self):
        """Open two fan sessions and one scorekeeper against a fresh future-deadline tournament."""
        self.tempDir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempDir.cleanup)
        self.dbPath = Path(self.tempDir.name) / "test.sqlite3"
        self.app = createApp(self.dbPath, adminKey="test-key", deadline="2099-01-01T00:00:00Z",
                             scoreCacheSeconds=2)
        self.host = self.app.test_client()
        self.friend = self.app.test_client()
        self.admin = self.app.test_client()
        self.picks = {"sf1": "Amherst", "sf2": "Carnegie Mellon", "final": "Carnegie Mellon"}
        self.code = self.post(self.host, "/api/pools", {"name": "College friends"}).json["code"]
        self.assertEqual(self.post(self.admin, "/api/admin/login", {"key": "test-key"}).status_code, 200)

    def post(self, client, path, payload):
        """Issue a mutation with the browser's own CSRF token."""
        token = client.get("/api/state").json["csrfToken"]
        return client.post(path, json=payload, headers={"X-CSRF-Token": token})

    def entry(self, client, name, picks=None):
        """Save one entry in the current pool for this browser."""
        return self.post(client, f"/api/pools/{self.code}/entries",
                         {"name": name, "picks": self.picks if picks is None else picks})

    def game(self, gameId, version, homeScore, awayScore, status="final", **extras):
        """Post an absolute score through the authenticated scorekeeper session."""
        return self.post(self.admin, f"/api/admin/games/{gameId}",
                         dict(version=version, homeScore=homeScore, awayScore=awayScore,
                              status=status, **extras))

    def testSubmissionsStayPrivateUntilLocked(self):
        """A fan can revise their predictions, while other sessions can only add their own."""
        self.assertRegex(self.code, r"^[A-Z]{6}$")
        self.assertEqual(self.entry(self.host, "Jane").status_code, 200)
        self.assertEqual(self.entry(self.friend, "Alex").status_code, 200)
        revised = {**self.picks, "final": "Amherst"}
        self.assertEqual(self.entry(self.host, "Jane", revised).status_code, 200)
        stateUrl = f"/api/state?code={self.code}"
        state = self.friend.get(stateUrl).json
        self.assertFalse(state["pool"]["isOwner"])
        other = [entry for entry in state["pool"]["entries"] if not entry["isMine"]]
        self.assertEqual(len(other), 1)
        self.assertIsNone(other[0]["picks"])
        self.assertEqual(self.post(self.admin, "/api/admin/lock", {}).status_code, 200)
        self.assertEqual(self.entry(self.host, "Jane").status_code, 409)
        state = self.friend.get(stateUrl).json
        self.assertEqual(state["pool"]["entries"][1]["picks"], revised)
        self.assertEqual([entry["rank"] for entry in state["pool"]["entries"]], [1, 1])

    def testValidationAndPrivileges(self):
        """CSRF, authorization, body validation and bracket consistency protect all write paths."""
        self.assertEqual(self.host.post("/api/admin/lock", json={}).status_code, 403)
        self.assertEqual(self.post(self.host, "/api/admin/lock", {}).status_code, 403)
        self.assertEqual(self.post(self.host, "/api/admin/login", {"key": "no"}).status_code, 403)
        self.assertEqual(self.post(self.host, "/api/admin/games/sf1", {}).status_code, 403)
        self.assertEqual(self.entry(self.host, "Bad", {**self.picks, "final": "St. Olaf"}).status_code, 400)
        self.assertEqual(self.entry(self.host, "Bad", {**self.picks, "sf2": "Amherst"}).status_code, 400)
        self.assertEqual(self.host.get("/api/state?code=MISSING").status_code, 404)
        self.assertEqual(self.host.get("/api/games/unknown").status_code, 404)
        self.assertEqual(self.game("final", 0, 1, 0).status_code, 409)
        self.assertEqual(self.game("sf1", 0, True, 0).status_code, 400)
        self.assertEqual(self.game("sf1", 0, 0, 0).status_code, 400)
        self.assertFalse(self.host.get("/api/state").json["locked"])

    def testHomeRemembersOnlyMyPools(self):
        """An owner can recover an empty pool and a returning friend can recover a saved entry."""
        mine = self.host.get("/api/state").json["myPools"]
        self.assertEqual([{"code": self.code, "name": "College friends",
                           "hasEntry": False, "isOwner": True}], mine)
        self.friend.get(f"/api/state?code={self.code}")
        self.assertEqual([], self.friend.get("/api/state").json["myPools"])
        self.assertEqual(200, self.entry(self.friend, "Alex").status_code)
        joined = self.friend.get("/api/state").json["myPools"]
        self.assertEqual([{"code": self.code, "name": "College friends",
                           "hasEntry": True, "isOwner": False}], joined)
        self.assertEqual([], self.admin.get("/api/state").json["myPools"])

    def testLiveScoreAndAdvancement(self):
        """Score writes lock the tournament, reject stale updates and advance a shootout winner."""
        self.entry(self.host, "Fan")
        self.assertEqual(self.host.get("/api/games/sf1").json["version"], 0)
        self.assertIsNone(self.host.get("/api/games/final").json["home"])
        first = self.game("sf1", 0, 1, 0, "live", message="Goal in the 23rd minute")
        self.assertEqual(first.json["version"], 1)
        self.assertEqual(self.host.get("/api/games/sf1").json["events"][0]["message"], "Goal in the 23rd minute")
        self.assertEqual(self.game("sf1", 0, 2, 0, "live").status_code, 409)
        self.assertEqual(self.entry(self.friend, "Late").status_code, 409)
        self.assertEqual(self.game("sf1", 1, 1, 1, winner="Amherst").status_code, 200)
        self.assertEqual(self.game("sf1", 2, 2, 1).status_code, 409)
        self.assertEqual(self.host.get("/api/games/final").json["home"], "Amherst")
        self.assertEqual(self.game("sf2", 0, 0, 1).status_code, 200)
        self.assertEqual(self.game("final", 2, 0, 2).json["winner"], "Carnegie Mellon")
        self.assertEqual(self.host.get(f"/api/state?code={self.code}").json["myEntry"]["points"], 3)

    def testConcurrentScoreEdits(self):
        """Two independent writers cannot both commit from the same observed revision."""
        gate = Barrier(2)

        def sendGoal(score):
            """Authenticate independently, synchronize, then submit an edit."""
            client = self.app.test_client()
            self.post(client, "/api/admin/login", {"key": "test-key"})
            token = client.get("/api/state").json["csrfToken"]
            gate.wait(timeout=5)
            return client.post("/api/admin/games/sf1", headers={"X-CSRF-Token": token},
                               json={"status": "live", "homeScore": score,
                                     "awayScore": 0, "version": 0}).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(sendGoal, (1, 2))), [200, 409])
        self.assertEqual(self.host.get("/api/games/sf1").json["version"], 1)

    def testReaderCacheExpiresAcrossInstances(self):
        """Independent workers share committed data after the documented one-second cache TTL."""
        otherReader = createApp(self.dbPath, adminKey="test-key", scoreCacheSeconds=1).test_client()
        with patch("app.web.monotonic", return_value=100) as clock:
            fresh = otherReader.get("/api/games/sf1")
            self.assertEqual(fresh.headers["X-Score-Source"], "sqlite")
            self.assertEqual(fresh.json["version"], 0)
            self.game("sf1", 0, 1, 0, "live")
            cached = otherReader.get("/api/games/sf1")
            self.assertEqual(cached.headers["X-Score-Source"], "cache")
            self.assertEqual(cached.json["version"], 0)
            clock.return_value = 101
            refreshed = otherReader.get("/api/games/sf1")
            self.assertEqual(refreshed.headers["X-Score-Source"], "sqlite")
            self.assertEqual(refreshed.json["version"], 1)

    def testConcurrentLockAndSubmit(self):
        """A concurrent deadline crossing yields either a whole accepted entry or no entry."""
        gate = Barrier(2)
        adminToken = self.admin.get("/api/state").json["csrfToken"]
        fanToken = self.host.get("/api/state").json["csrfToken"]

        def closeTournament():
            """Synchronize the scorekeeper's lock with the fan's request."""
            gate.wait(timeout=5)
            return self.admin.post("/api/admin/lock", json={}, headers={"X-CSRF-Token": adminToken})

        def submitPicks():
            """Submit all three picks to compete for the same SQLite write lock."""
            gate.wait(timeout=5)
            return self.host.post(f"/api/pools/{self.code}/entries",
                                  json={"name": "Deadline entrant", "picks": self.picks},
                                  headers={"X-CSRF-Token": fanToken})

        with ThreadPoolExecutor(max_workers=2) as workers:
            closing = workers.submit(closeTournament)
            submitting = workers.submit(submitPicks)
            self.assertEqual(closing.result().status_code, 200)
            submissionStatus = submitting.result().status_code
        self.assertIn(submissionStatus, (200, 409))
        state = self.host.get(f"/api/state?code={self.code}").json
        self.assertTrue(state["locked"])
        if submissionStatus == 200:
            self.assertEqual(state["myEntry"]["picks"], self.picks)
        else:
            self.assertIsNone(state["myEntry"])
        self.assertEqual(self.entry(self.host, "Later").status_code, 409)

    def testDeadlineAndRestart(self):
        """The server enforces actual time, persists its lock, and shares identities across workers."""
        self.entry(self.host, "Fan")
        self.post(self.admin, "/api/admin/lock", {})
        restarted = createApp(self.dbPath, adminKey="test-key", deadline="2099-03-01T00:00:00Z").test_client()
        cookie = self.host.get_cookie("bracket_session")
        restarted.set_cookie("bracket_session", cookie.value)
        state = restarted.get(f"/api/state?code={self.code}").json
        self.assertTrue(state["locked"])
        self.assertEqual(state["deadline"], "2099-01-01T00:00:00.000Z")
        self.assertEqual(state["myEntry"]["name"], "Fan")
        expired = createApp(Path(self.tempDir.name) / "expired.sqlite3", adminKey="test-key",
                            deadline="2000-01-01T00:00:00Z").test_client()
        code = self.post(expired, "/api/pools", {"name": "Replay"}).json["code"]
        denied = self.post(expired, f"/api/pools/{code}/entries", {"name": "Late", "picks": self.picks})
        self.assertEqual(denied.status_code, 409)
        self.assertEqual(expired.get(f"/api/state?code={code}").json["pool"]["entries"], [])


if __name__ == "__main__":
    unittest.main()
