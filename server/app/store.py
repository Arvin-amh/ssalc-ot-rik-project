"""SQLite storage. Passwords, browser sessions and the push key are encrypted at rest."""
import base64
import hashlib
import json
import os
import secrets
import sqlite3
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from .schedule import ClassSpec

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password BLOB NOT NULL,
    browser_state BLOB,
    credentials_ok INTEGER NOT NULL DEFAULT 1,
    automation INTEGER NOT NULL DEFAULT 1,
    reminder INTEGER NOT NULL DEFAULT 10,
    admin INTEGER NOT NULL DEFAULT 0,
    verified_at REAL
);
CREATE TABLE IF NOT EXISTS classes (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL, days TEXT NOT NULL, start TEXT NOT NULL, end TEXT NOT NULL,
    platform TEXT NOT NULL, url TEXT NOT NULL, enabled INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tokens (
    hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL, expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS push (
    endpoint TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    subscription TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chats (
    chat_id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    at REAL NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_by_user ON events(user_id, id);
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value BLOB NOT NULL);
"""
# Columns added after the first release, for databases that already exist.
ADDED = {"admin": "INTEGER NOT NULL DEFAULT 0", "verified_at": "REAL"}
EVENTS_KEPT = 300


class Store:
    def __init__(self, path: Path | str, secret: str):
        if path != ":memory:":
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch(mode=0o600)
            os.chmod(path, 0o600)
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA secure_delete = ON")
        self.db.executescript(SCHEMA)
        present = {column["name"] for column in self.db.execute("PRAGMA table_info(users)")}
        for name, kind in ADDED.items():
            if name not in present:
                self.db.execute(f"ALTER TABLE users ADD COLUMN {name} {kind}")
        self._fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))

    def seal(self, text: str) -> bytes:
        return self._fernet.encrypt(text.encode())

    def unseal(self, blob: bytes) -> str:
        return self._fernet.decrypt(blob).decode()

    # Users
    def user(self, user_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

    def user_named(self, username: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()

    def users(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM users").fetchall()

    def save_credentials(self, username: str, password: str) -> int:
        self.db.execute(
            "INSERT INTO users (username, password, verified_at) VALUES (?, ?, ?) ON CONFLICT(username) DO UPDATE "
            "SET password = excluded.password, credentials_ok = 1, verified_at = excluded.verified_at",
            (username, self.seal(password), time.time()),
        )
        return self.user_named(username)["id"]

    def password(self, user_id: int) -> str:
        return self.unseal(self.user(user_id)["password"])

    def set_credentials_ok(self, user_id: int, ok: bool) -> None:
        self.db.execute("UPDATE users SET credentials_ok = ? WHERE id = ?", (ok, user_id))

    def set_automation(self, user_id: int, on: bool) -> None:
        self.db.execute("UPDATE users SET automation = ? WHERE id = ?", (on, user_id))

    def set_admin(self, user_id: int, on: bool) -> None:
        self.db.execute("UPDATE users SET admin = ? WHERE id = ?", (on, user_id))

    def check(self) -> dict:
        """Whether everything saved can be read back. Never includes a password."""
        def opens(blob: bytes | None) -> bool | None:
            if not blob:
                return None
            try:
                return bool(self.unseal(blob))
            except InvalidToken:
                return False

        def count(table: str, user_id: int, where: str = "") -> int:
            return self.db.execute(f"SELECT COUNT(*) FROM {table} WHERE user_id = ? {where}", (user_id,)).fetchone()[0]

        pages, size = (self.db.execute(f"PRAGMA {name}").fetchone()[0] for name in ("page_count", "page_size"))
        return {
            "database": {"ok": self.db.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "bytes": pages * size},
            "accounts": [{
                "id": u["id"], "username": u["username"], "admin": bool(u["admin"]),
                "password_readable": bool(opens(u["password"])), "accepted": bool(u["credentials_ok"]),
                "verified_at": u["verified_at"], "session_readable": opens(u["browser_state"]),
                "classes": count("classes", u["id"]), "enabled": count("classes", u["id"], "AND enabled"),
                "chats": count("chats", u["id"]), "devices": count("push", u["id"]), "events": count("events", u["id"]),
                "last_event": self.db.execute("SELECT MAX(at) FROM events WHERE user_id = ?", (u["id"],)).fetchone()[0],
            } for u in self.users()],
        }

    def set_reminder(self, user_id: int, minutes: int) -> None:
        self.db.execute("UPDATE users SET reminder = ? WHERE id = ?", (minutes, user_id))

    def browser_state(self, user_id: int) -> dict | None:
        blob = self.user(user_id)["browser_state"]
        return json.loads(self.unseal(blob)) if blob else None

    def save_browser_state(self, user_id: int, state: dict | None) -> None:
        blob = self.seal(json.dumps(state)) if state else None
        self.db.execute("UPDATE users SET browser_state = ? WHERE id = ?", (blob, user_id))

    def delete_user(self, user_id: int) -> None:
        self.db.execute("DELETE FROM users WHERE id = ?", (user_id,))

    # Classes
    def classes(self, user_id: int) -> list[ClassSpec]:
        rows = self.db.execute("SELECT * FROM classes WHERE user_id = ? ORDER BY start, id", (user_id,))
        return [
            ClassSpec(r["name"], tuple(r["days"].split(",")), r["start"], r["end"],
                      r["platform"], r["url"], bool(r["enabled"]), r["id"])
            for r in rows
        ]

    def save_class(self, user_id: int, spec: ClassSpec) -> int:
        values = (spec.name, ",".join(spec.days), spec.start, spec.end, spec.platform, spec.url, spec.enabled)
        if spec.id:
            self.db.execute(
                "UPDATE classes SET name=?, days=?, start=?, end=?, platform=?, url=?, enabled=? "
                "WHERE id = ? AND user_id = ?", (*values, spec.id, user_id))
            return spec.id
        return self.db.execute(
            "INSERT INTO classes (name, days, start, end, platform, url, enabled, user_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (*values, user_id)).lastrowid

    def delete_class(self, user_id: int, class_id: int) -> bool:
        return self.db.execute(
            "DELETE FROM classes WHERE id = ? AND user_id = ?", (class_id, user_id)).rowcount > 0

    # Tokens: web sign-ins ("web") and one-time links ("login", "telegram")
    def issue_token(self, user_id: int, kind: str, lifetime: float) -> str:
        token = secrets.token_urlsafe(32)
        self.db.execute("DELETE FROM tokens WHERE expires < ?", (time.time(),))
        self.db.execute("INSERT INTO tokens VALUES (?, ?, ?, ?)",
                        (_hash(token), user_id, kind, time.time() + lifetime))
        return token

    def token_user(self, token: str, kind: str) -> int | None:
        row = self.db.execute("SELECT user_id FROM tokens WHERE hash = ? AND kind = ? AND expires > ?",
                              (_hash(token), kind, time.time())).fetchone()
        return row["user_id"] if row else None

    def spend_token(self, token: str, kind: str) -> int | None:
        user_id = self.token_user(token, kind)
        if user_id is not None:
            self.revoke_token(token)
        return user_id

    def revoke_token(self, token: str) -> None:
        self.db.execute("DELETE FROM tokens WHERE hash = ?", (_hash(token),))

    # Notification targets
    def add_push(self, user_id: int, subscription: dict) -> None:
        self.db.execute("INSERT OR REPLACE INTO push VALUES (?, ?, ?)",
                        (subscription["endpoint"], user_id, json.dumps(subscription)))

    def remove_push(self, endpoint: str, user_id: int | None = None) -> None:
        self.db.execute("DELETE FROM push WHERE endpoint = ? AND (? IS NULL OR user_id = ?)",
                        (endpoint, user_id, user_id))

    def push_targets(self, user_id: int) -> list[dict]:
        rows = self.db.execute("SELECT subscription FROM push WHERE user_id = ?", (user_id,))
        return [json.loads(r["subscription"]) for r in rows]

    def link_chat(self, chat_id: int, user_id: int) -> None:
        self.db.execute("INSERT OR REPLACE INTO chats VALUES (?, ?)", (chat_id, user_id))

    def unlink_chat(self, chat_id: int) -> None:
        self.db.execute("DELETE FROM chats WHERE chat_id = ?", (chat_id,))

    def chat_user(self, chat_id: int) -> int | None:
        row = self.db.execute("SELECT user_id FROM chats WHERE chat_id = ?", (chat_id,)).fetchone()
        return row["user_id"] if row else None

    def chats(self, user_id: int) -> list[int]:
        return [r["chat_id"] for r in self.db.execute("SELECT chat_id FROM chats WHERE user_id = ?", (user_id,))]

    # Activity
    def add_event(self, user_id: int, kind: str, text: str) -> None:
        self.db.execute("INSERT INTO events (user_id, at, kind, text) VALUES (?, ?, ?, ?)",
                        (user_id, time.time(), kind, text))
        self.db.execute(
            "DELETE FROM events WHERE user_id = ? AND id <= "
            "(SELECT id FROM events WHERE user_id = ? ORDER BY id DESC LIMIT 1 OFFSET ?)",
            (user_id, user_id, EVENTS_KEPT))

    def events(self, user_id: int, limit: int = 60) -> list[dict]:
        rows = self.db.execute("SELECT id, at, kind, text FROM events WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                               (user_id, limit))
        return [dict(r) for r in rows]

    # Server settings
    def setting(self, name: str) -> str | None:
        row = self.db.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
        return self.unseal(row["value"]) if row else None

    def save_setting(self, name: str, value: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (name, self.seal(value)))


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
