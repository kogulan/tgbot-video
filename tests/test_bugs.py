"""Tests that reproduce known bugs. They should FAIL before the fixes."""

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import db  # noqa: E402


class FakeMessage:
    def __init__(self):
        self.edits = []
        self.replies = []
        self.text = ""

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))
        sent = FakeMessage()
        sent.edits = self.edits
        return sent

    async def edit_text(self, text, **kwargs):
        self.edits.append((text, kwargs))


def make_update(user_id=42, text="https://youtu.be/abc"):
    msg = FakeMessage()
    msg.text = text
    return SimpleNamespace(
        effective_user=SimpleNamespace(id=user_id),
        effective_chat=SimpleNamespace(id=user_id),
        effective_message=msg,
        update_id=1,
    ), msg


def test_pasted_link_does_not_crash_on_rate_check(monkeypatch):
    """BUG: prepare_picker calls check_rate() without await, so unpacking fails."""
    monkeypatch.setattr(db, "check_rate", AsyncMock(return_value=(True, 0)))
    monkeypatch.setattr(bot, "is_admin", AsyncMock(return_value=False))
    monkeypatch.setattr(db, "get_user_lang_sync", lambda uid: "en")
    monkeypatch.setattr(bot, "extract_info_sync", lambda url, download=False, extra=None: {"title": "t", "formats": []})
    update, msg = make_update()
    asyncio.run(bot.prepare_picker(update, None, "https://youtu.be/abc", "video"))
    assert msg.edits, "bot never answered the link"


def test_lang_button_saves_without_error(monkeypatch):
    """BUG: lang_cb uses load_json/save_json/LANG_FILE, which bot.py never defines."""
    saved = {}
    monkeypatch.setattr(db, "set_user_lang_sync", lambda uid, lang: saved.update({uid: lang}))
    query = SimpleNamespace(
        data="lang|ta",
        from_user=SimpleNamespace(id=42),
        answer=AsyncMock(),
        edit_message_text=AsyncMock(),
    )
    update = SimpleNamespace(callback_query=query)
    asyncio.run(bot.lang_cb(update, None))
    query.edit_message_text.assert_awaited()
    assert saved.get(42) == "ta"


def test_history_button_data_fits_telegram_limit(monkeypatch):
    """BUG: Telegram allows at most 64 bytes of callback_data; full URLs are longer."""
    long_url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PLabcdefghijklmnop&index=3&t=120s"
    monkeypatch.setattr(db, "get_history", AsyncMock(return_value=[{"url": long_url, "title": "x", "at": "now"}]))
    monkeypatch.setattr(bot, "is_banned", AsyncMock(return_value=False))
    monkeypatch.setattr(bot, "is_allowed", AsyncMock(return_value=True))
    update, msg = make_update()
    asyncio.run(bot.history_cmd(update, None))
    markup = msg.replies[-1][1]["reply_markup"]
    data = markup.inline_keyboard[0][0].callback_data
    assert len(data.encode()) <= 64, f"callback_data is {len(data.encode())} bytes"


def test_nginx_https_block_forwards_api_logs():
    """BUG: the live log panel calls /api/logs, but Nginx does not forward it."""
    setup_text = (ROOT / "setup.sh").read_text(encoding="utf-8")
    https_block = setup_text.split("write_nginx_https() {")[1].split("run_certbot()")[0]
    assert "location /api/logs" in https_block
