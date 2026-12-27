"""SQLite database setup and connection manager for Kadiragram."""

from __future__ import annotations

import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
# Set KADIRAGRAM_UPLOADS_DIR to a persistent mount (or object-storage sync path) in production.
UPLOADS_DIR = Path(os.environ.get("KADIRAGRAM_UPLOADS_DIR", str(BASE_DIR / "uploads"))).expanduser()
DB_PATH = DATA_DIR / "pixgram.db"

# DATABASE_URL berilsa Postgres (Supabase) ishlatiladi, bo'lmasa lokal SQLite.
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
_pool = None


class _Row(dict):
    """sqlite3.Row kabi: row["ustun"] ham, row[0] ham ishlaydi."""

    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


def _row_factory(cursor):
    names = [column.name for column in cursor.description or []]
    return lambda values: _Row(zip(names, values))


def _to_postgres(sql: str) -> str:
    """Koddagi SQLite so'rovini Postgres yozuviga o'giradi."""
    ignore = "INSERT OR IGNORE" in sql
    sql = sql.replace("INSERT OR IGNORE", "INSERT")
    # SQLite AUTOINCREMENT syntax is not valid in PostgreSQL.
    sql = re.sub(
        r"\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b",
        "SERIAL PRIMARY KEY",
        sql,
        flags=re.IGNORECASE,
    )
    sql = sql.replace("COLLATE NOCASE", "")
    sql = re.sub(r"\bLIKE\b", "ILIKE", sql)
    sql = sql.replace("%", "%%").replace("?", "%s")
    if ignore:
        sql += " ON CONFLICT DO NOTHING"
    if re.match(r"\s*INSERT INTO (users|posts|comments|follow_requests|stories|notifications|reels|reel_comments|direct_messages|comment_replies)\b", sql):
        sql += " RETURNING id"
    return sql


class _Result:
    def __init__(self, cursor, lastrowid=None):
        self._cursor = cursor
        self.lastrowid = lastrowid
        self.rowcount = cursor.rowcount

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()

    def __iter__(self):
        return iter(self._cursor)


class _PostgresConnection:
    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, params=()):
        import psycopg

        query = _to_postgres(sql)
        values = tuple(int(v) if isinstance(v, bool) else v for v in params)
        try:
            cursor = self._conn.execute(query, values)
        except psycopg.IntegrityError as error:
            # main.py sqlite3.IntegrityError ni kutadi
            raise sqlite3.IntegrityError(str(error)) from error
        lastrowid = None
        if query.endswith(" RETURNING id"):
            row = cursor.fetchone()
            lastrowid = row["id"] if row else None
        return _Result(cursor, lastrowid)


def _get_pool():
    global _pool
    if _pool is None:
        from psycopg_pool import ConnectionPool

        _pool = ConnectionPool(
            DATABASE_URL,
            min_size=1,
            max_size=8,
            timeout=8,
            reconnect_timeout=60,
            open=True,
            check=ConnectionPool.check_connection,
            kwargs={"row_factory": _row_factory, "prepare_threshold": None},
        )
    return _pool


def reset_db_pool() -> None:
    """Discard a pool whose reconnect worker exhausted its retry window."""
    global _pool
    old_pool = _pool
    _pool = None
    if old_pool is not None:
        try:
            old_pool.close(timeout=1.0)
        except Exception:
            pass


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


