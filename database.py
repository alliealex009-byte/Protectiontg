import asyncio
import json
import os
import time
import aiosqlite

from config import (
    SQLITE_DB_PATH,
    INITIAL_OWNERS,
    BOT_BRAND_NAME,
    SUPPORT_URL,
    CHANNEL_URL,
    USAGE_VIDEO_URL,
    ALERT_MIN_HOURS,
    ALERT_MAX_HOURS,
    ALERT_DELETE_MIN_SEC,
    ALERT_DELETE_MAX_SEC,
)


class Database:
    """High-concurrency async SQLite database using WAL mode."""

    def __init__(self):
        self.db_path = SQLITE_DB_PATH
        self.conn: aiosqlite.Connection | None = None
        self._write_lock = asyncio.Lock()

    async def init(self):
        db_dir = os.path.dirname(self.db_path)
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)

        self.conn = await aiosqlite.connect(self.db_path)
        self.conn.row_factory = aiosqlite.Row

        # Tune SQLite for high-concurrency VPS workloads
        await self.conn.execute("PRAGMA journal_mode=WAL;")
        await self.conn.execute("PRAGMA synchronous=NORMAL;")
        await self.conn.execute("PRAGMA temp_store=MEMORY;")
        await self.conn.execute("PRAGMA cache_size=-64000;")
        await self.conn.execute("PRAGMA busy_timeout=10000;")

        await self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                joined_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS owners (
                user_id INTEGER PRIMARY KEY
            );

            CREATE TABLE IF NOT EXISTS chats (
                chat_id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                chat_type TEXT NOT NULL,
                added_by INTEGER NOT NULL,
                member_count INTEGER DEFAULT 0,
                reports_blocked INTEGER DEFAULT 0,
                deleted_content_types TEXT DEFAULT '[]',
                total_deleted_messages INTEGER DEFAULT 0,
                added_at INTEGER DEFAULT 0,
                last_scan_at INTEGER DEFAULT 0,
                updated_at INTEGER NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_chats_added_by ON chats(added_by);

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            """
        )

        # Safe migration for existing v5 databases missing added_at / last_scan_at
        async with self.conn.execute("PRAGMA table_info(chats)") as cur:
            existing_cols = {row["name"] for row in await cur.fetchall()}
        if "added_at" not in existing_cols:
            await self.conn.execute("ALTER TABLE chats ADD COLUMN added_at INTEGER DEFAULT 0")
        if "last_scan_at" not in existing_cols:
            await self.conn.execute("ALTER TABLE chats ADD COLUMN last_scan_at INTEGER DEFAULT 0")

        for oid in INITIAL_OWNERS:
            await self.conn.execute(
                "INSERT OR IGNORE INTO owners (user_id) VALUES (?)", (oid,)
            )

        defaults = {
            "auto_alerts_enabled": True,
            "brand_name": BOT_BRAND_NAME,
            "support_url": SUPPORT_URL,
            "channel_url": CHANNEL_URL,
            "usage_video": USAGE_VIDEO_URL,
            "alert_min_hours": ALERT_MIN_HOURS,
            "alert_max_hours": ALERT_MAX_HOURS,
            "alert_delete_min_sec": ALERT_DELETE_MIN_SEC,
            "alert_delete_max_sec": ALERT_DELETE_MAX_SEC,
            "anti_link_enabled": True,
            "anti_forward_enabled": False,
            "anti_flood_enabled": True,
        }
        for k, v in defaults.items():
            await self.conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (k, json.dumps(v)),
            )

        await self.conn.commit()

    async def close(self):
        if self.conn:
            await self.conn.close()
            self.conn = None

    # ---------- OWNERS (Owner & Pseudo-Owner have equal power) ----------
    async def is_owner(self, user_id: int) -> bool:
        if user_id in INITIAL_OWNERS:
            return True
        async with self.conn.execute(
            "SELECT 1 FROM owners WHERE user_id = ?", (user_id,)
        ) as cur:
            return await cur.fetchone() is not None

    async def add_owner(self, user_id: int):
        async with self._write_lock:
            await self.conn.execute(
                "INSERT OR IGNORE INTO owners (user_id) VALUES (?)", (user_id,)
            )
            await self.conn.commit()

    async def remove_owner(self, user_id: int):
        async with self._write_lock:
            await self.conn.execute(
                "DELETE FROM owners WHERE user_id = ?", (user_id,)
            )
            await self.conn.commit()

    async def list_owners(self) -> list[int]:
        async with self.conn.execute("SELECT user_id FROM owners") as cur:
            return [row["user_id"] for row in await cur.fetchall()]

    # ---------- USERS ----------
    async def add_user(self, user_id: int):
        async with self._write_lock:
            await self.conn.execute(
                "INSERT OR IGNORE INTO users (user_id, joined_at) VALUES (?, ?)",
                (user_id, int(time.time())),
            )
            await self.conn.commit()

    async def get_all_users(self) -> list[int]:
        async with self.conn.execute("SELECT user_id FROM users") as cur:
            return [row["user_id"] for row in await cur.fetchall()]

    # ---------- PROTECTED CHATS ----------
    async def save_chat(
        self,
        chat_id: int,
        title: str,
        chat_type: str,
        added_by: int,
        member_count: int = 0,
    ):
        now = int(time.time())
        async with self._write_lock:
            await self.conn.execute(
                """
                INSERT INTO chats (chat_id, title, chat_type, added_by, member_count, added_at, last_scan_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    title = excluded.title,
                    chat_type = excluded.chat_type,
                    added_by = excluded.added_by,
                    member_count = excluded.member_count,
                    updated_at = excluded.updated_at
                """,
                (chat_id, title or "Unnamed Chat", chat_type, added_by, member_count, now, now, now),
            )
            await self.conn.commit()

    async def update_chat_members(self, chat_id: int, member_count: int):
        async with self._write_lock:
            await self.conn.execute(
                "UPDATE chats SET member_count = ?, updated_at = ? WHERE chat_id = ?",
                (member_count, int(time.time()), chat_id),
            )
            await self.conn.commit()

    async def mark_chat_scanned(self, chat_id: int, cleared_reports: int):
        now = int(time.time())
        async with self._write_lock:
            await self.conn.execute(
                "UPDATE chats SET reports_blocked = reports_blocked + ?, last_scan_at = ? WHERE chat_id = ?",
                (cleared_reports, now, chat_id),
            )
            await self.conn.commit()

    async def remove_chat(self, chat_id: int):
        async with self._write_lock:
            await self.conn.execute("DELETE FROM chats WHERE chat_id = ?", (chat_id,))
            await self.conn.commit()

    async def get_user_chats(self, user_id: int) -> list[dict]:
        async with self.conn.execute(
            "SELECT * FROM chats WHERE added_by = ?", (user_id,)
        ) as cur:
            return [dict(row) for row in await cur.fetchall()]

    async def get_all_chats(self) -> list[dict]:
        async with self.conn.execute("SELECT * FROM chats") as cur:
            return [dict(row) for row in await cur.fetchall()]

    # ---------- REAL DELETED CONTENT LOGGING ----------
    async def log_deleted_content(self, chat_id: int, content_type: str):
        async with self._write_lock:
            async with self.conn.execute(
                "SELECT deleted_content_types FROM chats WHERE chat_id = ?", (chat_id,)
            ) as cur:
                row = await cur.fetchone()
                if not row:
                    return
                try:
                    types = json.loads(row["deleted_content_types"] or "[]")
                except Exception:
                    types = []
                if content_type not in types:
                    types.append(content_type)
            await self.conn.execute(
                "UPDATE chats SET deleted_content_types = ?, total_deleted_messages = total_deleted_messages + 1 WHERE chat_id = ?",
                (json.dumps(types), chat_id),
            )
            await self.conn.commit()

    async def pop_deleted_content_types(self, chat_id: int) -> list[str]:
        async with self._write_lock:
            async with self.conn.execute(
                "SELECT deleted_content_types FROM chats WHERE chat_id = ?", (chat_id,)
            ) as cur:
                row = await cur.fetchone()
                if not row:
                    return []
                try:
                    types = json.loads(row["deleted_content_types"] or "[]")
                except Exception:
                    types = []
            if types:
                await self.conn.execute(
                    "UPDATE chats SET deleted_content_types = '[]' WHERE chat_id = ?",
                    (chat_id,),
                )
                await self.conn.commit()
            return types

    # ---------- DYNAMIC BOT SETTINGS ----------
    async def get_settings(self) -> dict:
        raw = {}
        async with self.conn.execute("SELECT key, value FROM settings") as cur:
            for row in await cur.fetchall():
                try:
                    raw[row["key"]] = json.loads(row["value"])
                except Exception:
                    raw[row["key"]] = row["value"]

        return {
            "auto_alerts_enabled": bool(raw.get("auto_alerts_enabled", True)),
            "brand_name": raw.get("brand_name") or BOT_BRAND_NAME,
            "support_url": raw.get("support_url"),
            "channel_url": raw.get("channel_url"),
            "usage_video": raw.get("usage_video"),
            "alert_min_hours": float(raw.get("alert_min_hours", ALERT_MIN_HOURS)),
            "alert_max_hours": float(raw.get("alert_max_hours", ALERT_MAX_HOURS)),
            "alert_delete_min_sec": int(
                raw.get("alert_delete_min_sec", ALERT_DELETE_MIN_SEC)
            ),
            "alert_delete_max_sec": int(
                raw.get("alert_delete_max_sec", ALERT_DELETE_MAX_SEC)
            ),
            "anti_link_enabled": bool(raw.get("anti_link_enabled", True)),
            "anti_forward_enabled": bool(raw.get("anti_forward_enabled", False)),
            "anti_flood_enabled": bool(raw.get("anti_flood_enabled", True)),
        }

    async def update_setting(self, key: str, value):
        async with self._write_lock:
            await self.conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)),
            )
            await self.conn.commit()

    async def toggle_setting(self, key: str) -> bool:
        s = await self.get_settings()
        new_val = not bool(s.get(key, False))
        await self.update_setting(key, new_val)
        return new_val

    async def get_stats(self) -> tuple[int, int, int]:
        async with self.conn.execute("SELECT COUNT(*) FROM users") as c1:
            users_c = (await c1.fetchone())[0]
        async with self.conn.execute("SELECT COUNT(*) FROM chats") as c2:
            chats_c = (await c2.fetchone())[0]
        async with self.conn.execute("SELECT COUNT(*) FROM owners") as c3:
            owners_c = (await c3.fetchone())[0]
        return users_c, chats_c, owners_c
