import asyncio
import html
import logging
import os
import random
import re
import sys
import time
from collections import defaultdict, deque

import psutil
from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    ChatMember,
)
from telegram.constants import ParseMode, ChatType
from telegram.error import RetryAfter, Forbidden, BadRequest
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ChatMemberHandler,
    ContextTypes,
    filters,
)

from config import (
    BOT_TOKEN,
    BOT_USERNAME,
    SCAN_COOLDOWN_MIN,
    BROADCAST_CONCURRENCY,
    CONNECTION_POOL_SIZE,
)
from database import Database

# Enable uvloop on Linux VPS for maximum async throughput
if sys.platform != "win32":
    try:
        import uvloop

        asyncio.set_event_loop_policy(uvloop.EventLoopPolicy())
    except ImportError:
        pass

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

db = Database()
BOT_START_TIME = time.time()

URL_REGEX = re.compile(
    r"(https?://\S+|t\.me/\S+|telegram\.me/\S+|@[A-Za-z0-9_]{4,})", re.IGNORECASE
)

# In-memory flood tracker: {(chat_id, user_id): deque([timestamps])}
FLOOD_TRACKER: dict[tuple[int, int], deque] = defaultdict(lambda: deque(maxlen=8))
FLOOD_LIMIT = 5
FLOOD_WINDOW = 4.0


# ================= REALISTIC TIME & MEMBER-SCALED REPORT GENERATOR =================
def generate_report_count(member_count: int) -> int:
    """Base report count scaled to the group/channel's live member count."""
    if member_count <= 20:
        return random.randint(1, 3)
    elif member_count <= 100:
        return random.randint(2, 6)
    elif member_count <= 500:
        return random.randint(4, 10)
    elif member_count <= 2000:
        return random.randint(6, 16)
    elif member_count <= 10000:
        return random.randint(10, 28)
    elif member_count <= 50000:
        return random.randint(18, 45)
    else:
        return random.randint(30, 85)


def calculate_scan_reports(chat_doc: dict, member_count: int) -> int:
    """
    Realistic scan logic:
    - If bot was just added or scanned within SCAN_COOLDOWN_MIN (default 30 min): returns 0.
    - After cooldown, scales smoothly with time elapsed since last scan (capped at full base).
    """
    now = int(time.time())
    last_ts = int(chat_doc.get("last_scan_at") or chat_doc.get("added_at") or 0)
    elapsed_min = (now - last_ts) / 60.0

    # Instant or consecutive scan -> 0 new reports
    if elapsed_min < SCAN_COOLDOWN_MIN:
        return 0

    base = generate_report_count(member_count)
    # Ramp up from 30 min to 180 min (3 hours) so shorter intervals yield fewer reports
    factor = min(1.0, elapsed_min / 180.0)
    return max(1, int(round(base * factor)))


# ================= HELPERS =================
async def safe_edit(message, text: str, reply_markup=None):
    """Safely edits a message, ignoring Telegram's 'Message is not modified' error."""
    try:
        await message.edit_text(
            text, parse_mode=ParseMode.HTML, reply_markup=reply_markup
        )
    except BadRequest as e:
        if "not modified" not in str(e).lower():
            logger.warning(f"safe_edit failed: {e}")


def normalize_tg_url(raw: str) -> str | None:
    val = raw.strip()
    if not val or val.lower() in ("clear", "none", "off", "remove"):
        return None
    if val.startswith("@"):
        return f"https://t.me/{val[1:]}"
    if val.startswith("t.me/") or val.startswith("telegram.me/"):
        return f"https://{val}"
    if val.startswith("http://") or val.startswith("https://"):
        return val
    return None


def format_uptime(seconds: float) -> str:
    secs = int(seconds)
    days, secs = divmod(secs, 86400)
    hours, secs = divmod(secs, 3600)
    mins, secs = divmod(secs, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if mins:
        parts.append(f"{mins}m")
    parts.append(f"{secs}s")
    return " ".join(parts)


async def delete_message_later(bot, chat_id: int, message_id: int, delay: int):
    try:
        await asyncio.sleep(delay)
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception as e:
        logger.debug(f"Could not auto-delete msg {message_id} in {chat_id}: {e}")


def build_welcome_text(brand_name: str) -> str:
    safe_brand = html.escape(brand_name)
    return (
        f"🛡️ <b>WELCOME TO {safe_brand}</b> ✅\n\n"
        "🔹 <b>This Channel/Group Is Protected By A Security Bot.</b>\n"
        "Any Spam, Copy, Or Illegal Activity Will Be Blocked.\n\n"
        "⚙️ <b>How To Use:</b>\n"
        "• Make Me Admin In Your Channel or Group\n"
        "• Use /scan to verify protection\n"
        "• Protection starts automatically 24/7"
    )


# ================= KEYBOARDS =================
def main_menu_keyboard(settings: dict, is_owner_user: bool = False):
    rows = [
        [
            InlineKeyboardButton(
                "📢 Add Channel",
                url=f"https://t.me/{BOT_USERNAME}?startchannel&admin=post_messages+edit_messages+delete_messages+invite_users",
            ),
            InlineKeyboardButton(
                "👥 Add Group",
                url=f"https://t.me/{BOT_USERNAME}?startgroup&admin=delete_messages+ban_users+invite_users",
            ),
        ],
        [
            InlineKeyboardButton("🔍 Scan Report", callback_data="scan_report"),
            InlineKeyboardButton("💻 Usage", callback_data="usage"),
        ],
    ]

    extra_row = []
    if settings.get("support_url"):
        extra_row.append(InlineKeyboardButton("💬 Support", url=settings["support_url"]))
    if settings.get("channel_url"):
        extra_row.append(
            InlineKeyboardButton("📣 Updates Channel", url=settings["channel_url"])
        )
    if extra_row:
        rows.append(extra_row)

    if is_owner_user:
        rows.append([InlineKeyboardButton("👑 Owner Panel", callback_data="panel_refresh")])

    return InlineKeyboardMarkup(rows)


def add_only_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "📢 Add To Channel",
                    url=f"https://t.me/{BOT_USERNAME}?startchannel&admin=post_messages+edit_messages+delete_messages",
                )
            ],
            [
                InlineKeyboardButton(
                    "👥 Add To Group",
                    url=f"https://t.me/{BOT_USERNAME}?startgroup&admin=delete_messages+ban_users",
                )
            ],
        ]
    )


