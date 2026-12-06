import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
BOT_USERNAME = os.getenv("BOT_USERNAME", "").lstrip("@").strip()
MONGO_URL = os.getenv("MONGO_URL", "mongodb://localhost:27017").strip()
DB_NAME = os.getenv("DB_NAME", "protection_bot").strip()

_raw_owners = os.getenv("OWNER_IDS", "")
INITIAL_OWNERS = [
    int(x.strip()) for x in _raw_owners.split(",") if x.strip().isdigit()
]

BOT_BRAND_NAME = os.getenv("BOT_BRAND_NAME", "PROTECTIONBOT").strip()
USAGE_VIDEO_URL = os.getenv("USAGE_VIDEO_URL", "").strip() or None

ALERT_MIN_HOURS = float(os.getenv("ALERT_MIN_HOURS", "1"))
ALERT_MAX_HOURS = float(os.getenv("ALERT_MAX_HOURS", "6"))
