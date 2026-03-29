"""Tests for the CoinClicker backend API."""
import json
import os
import tempfile
import pytest
from app import app, init_db


@pytest.fixture
def client(tmp_path):
    db_file = str(tmp_path / "test.db")
    app.config["TESTING"] = True
    os.environ["DB_PATH"] = db_file
    # Patch the module-level DB_PATH used in app
    import app as app_module
    original = app_module.DB_PATH
    app_module.DB_PATH = db_file
    init_db()
    with app.test_client() as c:
        yield c
    app_module.DB_PATH = original


# ── helpers ────────────────────────────────────────────────────────────────

def register(client, username="testuser", password="Password1"):
    return client.post("/api/register",
                       data=json.dumps({"username": username, "password": password}),
                       content_type="application/json")


def login(client, username="testuser", password="Password1"):
    return client.post("/api/login",
                       data=json.dumps({"username": username, "password": password}),
                       content_type="application/json")


def auth_headers(token):
    return {"Authorization": f"Bearer {token}"}


# ── /api/register ──────────────────────────────────────────────────────────

class TestRegister:
    def test_register_success(self, client):
        r = register(client)
        assert r.status_code == 200
        assert r.get_json()["ok"] is True

    def test_register_duplicate_username(self, client):
        register(client)
        r = register(client)
        assert r.status_code == 409

    def test_register_missing_fields(self, client):
        r = client.post("/api/register",
                        data=json.dumps({"username": ""}),
                        content_type="application/json")
        assert r.status_code == 400

    def test_register_password_too_short(self, client):
        r = client.post("/api/register",
                        data=json.dumps({"username": "u", "password": "abc"}),
                        content_type="application/json")
        assert r.status_code == 400

    def test_register_password_invalid_chars(self, client):
        r = client.post("/api/register",
                        data=json.dumps({"username": "u", "password": "pass word!"}),
                        content_type="application/json")
        assert r.status_code == 400


# ── /api/login ─────────────────────────────────────────────────────────────

class TestLogin:
    def test_login_success(self, client):
        register(client)
        r = login(client)
        assert r.status_code == 200
        data = r.get_json()
        assert "token" in data
        assert data["username"] == "testuser"

    def test_login_wrong_password(self, client):
        register(client)
        r = login(client, password="WrongPass1")
        assert r.status_code == 401

    def test_login_unknown_user(self, client):
        r = login(client, username="ghost")
        assert r.status_code == 404

    def test_login_missing_fields(self, client):
        r = client.post("/api/login",
                        data=json.dumps({"username": ""}),
                        content_type="application/json")
        assert r.status_code == 400


# ── /api/logout ────────────────────────────────────────────────────────────

class TestLogout:
    def test_logout_invalidates_token(self, client):
        register(client)
        token = login(client).get_json()["token"]
        r = client.post("/api/logout", headers=auth_headers(token))
        assert r.status_code == 200
        # Token should no longer work
        r2 = client.get("/api/game", headers=auth_headers(token))
        assert r2.status_code == 401

    def test_logout_without_token_is_ok(self, client):
        r = client.post("/api/logout")
        assert r.status_code == 200


# ── /api/game ──────────────────────────────────────────────────────────────

class TestGame:
    def _token(self, client):
        register(client)
        return login(client).get_json()["token"]

    def test_get_game_default_state(self, client):
        token = self._token(client)
        r = client.get("/api/game", headers=auth_headers(token))
        assert r.status_code == 200
        data = r.get_json()
        assert data["coins"] == 0
        assert data["currentLocation"] == 1
        assert data["prestigeMultiplier"] == 1
        assert data["debuffActive"] is False
        assert data["banInputUsed"] is False

    def test_save_and_reload_game(self, client):
        token = self._token(client)
        payload = {"coins": 9999, "currentLocation": 3, "prestigeMultiplier": 4,
                   "totalClicks": 500, "debuffActive": True, "debuffTimeLeft": 42,
                   "banInputUsed": True}
        r = client.post("/api/game",
                        data=json.dumps(payload),
                        content_type="application/json",
                        headers=auth_headers(token))
        assert r.status_code == 200
        assert r.get_json()["ok"] is True

        r2 = client.get("/api/game", headers=auth_headers(token))
        data = r2.get_json()
        assert data["coins"] == 9999
        assert data["currentLocation"] == 3
        assert data["prestigeMultiplier"] == 4
        assert data["totalClicks"] == 500
        assert data["debuffActive"] is True
        assert data["debuffTimeLeft"] == 42
        assert data["banInputUsed"] is True

    def test_game_requires_auth(self, client):
        r = client.get("/api/game")
        assert r.status_code == 401

    def test_save_game_requires_auth(self, client):
        r = client.post("/api/game", data=json.dumps({"coins": 1}),
                        content_type="application/json")
        assert r.status_code == 401

    def test_save_overwrites_previous(self, client):
        token = self._token(client)
        client.post("/api/game", data=json.dumps({"coins": 100}),
                    content_type="application/json", headers=auth_headers(token))
        client.post("/api/game", data=json.dumps({"coins": 200}),
                    content_type="application/json", headers=auth_headers(token))
        r = client.get("/api/game", headers=auth_headers(token))
        assert r.get_json()["coins"] == 200