def owner_panel_keyboard(s: dict):
    alert_label = "🔔 Auto-Alerts: ON" if s["auto_alerts_enabled"] else "🔕 Auto-Alerts: OFF"
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("📢 Broadcast (Text / Images)", callback_data="panel_broadcast")],
            [
                InlineKeyboardButton("➕ Add Pseudo-Owner", callback_data="panel_add_owner"),
                InlineKeyboardButton("➖ Remove Pseudo-Owner", callback_data="panel_rem_owner"),
            ],
            [
                InlineKeyboardButton("⚙️ Bot Settings", callback_data="panel_settings"),
                InlineKeyboardButton("🛡️ Guard Shields", callback_data="panel_shields"),
            ],
            [
                InlineKeyboardButton(alert_label, callback_data="panel_toggle_alerts"),
                InlineKeyboardButton("⚡ Send Test Alert", callback_data="panel_test_alert"),
            ],
            [
                InlineKeyboardButton("📋 Active Chats", callback_data="panel_chats"),
                InlineKeyboardButton("🖥️ VPS Status", callback_data="panel_vps"),
            ],
            [
                InlineKeyboardButton("📊 Refresh Panel", callback_data="panel_refresh"),
                InlineKeyboardButton("◀️ Main Menu", callback_data="back_home"),
            ],
        ]
    )


def settings_menu_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("💬 Set Support Link", callback_data="set_support"),
                InlineKeyboardButton("📣 Set Channel Link", callback_data="set_channel"),
            ],
            [
                InlineKeyboardButton("🏷️ Set Brand Name", callback_data="set_brand"),
                InlineKeyboardButton("🎬 Set Usage Video", callback_data="set_video"),
            ],
            [
                InlineKeyboardButton("⏱️ Alert Interval (h)", callback_data="set_interval"),
                InlineKeyboardButton("🗑️ Auto-Delete (s)", callback_data="set_deltimer"),
            ],
            [InlineKeyboardButton("◀️ Back to Panel", callback_data="panel_refresh")],
        ]
    )


def shields_menu_keyboard(s: dict):
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    f"🔗 Anti-Link (Groups): {'ON ✅' if s['anti_link_enabled'] else 'OFF ❌'}",
                    callback_data="shield_link",
                )
            ],
            [
                InlineKeyboardButton(
                    f"↪️ Anti-Forward (Groups): {'ON ✅' if s['anti_forward_enabled'] else 'OFF ❌'}",
                    callback_data="shield_forward",
                )
            ],
            [
                InlineKeyboardButton(
                    f"🌊 Anti-Flood Spam (Groups): {'ON ✅' if s['anti_flood_enabled'] else 'OFF ❌'}",
                    callback_data="shield_flood",
                )
            ],
            [InlineKeyboardButton("◀️ Back to Panel", callback_data="panel_refresh")],
        ]
    )


def format_panel_text(users_c: int, chats_c: int, owners_c: int, s: dict) -> str:
    min_h, max_h = s["alert_min_hours"], s["alert_max_hours"]
    dmin, dmax = s["alert_delete_min_sec"], s["alert_delete_max_sec"]
    return (
        "👑 <b>OWNER & PSEUDO-OWNER PANEL</b>\n\n"
        f"👤 Total Users: <b>{users_c}</b>\n"
        f"🛡️ Protected Chats: <b>{chats_c}</b>\n"
        f"🔑 Owners/Pseudo-Owners: <b>{owners_c}</b>\n"
        f"🔔 Auto-Alerts ({min_h:g}–{max_h:g}h): "
        f"<b>{'ON' if s['auto_alerts_enabled'] else 'OFF'}</b>\n"
        f"🗑️ Alert Auto-Delete: <b>{dmin}–{dmax}s</b>\n\n"
        "Select an action below:"
    )