@contextmanager
def get_db() -> Iterator[sqlite3.Connection]:
    if DATABASE_URL:
        # pool.connection() o'zi commit / rollback qiladi
        with _get_pool().connection() as pg:
            yield _PostgresConnection(pg)
        return
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA = """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL COLLATE NOCASE,
                email TEXT UNIQUE NOT NULL COLLATE NOCASE,
                full_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                bio TEXT DEFAULT '',
                website TEXT DEFAULT '',
                avatar_url TEXT DEFAULT '',
                is_verified INTEGER DEFAULT 0,
                is_private INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                image_url TEXT NOT NULL,
                caption TEXT DEFAULT '',
                location TEXT DEFAULT '',
                filter_name TEXT DEFAULT 'normal',
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS likes (
                user_id INTEGER NOT NULL,
                post_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (user_id, post_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS bookmarks (
                user_id INTEGER NOT NULL,
                post_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (user_id, post_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS post_reposts (
                user_id INTEGER NOT NULL,
                post_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (user_id, post_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS comments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                post_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                body TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS follows (
                follower_id INTEGER NOT NULL,
                following_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (follower_id, following_id),
                FOREIGN KEY (follower_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (following_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS follow_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                requester_id INTEGER NOT NULL,
                target_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (requester_id, target_id),
                FOREIGN KEY (requester_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (target_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS blocked_users (
                blocker_id INTEGER NOT NULL,
                blocked_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (blocker_id, blocked_id),
                CHECK (blocker_id != blocked_id),
                FOREIGN KEY (blocker_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (blocked_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS user_account_links (
                owner_user_id INTEGER NOT NULL,
                linked_user_id INTEGER NOT NULL,
                linked_at TEXT NOT NULL,
                PRIMARY KEY (owner_user_id, linked_user_id),
                CHECK (owner_user_id != linked_user_id),
                FOREIGN KEY (owner_user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (linked_user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS stories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                image_url TEXT NOT NULL,
                caption TEXT DEFAULT '',
                filter_name TEXT DEFAULT 'normal',
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS story_views (
                user_id INTEGER NOT NULL,
                story_id INTEGER NOT NULL,
                viewed_at TEXT NOT NULL,
                PRIMARY KEY (user_id, story_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (story_id) REFERENCES stories(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recipient_id INTEGER NOT NULL,
                actor_id INTEGER NOT NULL,
                type TEXT NOT NULL,
                post_id INTEGER,
                reel_id INTEGER,
                instant_id TEXT,
                message TEXT DEFAULT '',
                is_read INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (recipient_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (actor_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS reels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                media_url TEXT NOT NULL,
                media_type TEXT NOT NULL DEFAULT 'video',
                media_scale REAL NOT NULL DEFAULT 1.0,
                caption TEXT DEFAULT '',
                audio_name TEXT DEFAULT 'Original audio',
                views_count INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS reel_views (
                user_id INTEGER NOT NULL,
                reel_id INTEGER NOT NULL,
                viewed_at TEXT NOT NULL,
                PRIMARY KEY (user_id, reel_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (reel_id) REFERENCES reels(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS reel_likes (
                user_id INTEGER NOT NULL,
                reel_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (user_id, reel_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (reel_id) REFERENCES reels(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS reel_bookmarks (
                user_id INTEGER NOT NULL,
                reel_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (user_id, reel_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (reel_id) REFERENCES reels(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS reel_reposts (
                user_id INTEGER NOT NULL,
                reel_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (user_id, reel_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (reel_id) REFERENCES reels(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS reel_comments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                reel_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                body TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (reel_id) REFERENCES reels(id) ON DELETE CASCADE,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS direct_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sender_id INTEGER NOT NULL,
                recipient_id INTEGER NOT NULL,
                body TEXT NOT NULL,
                created_at TEXT NOT NULL,
                is_read INTEGER NOT NULL DEFAULT 0,
                read_at TEXT,
                edited_at TEXT,
                deleted_for_sender INTEGER NOT NULL DEFAULT 0,
                deleted_for_recipient INTEGER NOT NULL DEFAULT 0,
                deleted_for_everyone INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (sender_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (recipient_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS chat_hidden (
                user_id INTEGER NOT NULL,
                other_user_id INTEGER NOT NULL,
                hidden_after_message_id INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                PRIMARY KEY (user_id, other_user_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (other_user_id) REFERENCES users(id) ON DELETE CASCADE,
                CHECK (user_id <> other_user_id)
            );

            CREATE TABLE IF NOT EXISTS message_reactions (
                message_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                emoji TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (message_id, user_id),
                FOREIGN KEY (message_id) REFERENCES direct_messages(id) ON DELETE CASCADE,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS app_migrations (
                version TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_posts_user_created ON posts(user_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_posts_created ON posts(created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_posts_user_created_id ON posts(user_id, created_at DESC, id DESC);
            CREATE INDEX IF NOT EXISTS idx_comments_post ON comments(post_id, created_at ASC);
            CREATE INDEX IF NOT EXISTS idx_comments_user_created ON comments(user_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_likes_post_created ON likes(post_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_likes_user_created ON likes(user_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_bookmarks_user_created ON bookmarks(user_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_post_reposts_user_created ON post_reposts(user_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_notifications_recipient ON notifications(recipient_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_follow_requests_target ON follow_requests(target_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_stories_expires ON stories(expires_at DESC);
            CREATE INDEX IF NOT EXISTS idx_reels_created ON reels(created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_reels_user_created ON reels(user_id, created_at DESC, id DESC);
            CREATE INDEX IF NOT EXISTS idx_reel_comments_reel ON reel_comments(reel_id, created_at ASC);
            CREATE INDEX IF NOT EXISTS idx_reel_comments_user_created ON reel_comments(user_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_reel_likes_user_created ON reel_likes(user_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_reel_bookmarks_user_created ON reel_bookmarks(user_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_reel_reposts_user_created ON reel_reposts(user_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_blocked_users_blocked ON blocked_users(blocked_id, blocker_id);
            CREATE INDEX IF NOT EXISTS idx_direct_messages_sender ON direct_messages(sender_id, recipient_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_direct_messages_recipient ON direct_messages(recipient_id, sender_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_chat_hidden_user ON chat_hidden(user_id, other_user_id, hidden_after_message_id);
            """


