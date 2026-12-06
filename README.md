# 🛡️ Telegram Protection Bot (v5 — Async SQLite WAL Edition)

Zero-dependency-database, high-throughput Telegram Channel & Group Protection Bot powered by **`python-telegram-bot` v22+**, **`uvloop`**, and **async SQLite (`aiosqlite` with WAL mode)**.

## ✨ Why SQLite WAL Mode?
No MongoDB server required. SQLite runs directly inside the bot with `PRAGMA journal_mode=WAL`, 64MB in-memory cache, and an async write lock — handling concurrent scans, broadcasts, and real-time group shields without database lock errors.

## 🚀 Quick Start

1. **Configure**
   ```bash
   cp .env.example .env
   nano .env
   ```
   Fill in `BOT_TOKEN`, `BOT_USERNAME`, and `OWNER_IDS`.

2. **Run with Docker (Persistent `./data` volume)**
   ```bash
   docker compose up -d --build
   ```

3. **Or Run Directly / with `systemd` on Ubuntu VPS**
   ```bash
   python3 -m venv venv && source venv/bin/activate
   pip install -r requirements.txt
   python bot.py
   ```
