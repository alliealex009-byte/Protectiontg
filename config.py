import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
BOT_USERNAME = os.getenv("BOT_USERNAME", "").lstrip("@").strip()
SQLITE_DB_PATH = os.getenv("SQLITE_DB_PATH", "data/bot_data.db").strip()

_raw_owners = os.getenv("OWNER_IDS", "")
INITIAL_OWNERS = [
    int(x.strip()) for x in _raw_owners.split(",") if x.strip().isdigit()
]

BOT_BRAND_NAME = os.getenv("BOT_BRAND_NAME", "PROTECTIONBOT").strip()
SUPPORT_URL = os.getenv("SUPPORT_URL", "").strip() or None
CHANNEL_URL = os.getenv("CHANNEL_URL", "").strip() or None
USAGE_VIDEO_URL = os.getenv("USAGE_VIDEO_URL", "").strip() or None

ALERT_MIN_HOURS = float(os.getenv("ALERT_MIN_HOURS", "1"))
ALERT_MAX_HOURS = float(os.getenv("ALERT_MAX_HOURS", "6"))

ALERT_DELETE_MIN_SEC = int(os.getenv("ALERT_DELETE_MIN_SEC", "60"))
ALERT_DELETE_MAX_SEC = int(os.getenv("ALERT_DELETE_MAX_SEC", "120"))

SCAN_COOLDOWN_MIN = int(os.getenv("SCAN_COOLDOWN_MIN", "30"))

BROADCAST_CONCURRENCY = int(os.getenv("BROADCAST_CONCURRENCY", "25"))
CONNECTION_POOL_SIZE = int(os.getenv("CONNECTION_POOL_SIZE", "64"))
