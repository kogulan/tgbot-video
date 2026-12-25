#!/usr/bin/env python3
"""Shared database management for VideoBot.

Handles SQLite connection, schema definition, migration from old JSON files,
and provides both sync and async thread-safe database interfaces.
"""

from __future__ import annotations

import os
import json
import sqlite3
import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from contextlib import contextmanager
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
DB_FILE = Path(os.getenv("DB_FILE", str(BASE_DIR / "videobot.db")))

# Legacy files for migration
HISTORY_FILE = Path(os.getenv("HISTORY_FILE", str(BASE_DIR / "history.json")))
RATE_FILE = Path(os.getenv("RATE_FILE", str(BASE_DIR / "rate_limit.json")))
STATS_FILE = Path(os.getenv("STATS_FILE", str(BASE_DIR / "stats.json")))
OVERRIDES_FILE = Path(os.getenv("OVERRIDES_FILE", str(BASE_DIR / "rate_overrides.json")))
LANG_FILE = Path(os.getenv("LANG_FILE", str(BASE_DIR / "user_lang.json")))
DAILY_STATS_FILE = Path(os.getenv("DAILY_STATS_FILE", str(BASE_DIR / "daily_stats.json")))
FAVS_FILE = Path(os.getenv("FAVS_FILE", str(BASE_DIR / "favourites.json")))
BAN_FILE = Path(os.getenv("BAN_FILE", str(BASE_DIR / "banned.json")))


@contextmanager
def get_db():
    """Context manager for SQLite DB connection with WAL and busy timeout configured."""
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_FILE))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Creates the SQLite database schema if it does not exist, and builds indexes."""
    with get_db() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS user_settings (
            user_id INTEGER PRIMARY KEY,
            language TEXT DEFAULT 'en',
            rate_limit_override INTEGER,
            is_banned INTEGER DEFAULT 0
        );
        """)
        conn.execute("""
        CREATE TABLE IF NOT EXISTS history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            url TEXT,
            title TEXT,
            at TEXT
        );
        """)
        conn.execute("""
        CREATE TABLE IF NOT EXISTS favourites (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            url TEXT,
            at TEXT
        );
        """)
        conn.execute("""
        CREATE TABLE IF NOT EXISTS rate_limits (
            user_id INTEGER,
            at TEXT
        );
        """)
        conn.execute("""
        CREATE TABLE IF NOT EXISTS user_stats (
            user_id INTEGER PRIMARY KEY,
            downloads INTEGER DEFAULT 0,
            bytes INTEGER DEFAULT 0,
            fails INTEGER DEFAULT 0
        );
        """)
        conn.execute("""
        CREATE TABLE IF NOT EXISTS daily_stats (
            day TEXT PRIMARY KEY,
            downloads INTEGER DEFAULT 0,
            bytes INTEGER DEFAULT 0
        );
        """)
        conn.execute("""
        CREATE TABLE IF NOT EXISTS daily_users (
            day TEXT,
            user_id INTEGER,
            PRIMARY KEY (day, user_id)
        );
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS files (
            path TEXT PRIMARY KEY,
            user_id INTEGER,
            at TEXT
        );
        """)

        # Performance Indexes
        conn.execute("CREATE INDEX IF NOT EXISTS idx_files_user ON files (user_id);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_history_user ON history (user_id);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_favourites_user ON favourites (user_id);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_rate_limits_user ON rate_limits (user_id);")


