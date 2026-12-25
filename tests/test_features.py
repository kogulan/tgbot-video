"""Tests for the new features: progress bar, file deletion, cleanup, /mystats."""

import asyncio
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import db  # noqa: E402


class FakeMessage:
    def __init__(self):
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append((text, kwargs))


def use_temp_db(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "DB_FILE", tmp_path / "test.db")
    db.init_db()


def allow_user(monkeypatch):
    monkeypatch.setattr(bot, "is_banned", AsyncMock(return_value=False))
    monkeypatch.setattr(bot, "is_allowed", AsyncMock(return_value=True))


def test_progress_bar_shape():
    assert bot.progress_bar(0) == "░" * 10
    assert bot.progress_bar(50) == "█" * 5 + "░" * 5
    assert bot.progress_bar(100) == "█" * 10


def test_progress_edits_one_message_not_new_messages(monkeypatch):
    """Progress updates should edit one message, once per 10% step."""
    monkeypatch.setattr(db, "get_user_lang_sync", lambda uid: "en")
    edit = MagicMock()
    monkeypatch.setattr(bot, "edit_progress", edit)
    monkeypatch.setattr(bot.asyncio, "run_coroutine_threadsafe", lambda coro, loop: None)
    context = SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()))
    session = bot.Session(sid="x", user_id=42, chat_id=42, url="u")

    hook = bot.progress_hook_factory(session, context, None, 777)
    for downloaded in [50, 150, 160, 250, 1000]:
        hook({"status": "downloading", "downloaded_bytes": downloaded, "total_bytes": 1000})

    # Steps reached: 10%, 20%, 100%. The 15% and 16% updates add nothing.
    assert edit.call_count == 3
    for call in edit.call_args_list:
        assert call.args[2] == 777  # same message id every time
    context.bot.send_message.assert_not_called()


def test_user_can_delete_own_file_only(monkeypatch, tmp_path):
    use_temp_db(monkeypatch, tmp_path)
    allow_user(monkeypatch)
    video = tmp_path / "video.mp4"
    video.write_bytes(b"data")

    asyncio.run(db.add_file(str(video), 42))
    bot.url_refs.clear()
    ref = bot.make_ref(str(video))

    def query(uid):
        return SimpleNamespace(
            data=f"d|{ref}",
            from_user=SimpleNamespace(id=uid),
            answer=AsyncMock(),
            edit_message_text=AsyncMock(),
        )

    # Another user cannot delete it.
    asyncio.run(bot.files_delete_cb(SimpleNamespace(callback_query=query(99)), None))
    assert video.exists()

    # The owner can.
    asyncio.run(bot.files_delete_cb(SimpleNamespace(callback_query=query(42)), None))
    assert not video.exists()
    assert asyncio.run(db.get_user_files(42)) == []


def test_cleanup_removes_old_file_records(monkeypatch, tmp_path):
    use_temp_db(monkeypatch, tmp_path)
    old = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    with db.get_db() as conn:
        conn.execute("INSERT INTO files (path, user_id, at) VALUES (?, ?, ?)", ("/old.mp4", 42, old))
    asyncio.run(bot.cleanup_once(None))
    assert asyncio.run(db.get_user_files(42)) == []


def test_mystats_shows_user_numbers(monkeypatch, tmp_path):
    use_temp_db(monkeypatch, tmp_path)
    allow_user(monkeypatch)
    monkeypatch.setattr(db, "get_user_lang_sync", lambda uid: "en")
    asyncio.run(db.add_stats(42, 2 * 1024**2))

    msg = FakeMessage()
    update = SimpleNamespace(effective_user=SimpleNamespace(id=42), effective_message=msg)
    asyncio.run(bot.mystats_cmd(update, None))

    text = msg.replies[-1][0]
    assert "Downloads: 1" in text
    assert "Data sent: 2.0 MB" in text