# ── ban / anti-cheat state ─────────────────────────────────────────────────

class TestBanState:
    def _token(self, client):
        register(client)
        return login(client).get_json()["token"]

    def test_ban_fields_default_false(self, client):
        token = self._token(client)
        data = client.get("/api/game", headers=auth_headers(token)).get_json()
        assert data["debuffActive"] is False
        assert data["banInputUsed"] is False

    def test_ban_state_persisted(self, client):
        token = self._token(client)
        client.post("/api/game",
                    data=json.dumps({"debuffActive": True, "debuffTimeLeft": 55,
                                     "banInputUsed": False, "cheatDetections": 2}),
                    content_type="application/json", headers=auth_headers(token))
        data = client.get("/api/game", headers=auth_headers(token)).get_json()
        assert data["debuffActive"] is True
        assert data["debuffTimeLeft"] == 55
        assert data["cheatDetections"] == 2

    def test_ban_input_used_persisted(self, client):
        token = self._token(client)
        client.post("/api/game",
                    data=json.dumps({"banInputUsed": True}),
                    content_type="application/json", headers=auth_headers(token))
        data = client.get("/api/game", headers=auth_headers(token)).get_json()
        assert data["banInputUsed"] is True

    def test_ban_clears_after_unban(self, client):
        token = self._token(client)
        # Simulate unban: debuffActive=False, debuffTimeLeft=0
        client.post("/api/game",
                    data=json.dumps({"debuffActive": False, "debuffTimeLeft": 0,
                                     "banInputUsed": True}),
                    content_type="application/json", headers=auth_headers(token))
        data = client.get("/api/game", headers=auth_headers(token)).get_json()
        assert data["debuffActive"] is False
        assert data["debuffTimeLeft"] == 0


# ── /api/leaderboard ───────────────────────────────────────────────────────

class TestLeaderboard:
    def test_leaderboard_returns_sorted_players(self, client):
        # Register two users with different click counts
        for uname, clicks in [("alice", 1000), ("bob", 5000), ("carol", 300)]:
            register(client, username=uname, password="Password1")
            token = login(client, username=uname).get_json()["token"]
            client.post("/api/game",
                        data=json.dumps({"totalClicks": clicks}),
                        content_type="application/json",
                        headers=auth_headers(token))

        token = login(client, username="alice").get_json()["token"]
        r = client.get("/api/leaderboard", headers=auth_headers(token))
        assert r.status_code == 200
        board = r.get_json()
        names = [p["name"] for p in board]
        assert names == ["bob", "alice", "carol"]

    def test_leaderboard_marks_current_user(self, client):
        register(client)
        token = login(client).get_json()["token"]
        r = client.get("/api/leaderboard", headers=auth_headers(token))
        board = r.get_json()
        assert any(p["isCurrent"] for p in board)

    def test_leaderboard_max_10(self, client):
        for i in range(15):
            uname = f"player{i}"
            register(client, username=uname)
            token = login(client, username=uname).get_json()["token"]
            client.post("/api/game",
                        data=json.dumps({"totalClicks": i * 100}),
                        content_type="application/json",
                        headers=auth_headers(token))

        token = login(client, username="player0").get_json()["token"]
        r = client.get("/api/leaderboard", headers=auth_headers(token))
        assert len(r.get_json()) <= 10

    def test_leaderboard_requires_auth(self, client):
        r = client.get("/api/leaderboard")
        assert r.status_code == 401


# ── /api/settings ──────────────────────────────────────────────────────────

class TestSettings:
    def test_settings_returns_username_and_last_played(self, client):
        register(client)
        token = login(client).get_json()["token"]
        r = client.get("/api/settings", headers=auth_headers(token))
        assert r.status_code == 200
        data = r.get_json()
        assert data["username"] == "testuser"
        assert "lastPlayed" in data

    def test_settings_updates_last_played_on_save(self, client):
        register(client)
        token = login(client).get_json()["token"]
        before = client.get("/api/settings", headers=auth_headers(token)).get_json()["lastPlayed"]
        import time; time.sleep(0.01)
        client.post("/api/game", data=json.dumps({"coins": 1}),
                    content_type="application/json", headers=auth_headers(token))
        after = client.get("/api/settings", headers=auth_headers(token)).get_json()["lastPlayed"]
        assert after >= before

    def test_settings_requires_auth(self, client):
        r = client.get("/api/settings")
        assert r.status_code == 401


# ── /api/account (DELETE) ──────────────────────────────────────────────────

class TestDeleteAccount:
    def test_delete_account(self, client):
        register(client)
        token = login(client).get_json()["token"]
        r = client.delete("/api/account", headers=auth_headers(token))
        assert r.status_code == 200
        # After deletion, logging in should fail
        r2 = login(client)
        assert r2.status_code == 404

    def test_delete_invalidates_token(self, client):
        register(client)
        token = login(client).get_json()["token"]
        client.delete("/api/account", headers=auth_headers(token))
        r = client.get("/api/game", headers=auth_headers(token))
        assert r.status_code == 401

    def test_delete_requires_auth(self, client):
        r = client.delete("/api/account")
        assert r.status_code == 401