def migrate_json_to_sqlite() -> None:
    """Migrates historical data from old JSON files to SQLite and backs up JSON files."""
    init_db()
    with get_db() as conn:
        # 1. User settings: user_lang.json, rate_overrides.json, banned.json
        langs: dict[str, str] = {}
        if LANG_FILE.exists():
            try:
                langs = json.loads(LANG_FILE.read_text(encoding="utf-8"))
            except Exception:
                pass

        overrides: dict[str, int] = {}
        if OVERRIDES_FILE.exists():
            try:
                overrides = json.loads(OVERRIDES_FILE.read_text(encoding="utf-8"))
            except Exception:
                pass

        banned: list[str] = []
        if BAN_FILE.exists():
            try:
                banned = json.loads(BAN_FILE.read_text(encoding="utf-8"))
            except Exception:
                pass

        all_uids = set(langs.keys()) | set(overrides.keys()) | set(banned)
        for uid_str in all_uids:
            try:
                uid = int(uid_str)
                lang = langs.get(uid_str, "en")
                override = overrides.get(uid_str, None)
                is_banned = 1 if uid_str in banned else 0
                conn.execute("""
                INSERT OR REPLACE INTO user_settings (user_id, language, rate_limit_override, is_banned)
                VALUES (?, ?, ?, ?)
                """, (uid, lang, override, is_banned))
            except Exception:
                pass

        # 2. History
        if HISTORY_FILE.exists():
            try:
                hist_data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
                for uid_str, rows in hist_data.items():
                    uid = int(uid_str)
                    for r in rows:
                        conn.execute("""
                        INSERT INTO history (user_id, url, title, at)
                        VALUES (?, ?, ?, ?)
                        """, (uid, r.get("url"), r.get("title"), r.get("at")))
            except Exception:
                pass

        # 3. Favourites
        if FAVS_FILE.exists():
            try:
                favs_data = json.loads(FAVS_FILE.read_text(encoding="utf-8"))
                for uid_str, urls in favs_data.items():
                    uid = int(uid_str)
                    for url in urls:
                        conn.execute("""
                        INSERT INTO favourites (user_id, url, at)
                        VALUES (?, ?, ?)
                        """, (uid, url, datetime.now(UTC).isoformat()))
            except Exception:
                pass

        # 4. Rate limits
        if RATE_FILE.exists():
            try:
                rate_data = json.loads(RATE_FILE.read_text(encoding="utf-8"))
                for uid_str, stamps in rate_data.items():
                    uid = int(uid_str)
                    for stamp in stamps:
                        conn.execute("""
                        INSERT INTO rate_limits (user_id, at)
                        VALUES (?, ?)
                        """, (uid, stamp))
            except Exception:
                pass

        # 5. User Stats
        if STATS_FILE.exists():
            try:
                stats_data = json.loads(STATS_FILE.read_text(encoding="utf-8"))
                for uid_str, row in stats_data.items():
                    uid = int(uid_str)
                    conn.execute("""
                    INSERT OR REPLACE INTO user_stats (user_id, downloads, bytes, fails)
                    VALUES (?, ?, ?, ?)
                    """, (uid, row.get("downloads", 0), row.get("bytes", 0), row.get("fails", 0)))
            except Exception:
                pass

        # 6. Daily Stats & Daily Users
        if DAILY_STATS_FILE.exists():
            try:
                daily_data = json.loads(DAILY_STATS_FILE.read_text(encoding="utf-8"))
                for day, row in daily_data.items():
                    conn.execute("""
                    INSERT OR REPLACE INTO daily_stats (day, downloads, bytes)
                    VALUES (?, ?, ?)
                    """, (day, row.get("downloads", 0), row.get("bytes", 0)))
                    for uid_str in row.get("users", []):
                        try:
                            uid = int(uid_str)
                            conn.execute("""
                            INSERT OR IGNORE INTO daily_users (day, user_id)
                            VALUES (?, ?)
                            """, (day, uid))
                        except Exception:
                            pass
            except Exception:
                pass

    # Backup legacy JSON files
    for f in [LANG_FILE, OVERRIDES_FILE, BAN_FILE, HISTORY_FILE, FAVS_FILE, RATE_FILE, STATS_FILE, DAILY_STATS_FILE]:
        if f.exists():
            try:
                f.rename(f.with_suffix(f.suffix + ".bak"))
            except Exception:
                pass


# -------------------------------------------------------------
# SYNCHRONOUS DATABASE INTERFACE (Used by dashboard.py)
# -------------------------------------------------------------

