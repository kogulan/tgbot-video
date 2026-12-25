#!/usr/bin/env python3
"""Production Telegram video downloader bot.

Designed for Ubuntu 24.04 + python-telegram-bot 21.5 webhook deployment.
"""

from __future__ import annotations

import asyncio
import csv
import html
import logging
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

import yt_dlp
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

import db

BASE_DIR = Path(__file__).resolve().parent


def load_env(path: Path = BASE_DIR / "bot.env") -> None:
    if not path.exists() and path.name == "bot.env":
        path = BASE_DIR / ".env"
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env()


BOT_TOKEN = os.getenv("BOT_TOKEN", "")
DOMAIN = os.getenv("DOMAIN", "")
WEBHOOK_PORT = int(os.getenv("WEBHOOK_PORT", "8443"))
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", secrets.token_urlsafe(24))
COOKIES_FILE = Path(os.getenv("COOKIES_FILE", str(BASE_DIR / "cookies.txt")))
DOWNLOAD_DIR = Path(os.getenv("DOWNLOAD_DIR", str(BASE_DIR / "downloads")))
ALLOWED_USERS_FILE = Path(os.getenv("ALLOWED_USERS_FILE", str(BASE_DIR / "allowed_users.txt")))
ADMIN_FILE = Path(os.getenv("ADMIN_FILE", str(BASE_DIR / "admins.txt")))
COOKIE_REMIND_FILE = Path(os.getenv("COOKIE_REMIND_FILE", str(BASE_DIR / "cookie_remind.txt")))
FILE_EXPIRE_SECONDS = int(os.getenv("FILE_EXPIRE_SECONDS", "3600"))
MAX_CONCURRENT_DOWNLOADS = int(os.getenv("MAX_CONCURRENT_DOWNLOADS", "2"))
DISK_WARN_GB = float(os.getenv("DISK_WARN_GB", "10"))
RATE_LIMIT_COUNT = int(os.getenv("RATE_LIMIT_COUNT", "5"))
RATE_LIMIT_WINDOW_HOURS = int(os.getenv("RATE_LIMIT_WINDOW_HOURS", "1"))
COOKIE_REMIND_DAYS = int(os.getenv("COOKIE_REMIND_DAYS", "30"))

DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    filename=str(BASE_DIR / "bot.log"),
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("videobot")