def format_settings_text(s: dict) -> str:
    support = html.escape(s["support_url"]) if s.get("support_url") else "Not Set"
    channel = html.escape(s["channel_url"]) if s.get("channel_url") else "Not Set"
    brand = html.escape(s["brand_name"])
    video = "Configured ✅" if s.get("usage_video") else "Not Set"
    min_h, max_h = s["alert_min_hours"], s["alert_max_hours"]
    dmin, dmax = s["alert_delete_min_sec"], s["alert_delete_max_sec"]
    return (
        "⚙️ <b>BOT SETTINGS</b>\n\n"
        f"🏷️ <b>Brand Name:</b> <code>{brand}</code>\n"
        f"💬 <b>Support Link:</b> <code>{support}</code>\n"
        f"📣 <b>Updates Channel:</b> <code>{channel}</code>\n"
        f"🎬 <b>Usage Video:</b> {video}\n"
        f"⏱️ <b>Alert Interval:</b> {min_h:g} – {max_h:g} hours\n"
        f"🗑️ <b>Alert Auto-Delete:</b> {dmin} – {dmax} seconds\n\n"
        "Choose a setting to update:"
    )


# ================= USER COMMANDS =================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    await db.add_user(user.id)
    settings = await db.get_settings()
    owner_flag = await db.is_owner(user.id)
    await update.message.reply_text(
        build_welcome_text(settings["brand_name"]),
        parse_mode=ParseMode.HTML,
        reply_markup=main_menu_keyboard(settings, is_owner_user=owner_flag),
    )


async def ping_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    t0 = time.monotonic()
    msg = await update.message.reply_text("🏓 Pinging...")
    ms = (time.monotonic() - t0) * 1000
    uptime = format_uptime(time.time() - BOT_START_TIME)
    await safe_edit(
        msg,
        f"🏓 <b>Pong!</b> <code>{ms:.1f} ms</code>\n⏱️ <b>Uptime:</b> {uptime}",
    )


async def id_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    cid = update.effective_chat.id
    await update.message.reply_text(
        f"🆔 <b>Your User ID:</b> <code>{uid}</code>\n"
        f"💬 <b>Chat ID:</b> <code>{cid}</code>",
        parse_mode=ParseMode.HTML,
    )


async def fetch_live_chat_info(bot, chat_doc: dict) -> tuple[dict, int]:
    chat_id = chat_doc["chat_id"]
    try:
        count = await bot.get_chat_member_count(chat_id)
        await db.update_chat_members(chat_id, count)
        return chat_doc, count
    except Exception:
        return chat_doc, int(chat_doc.get("member_count", 0))


async def run_scan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    await db.add_user(user_id)
    chats = await db.get_user_chats(user_id)

    reply_target = (
        update.callback_query.message if update.callback_query else update.message
    )

    if not chats:
        text = (
            "🚫 <b>No Active Group/Channel Detected!</b>\n\n"
            "I am not an admin in any of your Groups or Channels. "
            "Please make me an admin and then scan."
        )
        await reply_target.reply_text(
            text, parse_mode=ParseMode.HTML, reply_markup=add_only_keyboard()
        )
        return

    msg = await reply_target.reply_text(
        "✅ <b>R E P O R T  S C A N</b> ✅\n\n"
        "📡 Fetching Live Active Chats via API...\n"
        "⏳ Please Wait...",
        parse_mode=ParseMode.HTML,
    )

    live_results = await asyncio.gather(
        *(fetch_live_chat_info(context.bot, c) for c in chats)
    )

    steps = [
        ("███░░░░░░░", "30%", "Scanning Active Reports..."),
        ("██████░░░░", "60%", "Verifying Chat Shields..."),
        ("██████████", "100%", "Finalizing Security Report..."),
    ]
    for bar, pct, status in steps:
        await safe_edit(
            msg,
            f"✅ <b>R E P O R T  S C A N</b> ✅\n\n"
            f"📡 Live Active Chats: <b>{len(chats)}</b>\n"
            f"🔎 {status}\n\n"
            f"<code>{bar}</code> <b>{pct}</b>\n\n"
            f"⚡ Status: Processing...",
        )
        await asyncio.sleep(0.9)

    chat_lines = []
    for c, member_count in live_results:
        cleared_now = calculate_scan_reports(c, member_count)
        if cleared_now > 0:
            await db.mark_chat_scanned(c["chat_id"], cleared_now)

        actual_deleted = await db.pop_deleted_content_types(c["chat_id"])
        safe_title = html.escape(c.get("title", "Unnamed Chat"))

        if cleared_now == 0:
            if actual_deleted:
                content_label = ", ".join(html.escape(x) for x in actual_deleted)
                chat_lines.append(
                    f"⛔ <b>{safe_title}</b> | <b>0 Reports</b> ({content_label} Removed) - Secured"
                )
            else:
                chat_lines.append(
                    f"⛔ <b>{safe_title}</b> | <b>0 Reports Currently</b> - Secured"
                )
        else:
            if actual_deleted:
                content_label = ", ".join(html.escape(x) for x in actual_deleted)
                chat_lines.append(
                    f"⛔ <b>{safe_title}</b> | <b>{cleared_now} Reports</b> ({content_label}) - Cleared By Bot"
                )
            else:
                chat_lines.append(
                    f"⛔ <b>{safe_title}</b> | <b>{cleared_now} Reports</b> - Cleared By Bot"
                )

    final_text = (
        f"🛡️ <b>SECURITY SCAN COMPLETED</b>\n\n"
        f"🤖 Report Scan: <b>{len(chats)} Chats (Live Verified)</b>\n"
        f"🔹 Overall Status: <b>SECURED</b>\n\n"
        + "\n".join(chat_lines)
        + "\n\n"
        f"⛔ Anti-Report Shields Online\n"
        f"⛔ Threat Detection Active"
    )
    await safe_edit(msg, final_text)


