"""SQLite storage for galleries and per-user /random selections, so buttons survive restarts."""
import json
import os
import sqlite3
import threading
import time

GALLERY_TTL_DAYS = 7

DATA_DIR = os.getenv("DATA_DIR") or os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(DATA_DIR, "bot.db")

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None
_inserts = 0


def _db() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        os.makedirs(DATA_DIR, exist_ok=True)
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA synchronous=NORMAL")
        _conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS galleries (
                chat_id    INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                label      TEXT    NOT NULL,
                is_random  INTEGER NOT NULL DEFAULT 0,
                pins       TEXT    NOT NULL,
                idx        INTEGER NOT NULL DEFAULT 0,
                created_at REAL    NOT NULL,
                PRIMARY KEY (chat_id, message_id)
            );
            CREATE INDEX IF NOT EXISTS galleries_created_at ON galleries (created_at);
            CREATE TABLE IF NOT EXISTS user_state (
                user_id      INTEGER PRIMARY KEY,
                sel          TEXT    NOT NULL DEFAULT '[]',
                custom       TEXT    NOT NULL DEFAULT '[]',
                await_random INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS donations (
                charge_id  TEXT    PRIMARY KEY,  -- Telegram payment charge id (needed for refunds)
                user_id    INTEGER NOT NULL,
                username   TEXT,
                stars      INTEGER NOT NULL,
                created_at REAL    NOT NULL
            );
            """
        )
    return _conn


# ---------------------------------------------------------------- galleries

def save_gallery(chat_id: int, message_id: int, gallery: dict) -> None:
    global _inserts
    with _lock:
        db = _db()
        db.execute(
            "INSERT OR REPLACE INTO galleries VALUES (?, ?, ?, ?, ?, ?, ?)",
            (chat_id, message_id, gallery["label"], int(gallery["random"]),
             json.dumps(gallery["pins"], ensure_ascii=False), gallery.get("idx", 0), time.time()),
        )
        _inserts += 1
        if _inserts % 100 == 1:  # forget old galleries now and then so the database stays small
            db.execute("DELETE FROM galleries WHERE created_at < ?", (time.time() - GALLERY_TTL_DAYS * 86400,))
        db.commit()


def load_gallery(chat_id: int, message_id: int) -> dict | None:
    with _lock:
        row = _db().execute(
            "SELECT label, is_random, pins, idx FROM galleries WHERE chat_id = ? AND message_id = ?",
            (chat_id, message_id),
        ).fetchone()
    if not row:
        return None
    return {"label": row[0], "random": bool(row[1]), "pins": json.loads(row[2]), "idx": row[3]}


def set_gallery_index(chat_id: int, message_id: int, idx: int) -> None:
    with _lock:
        db = _db()
        db.execute("UPDATE galleries SET idx = ? WHERE chat_id = ? AND message_id = ?", (idx, chat_id, message_id))
        db.commit()


# ---------------------------------------------------------------- donations

def save_donation(charge_id: str, user_id: int, username: str | None, stars: int) -> None:
    with _lock:
        db = _db()
        db.execute(
            "INSERT OR IGNORE INTO donations VALUES (?, ?, ?, ?, ?)",
            (charge_id, user_id, username, stars, time.time()),
        )
        db.commit()


# ---------------------------------------------------------------- user state

def load_user(user_id: int) -> dict:
    with _lock:
        row = _db().execute(
            "SELECT sel, custom, await_random FROM user_state WHERE user_id = ?", (user_id,)
        ).fetchone()
    if not row:
        return {"sel": [], "custom": [], "await_random": False}
    return {"sel": json.loads(row[0]), "custom": json.loads(row[1]), "await_random": bool(row[2])}


def save_user(user_id: int, state: dict) -> None:
    with _lock:
        db = _db()
        db.execute(
            """INSERT INTO user_state (user_id, sel, custom, await_random) VALUES (?, ?, ?, ?)
               ON CONFLICT(user_id) DO UPDATE SET
                 sel = excluded.sel, custom = excluded.custom, await_random = excluded.await_random""",
            (user_id, json.dumps(state["sel"]), json.dumps(state["custom"], ensure_ascii=False),
             int(state["await_random"])),
        )
        db.commit()
