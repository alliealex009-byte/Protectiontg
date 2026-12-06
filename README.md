# 🛡️ Telegram Protection Bot (v6 — Async SQLite WAL Edition)

High-throughput Telegram Channel & Group Protection Bot powered by **`python-telegram-bot` v22+**, **`uvloop`**, and **async SQLite (`aiosqlite` WAL mode)**.

## ✨ Key Fixes in v6
- **Smart Scan Cooldown:** Freshly added chats or instant/consecutive scans return `0 Reports Currently - Secured` instead of random numbers. New reports accumulate only after `SCAN_COOLDOWN_MIN` (default 30 min) and scale with time elapsed + live member count.
- **Working Owner & Utility Commands:** `/owner`, `/panel`, `/admin`, `/ping`, and `/id` all work out-of-the-box, plus a `👑 Owner Panel` button appears directly on `/start` for owners/pseudo-owners.
- **Safe Button Editing:** Fixed `BadRequest: Message is not modified` errors on refresh/back buttons.

## 🚀 Update on VPS from GitHub
```bash
git pull origin main
docker compose up -d --build
# OR if using systemd:
# systemctl restart protection-bot
```
