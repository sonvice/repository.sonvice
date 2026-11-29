# -*- coding: utf-8 -*-
"""
CacheDB — SQLite cache + favorites + history + resume positions.
Includes per-thread connection management and automatic corrupt-DB backup & recovery.
"""
import json
import os
import shutil
import sqlite3
import threading
import time

from resources.lib.config import Config
from resources.lib.logger import log

_local = threading.local()
_schema_lock = threading.Lock()
_initialized_db_tokens = set()


class CacheDB:
    def __init__(self, db_path=None):
        self.db_path = db_path or Config.db_path()
        parent = os.path.dirname(self.db_path)
        if parent and not os.path.exists(parent):
            os.makedirs(parent, exist_ok=True)
        self._ensure_tables()

    def _conn(self):
        conn = getattr(_local, "conn", None)
        conn_path = getattr(_local, "conn_path", None)
        if conn is not None and conn_path != self.db_path:
            try:
                conn.close()
            except Exception:
                pass
            conn = None

        if conn is None:
            conn = sqlite3.connect(self.db_path, timeout=10)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            _local.conn = conn
            _local.conn_path = self.db_path
        return conn

    def close(self):
        """Close the current thread's cached SQLite connection."""
        conn = getattr(_local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
            _local.conn = None
            _local.conn_path = None

    def _recover_corrupt_db(self):
        """Preserve a corrupt database as .corrupt.<ts> and reset the connection."""
        self.close()
        if os.path.exists(self.db_path):
            backup = f"{self.db_path}.corrupt.{int(time.time())}"
            try:
                shutil.move(self.db_path, backup)
                log(f"Corrupt CacheDB backed up to {backup}", level="warning")
            except Exception as e:
                log(f"Failed moving corrupt DB: {e}", level="error")
                try:
                    os.remove(self.db_path)
                except Exception:
                    pass

    def _create_schema(self, conn):
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS cache (
                key     TEXT PRIMARY KEY,
                value   TEXT NOT NULL,
                expires REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS favorites (
                imdb_id    TEXT PRIMARY KEY,
                media_type TEXT NOT NULL,
                title      TEXT NOT NULL,
                year       TEXT,
                poster     TEXT,
                added_at   REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS history (
                imdb_id    TEXT PRIMARY KEY,
                media_type TEXT NOT NULL,
                title      TEXT NOT NULL,
                year       TEXT,
                poster     TEXT,
                extra      TEXT,
                watched_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS resume (
                content_id  TEXT PRIMARY KEY,
                media_type  TEXT NOT NULL,
                title       TEXT NOT NULL,
                poster      TEXT,
                imdb_id     TEXT,
                season      INTEGER,
                episode     INTEGER,
                position    REAL NOT NULL,
                duration    REAL NOT NULL,
                percent     REAL NOT NULL,
                updated_at  REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS search_history (
                query       TEXT PRIMARY KEY,
                updated_at  REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_cache_expires ON cache(expires);
            CREATE INDEX IF NOT EXISTS idx_history_watched ON history(watched_at);
            CREATE INDEX IF NOT EXISTS idx_resume_updated ON resume(updated_at);
            CREATE INDEX IF NOT EXISTS idx_search_history_updated ON search_history(updated_at);
        """)
        conn.commit()

    def _db_file_token(self):
        try:
            st = os.stat(self.db_path)
            return (os.path.abspath(self.db_path), st.st_ino, st.st_dev)
        except OSError:
            return None

    def _ensure_tables(self):
        token = self._db_file_token()
        if token is not None and token in _initialized_db_tokens:
            return
        with _schema_lock:
            token = self._db_file_token()
            if token is not None and token in _initialized_db_tokens:
                return
            try:
                self._create_schema(self._conn())
            except sqlite3.DatabaseError as e:
                log(f"CacheDB database error ({e}), recovering...", level="warning")
                self._recover_corrupt_db()
                self._create_schema(self._conn())
            new_tok = self._db_file_token()
            if new_tok is not None:
                _initialized_db_tokens.add(new_tok)

    @staticmethod
    def _is_empty_payload(val):
        return (
            not val
            or val == {}
            or val == []
            or (isinstance(val, dict) and val.get("results") == [])
            or (isinstance(val, dict) and val.get("metas") == [])
        )

    # ── Generic cache ──────────────────────────────────────
    def get(self, key):
        try:
            conn = self._conn()
            row = conn.execute(
                "SELECT value, expires FROM cache WHERE key = ?", (key,)
            ).fetchone()
            if row and row["expires"] > time.time():
                val = json.loads(row["value"])
                if self._is_empty_payload(val):
                    conn.execute("DELETE FROM cache WHERE key = ?", (key,))
                    conn.commit()
                    return None
                return val
            if row:
                conn.execute("DELETE FROM cache WHERE key = ?", (key,))
                conn.commit()
        except Exception as e:
            log(f"Cache get error [{key}]: {e}", level="error")
        return None

    def set(self, key, value, ttl=None):
        if self._is_empty_payload(value):
            return
        if ttl is None:
            ttl = Config.cache_ttl_seconds()
        try:
            conn = self._conn()
            conn.execute(
                "INSERT OR REPLACE INTO cache (key, value, expires) VALUES (?, ?, ?)",
                (key, json.dumps(value, ensure_ascii=False), time.time() + ttl),
            )
            conn.commit()
        except Exception as e:
            log(f"Cache set error [{key}]: {e}", level="error")

    def delete(self, key):
        try:
            conn = self._conn()
            conn.execute("DELETE FROM cache WHERE key = ?", (key,))
            conn.commit()
        except Exception:
            pass

    def clear_all(self):
        try:
            conn = self._conn()
            conn.execute("DELETE FROM cache")
            conn.commit()
        except Exception as e:
            log(f"Cache clear error: {e}", level="error")

    def cleanup_expired(self):
        try:
            conn = self._conn()
            cur = conn.execute("DELETE FROM cache WHERE expires <= ?", (time.time(),))
            conn.commit()
            return cur.rowcount
        except Exception:
            return 0

    # ── Favorites ──────────────────────────────────────────
    def add_favorite(self, imdb_id, media_type, title, year="", poster=""):
        try:
            conn = self._conn()
            conn.execute(
                """INSERT OR REPLACE INTO favorites
                   (imdb_id, media_type, title, year, poster, added_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (imdb_id, media_type, title, year, poster, time.time()),
            )
            conn.commit()
        except Exception as e:
            log(f"Fav add error: {e}", level="error")

    def remove_favorite(self, imdb_id):
        try:
            conn = self._conn()
            conn.execute("DELETE FROM favorites WHERE imdb_id = ?", (imdb_id,))
            conn.commit()
        except Exception:
            pass

    def is_favorite(self, imdb_id):
        row = self._conn().execute(
            "SELECT 1 FROM favorites WHERE imdb_id = ?", (imdb_id,)
        ).fetchone()
        return row is not None

    def get_favorites(self, media_type=None):
        if media_type:
            rows = self._conn().execute(
                "SELECT * FROM favorites WHERE media_type=? ORDER BY added_at DESC",
                (media_type,),
            ).fetchall()
        else:
            rows = self._conn().execute(
                "SELECT * FROM favorites ORDER BY added_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    # ── History ────────────────────────────────────────────
    def add_history(self, imdb_id, media_type, title, year="", poster="", extra=None):
        try:
            conn = self._conn()
            conn.execute(
                """INSERT OR REPLACE INTO history
                   (imdb_id, media_type, title, year, poster, extra, watched_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    imdb_id,
                    media_type,
                    title,
                    year,
                    poster,
                    json.dumps(extra) if extra else None,
                    time.time(),
                ),
            )
            conn.commit()
        except Exception as e:
            log(f"History error: {e}", level="error")

    def get_history(self, limit=50):
        rows = self._conn().execute(
            "SELECT * FROM history ORDER BY watched_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

    def clear_history(self):
        conn = self._conn()
        conn.execute("DELETE FROM history")
        conn.commit()

    # ── Resume / Continue Watching ─────────────────────────
    def save_resume(
        self,
        content_id,
        media_type,
        title,
        poster,
        imdb_id,
        season,
        episode,
        position,
        duration,
    ):
        """Save playback position for resume."""
        if duration <= 0:
            return
        percent = (position / duration) * 100
        if percent > 95:
            self.remove_resume(content_id)
            return
        if percent < 2:
            return
        try:
            conn = self._conn()
            conn.execute(
                """INSERT OR REPLACE INTO resume
                   (content_id, media_type, title, poster, imdb_id,
                    season, episode, position, duration, percent, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    content_id,
                    media_type,
                    title,
                    poster,
                    imdb_id,
                    season,
                    episode,
                    position,
                    duration,
                    percent,
                    time.time(),
                ),
            )
            conn.commit()
        except Exception as e:
            log(f"Resume save error: {e}", level="error")

    def get_resume(self, content_id):
        """Get resume position for a content_id."""
        try:
            row = self._conn().execute(
                "SELECT * FROM resume WHERE content_id = ?", (content_id,)
            ).fetchone()
            return dict(row) if row else None
        except Exception:
            return None

    def get_continue_watching(self, limit=20):
        """Get all items with resume positions, newest first."""
        rows = self._conn().execute(
            "SELECT * FROM resume WHERE percent < 95 ORDER BY updated_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def remove_resume(self, content_id):
        try:
            conn = self._conn()
            conn.execute("DELETE FROM resume WHERE content_id = ?", (content_id,))
            conn.execute("DELETE FROM cache WHERE key = ?", (f"resume_stream:{content_id}",))
            conn.commit()
        except Exception:
            pass

    def clear_resume(self):
        conn = self._conn()
        conn.execute("DELETE FROM resume")
        conn.execute("DELETE FROM cache WHERE key LIKE 'resume_stream:%'")
        conn.commit()

    def delete_prefix(self, prefix):
        """Delete cached keys starting with prefix (used after addon list changes)."""
        if not prefix:
            return
        try:
            conn = self._conn()
            conn.execute("DELETE FROM cache WHERE key LIKE ?", (f"{prefix}%",))
            conn.commit()
        except Exception as e:
            log(f"Cache delete_prefix error [{prefix}]: {e}", level="error")

    # ── Search history ─────────────────────────────────────
    def add_search_history(self, query, limit=15):
        """Record a search query, deduplicating case-insensitively and keeping newest `limit` entries."""
        cleaned = " ".join(str(query or "").split()).strip()
        if not cleaned:
            return
        try:
            conn = self._conn()
            conn.execute("DELETE FROM search_history WHERE LOWER(query) = LOWER(?)", (cleaned,))
            conn.execute(
                "INSERT OR REPLACE INTO search_history (query, updated_at) VALUES (?, ?)",
                (cleaned, time.time()),
            )
            conn.execute(
                """DELETE FROM search_history WHERE query NOT IN (
                       SELECT query FROM search_history ORDER BY updated_at DESC LIMIT ?
                   )""",
                (max(1, int(limit)),),
            )
            conn.commit()
        except Exception as e:
            log(f"Search history save error: {e}", level="error")

    def get_search_history(self, limit=15):
        """Return recent search queries ordered newest-first."""
        try:
            rows = self._conn().execute(
                "SELECT query FROM search_history ORDER BY updated_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
            return [r["query"] for r in rows]
        except Exception as e:
            log(f"Search history read error: {e}", level="error")
            return []

    def clear_search_history(self):
        """Delete all saved search queries."""
        try:
            conn = self._conn()
            conn.execute("DELETE FROM search_history")
            conn.commit()
        except Exception as e:
            log(f"Search history clear error: {e}", level="error")