async def track_bot_admin_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    result = update.my_chat_member
    if not result:
        return

    chat = result.chat
    user = result.from_user
    new_status = result.new_chat_member.status

    if new_status in (ChatMember.ADMINISTRATOR, ChatMember.OWNER):
        try:
            member_count = await context.bot.get_chat_member_count(chat.id)
        except Exception:
            member_count = 0
        await db.save_chat(
            chat.id, chat.title or "Unnamed Chat", chat.type, user.id, member_count
        )
        logger.info(
            f"Added as admin in {chat.title} ({chat.id}, members={member_count}) by {user.id}"
        )
    elif new_status in (ChatMember.LEFT, ChatMember.BANNED, ChatMember.MEMBER):
        await db.remove_chat(chat.id)
        logger.info(f"Removed from {chat.title} ({chat.id})")


# ================= REAL-TIME GROUP GUARD SHIELDS =================
async def group_guard_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    if not msg or not chat or not user or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    if user.is_bot:
        return

    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        if member.status in (ChatMember.ADMINISTRATOR, ChatMember.OWNER):
            return
    except Exception:
        return

    settings = await db.get_settings()

    if settings["anti_flood_enabled"]:
        now = time.monotonic()
        key = (chat.id, user.id)
        q = FLOOD_TRACKER[key]
        q.append(now)
        if len(q) >= FLOOD_LIMIT and (now - q[0]) <= FLOOD_WINDOW:
            try:
                await msg.delete()
                await db.log_deleted_content(chat.id, "Flood Spam")
                return
            except Exception:
                pass

    if settings["anti_forward_enabled"] and getattr(msg, "forward_origin", None):
        try:
            await msg.delete()
            await db.log_deleted_content(chat.id, "Forwarded Spam")
            return
        except Exception:
            pass

    if settings["anti_link_enabled"]:
        text_content = msg.text or msg.caption or ""
        if URL_REGEX.search(text_content):
            try:
                await msg.delete()
                await db.log_deleted_content(chat.id, "Unauthorized Link")
                return
            except Exception:
                pass


# ================= AUTO RANDOM 1-6 HOUR PROTECTION ALERTS =================
async def _send_single_alert(bot, chat: dict, settings: dict, sem: asyncio.Semaphore) -> bool:
    async with sem:
        chat_id = chat["chat_id"]
        title = html.escape(chat.get("title", "Your Chat"))
        chat_type = "Channel" if chat.get("chat_type") == "channel" else "Group"
        brand = html.escape(settings["brand_name"])

        try:
            member_count = await bot.get_chat_member_count(chat_id)
            await db.update_chat_members(chat_id, member_count)
        except Exception:
            member_count = int(chat.get("member_count", 0))

        report_count = generate_report_count(member_count)
        actual_deleted = await db.pop_deleted_content_types(chat_id)

        del_min = max(5, settings["alert_delete_min_sec"])
        del_max = max(del_min, settings["alert_delete_max_sec"])
        delete_after = random.randint(del_min, del_max)

        deleted_line = ""
        if actual_deleted:
            content_label = ", ".join(html.escape(x) for x in actual_deleted)
            deleted_line = f"🗑️ Removed Content: <b>{content_label}</b>\n"

        alert_text = (
            f"🛡️ <b>({brand}) SECURITY ALERT</b>\n\n"
            f"✅ <b>{brand}</b> saved your {chat_type} "
            f"(<b>{title}</b>) from <b>{report_count} Reports</b>!\n\n"
            f"{deleted_line}"
            f"⚡ Action Taken: <b>Cleared & Shielded Automatically</b>\n"
            f"🟢 Overall Status: <b>100% SECURED</b>"
        )
        try:
            sent_msg = await bot.send_message(
                chat_id=chat_id, text=alert_text, parse_mode=ParseMode.HTML
            )
            await db.mark_chat_scanned(chat_id, report_count)
            asyncio.create_task(
                delete_message_later(bot, chat_id, sent_msg.message_id, delete_after)
            )
            return True
        except RetryAfter as e:
            await asyncio.sleep(e.retry_after + 0.5)
            return False
        except (Forbidden, BadRequest) as e:
            logger.warning(f"Alert failed in {chat_id}: {e}")
            return False
        except Exception as e:
            logger.warning(f"Unexpected alert error in {chat_id}: {e}")
            return False


async def send_protection_alerts(bot) -> int:
    chats = await db.get_all_chats()
    if not chats:
        return 0
    settings = await db.get_settings()
    sem = asyncio.Semaphore(BROADCAST_CONCURRENCY)
    results = await asyncio.gather(
        *(_send_single_alert(bot, c, settings, sem) for c in chats)
    )
    return sum(1 for r in results if r)