STRINGS: dict[str, dict[str, str]] = {
    "en": {
        "not_authorized": "You are not authorized to use this bot.",
        "banned": "Access denied.",
        "unsupported_url": "Send a supported YouTube, Instagram, Facebook, or TikTok link.",
        "fetching": "Fetching video details...",
        "fetch_error": "Could not fetch details. The link may need fresh cookies.",
        "youtube_bot_check": "YouTube rejected this request with a bot/sign-in check. Refresh YouTube cookies from a logged-in browser, or try another YouTube account.",
        "no_formats": "No downloadable formats were found.",
        "pick_quality": "Pick a quality for:\n<b>{title}</b>",
        "already_downloading": "You already have an active download.",
        "already_in_queue": "You already have a download waiting in queue.",
        "rate_limited": "Rate limit reached. Try again in {minutes} minutes.",
        "queue_full": "Queue is busy. Please try again soon.",
        "starting": "Starting download...",
        "downloading": "Downloading...",
        "progress": "Download progress: {percent}%",
        "dl_failed": "Download failed. Please try another format or refresh cookies.",
        "cancelled": "Cancelled.",
        "uploading_tg": "Uploading to Telegram...",
        "done": "Done.",
        "link_expires": "File is larger than Telegram limit. Download link expires in 1 hour:\n{url}",
        "send_failed": "Downloaded, but Telegram could not receive it. Use this link:\n{url}",
        "session_expired": "This selection expired. Send the URL again.",
        "cancel_sent": "Cancellation requested.",
        "removed_queue": "Removed your queued download.",
        "nothing_to_cancel": "Nothing to cancel.",
        "history_empty": "No history yet.",
        "history_cleared": "History and rate limit cleared.",
        "queue_pos_update": "Queue position updated: {pos}",
        "audio_pick": "Pick an audio format:",
        "fav_added": "Added to favourites.",
        "fav_removed": "Removed favourite #{n}.",
        "fav_full": "Favourites full. Remove one first.",
        "fav_empty": "No favourites saved.",
        "search_usage": "Usage: /search search words",
        "search_fetching": "Searching YouTube...",
        "search_no_results": "No results found.",
        "dup_joining": "That URL is already downloading. I will share the result when ready.",
        "start_msg": "Welcome. Send a video link or use /audio, /clip, /playlist, /search, /fav, /history, /queue, /status, /lang.",
    },
    "ta": {
        "not_authorized": "இந்த bot பயன்படுத்த உங்களுக்கு அனுமதி இல்லை.",
        "banned": "அணுகல் மறுக்கப்பட்டது.",
        "unsupported_url": "YouTube, Instagram, Facebook அல்லது TikTok இணைப்பை அனுப்பவும்.",
        "fetching": "வீடியோ விவரங்கள் பெறப்படுகிறது...",
        "fetch_error": "விவரங்களை பெற முடியவில்லை. புதிய cookies தேவைப்படலாம்.",
        "youtube_bot_check": "YouTube இந்த கோரிக்கையை bot/sign-in சோதனையால் மறுத்தது. Login செய்த browser-இல் இருந்து YouTube cookies-ஐ புதுப்பிக்கவும் அல்லது வேறு YouTube account முயற்சிக்கவும்.",
        "no_formats": "பதிவிறக்கக்கூடிய வடிவங்கள் இல்லை.",
        "pick_quality": "தரத்தைத் தேர்ந்தெடுக்கவும்:\n<b>{title}</b>",
        "already_downloading": "உங்களுக்கு ஏற்கனவே ஒரு பதிவிறக்கம் நடக்கிறது.",
        "already_in_queue": "உங்கள் பதிவிறக்கம் ஏற்கனவே வரிசையில் உள்ளது.",
        "rate_limited": "வரம்பை அடைந்துவிட்டீர்கள். {minutes} நிமிடங்களில் முயற்சிக்கவும்.",
        "queue_full": "வரிசை பிஸியாக உள்ளது. சிறிது நேரத்தில் முயற்சிக்கவும்.",
        "starting": "பதிவிறக்கம் தொடங்குகிறது...",
        "downloading": "பதிவிறக்கப்படுகிறது...",
        "progress": "பதிவிறக்க முன்னேற்றம்: {percent}%",
        "dl_failed": "பதிவிறக்கம் தோல்வியடைந்தது. வேறு தரம் அல்லது புதிய cookies முயற்சிக்கவும்.",
        "cancelled": "ரத்து செய்யப்பட்டது.",
        "uploading_tg": "Telegram-க்கு பதிவேற்றுகிறது...",
        "done": "முடிந்தது.",
        "link_expires": "கோப்பு Telegram வரம்பை விட பெரியது. இணைப்பு 1 மணி நேரத்தில் காலாவதியாகும்:\n{url}",
        "send_failed": "பதிவிறக்கம் முடிந்தது, ஆனால் Telegram அனுப்ப முடியவில்லை. இந்த இணைப்பைப் பயன்படுத்தவும்:\n{url}",
        "session_expired": "இந்த தேர்வு காலாவதியானது. இணைப்பை மீண்டும் அனுப்பவும்.",
        "cancel_sent": "ரத்து கோரிக்கை அனுப்பப்பட்டது.",
        "removed_queue": "உங்கள் வரிசை பதிவிறக்கம் நீக்கப்பட்டது.",
        "nothing_to_cancel": "ரத்து செய்ய எதுவும் இல்லை.",
        "history_empty": "வரலாறு இல்லை.",
        "history_cleared": "வரலாறு மற்றும் வரம்பு அழிக்கப்பட்டது.",
        "queue_pos_update": "வரிசை நிலை புதுப்பிப்பு: {pos}",
        "audio_pick": "ஆடியோ வடிவத்தைத் தேர்ந்தெடுக்கவும்:",
        "fav_added": "பிடித்தவற்றில் சேர்க்கப்பட்டது.",
        "fav_removed": "பிடித்தது #{n} நீக்கப்பட்டது.",
        "fav_full": "பிடித்தவை நிரம்பியுள்ளது. ஒன்றை நீக்கவும்.",
        "fav_empty": "பிடித்தவை இல்லை.",
        "search_usage": "பயன்பாடு: /search தேடல் சொற்கள்",
        "search_fetching": "YouTube-ல் தேடுகிறது...",
        "search_no_results": "முடிவுகள் இல்லை.",
        "dup_joining": "அந்த URL ஏற்கனவே பதிவிறங்குகிறது. முடிந்ததும் பகிர்கிறேன்.",
        "start_msg": "வரவேற்கிறேன். வீடியோ இணைப்பை அனுப்பவும் அல்லது /audio, /clip, /playlist, /search, /fav, /history, /queue, /status, /lang பயன்படுத்தவும்.",
    },
}


def now() -> datetime:
    return datetime.now(UTC)


def read_ids(path: Path) -> set[int]:
    if not path.exists():
        return set()
    ids: set[int] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.isdigit():
            ids.add(int(line))
    return ids