def is_banned_sync(user_id: int) -> bool:
    with get_db() as conn:
        row = conn.execute("SELECT is_banned FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
        return bool(row and row["is_banned"] == 1)


def ban_user_sync(user_id: int) -> None:
    with get_db() as conn:
        conn.execute("""
        INSERT INTO user_settings (user_id, is_banned)
        VALUES (?, 1)
        ON CONFLICT(user_id) DO UPDATE SET is_banned = 1
        """, (user_id,))


def unban_user_sync(user_id: int) -> None:
    with get_db() as conn:
        conn.execute("""
        INSERT INTO user_settings (user_id, is_banned)
        VALUES (?, 0)
        ON CONFLICT(user_id) DO UPDATE SET is_banned = 0
        """, (user_id,))


def get_banned_users_sync() -> list[int]:
    with get_db() as conn:
        rows = conn.execute("SELECT user_id FROM user_settings WHERE is_banned = 1").fetchall()
        return [r["user_id"] for r in rows]


def get_user_lang_sync(user_id: int) -> str:
    with get_db() as conn:
        row = conn.execute("SELECT language FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
        return row["language"] if row and row["language"] else "en"


def set_user_lang_sync(user_id: int, lang: str) -> None:
    with get_db() as conn:
        conn.execute("""
        INSERT INTO user_settings (user_id, language)
        VALUES (?, ?)
        ON CONFLICT(user_id) DO UPDATE SET language = ?
        """, (user_id, lang, lang))


def check_rate_sync(user_id: int, window_hours: int, default_limit: int, is_admin: bool) -> tuple[bool, int]:
    if is_admin:
        return True, 0
    with get_db() as conn:
        row = conn.execute("SELECT rate_limit_override FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
        limit = row["rate_limit_override"] if row and row["rate_limit_override"] is not None else default_limit
        if limit == 0:
            return True, 0
        
        cutoff = (datetime.now(UTC) - timedelta(hours=window_hours)).isoformat()
        conn.execute("DELETE FROM rate_limits WHERE user_id = ? AND at <= ?", (user_id, cutoff))
        
        stamps = [r["at"] for r in conn.execute("SELECT at FROM rate_limits WHERE user_id = ? ORDER BY at ASC", (user_id,)).fetchall()]
        if len(stamps) < limit:
            return True, 0
            
        oldest_stamp = datetime.fromisoformat(stamps[0])
        wait = int((oldest_stamp + timedelta(hours=window_hours) - datetime.now(UTC)).total_seconds() // 60) + 1
        return False, max(wait, 1)


def consume_rate_sync(user_id: int, is_admin: bool) -> None:
    if is_admin:
        return
    with get_db() as conn:
        row = conn.execute("SELECT rate_limit_override FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
        limit = row["rate_limit_override"] if row and row["rate_limit_override"] is not None else -1
        if limit == 0:
            return
        conn.execute("INSERT INTO rate_limits (user_id, at) VALUES (?, ?)", (user_id, datetime.now(UTC).isoformat()))


def add_history_sync(user_id: int, url: str, title: str) -> None:
    with get_db() as conn:
        conn.execute("""
        INSERT INTO history (user_id, url, title, at)
        VALUES (?, ?, ?, ?)
        """, (user_id, url, title, datetime.now(UTC).isoformat()))
        
        # Keep last 5 history items
        rows = conn.execute("SELECT id FROM history WHERE user_id = ? ORDER BY at DESC LIMIT 5", (user_id,)).fetchall()
        if len(rows) >= 5:
            keep_ids = [r["id"] for r in rows]
            conn.execute(f"""
            DELETE FROM history WHERE user_id = ? AND id NOT IN ({','.join('?' for _ in keep_ids)})
            """, (user_id, *keep_ids))


def get_history_sync(user_id: int) -> list[dict[str, Any]]:
    with get_db() as conn:
        rows = conn.execute("SELECT url, title, at FROM history WHERE user_id = ? ORDER BY at DESC LIMIT 5", (user_id,)).fetchall()
        return [{"url": r["url"], "title": r["title"], "at": r["at"]} for r in rows]


def clear_history_sync(user_id: int) -> None:
    with get_db() as conn:
        conn.execute("DELETE FROM history WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM rate_limits WHERE user_id = ?", (user_id,))


def get_favourites_sync(user_id: int) -> list[str]:
    with get_db() as conn:
        rows = conn.execute("SELECT url FROM favourites WHERE user_id = ? ORDER BY id ASC", (user_id,)).fetchall()
        return [r["url"] for r in rows]


def add_favourite_sync(user_id: int, url: str, max_count: int = 10) -> bool:
    with get_db() as conn:
        row = conn.execute("SELECT COUNT(*) as count FROM favourites WHERE user_id = ?", (user_id,)).fetchone()
        if row and row["count"] >= max_count:
            return False
        conn.execute("INSERT INTO favourites (user_id, url, at) VALUES (?, ?, ?)", (user_id, url, datetime.now(UTC).isoformat()))
        return True


def remove_favourite_sync(user_id: int, index: int) -> bool:
    with get_db() as conn:
        rows = conn.execute("SELECT id FROM favourites WHERE user_id = ? ORDER BY id ASC", (user_id,)).fetchall()
        if 0 <= index < len(rows):
            target_id = rows[index]["id"]
            conn.execute("DELETE FROM favourites WHERE id = ?", (target_id,))
            return True
        return False


def add_stats_sync(user_id: int, bytes_sent: int) -> None:
    day = datetime.now(UTC).date().isoformat()
    with get_db() as conn:
        conn.execute("""
        INSERT INTO user_stats (user_id, downloads, bytes, fails)
        VALUES (?, 1, ?, 0)
        ON CONFLICT(user_id) DO UPDATE SET
            downloads = downloads + 1,
            bytes = bytes + ?,
            fails = 0
        """, (user_id, bytes_sent, bytes_sent))
        
        conn.execute("INSERT OR IGNORE INTO user_settings (user_id) VALUES (?)", (user_id,))
        
        conn.execute("""
        INSERT INTO daily_stats (day, downloads, bytes)
        VALUES (?, 1, ?)
        ON CONFLICT(day) DO UPDATE SET
            downloads = downloads + 1,
            bytes = bytes + ?
        """, (day, bytes_sent, bytes_sent))
        
        conn.execute("INSERT OR IGNORE INTO daily_users (day, user_id) VALUES (?, ?)", (day, user_id))


def add_fail_sync(user_id: int) -> int:
    with get_db() as conn:
        conn.execute("""
        INSERT INTO user_stats (user_id, downloads, bytes, fails)
        VALUES (?, 0, 0, 1)
        ON CONFLICT(user_id) DO UPDATE SET fails = fails + 1
        """, (user_id,))
        
        conn.execute("INSERT OR IGNORE INTO user_settings (user_id) VALUES (?)", (user_id,))
        
        row = conn.execute("SELECT fails FROM user_stats WHERE user_id = ?", (user_id,)).fetchone()
        return row["fails"] if row else 1


def clear_fails_sync(user_id: int) -> None:
    with get_db() as conn:
        conn.execute("UPDATE user_stats SET fails = 0 WHERE user_id = ?", (user_id,))


def set_rate_limit_sync(user_id: int, limit: int) -> None:
    with get_db() as conn:
        conn.execute("""
        INSERT INTO user_settings (user_id, rate_limit_override)
        VALUES (?, ?)
        ON CONFLICT(user_id) DO UPDATE SET rate_limit_override = ?
        """, (user_id, limit, limit))


def reset_rate_limit_sync(user_id: int) -> None:
    with get_db() as conn:
        conn.execute("UPDATE user_settings SET rate_limit_override = NULL WHERE user_id = ?", (user_id,))


def get_user_stats_rows_sync() -> list[dict[str, Any]]:
    with get_db() as conn:
        rows = conn.execute("SELECT user_id, downloads, bytes, fails FROM user_stats ORDER BY downloads DESC").fetchall()
        return [{"user_id": str(r["user_id"]), "downloads": r["downloads"], "bytes": r["bytes"], "fails": r["fails"]} for r in rows]


def get_daily_stats_rows_sync(limit: int = 14) -> list[dict[str, Any]]:
    with get_db() as conn:
        rows = conn.execute(f"""
        SELECT ds.day, ds.downloads, ds.bytes, COUNT(du.user_id) as users_count
        FROM daily_stats ds
        LEFT JOIN daily_users du ON ds.day = du.day
        GROUP BY ds.day
        ORDER BY ds.day DESC
        LIMIT {limit}
        """).fetchall()
        return [{"day": r["day"], "downloads": r["downloads"], "bytes": r["bytes"], "users_count": r["users_count"]} for r in rows]


# -------------------------------------------------------------
# ASYNCHRONOUS DATABASE INTERFACE (Used by bot.py)
# -------------------------------------------------------------

async def is_banned(user_id: int) -> bool:
    return await asyncio.to_thread(is_banned_sync, user_id)


async def ban_user(user_id: int) -> None:
    await asyncio.to_thread(ban_user_sync, user_id)


async def unban_user(user_id: int) -> None:
    await asyncio.to_thread(unban_user_sync, user_id)


async def get_banned_users() -> list[int]:
    return await asyncio.to_thread(get_banned_users_sync)


async def get_user_lang(user_id: int) -> str:
    return await asyncio.to_thread(get_user_lang_sync, user_id)


async def set_user_lang(user_id: int, lang: str) -> None:
    await asyncio.to_thread(set_user_lang_sync, user_id, lang)


async def check_rate(user_id: int, window_hours: int, default_limit: int, is_admin: bool) -> tuple[bool, int]:
    return await asyncio.to_thread(check_rate_sync, user_id, window_hours, default_limit, is_admin)


async def consume_rate(user_id: int, is_admin: bool) -> None:
    await asyncio.to_thread(consume_rate_sync, user_id, is_admin)


async def add_history(user_id: int, url: str, title: str) -> None:
    await asyncio.to_thread(add_history_sync, user_id, url, title)


async def get_history(user_id: int) -> list[dict[str, Any]]:
    return await asyncio.to_thread(get_history_sync, user_id)


async def clear_history(user_id: int) -> None:
    await asyncio.to_thread(clear_history_sync, user_id)


async def get_favourites(user_id: int) -> list[str]:
    return await asyncio.to_thread(get_favourites_sync, user_id)


async def add_favourite(user_id: int, url: str, max_count: int = 10) -> bool:
    return await asyncio.to_thread(add_favourite_sync, user_id, url, max_count)


async def remove_favourite(user_id: int, index: int) -> bool:
    return await asyncio.to_thread(remove_favourite_sync, user_id, index)


async def add_stats(user_id: int, bytes_sent: int) -> None:
    await asyncio.to_thread(add_stats_sync, user_id, bytes_sent)


async def add_fail(user_id: int) -> int:
    return await asyncio.to_thread(add_fail_sync, user_id)


async def clear_fails(user_id: int) -> None:
    await asyncio.to_thread(clear_fails_sync, user_id)


async def set_rate_limit(user_id: int, limit: int) -> None:
    await asyncio.to_thread(set_rate_limit_sync, user_id, limit)


async def reset_rate_limit(user_id: int) -> None:
    await asyncio.to_thread(reset_rate_limit_sync, user_id)


def get_daily_summary_sync(day: str) -> dict[str, Any]:
    with get_db() as conn:
        ds = conn.execute("SELECT downloads, bytes FROM daily_stats WHERE day = ?", (day,)).fetchone()
        users_count = conn.execute("SELECT COUNT(user_id) as count FROM daily_users WHERE day = ?", (day,)).fetchone()["count"]
        if ds:
            return {"downloads": ds["downloads"], "bytes": ds["bytes"], "users_count": users_count}
        return {"downloads": 0, "bytes": 0, "users_count": 0}


async def get_daily_summary(day: str) -> dict[str, Any]:
    return await asyncio.to_thread(get_daily_summary_sync, day)



def tail_file(path: Path, lines_count: int = 50) -> list[str]:
    """Reads the last N lines of a file by seeking backwards from the end, avoiding OOM."""
    if not path.exists():
        return []
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            file_size = f.tell()
            buffer_size = 4096
            data = []
            while file_size > 0 and len(data) <= lines_count:
                seek_pos = max(0, file_size - buffer_size)
                f.seek(seek_pos)
                chunk = f.read(file_size - seek_pos)
                data.insert(0, chunk)
                file_size = seek_pos
                buffer_size *= 2
            
            decoded = b"".join(data).decode("utf-8", errors="replace")
            lines = decoded.splitlines()
            return lines[-lines_count:]
    except Exception:
        return []



# -------------------------------------------------------------
# FILE OWNERSHIP, USER STATS (sync + async)
# -------------------------------------------------------------

def add_file_sync(path: str, user_id: int) -> None:
    with get_db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO files (path, user_id, at) VALUES (?, ?, ?)",
            (path, user_id, datetime.now(UTC).isoformat()),
        )


def get_user_files_sync(user_id: int) -> list[str]:
    with get_db() as conn:
        rows = conn.execute(
            "SELECT path FROM files WHERE user_id = ? ORDER BY at DESC LIMIT 10", (user_id,)
        ).fetchall()
        return [r["path"] for r in rows]


def delete_file_record_sync(path: str, user_id: int) -> bool:
    with get_db() as conn:
        cur = conn.execute("DELETE FROM files WHERE path = ? AND user_id = ?", (path, user_id))
        return cur.rowcount > 0


def prune_files_sync(cutoff_iso: str) -> None:
    with get_db() as conn:
        conn.execute("DELETE FROM files WHERE at <= ?", (cutoff_iso,))


def get_user_stats_sync(user_id: int) -> dict[str, int]:
    with get_db() as conn:
        row = conn.execute(
            "SELECT downloads, bytes, fails FROM user_stats WHERE user_id = ?", (user_id,)
        ).fetchone()
        if not row:
            return {"downloads": 0, "bytes": 0, "fails": 0}
        return {"downloads": row["downloads"], "bytes": row["bytes"], "fails": row["fails"]}


async def add_file(path: str, user_id: int) -> None:
    await asyncio.to_thread(add_file_sync, path, user_id)


async def get_user_files(user_id: int) -> list[str]:
    return await asyncio.to_thread(get_user_files_sync, user_id)


async def delete_file_record(path: str, user_id: int) -> bool:
    return await asyncio.to_thread(delete_file_record_sync, path, user_id)


async def prune_files(cutoff_iso: str) -> None:
    await asyncio.to_thread(prune_files_sync, cutoff_iso)


async def get_user_stats(user_id: int) -> dict[str, int]:
    return await asyncio.to_thread(get_user_stats_sync, user_id)
