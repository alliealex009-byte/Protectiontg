import time
from motor.motor_asyncio import AsyncIOMotorClient
from config import MONGO_URL, DB_NAME, INITIAL_OWNERS


class Database:
    def __init__(self):
        self.client = AsyncIOMotorClient(MONGO_URL)
        self.db = self.client[DB_NAME]
        self.users = self.db["users"]
        self.chats = self.db["chats"]
        self.owners = self.db["owners"]
        self.settings = self.db["settings"]

    async def init(self):
        for oid in INITIAL_OWNERS:
            await self.owners.update_one(
                {"user_id": oid}, {"$setOnInsert": {"user_id": oid}}, upsert=True
            )
        await self.settings.update_one(
            {"_id": "global"},
            {"$setOnInsert": {"auto_alerts_enabled": True}},
            upsert=True,
        )

    # ---------- OWNERS (Owner & Pseudo-Owner have equal power) ----------
    async def is_owner(self, user_id: int) -> bool:
        doc = await self.owners.find_one({"user_id": user_id})
        return doc is not None

    async def add_owner(self, user_id: int):
        await self.owners.update_one(
            {"user_id": user_id}, {"$set": {"user_id": user_id}}, upsert=True
        )

    async def remove_owner(self, user_id: int):
        await self.owners.delete_one({"user_id": user_id})

    async def list_owners(self):
        return [doc["user_id"] async for doc in self.owners.find({})]

    # ---------- USERS ----------
    async def add_user(self, user_id: int):
        await self.users.update_one(
            {"user_id": user_id},
            {"$setOnInsert": {"user_id": user_id, "joined_at": int(time.time())}},
            upsert=True,
        )

    async def get_all_users(self):
        return [doc["user_id"] async for doc in self.users.find({})]

    # ---------- PROTECTED CHATS ----------
    async def save_chat(self, chat_id: int, title: str, chat_type: str, added_by: int):
        await self.chats.update_one(
            {"chat_id": chat_id},
            {
                "$set": {
                    "chat_id": chat_id,
                    "title": title or "Unnamed Chat",
                    "chat_type": chat_type,
                    "added_by": added_by,
                    "updated_at": int(time.time()),
                },
                "$setOnInsert": {"reports_blocked": 0},
            },
            upsert=True,
        )

    async def remove_chat(self, chat_id: int):
        await self.chats.delete_one({"chat_id": chat_id})

    async def get_user_chats(self, user_id: int):
        return [doc async for doc in self.chats.find({"added_by": user_id})]

    async def get_all_chats(self):
        return [doc async for doc in self.chats.find({})]

    async def increment_blocked_reports(self, chat_id: int, count: int):
        await self.chats.update_one(
            {"chat_id": chat_id}, {"$inc": {"reports_blocked": count}}
        )

    # ---------- SETTINGS & STATS ----------
    async def get_auto_alerts_enabled(self) -> bool:
        doc = await self.settings.find_one({"_id": "global"})
        return bool(doc.get("auto_alerts_enabled", True)) if doc else True

    async def toggle_auto_alerts(self) -> bool:
        current = await self.get_auto_alerts_enabled()
        new_val = not current
        await self.settings.update_one(
            {"_id": "global"}, {"$set": {"auto_alerts_enabled": new_val}}, upsert=True
        )
        return new_val

    async def get_stats(self):
        users_c = await self.users.count_documents({})
        chats_c = await self.chats.count_documents({})
        owners_c = await self.owners.count_documents({})
        return users_c, chats_c, owners_c