def write_ids(path: Path, ids: set[int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(str(i) for i in sorted(ids)) + ("\n" if ids else ""), encoding="utf-8")


async def read_ids_async(path: Path) -> set[int]:
    return await asyncio.to_thread(read_ids, path)


async def write_ids_async(path: Path, ids: set[int]) -> None:
    await asyncio.to_thread(write_ids, path, ids)


# User language in-memory cache to keep t() synchronous and avoid excessive SQL queries
user_languages_cache: dict[int, str] = {}


def user_lang(user_id: int) -> str:
    if user_id not in user_languages_cache:
        user_languages_cache[user_id] = db.get_user_lang_sync(user_id)
    return user_languages_cache[user_id]


def t(user_id: int, key: str, **kwargs: Any) -> str:
    lang = user_lang(user_id)
    template = STRINGS.get(lang, STRINGS["en"]).get(key, STRINGS["en"].get(key, key))
    return template.format(**kwargs)


def fetch_error_key(exc: Exception) -> str:
    text = str(exc).lower()
    if "sign in to confirm" in text or "not a bot" in text:
        return "youtube_bot_check"
    return "fetch_error"


def is_supported_url(text: str) -> bool:
    return bool(re.search(r"https?://", text) and re.search(r"(youtube\.com|youtu\.be|instagram\.com|facebook\.com|fb\.watch|tiktok\.com)", text, re.I))


def safe_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")
    return cleaned[:120] or "video"


def public_url(path: Path) -> str:
    return f"https://{DOMAIN}/videos/{quote(path.name)}"


# Cache configurations for Admins and Allowed Users to prevent disk blocking
_admins_cache: set[int] = set()
_admins_last_read = 0.0

async def get_admins() -> set[int]:
    global _admins_last_read, _admins_cache
    now_time = time.time()
    if now_time - _admins_last_read > 10.0:
        _admins_cache = await read_ids_async(ADMIN_FILE)
        _admins_last_read = now_time
    return _admins_cache

async def is_admin(user_id: int) -> bool:
    return user_id in await get_admins()


_allowed_users_cache: set[int] = set()
_allowed_users_last_read = 0.0

async def get_allowed_users() -> set[int]:
    global _allowed_users_last_read, _allowed_users_cache
    now_time = time.time()
    if now_time - _allowed_users_last_read > 10.0:
        _allowed_users_cache = await read_ids_async(ALLOWED_USERS_FILE)
        _allowed_users_last_read = now_time
    return _allowed_users_cache

async def is_allowed(user_id: int) -> bool:
    allowed = await get_allowed_users()
    return user_id in allowed or await is_admin(user_id)


async def is_banned(user_id: int) -> bool:
    return await db.is_banned(user_id)


async def gate(update: Update) -> bool:
    user = update.effective_user
    msg = update.effective_message
    if not user or not msg:
        return False
    if await is_banned(user.id):
        return False
    if not await is_allowed(user.id):
        await msg.reply_text(t(user.id, "not_authorized"))
        return False
    return True


def admin_only(func):
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = update.effective_user
        if not user or not await is_admin(user.id):
            return
        await func(update, context)

    return wrapper


async def check_rate(user_id: int) -> tuple[bool, int]:
    admin = await is_admin(user_id)
    return await db.check_rate(user_id, RATE_LIMIT_WINDOW_HOURS, RATE_LIMIT_COUNT, admin)


async def consume_rate(user_id: int) -> None:
    admin = await is_admin(user_id)
    await db.consume_rate(user_id, admin)



@dataclass
class Session:
    sid: str
    user_id: int
    chat_id: int
    url: str
    title: str = ""
    mode: str = "video"
    start: str | None = None
    end: str | None = None
    fmt: str | None = None
    ext: str | None = None
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    message_id: int | None = None


sessions: dict[str, Session] = {}
waiting_queue: deque[Session] = deque()
active_downloads: dict[int, Session] = {}
in_progress_waiters: dict[str, list[tuple[int, int]]] = {}
queue_lock = asyncio.Lock()
semaphore = asyncio.Semaphore(MAX_CONCURRENT_DOWNLOADS)
shutdown_event = asyncio.Event()


def ydl_base_opts() -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "restrictfilenames": True,
        "js_runtimes": {"deno": {}, "node": {}},
        "remote_components": {"ejs:github", "ejs:npm"},
        "extractor_args": {"youtube": {"player_client": ["tv", "web"]}},
    }
    if COOKIES_FILE.exists() and COOKIES_FILE.stat().st_size > 0:
        opts["cookiefile"] = str(COOKIES_FILE)
    return opts


async def run_blocking(func, *args):
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, lambda: func(*args))