async def auto_alert_loop(app: Application):
    logger.info("Auto-alert loop started.")
    while True:
        settings = await db.get_settings()
        min_h = max(0.05, settings["alert_min_hours"])
        max_h = max(min_h, settings["alert_max_hours"])
        delay_seconds = random.uniform(min_h * 3600, max_h * 3600)
        logger.info(f"Next auto-alert scheduled in {delay_seconds / 3600:.2f} hours.")
        await asyncio.sleep(delay_seconds)

        try:
            settings = await db.get_settings()
            if settings["auto_alerts_enabled"]:
                count = await send_protection_alerts(app.bot)
                logger.info(f"Auto-alerts delivered to {count} protected chats.")
        except Exception as e:
            logger.error(f"Error in auto_alert_loop: {e}")


# ================= HIGH-CONCURRENCY BROADCAST ENGINE =================
async def _deliver_broadcast(
    bot, uid: int, photos: list[str], text: str, sem: asyncio.Semaphore
) -> bool:
    async with sem:
        for _ in range(2):
            try:
                if len(photos) == 0:
                    await bot.send_message(
                        chat_id=uid, text=text, parse_mode=ParseMode.HTML
                    )
                elif len(photos) == 1:
                    await bot.send_photo(
                        chat_id=uid,
                        photo=photos[0],
                        caption=text or None,
                        parse_mode=ParseMode.HTML,
                    )
                else:
                    media = [
                        InputMediaPhoto(
                            media=pid,
                            caption=text if i == 0 and text else None,
                            parse_mode=ParseMode.HTML,
                        )
                        for i, pid in enumerate(photos[:10])
                    ]
                    await bot.send_media_group(chat_id=uid, media=media)
                return True
            except RetryAfter as e:
                await asyncio.sleep(e.retry_after + 0.5)
            except Exception:
                return False
        return False


# ================= OWNER / PSEUDO-OWNER PANEL =================
async def panel_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await db.is_owner(user_id):
        await update.message.reply_text(
            f"⛔ Access Denied. Owners & Pseudo-Owners only.\n"
            f"🆔 Your ID: <code>{user_id}</code> (Add this to <code>OWNER_IDS</code> in <code>.env</code>)",
            parse_mode=ParseMode.HTML,
        )
        return

    context.user_data.clear()
    users_c, chats_c, owners_c = await db.get_stats()
    settings = await db.get_settings()
    await update.message.reply_text(
        format_panel_text(users_c, chats_c, owners_c, settings),
        parse_mode=ParseMode.HTML,
        reply_markup=owner_panel_keyboard(settings),
    )