def _init_postgres() -> None:
    script = (
        SCHEMA.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
        .replace("TEXT UNIQUE NOT NULL COLLATE NOCASE", "CITEXT UNIQUE NOT NULL")
        .replace(" REAL ", " DOUBLE PRECISION ")
    )
    with _get_pool().connection() as pg:
        pg.execute("CREATE EXTENSION IF NOT EXISTS citext")
        for statement in script.split(";"):
            if statement.strip():
                pg.execute(statement)
        pg.execute("ALTER TABLE notifications ADD COLUMN IF NOT EXISTS reel_id INTEGER")
        pg.execute("ALTER TABLE notifications ADD COLUMN IF NOT EXISTS instant_id TEXT")
        pg.execute("ALTER TABLE direct_messages ADD COLUMN IF NOT EXISTS read_at TEXT")
        pg.execute("ALTER TABLE direct_messages ADD COLUMN IF NOT EXISTS edited_at TEXT")
        pg.execute("ALTER TABLE direct_messages ADD COLUMN IF NOT EXISTS deleted_for_sender INTEGER NOT NULL DEFAULT 0")
        pg.execute("ALTER TABLE direct_messages ADD COLUMN IF NOT EXISTS deleted_for_recipient INTEGER NOT NULL DEFAULT 0")
        pg.execute("ALTER TABLE direct_messages ADD COLUMN IF NOT EXISTS deleted_for_everyone INTEGER NOT NULL DEFAULT 0")
        pg.execute("CREATE TABLE IF NOT EXISTS chat_hidden (user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, other_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, hidden_after_message_id INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, PRIMARY KEY (user_id, other_user_id), CHECK (user_id <> other_user_id))")
        pg.execute("CREATE INDEX IF NOT EXISTS idx_chat_hidden_user ON chat_hidden(user_id, other_user_id, hidden_after_message_id)")
        pg.execute("CREATE TABLE IF NOT EXISTS message_reactions (message_id INTEGER NOT NULL REFERENCES direct_messages(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, emoji TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (message_id, user_id))")
        pg.execute("ALTER TABLE reel_views ADD COLUMN IF NOT EXISTS watch_count INTEGER NOT NULL DEFAULT 1")
        pg.execute("CREATE TABLE IF NOT EXISTS blocked_users (blocker_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, blocked_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, created_at TEXT NOT NULL, PRIMARY KEY (blocker_id, blocked_id), CHECK (blocker_id <> blocked_id))")


