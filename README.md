# VideoBot Setup Guide

This package builds a Telegram video downloader bot for Ubuntu 24.04 on Oracle Cloud Free Tier.

## Files

- `bot.py` - Telegram bot webhook service.
- `db.py` - Shared SQLite database interface and auto-migration manager.
- `dashboard.py` - password protected HTTP dashboard on `127.0.0.1:8081`.
- `setup.sh` - interactive installer for Ubuntu 24.04.
- `downloads/` - temporary files served as `/videos/`.

## Quick Install

1. Copy this folder to your OCI Ubuntu server.
2. Make the installer executable:

   ```bash
   chmod +x setup.sh
   ```

3. Run it:

   ```bash
   sudo bash setup.sh
   ```

The script asks for your Telegram bot token, NoIP domain, admin Telegram user ID, dashboard password, concurrency, rate limit, and Let's Encrypt email.

On reruns, `setup.sh` reads existing values from `/home/ubuntu/videobot/bot.env` and asks whether to keep them before prompting for replacements. Existing admins and allowed users are read from text files, while statistics, history, favourites, bans, and rate limits are preserved in a centralized SQLite database (`videobot.db`). On first boot, the system automatically migrates legacy JSON files into SQLite and backs up the original JSONs as `.bak`. If an older `/home/ubuntu/videobot/.env` exists, setup reads it once, writes `bot.env`, and keeps a backup as `.env.bak`.

## DNS and SSL

Point your NoIP domain to the OCI public IP before running setup. If DNS has not propagated, certbot may fail. The setup script keeps going and prints the retry command.

Manual retry:

```bash
sudo certbot certonly --webroot -w /var/www/html -d YOUR_DOMAIN --email YOUR_EMAIL --agree-tos
sudo nginx -t
sudo systemctl reload nginx
```

## OCI Firewall Persistence

Some Ubuntu 24.04 images cannot install `iptables-persistent` beside `ufw` because of apt repository/package conflicts. The installer now applies the required port rules immediately, then tries `netfilter-persistent`. If apt refuses that package, it installs `videobot-oci-firewall.service` as a fallback so ports 80 and 443 are reopened on boot.

## Cookies

Some YouTube, Instagram, and Facebook downloads need browser cookies.

1. Use a local browser extension such as "Get cookies.txt LOCALLY".
2. Export cookies from `youtube.com`, `instagram.com`, and `facebook.com`.
3. Merge them:

   ```bash
   cat youtube.txt instagram.txt facebook.txt > cookies.txt
   ```

4. Upload:

   ```bash
   scp cookies.txt ubuntu@SERVER_IP:/home/ubuntu/videobot/cookies.txt
   ```

5. Fix ownership and permissions:

   ```bash
   sudo chown ubuntu:ubuntu /home/ubuntu/videobot/cookies.txt
   sudo chmod 600 /home/ubuntu/videobot/cookies.txt
   ```

6. Confirm YouTube formats can be listed:

   ```bash
   cd /home/ubuntu/videobot
   sudo -u ubuntu ./venv/bin/python3 -m yt_dlp \
     --cookies /home/ubuntu/videobot/cookies.txt \
     --js-runtimes deno \
     --js-runtimes node \
     --remote-components ejs:npm \
     --remote-components ejs:github \
     --extractor-args "youtube:player_client=tv,web" \
     --list-formats "https://youtu.be/VIDEO_ID"
   ```

The installer includes `nodejs` and installs `yt-dlp[default]`, and `bot.py` configures yt-dlp with Deno/Node JavaScript runtimes plus remote EJS solver components. This is required for YouTube links that trigger the `n challenge solving failed`, `Only images are available`, or `Sign in to confirm you're not a bot` errors.

## Services

```bash
sudo systemctl status videobot
sudo systemctl status videobot-dashboard
sudo journalctl -u videobot -n 100
sudo journalctl -u videobot-dashboard -n 100
```

## URLs

- Bot webhook: `https://YOUR_DOMAIN/<secret>`
- Dashboard: `https://YOUR_DOMAIN/dashboard`
- Health: `https://YOUR_DOMAIN/health`
- Large files: `https://YOUR_DOMAIN/videos/FILENAME`

## Admin Notes

- Only IDs in `allowed_users.txt` can use the bot.
- Admin IDs in `admins.txt` bypass rate limits.
- Centralized database storage uses SQLite (`videobot.db`), which runs in WAL (Write-Ahead Logging) mode to support concurrent multi-process access.
- NoIP free domains must be confirmed manually every 30 days.
- OCI free tier public IPs are static, so a dynamic update client is not required.
- Large files are deleted automatically after 1 hour.

## Telegram Commands

Users can send a supported video URL directly, or use:

`/audio`, `/clip`, `/playlist`, `/search`, `/fav`, `/history`, `/clearhistory`, `/cancel`, `/queue`, `/status`, `/lang`

Admins can use:

`/stats`, `/export`, `/logs`, `/broadcast`, `/clearqueue`, `/ban`, `/unban`, `/setlimit`, `/resetlimit`, `/adduser`, `/removeuser`, `/listusers`