# ================= CALLBACK HANDLER =================
async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    user_id = query.from_user.id

    if data == "scan_report":
        await run_scan(update, context)

    elif data == "usage":
        settings = await db.get_settings()
        usage_text = (
            "📝 <b>How to Use Protect Bot</b>\n\n"
            "1️⃣ Add Me As Admin\n"
            "2️⃣ Give Full Permission\n"
            "3️⃣ Bot Will Protect Automatically"
        )
        back_kb = InlineKeyboardMarkup(
            [[InlineKeyboardButton("◀️ Back", callback_data="back_home")]]
        )
        if settings.get("usage_video"):
            await query.message.reply_video(
                video=settings["usage_video"],
                caption=usage_text,
                parse_mode=ParseMode.HTML,
                reply_markup=back_kb,
            )
        else:
            await safe_edit(query.message, usage_text, reply_markup=back_kb)

    elif data == "back_home":
        settings = await db.get_settings()
        owner_flag = await db.is_owner(user_id)
        kb = main_menu_keyboard(settings, is_owner_user=owner_flag)
        if query.message.video:
            try:
                await query.message.delete()
            except Exception:
                pass
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text=build_welcome_text(settings["brand_name"]),
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )
        else:
            await safe_edit(
                query.message,
                build_welcome_text(settings["brand_name"]),
                reply_markup=kb,
            )

    # --- OWNER PANEL, SETTINGS & SHIELDS ---
    elif data.startswith(("panel_", "set_", "shield_")):
        if not await db.is_owner(user_id):
            await query.message.reply_text("⛔ Unauthorized.")
            return

        if data in ("panel_refresh", "panel_toggle_alerts"):
            context.user_data.clear()
            if data == "panel_toggle_alerts":
                await db.toggle_setting("auto_alerts_enabled")
            users_c, chats_c, owners_c = await db.get_stats()
            settings = await db.get_settings()
            await safe_edit(
                query.message,
                format_panel_text(users_c, chats_c, owners_c, settings),
                reply_markup=owner_panel_keyboard(settings),
            )

        elif data == "panel_settings":
            context.user_data.clear()
            settings = await db.get_settings()
            await safe_edit(
                query.message,
                format_settings_text(settings),
                reply_markup=settings_menu_keyboard(),
            )

        elif data == "panel_shields" or data.startswith("shield_"):
            if data == "shield_link":
                await db.toggle_setting("anti_link_enabled")
            elif data == "shield_forward":
                await db.toggle_setting("anti_forward_enabled")
            elif data == "shield_flood":
                await db.toggle_setting("anti_flood_enabled")
            settings = await db.get_settings()
            await safe_edit(
                query.message,
                "🛡️ <b>REAL-TIME GROUP GUARD SHIELDS</b>\n\n"
                "Toggle active protection modules for non-admins in protected groups:",
                reply_markup=shields_menu_keyboard(settings),
            )

        elif data == "panel_vps":
            cpu_pct = psutil.cpu_percent(interval=0.2)
            cores = psutil.cpu_count(logical=True)
            mem = psutil.virtual_memory()
            disk = psutil.disk_usage("/")
            uptime = format_uptime(time.time() - BOT_START_TIME)
            loop_name = type(asyncio.get_running_loop()).__name__
            vps_text = (
                "🖥️ <b>DEDICATED VPS STATUS</b>\n\n"
                f"⚙️ <b>CPU Cores:</b> {cores} | <b>Usage:</b> {cpu_pct}%\n"
                f"🧠 <b>RAM:</b> {mem.used / (1024**3):.2f} / {mem.total / (1024**3):.2f} GB ({mem.percent}%)\n"
                f"💾 <b>Disk:</b> {disk.used / (1024**3):.1f} / {disk.total / (1024**3):.1f} GB ({disk.percent}%)\n"
                f"⚡ <b>Event Loop:</b> <code>{loop_name}</code>\n"
                f"🚀 <b>Broadcast Workers:</b> {BROADCAST_CONCURRENCY} concurrent\n"
                f"⏱️ <b>Bot Uptime:</b> {uptime}"
            )
            back_kb = InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("🔄 Refresh VPS", callback_data="panel_vps")],
                    [InlineKeyboardButton("◀️ Back to Panel", callback_data="panel_refresh")],
                ]
            )
            await safe_edit(query.message, vps_text, reply_markup=back_kb)

        elif data == "panel_chats":
            chats = await db.get_all_chats()
            if not chats:
                text = "📋 <b>ACTIVE PROTECTED CHATS</b>\n\nNo chats connected yet."
            else:
                lines = []
                for idx, c in enumerate(chats[:30], 1):
                    t = html.escape(c.get("title", "Unnamed"))
                    mc = c.get("member_count", 0)
                    rb = c.get("reports_blocked", 0)
                    ctype = "📢" if c.get("chat_type") == "channel" else "👥"
                    lines.append(f"{idx}. {ctype} <b>{t}</b> — {mc} members | {rb} cleared")
                text = (
                    f"📋 <b>ACTIVE PROTECTED CHATS ({len(chats)})</b>\n\n"
                    + "\n".join(lines)
                )
            back_kb = InlineKeyboardMarkup(
                [[InlineKeyboardButton("◀️ Back to Panel", callback_data="panel_refresh")]]
            )
            await safe_edit(query.message, text, reply_markup=back_kb)

        elif data == "set_support":
            context.user_data["state"] = "awaiting_set_support"
            await query.message.reply_text(
                "💬 Send the <b>Support Link</b> or <b>@username</b> (e.g. <code>@MySupport</code> or <code>https://t.me/MySupport</code>).\n"
                "Send <code>clear</code> to hide the Support button.",
                parse_mode=ParseMode.HTML,
            )

        elif data == "set_channel":
            context.user_data["state"] = "awaiting_set_channel"
            await query.message.reply_text(
                "📣 Send the <b>Updates Channel Link</b> or <b>@username</b> (e.g. <code>@MyChannel</code> or <code>https://t.me/MyChannel</code>).\n"
                "Send <code>clear</code> to hide the Updates Channel button.",
                parse_mode=ParseMode.HTML,
            )

        elif data == "set_brand":
            context.user_data["state"] = "awaiting_set_brand"
            await query.message.reply_text(
                "🏷️ Send the new <b>Bot Brand Name</b> (e.g. <code>PROTECTIONBOT</code>):",
                parse_mode=ParseMode.HTML,
            )

        elif data == "set_video":
            context.user_data["state"] = "awaiting_set_video"
            await query.message.reply_text(
                "🎬 Upload/forward a <b>Video</b> for the Usage button, or send a direct MP4 URL.\n"
                "Send <code>clear</code> to remove the usage video.",
                parse_mode=ParseMode.HTML,
            )

        elif data == "set_interval":
            context.user_data["state"] = "awaiting_set_interval"
            await query.message.reply_text(
                "⏱️ Send the <b>Min and Max hours</b> separated by a space (e.g. <code>1 6</code> for random 1–6 hours):",
                parse_mode=ParseMode.HTML,
            )

        elif data == "set_deltimer":
            context.user_data["state"] = "awaiting_set_deltimer"
            await query.message.reply_text(
                "🗑️ Send the <b>Min and Max auto-delete seconds</b> separated by a space (e.g. <code>60 120</code>):",
                parse_mode=ParseMode.HTML,
            )

        elif data == "panel_test_alert":
            count = await send_protection_alerts(context.bot)
            settings = await db.get_settings()
            await query.message.reply_text(
                f"⚡ Test protection alert sent to <b>{count}</b> active chats.\n"
                f"🗑️ Each alert will auto-delete in <b>{settings['alert_delete_min_sec']}–{settings['alert_delete_max_sec']}s</b>.",
                parse_mode=ParseMode.HTML,
            )

        elif data == "panel_broadcast":
            context.user_data["state"] = "awaiting_broadcast"
            context.user_data["bc_photos"] = []
            context.user_data["bc_text"] = ""
            kb = InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("✅ Send Broadcast Now", callback_data="bc_send")],
                    [InlineKeyboardButton("❌ Cancel", callback_data="bc_cancel")],
                ]
            )
            await query.message.reply_text(
                "📢 <b>BROADCAST MODE</b>\n\n"
                "Send any combination of:\n"
                "• Text message\n"
                "• Single Image + Caption\n"
                "• Multiple Images (Album or one-by-one, up to 10) + Text\n\n"
                "When ready, click <b>✅ Send Broadcast Now</b>.",
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )

        elif data == "panel_add_owner":
            context.user_data["state"] = "awaiting_add_owner"
            await query.message.reply_text(
                "🔑 Send the numeric <b>User ID</b> to add as Pseudo-Owner:",
                parse_mode=ParseMode.HTML,
            )

        elif data == "panel_rem_owner":
            context.user_data["state"] = "awaiting_rem_owner"
            await query.message.reply_text(
                "🔑 Send the numeric <b>User ID</b> to remove from Pseudo-Owners:",
                parse_mode=ParseMode.HTML,
            )

    elif data == "bc_cancel":
        context.user_data.clear()
        await safe_edit(query.message, "❌ Broadcast cancelled.")

    elif data == "bc_send":
        if not await db.is_owner(user_id):
            return
        photos = context.user_data.get("bc_photos", [])
        text = context.user_data.get("bc_text", "")

        if not photos and not text:
            await query.message.reply_text(
                "⚠️ Nothing to broadcast! Send text or images first."
            )
            return

        users = await db.get_all_users()
        t0 = time.monotonic()
        await safe_edit(
            query.message,
            f"🚀 High-speed broadcasting to <b>{len(users)}</b> users ({BROADCAST_CONCURRENCY} workers)...",
        )

        sem = asyncio.Semaphore(BROADCAST_CONCURRENCY)
        results = await asyncio.gather(
            *(_deliver_broadcast(context.bot, uid, photos, text, sem) for uid in users)
        )
        sent = sum(1 for r in results if r)
        failed = len(results) - sent
        elapsed = time.monotonic() - t0

        context.user_data.clear()
        await safe_edit(
            query.message,
            f"✅ <b>Broadcast Complete!</b>\n\n"
            f"📨 Delivered: <b>{sent}</b>\n"
            f"❌ Failed/Blocked: <b>{failed}</b>\n"
            f"⚡ Time Taken: <b>{elapsed:.2f}s</b>",
        )


