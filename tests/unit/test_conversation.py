import asyncio
from itertools import count
from unittest.mock import AsyncMock

import pytest

from src.core.conversation import ConversationService
from src.core.memory import DuplicateMessage
from src.llm.client import LLMError
from src.storage.db import connect, migrate


_message_ids = count(1)


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "conversation.db"
    con = connect(path)
    migrate(con)
    con.close()
    return path


def service(path, llm, turns=2):
    return ConversationService(path, llm, turns)


def reply(service, user_id, text):
    return asyncio.run(service.reply(user_id, text, f"msg-{next(_message_ids)}"))


def test_reply_and_restart_restore_recent_context(db_path):
    llm = AsyncMock()
    llm.chat_with_context.return_value = "reply"
    first = service(db_path, llm)
    assert reply(first, "u1", "hello") == "reply"
    second = service(db_path, llm)
    reply(second, "u1", "again")
    assert llm.chat_with_context.await_args.args[1] == [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "reply"},
    ]


def test_failure_does_not_write_turn(db_path):
    llm = AsyncMock()
    llm.chat_with_context.side_effect = LLMError("failed")
    with pytest.raises(LLMError):
        reply(service(db_path, llm), "u1", "hello")
    con = connect(db_path)
    try:
        assert con.execute("SELECT count(*) FROM messages").fetchone()[0] == 0
    finally:
        con.close()


def test_clear_survives_restart_without_deleting_messages(db_path):
    llm = AsyncMock()
    llm.chat_with_context.return_value = "reply"
    first = service(db_path, llm)
    reply(first, "u1", "old conversation")
    first.clear("u1")
    reply(service(db_path, llm), "u1", "new conversation")
    history = llm.chat_with_context.await_args.args[1]
    assert len(history) == 1
    assert history[0]["role"] == "system"
    assert "[context_reset]" in history[0]["content"]
    assert "old conversation" not in history[0]["content"]
    con = connect(db_path)
    try:
        assert con.execute("SELECT count(*) FROM messages").fetchone()[0] == 4
    finally:
        con.close()


def test_context_is_bounded_and_user_isolated(db_path):
    llm = AsyncMock()
    llm.chat_with_context.return_value = "ok"
    bot = service(db_path, llm, turns=1)
    reply(bot, "u1", "first")
    reply(bot, "u1", "second")
    reply(bot, "u2", "different user")
    assert llm.chat_with_context.await_args.args[1] == []
    reply(bot, "u1", "third")
    history = llm.chat_with_context.await_args.args[1]
    assert [{"role": "user", "content": "second"}, {"role": "assistant", "content": "ok"}] == history


def test_retrieves_older_matching_message(db_path):
    llm = AsyncMock()
    llm.chat_with_context.return_value = "ok"
    bot = service(db_path, llm, turns=1)
    reply(bot, "u1", "我喜欢吃牛肉面")
    reply(bot, "u1", "聊聊别的")
    reply(bot, "u1", "牛肉面")
    history = llm.chat_with_context.await_args.args[1]
    assert any("我喜欢吃牛肉面" in item["content"] for item in history)


def test_input_and_history_character_limits(db_path):
    llm = AsyncMock()
    llm.chat_with_context.return_value = "ok"
    bot = service(db_path, llm)
    with pytest.raises(ValueError, match="length"):
        asyncio.run(bot.reply("u1", "x" * 4001, "too-long"))
    reply(bot, "u1", "x" * 4000)
    reply(bot, "u1", "y" * 4000)
    reply(bot, "u1", "z")
    assert sum(len(item["content"]) for item in llm.chat_with_context.await_args.args[1]) <= 6000


def test_duplicate_message_id_skips_llm_and_storage(db_path):
    llm = AsyncMock()
    llm.chat_with_context.return_value = "reply"
    bot = service(db_path, llm)
    assert asyncio.run(bot.reply("u1", "hello", "dup-1")) == "reply"
    with pytest.raises(DuplicateMessage):
        asyncio.run(bot.reply("u1", "again", "dup-1"))
    assert llm.chat_with_context.await_count == 1
    con = connect(db_path)
    try:
        assert con.execute("SELECT count(*) FROM messages").fetchone()[0] == 2
    finally:
        con.close()


def test_missing_channel_message_id_is_rejected(db_path):
    llm = AsyncMock()
    bot = service(db_path, llm)
    with pytest.raises(ValueError, match="channel_message_id"):
        asyncio.run(bot.reply("u1", "hello", ""))
    llm.chat_with_context.assert_not_awaited()
    con = connect(db_path)
    try:
        assert con.execute("SELECT count(*) FROM messages").fetchone()[0] == 0
    finally:
        con.close()
