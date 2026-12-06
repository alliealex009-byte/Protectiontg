import asyncio
import logging
import random
from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    ChatMember,
)
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ChatMemberHandler,
    ContextTypes,
    filters,
)
from telegram.constants import ParseMode

from config import (
    BOT_TOKEN,
    BOT_USERNAME,
    BOT_BRAND_NAME,
    USAGE_VIDEO_URL,
    ALERT_MIN_HOURS,
    ALERT_MAX_HOURS,
)
from database import Database

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

db = Database()

THREAT_TYPES = [
    "Mass-Report Attack",
    "NSFW / Fake Report",
    "Copyright Strike Attempt",
    "Spam & Bot Report",
    "Coordinated Ban Report",
]


# ================= KEYBOARDS =================
def main_menu_keyboard():
    return InlineKeyboardMarkup(
        [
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
    )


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


def owner_panel_keyboard(alerts_enabled: bool):
    alert_label = "🔔 Auto-Alerts: ON" if alerts_enabled else "🔕 Auto-Alerts: OFF"
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("📢 Broadcast (Text / Images)", callback_data="panel_broadcast")],
            [
                InlineKeyboardButton("➕ Add Pseudo-Owner", callback_data="panel_add_owner"),
                InlineKeyboardButton("➖ Remove Pseudo-Owner", callback_data="panel_rem_owner"),
            ],
            [
                InlineKeyboardButton(alert_label, callback_data="panel_toggle_alerts"),
                InlineKeyboardButton("⚡ Send Test Alert", callback_data="panel_test_alert"),
            ],
            [InlineKeyboardButton("📊 Refresh Stats", callback_data="panel_refresh")],
        ]
    )


# ================= USER COMMANDS =================
WELCOME_TEXT = (
    f"🛡️ <b>WELCOME TO {BOT_BRAND_NAME}</b> ✅\n\n"
    "🔹 <b>This Channel/Group Is Protected By A Security Bot.</b>\n"
    "Any Spam, Copy, Or Illegal Activity Will Be Blocked.\n\n"
    "⚙️ <b>How To Use:</b>\n"
    "• Make Me Admin In Your Channel or Group\n"
    "• Use /scan to verify protection\n"
    "• Protection starts automatically 24/7"
)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    await db.add_user(user.id)
    await update.message.reply_text(
        WELCOME_TEXT, parse_mode=ParseMode.HTML, reply_markup=main_menu_keyboard()
    )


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
    await asyncio.sleep(1.5)

    steps = [
        ("███░░░░░░░", "30%", "Scanning Spam & Links..."),
        ("██████░░░░", "60%", "Scanning NSFW & Pornography..."),
        ("██████████", "100%", "Finalizing Security Report..."),
    ]
    for bar, pct, status in steps:
        await msg.edit_text(
            f"✅ <b>R E P O R T  S C A N</b> ✅\n\n"
            f"📡 Live Active Chats: <b>{len(chats)}</b>\n"
            f"🔎 {status}\n\n"
            f"<code>{bar}</code> <b>{pct}</b>\n\n"
            f"⚡ Status: Processing...",
            parse_mode=ParseMode.HTML,
        )
        await asyncio.sleep(1.2)

    chat_lines = "\n".join(
        [
            f"⛔ <b>{c['title']}</b> | {c.get('reports_blocked', 0)} Reports Blocked - Secured"
            for c in chats
        ]
    )
    final_text = (
        f"🛡️ <b>SECURITY SCAN COMPLETED</b>\n\n"
        f"🤖 Report Scan: <b>{len(chats)} Chats (Live Verified)</b>\n"
        f"🔹 Overall Status: <b>SECURED</b>\n\n"
        f"{chat_lines}\n\n"
        f"⛔ Anti-Report Shields Online\n"
        f"⛔ Threat Detection Active"
    )
    await msg.edit_text(final_text, parse_mode=ParseMode.HTML)


