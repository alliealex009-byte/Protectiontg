# 🛡️ Telegram Protection Bot

A full-featured asynchronous Telegram Channel & Group Protection Bot backed by **MongoDB (`motor`)** and **`python-telegram-bot` v22+**.

## ✨ Features
- **Channel & Group Tracking:** Automatically detects when added/removed as admin.
- **Interactive Security Scan (`/scan`):** Live progress bar animation and active chat verification.
- **Auto Random 1–6 Hour Alerts:** Automatically posts randomized security alerts (e.g., *(PROTECTIONBOT) saved your channel/group from 5 reports*) to protected chats, with an ON/OFF toggle and manual test button in `/panel`.
- **Equal-Power Owner & Pseudo-Owner System:** Both have identical permissions and can add/remove pseudo-owners dynamically via `/panel`.
- **Rich Broadcasting:** Broadcast plain text, single image + caption, or multi-image albums (up to 10 photos) + text to all bot users.

## 🚀 Quick Start

1. **Clone & Configure**
   ```bash
   cp .env.example .env
   nano .env
   ```
   Fill in `BOT_TOKEN`, `BOT_USERNAME`, `MONGO_URL`, and `OWNER_IDS`.

2. **Run Locally**
   ```bash
   pip install -r requirements.txt
   python bot.py
   ```

3. **Run with Docker**
   ```bash
   docker compose up -d --build
   ```

## 🎮 Commands
- `/start` — Main menu (Add Channel, Add Group, Scan Report, Usage)
- `/scan` — Run a live security scan on your connected chats
- `/panel` — Owner & Pseudo-Owner control panel