def _init_sqlite() -> None:
    with get_db() as conn:
        conn.executescript(SCHEMA)
        user_columns = {row["name"] for row in conn.execute("PRAGMA table_info(users)")}
        if "is_private" not in user_columns:
            conn.execute("ALTER TABLE users ADD COLUMN is_private INTEGER NOT NULL DEFAULT 0")
        reel_columns = {row["name"] for row in conn.execute("PRAGMA table_info(reels)")}
        if "media_scale" not in reel_columns:
            conn.execute("ALTER TABLE reels ADD COLUMN media_scale REAL NOT NULL DEFAULT 1.0")
        notification_columns = {row["name"] for row in conn.execute("PRAGMA table_info(notifications)")}
        if "reel_id" not in notification_columns:
            conn.execute("ALTER TABLE notifications ADD COLUMN reel_id INTEGER")
        message_columns = {row["name"] for row in conn.execute("PRAGMA table_info(direct_messages)")}
        if "read_at" not in message_columns:
            conn.execute("ALTER TABLE direct_messages ADD COLUMN read_at TEXT")
        if "edited_at" not in message_columns:
            conn.execute("ALTER TABLE direct_messages ADD COLUMN edited_at TEXT")
        if "deleted_for_sender" not in message_columns:
            conn.execute("ALTER TABLE direct_messages ADD COLUMN deleted_for_sender INTEGER NOT NULL DEFAULT 0")
        if "deleted_for_recipient" not in message_columns:
            conn.execute("ALTER TABLE direct_messages ADD COLUMN deleted_for_recipient INTEGER NOT NULL DEFAULT 0")
        if "deleted_for_everyone" not in message_columns:
            conn.execute("ALTER TABLE direct_messages ADD COLUMN deleted_for_everyone INTEGER NOT NULL DEFAULT 0")
        conn.execute("CREATE TABLE IF NOT EXISTS chat_hidden (user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, other_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, hidden_after_message_id INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, PRIMARY KEY (user_id, other_user_id), CHECK (user_id <> other_user_id))")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_hidden_user ON chat_hidden(user_id, other_user_id, hidden_after_message_id)")
        conn.execute("CREATE TABLE IF NOT EXISTS message_reactions (message_id INTEGER NOT NULL REFERENCES direct_messages(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, emoji TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (message_id, user_id))")
        view_columns = {row["name"] for row in conn.execute("PRAGMA table_info(reel_views)")}
        if "watch_count" not in view_columns:
            conn.execute("ALTER TABLE reel_views ADD COLUMN watch_count INTEGER NOT NULL DEFAULT 1")


def init_db() -> None:
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    (UPLOADS_DIR / "posts").mkdir(parents=True, exist_ok=True)
    (UPLOADS_DIR / "avatars").mkdir(parents=True, exist_ok=True)
    (UPLOADS_DIR / "stories").mkdir(parents=True, exist_ok=True)
    (UPLOADS_DIR / "reels").mkdir(parents=True, exist_ok=True)

    if DATABASE_URL:
        _init_postgres()
    else:
        _init_sqlite()
    with get_db() as conn:
        migration_version = "clear_existing_follow_graph_v1"
        if not conn.execute(
            "SELECT 1 FROM app_migrations WHERE version = ?",
            (migration_version,),
        ).fetchone():
            conn.execute("DELETE FROM follows")
            conn.execute("DELETE FROM follow_requests")
            conn.execute(
                "INSERT INTO app_migrations (version, applied_at) VALUES (?, ?)",
                (migration_version, utc_now_iso()),
            )