def extract_info_sync(url: str, download: bool = False, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    opts = ydl_base_opts()
    if extra:
        opts.update(extra)
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.extract_info(url, download=download)


def search_sync(query: str) -> dict[str, Any]:
    return extract_info_sync(f"ytsearch5:{query}", False, {"extract_flat": True})


url_refs: dict[str, str] = {}


def make_ref(url: str) -> str:
    """Store a URL on the server and return a short id for button data."""
    if len(url_refs) >= 1000:
        url_refs.pop(next(iter(url_refs)))
    ref = secrets.token_urlsafe(6)
    url_refs[ref] = url
    return ref


def two_column_keyboard(buttons: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    return InlineKeyboardMarkup(rows)


def quality_buttons(info: dict[str, Any], sid: str) -> InlineKeyboardMarkup:
    buttons: list[InlineKeyboardButton] = []
    formats = info.get("formats") or []
    targets = (144, 360, 720)
    by_height: dict[int, dict[str, Any]] = {}
    for fmt in formats:
        try:
            fmt["height"] = int(fmt.get("height") or 0)
        except (TypeError, ValueError):
            fmt["height"] = 0
        if (
            fmt.get("format_id")
            and fmt.get("height")
            and fmt.get("vcodec") != "none"
            and fmt.get("ext") == "mp4"
        ):
            height = int(fmt["height"])
            current = by_height.get(height)
            score = fmt.get("tbr") or fmt.get("vbr") or fmt.get("filesize") or 0
            current_score = (current or {}).get("tbr") or (current or {}).get("vbr") or (current or {}).get("filesize") or 0
            if current is None or score > current_score:
                by_height[height] = fmt
    available_heights = sorted(by_height)
    chosen_heights: list[int] = []
    for target in targets:
        next_height = next((height for height in available_heights if height >= target and height not in chosen_heights), None)
        if next_height is not None:
            chosen_heights.append(next_height)
    if available_heights and available_heights[-1] not in chosen_heights:
        chosen_heights.append(available_heights[-1])
    for height in chosen_heights:
        best = by_height[height]
        buttons.append(InlineKeyboardButton(f"{height}p", callback_data=f"q|{sid}|{best['format_id']}"))
    return two_column_keyboard(buttons)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await gate(update):
        await update.effective_message.reply_text(t(update.effective_user.id, "start_msg"))


async def lang(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await gate(update):
        return
    kb = InlineKeyboardMarkup(
        [[InlineKeyboardButton("English", callback_data="lang|en"), InlineKeyboardButton("தமிழ்", callback_data="lang|ta")]]
    )
    await update.effective_message.reply_text("Choose language / மொழியை தேர்வு செய்யவும்:", reply_markup=kb)


async def lang_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.from_user:
        return
    await q.answer()
    _, lang_code = q.data.split("|", 1)
    await db.set_user_lang(q.from_user.id, lang_code)
    user_languages_cache[q.from_user.id] = lang_code
    await q.edit_message_text("Saved." if lang_code == "en" else "சேமிக்கப்பட்டது.")


async def handle_url(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await gate(update):
        return
    text = (update.effective_message.text or "").strip()
    if not is_supported_url(text):
        await update.effective_message.reply_text(t(update.effective_user.id, "unsupported_url"))
        return
    await prepare_picker(update, context, text, "video")


async def prepare_picker(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    url: str,
    mode: str,
    start_at: str | None = None,
    end_at: str | None = None,
    user_id_override: int | None = None,
    chat_id_override: int | None = None,
) -> None:
    user_id = user_id_override or update.effective_user.id
    chat_id = chat_id_override or update.effective_chat.id
    source_message = update.effective_message
    ok, wait = await check_rate(user_id)
    if not ok:
        await source_message.reply_text(t(user_id, "rate_limited", minutes=wait))
        return
    msg = await source_message.reply_text(t(user_id, "fetching"))
    try:
        info = await run_blocking(extract_info_sync, url, False)
    except Exception as exc:
        log.exception("metadata fetch failed for url=%s error=%s", url, exc)
        await msg.edit_text(t(user_id, fetch_error_key(exc)))
        return
    sid = secrets.token_urlsafe(8)
    session = Session(
        sid=sid,
        user_id=user_id,
        chat_id=chat_id,
        url=url,
        title=info.get("title") or "video",
        mode=mode,
        start=start_at,
        end=end_at,
    )
    sessions[sid] = session

    if mode == "audio":
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("MP3", callback_data=f"a|{sid}|mp3")]])
        await msg.edit_text(t(user_id, "audio_pick"), reply_markup=kb)
        return
    kb = quality_buttons(info, sid)
    if not kb.inline_keyboard:
        await msg.edit_text(t(user_id, "no_formats"))
        return
    await msg.edit_text(t(user_id, "pick_quality", title=html.escape(session.title[:180])), parse_mode="HTML", reply_markup=kb)


async def audio_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await gate(update):
        return
    if not context.args:
        await update.effective_message.reply_text("Usage: /audio <url>")
        return
    await prepare_picker(update, context, context.args[0], "audio")


async def clip_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await gate(update):
        return
    if len(context.args) < 3:
        await update.effective_message.reply_text("Usage: /clip <url> <start> <end>")
        return
    await prepare_picker(update, context, context.args[0], "clip", context.args[1], context.args[2])


async def playlist_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await gate(update):
        return
    if not context.args:
        await update.effective_message.reply_text("Usage: /playlist <url>")
        return
    msg = await update.effective_message.reply_text(t(update.effective_user.id, "fetching"))
    try:
        info = await run_blocking(extract_info_sync, context.args[0], False, {"extract_flat": True, "noplaylist": False})
    except Exception:
        await msg.edit_text(t(update.effective_user.id, "fetch_error"))
        return
    entries = [e for e in info.get("entries", []) if e.get("url") or e.get("webpage_url")]
    await msg.edit_text(f"Queued {len(entries)} playlist items.")
    for entry in entries:
        url = entry.get("webpage_url") or entry.get("url")
        fake = Update(update.update_id, message=update.effective_message)
        await prepare_picker(fake, context, url, "video")


async def search_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await gate(update):
        return
    if not context.args:
        await update.effective_message.reply_text(t(update.effective_user.id, "search_usage"))
        return
    msg = await update.effective_message.reply_text(t(update.effective_user.id, "search_fetching"))
    try:
        info = await run_blocking(search_sync, " ".join(context.args))
    except Exception:
        await msg.edit_text(t(update.effective_user.id, "search_no_results"))
        return
    rows = []
    for entry in (info.get("entries") or [])[:5]:
        title = (entry.get("title") or "Video")[:50]
        url = entry.get("url") or entry.get("webpage_url")
        if url and not str(url).startswith("http"):
            url = f"https://www.youtube.com/watch?v={url}"
        rows.append([InlineKeyboardButton(title, callback_data=f"s|{make_ref(str(url))}")])
    if not rows:
        await msg.edit_text(t(update.effective_user.id, "search_no_results"))
        return
    await msg.edit_text("Pick a result:", reply_markup=InlineKeyboardMarkup(rows))


async def search_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.message:
        return
    await q.answer()
    url = q.data.split("|", 1)[1]
    real_url = url_refs.get(url)
    if not real_url:
        await q.message.reply_text(t(q.from_user.id, "session_expired"))
        return
    fake = Update(update.update_id, message=q.message)
    await prepare_picker(fake, context, real_url, "video", user_id_override=q.from_user.id, chat_id_override=q.message.chat_id)


async def picker_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.from_user:
        return
    await q.answer()
    parts = q.data.split("|")
    sid = parts[1]
    session = sessions.get(sid)
    if not session or session.user_id != q.from_user.id:
        await q.edit_message_text(t(q.from_user.id, "session_expired"))
        return
    if parts[0] == "q":
        session.fmt = parts[2]
    else:
        session.mode = "audio"
        session.ext = parts[2]
    await q.edit_message_text(t(q.from_user.id, "starting"))
    await enqueue_or_start(session, context)


async def enqueue_or_start(session: Session, context: ContextTypes.DEFAULT_TYPE) -> None:
    async with queue_lock:
        if session.user_id in active_downloads:
            await context.bot.send_message(session.chat_id, t(session.user_id, "already_downloading"))
            return
        if any(s.user_id == session.user_id for s in waiting_queue):
            await context.bot.send_message(session.chat_id, t(session.user_id, "already_in_queue"))
            return
        if session.url in in_progress_waiters:
            in_progress_waiters[session.url].append((session.user_id, session.chat_id))
            await context.bot.send_message(session.chat_id, t(session.user_id, "dup_joining"))
            return
        in_progress_waiters[session.url] = [(session.user_id, session.chat_id)]
        if semaphore.locked():
            waiting_queue.append(session)
            await context.bot.send_message(session.chat_id, f"Queued. Position: {len(waiting_queue)}")
            await notify_positions(context)
            return
    asyncio.create_task(download_worker(session, context))


async def notify_positions(context: ContextTypes.DEFAULT_TYPE) -> None:
    for idx, session in enumerate(waiting_queue, start=1):
        try:
            await context.bot.send_message(session.chat_id, t(session.user_id, "queue_pos_update", pos=idx))
        except TelegramError:
            pass


async def pump_queue(context: ContextTypes.DEFAULT_TYPE) -> None:
    async with queue_lock:
        if not waiting_queue:
            return
        session = waiting_queue.popleft()
        await notify_positions(context)
    asyncio.create_task(download_worker(session, context))


def progress_bar(percent: int, width: int = 10) -> str:
    filled = max(0, min(width, percent * width // 100))
    return "█" * filled + "░" * (width - filled)


async def edit_progress(context: ContextTypes.DEFAULT_TYPE, chat_id: int, message_id: int, text: str) -> None:
    try:
        await context.bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=text)
    except TelegramError:
        pass


def progress_hook_factory(session: Session, context: ContextTypes.DEFAULT_TYPE, loop: asyncio.AbstractEventLoop, message_id: int):
    last_bucket = {"v": -1}

    def hook(d: dict[str, Any]) -> None:
        if session.cancel.is_set():
            raise yt_dlp.utils.DownloadError("cancelled")
        if d.get("status") != "downloading":
            return
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        downloaded = d.get("downloaded_bytes") or 0
        if not total:
            return
        percent = int(downloaded * 100 / total)
        bucket = percent // 10 * 10
        if bucket > last_bucket["v"] and bucket > 0:
            last_bucket["v"] = bucket
            text = f"{t(session.user_id, 'progress', percent=bucket)}\n{progress_bar(bucket)}"
            asyncio.run_coroutine_threadsafe(
                edit_progress(context, session.chat_id, message_id, text),
                loop,
            )

    return hook


def download_sync(session: Session, context: ContextTypes.DEFAULT_TYPE, loop: asyncio.AbstractEventLoop, message_id: int) -> Path:
    prefix = f"{int(time.time())}_{safe_name(session.title)}"
    outtmpl = str(DOWNLOAD_DIR / f"{prefix}.%(ext)s")
    opts = ydl_base_opts()
    opts.update(
        {
            "outtmpl": outtmpl,
            "progress_hooks": [progress_hook_factory(session, context, loop, message_id)],
            "merge_output_format": "mp4",
            "noplaylist": True,
        }
    )
    if session.mode == "audio":
        opts["format"] = "bestaudio/best"
        opts["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ]
    else:
        fmt = session.fmt or "best"
        opts["format"] = (
            "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
            if fmt == "best"
            else f"{fmt}+bestaudio[ext=m4a]/{fmt}+bestaudio/best[ext=mp4]/best"
        )
    if session.mode == "clip" and session.start and session.end:
        opts["download_ranges"] = yt_dlp.utils.download_range_func(None, [(session.start, session.end)])
        opts["force_keyframes_at_cuts"] = True
    before = set(DOWNLOAD_DIR.glob(f"{prefix}*"))
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([session.url])
    after = set(DOWNLOAD_DIR.glob(f"{prefix}*"))
    created = sorted(after - before, key=lambda p: p.stat().st_size if p.exists() else 0, reverse=True)
    if not created:
        created = sorted(DOWNLOAD_DIR.glob(f"{prefix}*"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not created:
        raise FileNotFoundError("download output missing")
    return created[0]


async def download_worker(session: Session, context: ContextTypes.DEFAULT_TYPE) -> None:
    await semaphore.acquire()
    active_downloads[session.user_id] = session
    await consume_rate(session.user_id)
    try:
        await context.bot.send_chat_action(session.chat_id, ChatAction.UPLOAD_VIDEO)
        status = await context.bot.send_message(session.chat_id, t(session.user_id, "downloading"))
        path = await run_blocking(download_sync, session, context, asyncio.get_running_loop(), status.message_id)
        if session.cancel.is_set():
            await context.bot.send_message(session.chat_id, t(session.user_id, "cancelled"))
            return
        size = path.stat().st_size
        await db.add_file(str(path), session.user_id)
        await db.add_history(session.user_id, session.url, session.title)
        await db.add_stats(session.user_id, size)
        await db.clear_fails(session.user_id)
        waiters = in_progress_waiters.get(session.url, [(session.user_id, session.chat_id)])
        if size <= 50 * 1024 * 1024:
            for uid, chat_id in waiters:
                try:
                    await context.bot.send_message(chat_id, t(uid, "uploading_tg"))
                    with path.open("rb") as fh:
                        if session.mode == "audio":
                            await context.bot.send_audio(chat_id, fh, title=session.title[:64])
                        else:
                            await context.bot.send_video(chat_id, fh, caption=session.title[:900], supports_streaming=True)
                    await context.bot.send_message(chat_id, t(uid, "done"))
                except TelegramError:
                    await context.bot.send_message(chat_id, t(uid, "send_failed", url=public_url(path)))
        else:
            for uid, chat_id in waiters:
                await context.bot.send_message(chat_id, t(uid, "link_expires", url=public_url(path)))
    except Exception:
        log.exception("download failed for user=%s url=%s", session.user_id, session.url)
        failures = await db.add_fail(session.user_id)
        await context.bot.send_message(session.chat_id, t(session.user_id, "dl_failed"))
        if failures >= 3:
            await notify_admins(context, f"User {session.user_id} has {failures} failed downloads in a row.")
    finally:
        active_downloads.pop(session.user_id, None)
        in_progress_waiters.pop(session.url, None)
        sessions.pop(session.sid, None)
        semaphore.release()
        await pump_queue(context)


async def cancel_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await gate(update):
        return
    user_id = update.effective_user.id
    if user_id in active_downloads:
        active_downloads[user_id].cancel.set()
        await update.effective_message.reply_text(t(user_id, "cancel_sent"))
        return
    for idx, session in enumerate(list(waiting_queue)):
        if session.user_id == user_id:
            del waiting_queue[idx]
            await update.effective_message.reply_text(t(user_id, "removed_queue"))
            await notify_positions(context)
            return
    await update.effective_message.reply_text(t(user_id, "nothing_to_cancel"))


async def queue_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await gate(update):
        return
    uid = update.effective_user.id
    lines = ["Active:"]
    if active_downloads:
        for session in active_downloads.values():
            marker = " (you)" if session.user_id == uid else ""
            lines.append(f"- {session.user_id}{marker}: {session.title[:60]}")
    else:
        lines.append("- none")
    lines.append("Waiting:")
    if waiting_queue:
        for i, session in enumerate(waiting_queue, 1):
            marker = " (you)" if session.user_id == uid else ""
            lines.append(f"{i}. {session.user_id}{marker}: {session.title[:60]}")
    else:
        lines.append("- none")
    await update.effective_message.reply_text("\n".join(lines))


async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await gate(update):
        return
    uid = update.effective_user.id
    total, used, free = shutil.disk_usage(DOWNLOAD_DIR)
    ok, wait = await check_rate(uid)
    rate = "available" if ok else f"wait {wait}m"
    uptime = int(time.time() - context.application.bot_data.get("started_at", time.time()))
    await update.effective_message.reply_text(
        f"Uptime: {uptime // 3600}h {(uptime % 3600) // 60}m\n"
        f"Disk free: {free / 1024**3:.1f} GB\n"
        f"Rate limit: {rate}\n"
        f"Active: {len(active_downloads)}\n"
        f"Waiting: {len(waiting_queue)}"
    )


async def history_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await gate(update):
        return
    uid = update.effective_user.id
    rows = await db.get_history(uid)
    if not rows:
        await update.effective_message.reply_text(t(uid, "history_empty"))
        return
    kb = [[InlineKeyboardButton((r.get("title") or "Video")[:50], callback_data=f"h|{make_ref(r.get('url', ''))}")] for r in rows[:5]]
    await update.effective_message.reply_text("History:", reply_markup=InlineKeyboardMarkup(kb))


async def history_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q:
        return
    await q.answer()
    real_url = url_refs.get(q.data.split("|", 1)[1])
    if not real_url:
        await q.message.reply_text(t(q.from_user.id, "session_expired"))
        return
    await prepare_picker(
        Update(update.update_id, message=q.message),
        context,
        real_url,
        "video",
        user_id_override=q.from_user.id,
        chat_id_override=q.message.chat_id,
    )


async def clearhistory_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await gate(update):
        return
    uid = update.effective_user.id
    await db.clear_history(uid)
    await update.effective_message.reply_text(t(uid, "history_cleared"))


async def fav_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await gate(update):
        return
    uid = update.effective_user.id
    favs = await db.get_favourites(uid)
    if context.args and context.args[0] == "add" and len(context.args) > 1:
        added = await db.add_favourite(uid, context.args[1])
        if not added:
            await update.effective_message.reply_text(t(uid, "fav_full"))
            return
        await update.effective_message.reply_text(t(uid, "fav_added"))
        return
    if context.args and context.args[0] == "remove" and len(context.args) > 1 and context.args[1].isdigit():
        idx = int(context.args[1]) - 1
        removed = await db.remove_favourite(uid, idx)
        if removed:
            await update.effective_message.reply_text(t(uid, "fav_removed", n=idx + 1))
            return
    if not favs:
        await update.effective_message.reply_text(t(uid, "fav_empty"))
        return
    kb = [[InlineKeyboardButton(f"{i}. {url[:45]}", callback_data=f"h|{make_ref(url)}")] for i, url in enumerate(favs, 1)]
    await update.effective_message.reply_text("Favourites:", reply_markup=InlineKeyboardMarkup(kb))


@admin_only
async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    rows = await asyncio.to_thread(db.get_user_stats_rows_sync)
    lines = ["Stats:"]
    for row in rows[:30]:
        lines.append(f"{row['user_id']}: {row.get('downloads', 0)} downloads, {row.get('bytes', 0) / 1024**2:.1f} MB")
    await update.effective_message.reply_text("\n".join(lines) if len(lines) > 1 else "No stats.")


@admin_only
async def export_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    rows = await asyncio.to_thread(db.get_user_stats_rows_sync)
    with tempfile.NamedTemporaryFile("w", delete=False, newline="", suffix=".csv", encoding="utf-8") as tmp:
        writer = csv.writer(tmp)
        writer.writerow(["user_id", "downloads", "bytes", "fails"])
        for row in rows:
            writer.writerow([row["user_id"], row.get("downloads", 0), row.get("bytes", 0), row.get("fails", 0)])
        name = tmp.name
    with open(name, "rb") as fh:
        await update.effective_message.reply_document(fh, filename="videobot-stats.csv")
    Path(name).unlink(missing_ok=True)


@admin_only
async def logs_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    path = BASE_DIR / "bot.log"
    if not path.exists():
        await update.effective_message.reply_text("No log file.")
        return
    lines = await asyncio.to_thread(db.tail_file, path, 50)
    await update.effective_message.reply_text("<pre>" + html.escape("\n".join(lines)[-3900:]) + "</pre>", parse_mode="HTML")


@admin_only
async def broadcast_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.effective_message.reply_text("Usage: /broadcast <message>")
        return
    text = " ".join(context.args)
    sent = 0
    for uid in await read_ids_async(ALLOWED_USERS_FILE):
        try:
            await context.bot.send_message(uid, text)
            sent += 1
        except TelegramError:
            pass
    await update.effective_message.reply_text(f"Broadcast sent to {sent} users.")


@admin_only
async def clearqueue_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    for session in active_downloads.values():
        session.cancel.set()
    waiting_queue.clear()
    await update.effective_message.reply_text("Active downloads cancelling; waiting queue cleared.")


async def edit_id_file(update: Update, context: ContextTypes.DEFAULT_TYPE, path: Path, add: bool) -> None:
    if not context.args or not context.args[0].isdigit():
        await update.effective_message.reply_text("Numeric user ID required.")
        return
    ids = await read_ids_async(path)
    uid = int(context.args[0])
    ids.add(uid) if add else ids.discard(uid)
    await write_ids_async(path, ids)
    # Clear caches
    global _admins_last_read, _allowed_users_last_read
    _admins_last_read = 0.0
    _allowed_users_last_read = 0.0
    await update.effective_message.reply_text("Saved.")


@admin_only
async def adduser_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await edit_id_file(update, context, ALLOWED_USERS_FILE, True)


@admin_only
async def removeuser_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await edit_id_file(update, context, ALLOWED_USERS_FILE, False)


@admin_only
async def listusers_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    ids = await read_ids_async(ALLOWED_USERS_FILE)
    await update.effective_message.reply_text("\n".join(str(i) for i in sorted(ids)) or "No users.")


@admin_only
async def ban_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args or not context.args[0].isdigit():
        await update.effective_message.reply_text("Usage: /ban <id>")
        return
    await db.ban_user(int(context.args[0]))
    await update.effective_message.reply_text("Banned.")


@admin_only
async def unban_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args or not context.args[0].isdigit():
        await update.effective_message.reply_text("Usage: /unban <id>")
        return
    await db.unban_user(int(context.args[0]))
    await update.effective_message.reply_text("Unbanned.")


@admin_only
async def setlimit_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if len(context.args) < 2 or not context.args[0].isdigit() or not context.args[1].isdigit():
        await update.effective_message.reply_text("Usage: /setlimit <id> <n>")
        return
    await db.set_rate_limit(int(context.args[0]), int(context.args[1]))
    await update.effective_message.reply_text("Limit saved.")


@admin_only
async def resetlimit_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args or not context.args[0].isdigit():
        await update.effective_message.reply_text("Usage: /resetlimit <id>")
        return
    await db.reset_rate_limit(int(context.args[0]))
    await update.effective_message.reply_text("Limit reset.")


async def notify_admins(context: ContextTypes.DEFAULT_TYPE, text: str) -> None:
    for uid in await read_ids_async(ADMIN_FILE):
        try:
            await context.bot.send_message(uid, text)
        except TelegramError:
            pass


async def cleanup_once(context: Any) -> None:
    cutoff = time.time() - FILE_EXPIRE_SECONDS
    for path in DOWNLOAD_DIR.glob("*"):
        if path.is_file() and path.stat().st_mtime < cutoff:
            path.unlink(missing_ok=True)
    await db.prune_files((now() - timedelta(seconds=FILE_EXPIRE_SECONDS)).isoformat())


async def disk_once(context: Any) -> None:
    _total, _used, free = shutil.disk_usage(DOWNLOAD_DIR)
    if free / 1024**3 < DISK_WARN_GB:
        await notify_admins(context, f"Disk warning: only {free / 1024**3:.1f} GB free.")


async def daily_summary_once(context: Any) -> None:
    yesterday = (now().date() - timedelta(days=1)).isoformat()
    row = await db.get_daily_summary(yesterday)
    await notify_admins(
        context,
        f"Daily summary {yesterday}: {row.get('downloads', 0)} downloads, "
        f"{row.get('users_count', 0)} active users, {row.get('bytes', 0) / 1024**2:.1f} MB.",
    )


async def cookie_reminder_once(context: Any) -> None:
    last = COOKIE_REMIND_FILE.read_text(encoding="utf-8").strip() if COOKIE_REMIND_FILE.exists() else ""
    try:
        last_dt = datetime.fromisoformat(last)
    except ValueError:
        last_dt = now() - timedelta(days=COOKIE_REMIND_DAYS + 1)
    if now() - last_dt >= timedelta(days=COOKIE_REMIND_DAYS):
        await notify_admins(context, "Reminder: refresh /home/ubuntu/videobot/cookies.txt and confirm your NoIP free domain.")
        COOKIE_REMIND_FILE.write_text(now().isoformat(), encoding="utf-8")


async def startup_checks(app: Application) -> None:
    app.bot_data["started_at"] = time.time()
    try:
        result = subprocess.run([sys.executable, "-m", "yt_dlp", "--version"], check=False, capture_output=True, text=True, timeout=10)
        version = result.stdout.strip() or "unknown"
    except Exception:
        version = "unknown"
    await notify_admins(app, f"VideoBot started. yt-dlp version: {version}")
    asyncio.create_task(background_every(app, cleanup_once, 300, 30))
    asyncio.create_task(background_every(app, disk_once, 1800, 60))
    asyncio.create_task(background_every(app, cookie_reminder_once, 86400, 120))
    asyncio.create_task(daily_summary_loop(app))


async def background_every(app: Application, func, interval: int, first: int) -> None:
    await asyncio.sleep(first)
    while True:
        try:
            await func(app)
        except Exception:
            log.exception("background job failed: %s", getattr(func, "__name__", func))
        await asyncio.sleep(interval)


async def daily_summary_loop(app: Application) -> None:
    while True:
        target = now().replace(hour=0, minute=0, second=0, microsecond=0)
        if target <= now():
            target += timedelta(days=1)
        await asyncio.sleep((target - now()).total_seconds())
        try:
            await daily_summary_once(app)
        except Exception:
            log.exception("daily summary failed")


async def files_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await gate(update):
        return
    uid = update.effective_user.id
    paths = [p for p in await db.get_user_files(uid) if Path(p).exists()]
    if not paths:
        await update.effective_message.reply_text("You have no files on the server.")
        return
    kb = [
        [InlineKeyboardButton(f"Delete {Path(p).name[:40]}", callback_data=f"d|{make_ref(p)}")]
        for p in paths
    ]
    await update.effective_message.reply_text("Your files (tap to delete):", reply_markup=InlineKeyboardMarkup(kb))


async def files_delete_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.from_user:
        return
    await q.answer()
    uid = q.from_user.id
    path = url_refs.get(q.data.split("|", 1)[1])
    if not path:
        await q.edit_message_text(t(uid, "session_expired"))
        return
    # The database check makes sure users can only delete their own files.
    if await db.delete_file_record(path, uid):
        Path(path).unlink(missing_ok=True)
        await q.edit_message_text("Deleted.")
    else:
        await q.edit_message_text(t(uid, "session_expired"))


async def mystats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await gate(update):
        return
    uid = update.effective_user.id
    s = await db.get_user_stats(uid)
    await update.effective_message.reply_text(
        f"Your stats:\n"
        f"Downloads: {s['downloads']}\n"
        f"Data sent: {s['bytes'] / 1024**2:.1f} MB\n"
        f"Failed in a row: {s['fails']}"
    )


def register_handlers(app: Application) -> None:
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("audio", audio_cmd))
    app.add_handler(CommandHandler("clip", clip_cmd))
    app.add_handler(CommandHandler("playlist", playlist_cmd))
    app.add_handler(CommandHandler("search", search_cmd))
    app.add_handler(CommandHandler("fav", fav_cmd))
    app.add_handler(CommandHandler("history", history_cmd))
    app.add_handler(CommandHandler("clearhistory", clearhistory_cmd))
    app.add_handler(CommandHandler("files", files_cmd))
    app.add_handler(CommandHandler("mystats", mystats_cmd))
    app.add_handler(CommandHandler("cancel", cancel_cmd))
    app.add_handler(CommandHandler("queue", queue_cmd))
    app.add_handler(CommandHandler("status", status_cmd))
    app.add_handler(CommandHandler("lang", lang))
    app.add_handler(CommandHandler("stats", stats_cmd))
    app.add_handler(CommandHandler("export", export_cmd))
    app.add_handler(CommandHandler("logs", logs_cmd))
    app.add_handler(CommandHandler("broadcast", broadcast_cmd))
    app.add_handler(CommandHandler("clearqueue", clearqueue_cmd))
    app.add_handler(CommandHandler("ban", ban_cmd))
    app.add_handler(CommandHandler("unban", unban_cmd))
    app.add_handler(CommandHandler("setlimit", setlimit_cmd))
    app.add_handler(CommandHandler("resetlimit", resetlimit_cmd))
    app.add_handler(CommandHandler("adduser", adduser_cmd))
    app.add_handler(CommandHandler("removeuser", removeuser_cmd))
    app.add_handler(CommandHandler("listusers", listusers_cmd))
    app.add_handler(CallbackQueryHandler(lang_cb, pattern=r"^lang\|"))
    app.add_handler(CallbackQueryHandler(picker_cb, pattern=r"^[qa]\|"))
    app.add_handler(CallbackQueryHandler(search_cb, pattern=r"^s\|"))
    app.add_handler(CallbackQueryHandler(history_cb, pattern=r"^h\|"))
    app.add_handler(CallbackQueryHandler(files_delete_cb, pattern=r"^d\|"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_url))


def main() -> None:
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN missing. Run setup.sh or create bot.env.")
    
    # Initialize DB and run legacy migrations on startup
    db.migrate_json_to_sqlite()
    
    app = Application.builder().token(BOT_TOKEN).post_init(startup_checks).build()
    register_handlers(app)

    webhook_url = f"https://{DOMAIN}/{WEBHOOK_SECRET}"
    app.run_webhook(
        listen="127.0.0.1",
        port=WEBHOOK_PORT,
        url_path=WEBHOOK_SECRET,
        webhook_url=webhook_url,
        secret_token=WEBHOOK_SECRET,
        drop_pending_updates=True,
        stop_signals=(signal.SIGINT, signal.SIGTERM),
    )


if __name__ == "__main__":
    main()
