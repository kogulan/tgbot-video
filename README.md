# VideoBot Setup & Administration Guide

This package builds a robust, high-performance Telegram video downloader bot and administration control panel optimized for Ubuntu 24.04 deployments (such as Oracle Cloud Free Tier).

---

## Key Features

1. **Centralized SQLite Storage ([db.py](file:///home/ubuntu/projects/tgbot-video/db.py)):** Replaced legacy JSON-based storage with a unified SQLite database (`videobot.db`) running in WAL (Write-Ahead Logging) mode. This guarantees safe, non-blocking concurrent database access for both the bot and dashboard.
2. **Auto-Migration:** On startup, the system automatically detects old JSON files (`stats.json`, `history.json`, etc.), parses and imports their data into SQLite tables, and archives them with `.bak` extensions.
3. **Async Performance:** The bot ([bot.py](file:///home/ubuntu/projects/tgbot-video/bot.py)) offloads database operations to thread pools using `asyncio.to_thread` and caches settings (like user languages and admin lists) in memory to keep the event loop entirely non-blocking.
4. **Secure & Aesthetic Control Panel ([dashboard.py](file:///home/ubuntu/projects/tgbot-video/dashboard.py)):** Redesigned the admin panel into a premium, glassmorphic dark-mode interface. It uses secure in-memory session tokens (`secrets.token_hex`) and features a real-time AJAX-polling log terminal that reads lines efficiently from the end of the file to prevent Out-Of-Memory (OOM) crashes on large logs.
5. **Robust System Configuration ([setup.sh](file:///home/ubuntu/projects/tgbot-video/setup.sh)):** Automated installer that sets up Nginx, firewall rules, systemd services, and registers automatic Certbot deploy hooks to reload Nginx cleanly upon SSL renewals.

---

## Repository Directory

* `bot.py` - Core Telegram bot webhook service.
* `db.py` - Shared database module (SQLite interfaces, schemas, and legacy migrations).
* `dashboard.py` - Admin control panel running on local port `8081` (proxied by Nginx).
* `setup.sh` - Interactive installation and migration script for Ubuntu.
* `downloads/` - Download storage directory (files automatically expire and delete after 1 hour).

---

## Installation & Deployment

### 1. Pre-requisites
Point your NoIP (or custom) domain name to your Ubuntu server's public IP address. Open ports `80` and `443` in your hosting dashboard's ingress security rules.

### 2. Run the Installer
1. Clone or copy this directory to `/home/ubuntu/videobot`.
2. Make the installer executable and run it:
   ```bash
   chmod +x setup.sh
   sudo ./setup.sh
   ```
3. The script will guide you interactively through configuring:
   * Telegram Bot Token
   * NoIP Domain Name
   * Telegram Admin User ID (bypasses rate limits)
   * Dashboard Admin Password
   * Concurrency Limits & Hourly Download Limits
   * Let's Encrypt Email Address

On reruns, `setup.sh` loads existing values from `/home/ubuntu/videobot/bot.env` so you can keep them instead of retyping.

---

## Administration

### Cookies for Captcha & Sign-in Bypasses
Many sites (YouTube, Instagram, Facebook) require browser cookies to download videos.

1. Use a browser extension (such as "Get cookies.txt LOCALLY") to export Netscape format cookies from `youtube.com`, `instagram.com`, and `facebook.com`.
2. Merge the cookies:
   ```bash
   cat youtube.txt instagram.txt facebook.txt > cookies.txt
   ```
3. Upload to your server:
   ```bash
   scp cookies.txt ubuntu@YOUR_SERVER_IP:/home/ubuntu/videobot/cookies.txt
   ```
4. Fix ownership and permissions:
   ```bash
   sudo chown ubuntu:ubuntu /home/ubuntu/videobot/cookies.txt
   sudo chmod 600 /home/ubuntu/videobot/cookies.txt
   ```

### Managing Services
The system registers two systemd services:
```bash
# Check status
sudo systemctl status videobot
sudo systemctl status videobot-dashboard

# View logs
sudo journalctl -u videobot -n 100
sudo journalctl -u videobot-dashboard -n 100
```

---

## Telegram Commands Reference

### User Commands
* `/start` - Displays the welcome message.
* `/lang` - Sets user language preference (English/Tamil).
* `/audio <url>` - Downloads and extracts audio from a video link.
* `/clip <url> <start_time> <end_time>` - Downloads a specific cut segment.
* `/playlist <url>` - Queues a playlist or channel.
* `/search <keywords>` - Searches YouTube and displays inline selections.
* `/fav` - Manages user favorite video URLs.
* `/history` - Displays the user's last 5 downloads.
* `/queue` - Displays current active downloads and queue positions.
* `/status` - Displays system disk space, uptime, and rate limits.
* `/cancel` - Requests cancellation of the user's active or queued download.

### Admin Commands
* `/stats` - Displays download stats by user.
* `/export` - Exports download statistics as a CSV file.
* `/logs` - Displays the last 50 lines of the server log file.
* `/broadcast <msg>` - Broadcasts a notification to all whitelisted users.
* `/clearqueue` - Cancels all active downloads and flushes the queue.
* `/adduser <id>` / `/removeuser <id>` - Whitelists/removes users.
* `/listusers` - Displays all whitelisted user IDs.
* `/ban <id>` / `/unban <id>` - Manages access blacklists.
* `/setlimit <id> <n>` / `/resetlimit <id>` - Manages custom hourly download overrides.