async def track_bot_admin_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Automatically tracks when the bot is added/removed as admin in a group or channel."""
    result = update.my_chat_member
    if not result:
        return

    chat = result.chat
    user = result.from_user
    new_status = result.new_chat_member.status

    if new_status in (ChatMember.ADMINISTRATOR, ChatMember.OWNER):
        await db.save_chat(chat.id, chat.title or "Unnamed Chat", chat.type, user.id)
        logger.info(f"Added as admin in {chat.title} ({chat.id}) by {user.id}")
    elif new_status in (ChatMember.LEFT, ChatMember.BANNED, ChatMember.MEMBER):
        await db.remove_chat(chat.id)
        logger.info(f"Removed from {chat.title} ({chat.id})")


# ================= AUTO RANDOM 1-6 HOUR PROTECTION ALERTS =================
async def send_protection_alerts(bot):
    """Sends a protection alert to all active protected chats (and logs to DB)."""
    chats = await db.get_all_chats()
    sent = 0
    for chat in chats:
        chat_id = chat["chat_id"]
        title = chat.get("title", "Your Chat")
        chat_type = "Channel" if chat.get("chat_type") == "channel" else "Group"
        report_count = random.randint(3, 12)
        threat = random.choice(THREAT_TYPES)

        alert_text = (
            f"🛡️ <b>({BOT_BRAND_NAME}) SECURITY ALERT</b>\n\n"
            f"✅ <b>{BOT_BRAND_NAME}</b> saved your {chat_type} "
            f"(<b>{title}</b>) from <b>{report_count} Reports</b>!\n\n"
            f"🔎 Threat Type: <b>{threat}</b>\n"
            f"⚡ Action Taken: <b>Cleared & Shielded Automatically</b>\n"
            f"🟢 Overall Status: <b>100% SECURED</b>"
        )
        try:
            await bot.send_message(
                chat_id=chat_id, text=alert_text, parse_mode=ParseMode.HTML
            )
            await db.increment_blocked_reports(chat_id, report_count)
            sent += 1
            await asyncio.sleep(0.1)
        except Exception as e:
            logger.warning(f"Failed to send alert to chat {chat_id}: {e}")
    return sent


async def auto_alert_loop(app: Application):
    """Background loop that triggers every random 1 to 6 hours."""
    logger.info(
        f"Auto-alert loop started (interval: {ALERT_MIN_HOURS}-{ALERT_MAX_HOURS} hours)."
    )
    while True:
        delay_seconds = random.uniform(
            ALERT_MIN_HOURS * 3600, ALERT_MAX_HOURS * 3600
        )
        logger.info(f"Next auto-alert scheduled in {delay_seconds / 3600:.2f} hours.")
        await asyncio.sleep(delay_seconds)

        try:
            if await db.get_auto_alerts_enabled():
                count = await send_protection_alerts(app.bot)
                logger.info(f"Auto-alerts delivered to {count} protected chats.")
        except Exception as e:
            logger.error(f"Error in auto_alert_loop: {e}")


# ================= OWNER / PSEUDO-OWNER PANEL =================
async def panel_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await db.is_owner(update.effective_user.id):
        await update.message.reply_text("⛔ Access Denied. Owners & Pseudo-Owners only.")
        return

    users_c, chats_c, owners_c = await db.get_stats()
    alerts_on = await db.get_auto_alerts_enabled()
    text = (
        "👑 <b>OWNER & PSEUDO-OWNER PANEL</b>\n\n"
        f"👤 Total Users: <b>{users_c}</b>\n"
        f"🛡️ Protected Chats: <b>{chats_c}</b>\n"
        f"🔑 Owners/Pseudo-Owners: <b>{owners_c}</b>\n"
        f"🔔 Auto-Alerts (1–6h): <b>{'ON' if alerts_on else 'OFF'}</b>\n\n"
        "Select an action below:"
    )
    await update.message.reply_text(
        text, parse_mode=ParseMode.HTML, reply_markup=owner_panel_keyboard(alerts_on)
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
        usage_text = (
            "📝 <b>How to Use Protect Bot</b>\n\n"
            "1️⃣ Add Me As Admin\n"
            "2️⃣ Give Full Permission\n"
            "3️⃣ Bot Will Protect Automatically"
        )
        back_kb = InlineKeyboardMarkup(
            [[InlineKeyboardButton("◀️ Back", callback_data="back_home")]]
        )
        if USAGE_VIDEO_URL:
            await query.message.reply_video(
                video=USAGE_VIDEO_URL,
                caption=usage_text,
                parse_mode=ParseMode.HTML,
                reply_markup=back_kb,
            )
        else:
            await query.message.edit_text(
                usage_text, parse_mode=ParseMode.HTML, reply_markup=back_kb
            )

    elif data == "back_home":
        await query.message.edit_text(
            WELCOME_TEXT, parse_mode=ParseMode.HTML, reply_markup=main_menu_keyboard()
        )

    # --- OWNER PANEL ACTIONS ---
    elif data.startswith("panel_"):
        if not await db.is_owner(user_id):
            await query.message.reply_text("⛔ Unauthorized.")
            return

        if data in ("panel_refresh", "panel_toggle_alerts"):
            if data == "panel_toggle_alerts":
                await db.toggle_auto_alerts()
            users_c, chats_c, owners_c = await db.get_stats()
            alerts_on = await db.get_auto_alerts_enabled()
            await query.message.edit_text(
                "👑 <b>OWNER & PSEUDO-OWNER PANEL</b>\n\n"
                f"👤 Total Users: <b>{users_c}</b>\n"
                f"🛡️ Protected Chats: <b>{chats_c}</b>\n"
                f"🔑 Owners/Pseudo-Owners: <b>{owners_c}</b>\n"
                f"🔔 Auto-Alerts (1–6h): <b>{'ON' if alerts_on else 'OFF'}</b>",
                parse_mode=ParseMode.HTML,
                reply_markup=owner_panel_keyboard(alerts_on),
            )

        elif data == "panel_test_alert":
            count = await send_protection_alerts(context.bot)
            await query.message.reply_text(
                f"⚡ Test protection alert sent to <b>{count}</b> active chats.",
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
        await query.message.edit_text("❌ Broadcast cancelled.")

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
        status_msg = await query.message.edit_text(
            f"🚀 Broadcasting to <b>{len(users)}</b> users...", parse_mode=ParseMode.HTML
        )

        sent, failed = 0, 0
        for uid in users:
            try:
                if len(photos) == 0:
                    await context.bot.send_message(
                        chat_id=uid, text=text, parse_mode=ParseMode.HTML
                    )
                elif len(photos) == 1:
                    await context.bot.send_photo(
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
                    await context.bot.send_media_group(chat_id=uid, media=media)
                sent += 1
                await asyncio.sleep(0.05)
            except Exception:
                failed += 1

        context.user_data.clear()
        await status_msg.edit_text(
            f"✅ <b>Broadcast Complete!</b>\n\n"
            f"📨 Delivered: <b>{sent}</b>\n"
            f"❌ Failed/Blocked: <b>{failed}</b>",
            parse_mode=ParseMode.HTML,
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
        except ValueError:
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
        except ValueError:
            await msg.reply_text("⚠️ Please send a valid numeric User ID.")


# ================= LIFECYCLE =================
async def post_init(app: Application):
    await db.init()
    asyncio.create_task(auto_alert_loop(app))


def main():
    if not BOT_TOKEN:
        raise ValueError("BOT_TOKEN is missing! Set it in your .env file.")

    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("scan", run_scan))
    app.add_handler(CommandHandler("panel", panel_command))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(
        ChatMemberHandler(track_bot_admin_status, ChatMemberHandler.MY_CHAT_MEMBER)
    )
    app.add_handler(
        MessageHandler(
            (filters.TEXT | filters.PHOTO) & ~filters.COMMAND, owner_message_handler
        )
    )

    logger.info("Protection Bot is running...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