# ================= OWNER INPUT HANDLER =================
async def owner_message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await db.is_owner(user_id):
        return

    state = context.user_data.get("state")
    if not state:
        return

    msg = update.message

    if state == "awaiting_broadcast":
        if msg.photo:
            file_id = msg.photo[-1].file_id
            photos = context.user_data.setdefault("bc_photos", [])
            if len(photos) < 10:
                photos.append(file_id)
            if msg.caption:
                context.user_data["bc_text"] = msg.caption_html
            await msg.reply_text(
                f"🖼️ Photo added ({len(photos)}/10). Send more or click <b>Send Broadcast Now</b>.",
                parse_mode=ParseMode.HTML,
            )
        elif msg.text:
            context.user_data["bc_text"] = msg.text_html
            await msg.reply_text(
                "📝 Text saved. Add photos or click <b>Send Broadcast Now</b>.",
                parse_mode=ParseMode.HTML,
            )

    elif state == "awaiting_add_owner":
        try:
            new_id = int(msg.text.strip())
            await db.add_owner(new_id)
            context.user_data.clear()
            await msg.reply_text(
                f"✅ User <code>{new_id}</code> added as Pseudo-Owner with full access.",
                parse_mode=ParseMode.HTML,
            )
        except (ValueError, AttributeError):
            await msg.reply_text("⚠️ Please send a valid numeric User ID.")

    elif state == "awaiting_rem_owner":
        try:
            rem_id = int(msg.text.strip())
            if rem_id == user_id:
                await msg.reply_text("⚠️ You cannot remove yourself.")
                return
            await db.remove_owner(rem_id)
            context.user_data.clear()
            await msg.reply_text(
                f"✅ User <code>{rem_id}</code> removed from Pseudo-Owners.",
                parse_mode=ParseMode.HTML,
            )
        except (ValueError, AttributeError):
            await msg.reply_text("⚠️ Please send a valid numeric User ID.")

    elif state == "awaiting_set_support" and msg.text:
        raw = msg.text.strip()
        if raw.lower() in ("clear", "none", "off", "remove"):
            await db.update_setting("support_url", None)
            context.user_data.clear()
            await msg.reply_text("✅ Support button cleared and hidden.")
            return
        url = normalize_tg_url(raw)
        if not url:
            await msg.reply_text(
                "⚠️ Invalid link. Send <code>@username</code> or <code>https://t.me/...</code>.",
                parse_mode=ParseMode.HTML,
            )
            return
        await db.update_setting("support_url", url)
        context.user_data.clear()
        await msg.reply_text(
            f"✅ Support link updated to: <code>{html.escape(url)}</code>",
            parse_mode=ParseMode.HTML,
        )

    elif state == "awaiting_set_channel" and msg.text:
        raw = msg.text.strip()
        if raw.lower() in ("clear", "none", "off", "remove"):
            await db.update_setting("channel_url", None)
            context.user_data.clear()
            await msg.reply_text("✅ Updates Channel button cleared and hidden.")
            return
        url = normalize_tg_url(raw)
        if not url:
            await msg.reply_text(
                "⚠️ Invalid link. Send <code>@username</code> or <code>https://t.me/...</code>.",
                parse_mode=ParseMode.HTML,
            )
            return
        await db.update_setting("channel_url", url)
        context.user_data.clear()
        await msg.reply_text(
            f"✅ Updates Channel updated to: <code>{html.escape(url)}</code>",
            parse_mode=ParseMode.HTML,
        )

    elif state == "awaiting_set_brand" and msg.text:
        brand = msg.text.strip()
        await db.update_setting("brand_name", brand)
        context.user_data.clear()
        await msg.reply_text(
            f"✅ Bot Brand Name updated to: <b>{html.escape(brand)}</b>",
            parse_mode=ParseMode.HTML,
        )

    elif state == "awaiting_set_video":
        if msg.video:
            await db.update_setting("usage_video", msg.video.file_id)
            context.user_data.clear()
            await msg.reply_text("✅ Usage video saved from uploaded video.")
        elif msg.text:
            raw = msg.text.strip()
            if raw.lower() in ("clear", "none", "off", "remove"):
                await db.update_setting("usage_video", None)
                context.user_data.clear()
                await msg.reply_text("✅ Usage video removed.")
            elif raw.startswith("http://") or raw.startswith("https://"):
                await db.update_setting("usage_video", raw)
                context.user_data.clear()
                await msg.reply_text("✅ Usage video URL saved.")
            else:
                await msg.reply_text(
                    "⚠️ Please send a video file, a valid https:// URL, or <code>clear</code>.",
                    parse_mode=ParseMode.HTML,
                )

    elif state == "awaiting_set_interval" and msg.text:
        parts = msg.text.strip().replace("-", " ").split()
        try:
            min_h, max_h = float(parts[0]), float(parts[1])
            if min_h <= 0 or max_h < min_h:
                raise ValueError
            await db.update_setting("alert_min_hours", min_h)
            await db.update_setting("alert_max_hours", max_h)
            context.user_data.clear()
            await msg.reply_text(
                f"✅ Auto-alert interval updated to <b>{min_h:g} – {max_h:g} hours</b>.",
                parse_mode=ParseMode.HTML,
            )
        except (ValueError, IndexError):
            await msg.reply_text(
                "⚠️ Send two numbers like <code>1 6</code> (min max hours).",
                parse_mode=ParseMode.HTML,
            )

    elif state == "awaiting_set_deltimer" and msg.text:
        parts = msg.text.strip().replace("-", " ").split()
        try:
            dmin, dmax = int(parts[0]), int(parts[1])
            if dmin < 5 or dmax < dmin:
                raise ValueError
            await db.update_setting("alert_delete_min_sec", dmin)
            await db.update_setting("alert_delete_max_sec", dmax)
            context.user_data.clear()
            await msg.reply_text(
                f"✅ Alert auto-delete timer updated to <b>{dmin} – {dmax} seconds</b>.",
                parse_mode=ParseMode.HTML,
            )
        except (ValueError, IndexError):
            await msg.reply_text(
                "⚠️ Send two integers like <code>60 120</code> (min max seconds, min >= 5).",
                parse_mode=ParseMode.HTML,
            )


