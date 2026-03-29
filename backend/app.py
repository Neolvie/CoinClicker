import os
import json
import sqlite3
import secrets
import hashlib
from datetime import datetime, timezone
from flask import Flask, request, jsonify, g
from flask_cors import CORS

app = Flask(__name__)
CORS(app)

DB_PATH = os.environ.get("DB_PATH", "/data/game.db")


# ==================== DB ====================

def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    db = sqlite3.connect(DB_PATH)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            last_played TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS game_data (
            username TEXT PRIMARY KEY,
            data TEXT NOT NULL,
            FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS tokens (
            token TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
        );
    """)
    db.commit()
    db.close()


def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode()).hexdigest()


def default_game_data() -> dict:
    return {
        "coins": 0,
        "currentLocation": 1,
        "maxLocations": 10,
        "prestigeMultiplier": 1,
        "hasTransitioned": False,
        "transitionReady": False,
        "permanentBuffMultiplier": 1,
        "permanentBuffCount": 0,
        "maxPermanentBuffs": 10,
        "permBuffBoughtInLocation": False,
        "totalClicks": 0,
        "totalEarned": 0,
        "totalSpent": 0,
        "bossesKilled": 0,
        "swordsBought": 0,
        "armorBought": 0,
        "cheatDetections": 0,
        "basePlayerHp": 100,
        "playerHp": 100,
        "playerMaxHp": 100,
        "playerDefense": 0,
        "baseGoal": 10000000,
        "currentGoal": 10000000,
        "baseClickPower": 1,
        "clickMultiplier": 1,
        "autoClickPower": 0,
        "hasAutoClicker": False,
        "lvlMultiplier": 1,
        "costMultiplier": 100,
        "lvlPower": 1,
        "costPower": 500,
        "lvlAuto": 0,
        "costAutoUpgrade": 20000,
        "costAutoClickerStart": 10000,
        "permBuffCost": 1000000,
        "currentSword": None,
        "currentArmor": None,
        "ownedSwords": [],
        "ownedArmor": [],
        "currentBossIndex": 0,
        "bossBattleActive": False,
        "bossTimeLeft": 0,
        "bossAttackTimeLeft": 10,
        "currentBossHp": 0,
        "maxBossHp": 0,
        "currentBossDamage": 0,
        "defeatedBosses": [],
        "clickTimes": [],
        "debuffActive": False,
        "debuffTimeLeft": 0,
        "banInputUsed": False,
    }


# ==================== AUTH HELPERS ====================

def get_token_from_request() -> str | None:
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:]
    return None


def get_current_user() -> str | None:
    token = get_token_from_request()
    if not token:
        return None
    db = get_db()
    row = db.execute("SELECT username FROM tokens WHERE token = ?", (token,)).fetchone()
    return row["username"] if row else None


def require_auth():
    """Returns (username, None) or (None, error_response)."""
    username = get_current_user()
    if not username:
        return None, (jsonify({"error": "Unauthorized"}), 401)
    return username, None


# ==================== ROUTES ====================

@app.post("/api/register")
def register():
    data = request.get_json(force=True)
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""

    if not username or not password:
        return jsonify({"error": "Заполните все поля"}), 400
    if len(password) < 8:
        return jsonify({"error": "Пароль должен быть не менее 8 символов"}), 400
    if not password.isalnum():
        return jsonify({"error": "Пароль должен содержать только буквы и цифры"}), 400

    db = get_db()
    existing = db.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone()
    if existing:
        return jsonify({"error": "Пользователь уже существует"}), 409

    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        "INSERT INTO users (username, password_hash, created_at, last_played) VALUES (?,?,?,?)",
        (username, hash_password(password), now, now),
    )
    db.execute(
        "INSERT INTO game_data (username, data) VALUES (?,?)",
        (username, json.dumps(default_game_data())),
    )
    db.commit()
    return jsonify({"ok": True})


@app.post("/api/login")
def login():
    data = request.get_json(force=True)
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""

    if not username or not password:
        return jsonify({"error": "Введите имя и пароль"}), 400

    db = get_db()
    row = db.execute("SELECT password_hash FROM users WHERE username = ?", (username,)).fetchone()
    if not row:
        return jsonify({"error": "Пользователь не найден"}), 404
    if row["password_hash"] != hash_password(password):
        return jsonify({"error": "Неверный пароль"}), 401

    token = secrets.token_hex(32)
    now = datetime.now(timezone.utc).isoformat()
    db.execute("INSERT INTO tokens (token, username, created_at) VALUES (?,?,?)", (token, username, now))
    db.commit()
    return jsonify({"token": token, "username": username})


@app.post("/api/logout")
def logout():
    token = get_token_from_request()
    if token:
        db = get_db()
        db.execute("DELETE FROM tokens WHERE token = ?", (token,))
        db.commit()
    return jsonify({"ok": True})


@app.get("/api/game")
def get_game():
    username, err = require_auth()
    if err:
        return err

    db = get_db()
    row = db.execute("SELECT data FROM game_data WHERE username = ?", (username,)).fetchone()
    if not row:
        return jsonify({"error": "Game data not found"}), 404

    return jsonify(json.loads(row["data"]))


@app.post("/api/game")
def save_game():
    username, err = require_auth()
    if err:
        return err

    game_data = request.get_json(force=True)
    now = datetime.now(timezone.utc).isoformat()

    db = get_db()
    db.execute(
        "INSERT INTO game_data (username, data) VALUES (?,?) "
        "ON CONFLICT(username) DO UPDATE SET data = excluded.data",
        (username, json.dumps(game_data)),
    )
    db.execute("UPDATE users SET last_played = ? WHERE username = ?", (now, username))
    db.commit()
    return jsonify({"ok": True})


@app.get("/api/settings")
def get_settings():
    username, err = require_auth()
    if err:
        return err

    db = get_db()
    row = db.execute("SELECT last_played FROM users WHERE username = ?", (username,)).fetchone()
    return jsonify({
        "username": username,
        "lastPlayed": row["last_played"] if row else None,
    })


@app.delete("/api/account")
def delete_account():
    username, err = require_auth()
    if err:
        return err

    db = get_db()
    db.execute("DELETE FROM tokens WHERE username = ?", (username,))
    db.execute("DELETE FROM game_data WHERE username = ?", (username,))
    db.execute("DELETE FROM users WHERE username = ?", (username,))
    db.commit()
    return jsonify({"ok": True})


@app.get("/api/leaderboard")
def leaderboard():
    username, err = require_auth()
    if err:
        return err

    db = get_db()
    rows = db.execute("SELECT username, data FROM game_data").fetchall()

    players = []
    for row in rows:
        data = json.loads(row["data"])
        total_upgrades = (
            (data.get("lvlMultiplier", 1) - 1)
            + (data.get("lvlPower", 1) - 1)
            + data.get("swordsBought", 0)
            + data.get("armorBought", 0)
        )
        prestige = data.get("prestigeMultiplier", 1)
        import math
        prestiges = math.log2(prestige) if prestige > 1 else 0
        players.append({
            "name": row["username"],
            "clicks": data.get("totalClicks", 0),
            "prestiges": prestiges,
            "upgrades": total_upgrades,
            "isCurrent": row["username"] == username,
        })

    players.sort(key=lambda p: p["clicks"], reverse=True)
    return jsonify(players[:10])


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=5000, debug=False)