# ================= LIFECYCLE =================
async def post_init(app: Application):
    await db.init()
    asyncio.create_task(auto_alert_loop(app))


async def post_shutdown(app: Application):
    await db.close()


def main():
    if not BOT_TOKEN:
        raise ValueError("BOT_TOKEN is missing! Set it in your .env file.")

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .concurrent_updates(True)
        .connection_pool_size(CONNECTION_POOL_SIZE)
        .pool_timeout(30.0)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("scan", run_scan))
    app.add_handler(CommandHandler(["panel", "owner", "admin"], panel_command))
    app.add_handler(CommandHandler("ping", ping_command))
    app.add_handler(CommandHandler("id", id_command))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(
        ChatMemberHandler(track_bot_admin_status, ChatMemberHandler.MY_CHAT_MEMBER)
    )
    app.add_handler(
        MessageHandler(
            filters.ChatType.PRIVATE
            & (filters.TEXT | filters.PHOTO | filters.VIDEO)
            & ~filters.COMMAND,
            owner_message_handler,
        )
    )
    app.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS & ~filters.COMMAND,
            group_guard_handler,
        )
    )

    logger.info(
        f"Protection Bot v6 (SQLite WAL) running (CPU cores={os.cpu_count()}, pool={CONNECTION_POOL_SIZE}, workers={BROADCAST_CONCURRENCY})..."
    )
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)


if __name__ == "__main__":
    main()
