"""Daily metrics are local-date based and commit with their source actions."""

import asyncio
from datetime import datetime
import sqlite3
from unittest.mock import AsyncMock

import pytest

from src.core.conversation import ConversationService
from src.core.memory import DuplicateMessage, MemoryStore
from src.core.metrics import MetricsStore
from src.core.status import StatusService
from src.storage.db import connect, migrate


@pytest.fixture
def metrics_db(tmp_path):
    path = tmp_path / "metrics.db"
    con = connect(path)
    migrate(con)
    yield path, con
    con.close()


def at(text="2026-11-25T04:00:00+00:00"):
    return datetime.fromisoformat(text)


def counters(con, user="owner", day="2026-11-25"):
    row = con.execute(
        "SELECT d.user_messages,d.bot_messages,d.commands FROM daily_metrics d "
        "JOIN users u ON u.id=d.user_id WHERE u.qq=? AND d.date=?", (user, day),
    ).fetchone()
    return tuple(row) if row else None


def bot(path, now=None, llm=None):
    return ConversationService(path, llm or AsyncMock(), 4, clock=lambda: now or at())


def test_message_metrics_are_per_user_and_role(metrics_db):
    _, con = metrics_db
    store = MemoryStore(con)
    store.add_turn("owner", "body", "reply", at(), channel_message_id="pair")
    store.add_message("owner", "user", "next", at(), channel_message_id="next")
    store.add_message("owner", "system", "notice", at())
    store.add_turn("other", "body", "reply", at(), channel_message_id="other")
    assert counters(con) == (2, 1, 0)
    assert counters(con, "other") == (1, 1, 0)
    with pytest.raises(DuplicateMessage):
        store.add_turn("owner", "body", "reply", at(), channel_message_id="pair")
    assert counters(con) == (2, 1, 0)


def test_message_refresh_is_repeatable_and_preserves_other_metrics(metrics_db):
    _, con = metrics_db
    MemoryStore(con).add_turn("owner", "body", "reply", at(), channel_message_id="pair")
    with con:
        con.execute("UPDATE daily_metrics SET commands=3, proactive_sent=2")
        MetricsStore(con).refresh_messages("owner", at())
        MetricsStore(con).refresh_messages("owner", at())
    assert counters(con) == (1, 1, 3)
    assert con.execute("SELECT proactive_sent FROM daily_metrics").fetchone()[0] == 2


def test_existing_day_messages_are_included_without_historical_backfill(metrics_db):
    _, con = metrics_db
    with con:
        con.execute("INSERT INTO users(qq, created_at) VALUES ('owner', '2026-11-24T00:00:00Z')")
        con.execute("INSERT INTO messages(user_id,role,content,ts) VALUES (1,'user','old','2026-11-25T00:00:00Z')")
        con.execute("INSERT INTO messages(user_id,role,content,ts) VALUES (1,'user','yesterday','2026-11-24T00:00:00Z')")
    MemoryStore(con).add_turn("owner", "body", "reply", at(), channel_message_id="new")
    assert counters(con) == (2, 1, 0)
    assert counters(con, day="2026-11-24") is None


def test_injected_clock_splits_messages_and_commands_at_shanghai_midnight(metrics_db):
    path, con = metrics_db
    llm = AsyncMock()
    llm.chat_with_context.return_value = "reply"
    for index, now in enumerate([at("2026-11-24T15:59:59.999999+00:00"), at("2026-11-24T16:00:00+00:00")]):
        service = bot(path, now, llm)
        asyncio.run(service.reply("owner", "body", f"message-{index}"))
        assert service.apply_command("owner", "/help", f"command-{index}")
    assert counters(con, day="2026-11-24") == (1, 1, 1)
    assert counters(con) == (1, 1, 1)


def test_command_duplicate_survives_restart_and_date_change(metrics_db):
    path, con = metrics_db
    assert bot(path).apply_command("owner", "/help", "command")
    tomorrow = bot(path, at("2026-11-26T04:00:00+00:00"))
    assert not tomorrow.apply_command("owner", "/help", "command")
    assert counters(con) == (0, 0, 1)
    assert counters(con, day="2026-11-26") is None
    assert con.execute("SELECT count(*) FROM messages").fetchone()[0] == 0


def test_command_and_message_failure_roll_back_all_data(metrics_db):
    path, con = metrics_db
    with con:
        con.execute("CREATE TRIGGER fail_metrics BEFORE INSERT ON daily_metrics BEGIN SELECT RAISE(ABORT, 'metrics failure'); END")
    with pytest.raises(sqlite3.IntegrityError, match="metrics failure"):
        MemoryStore(con).add_turn("owner", "body", "reply", at(), channel_message_id="failure")
    with pytest.raises(sqlite3.IntegrityError, match="metrics failure"):
        bot(path).apply_command("owner", "/clear", "command-failure")
    for table in ("users", "messages", "agent_state", "daily_metrics"):
        assert con.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


def test_repeated_clear_does_not_clear_new_messages(metrics_db):
    path, con = metrics_db
    service = bot(path)
    assert service.apply_command("owner", "/clear", "clear")
    MemoryStore(con).add_turn("owner", "body", "reply", at(), channel_message_id="new")
    assert not service.apply_command("owner", "/clear", "clear")
    cutoff = con.execute("SELECT value FROM agent_state WHERE key='conversation_clear_after'").fetchone()[0]
    assert cutoff == "0"
    assert counters(con) == (1, 1, 1)


def test_failed_llm_does_not_write_metrics(metrics_db):
    path, con = metrics_db
    llm = AsyncMock()
    llm.chat_with_context.side_effect = RuntimeError("offline failure")
    with pytest.raises(RuntimeError, match="offline failure"):
        asyncio.run(bot(path, llm=llm).reply("owner", "body", "failure"))
    assert con.execute("SELECT count(*) FROM daily_metrics").fetchone()[0] == 0


def test_status_reads_commands_without_counting_direct_queries(metrics_db):
    path, con = metrics_db
    assert bot(path).apply_command("owner", "/status", "status")
    status = StatusService(path, clock=lambda: at())
    before = list(con.iterdump())
    assert status.snapshot("owner").today_commands == 1
    assert "今日命令计数：1" in status.render("owner")
    assert list(con.iterdump()) == before
    assert StatusService(path, clock=lambda: at("2026-11-26T04:00:00+00:00")).snapshot("owner").today_commands == 0


@pytest.mark.parametrize("command", ["/help", "/帮助", "/clear", "/status"])
def test_invalid_command_ids_never_write(metrics_db, command):
    path, con = metrics_db
    with pytest.raises(ValueError, match="channel_message_id"):
        bot(path).apply_command("owner", command, "")
    with pytest.raises(ValueError, match="timezone"):
        bot(path, datetime(2026, 11, 25)).apply_command("owner", command, "id")
    assert con.execute("SELECT count(*) FROM daily_metrics").fetchone()[0] == 0


def test_concurrent_command_duplicate_is_counted_once(metrics_db):
    from concurrent.futures import ThreadPoolExecutor
    path, con = metrics_db
    def run(_):
        return bot(path).apply_command("owner", "/help", "concurrent")
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(run, range(2))) == [False, True]
    assert counters(con) == (0, 0, 1)


def test_command_receipts_are_channel_scoped_and_block_chat_replays(metrics_db):
    path, con = metrics_db
    service = bot(path)
    assert service.apply_command("owner", "/help", "same", channel="qq")
    assert service.apply_command("owner", "/help", "same", channel="test")
    with pytest.raises(DuplicateMessage):
        asyncio.run(service.reply("owner", "body", "same"))
    service.llm.chat_with_context.assert_not_awaited()
    MemoryStore(con).add_turn("owner", "body", "reply", at(), channel_message_id="chat")
    assert not service.apply_command("owner", "/clear", "chat")
    assert counters(con) == (1, 1, 2)


def test_clear_failure_rolls_back_command_receipt_and_counter(metrics_db):
    path, con = metrics_db
    MemoryStore(con).add_turn("owner", "body", "reply", at(), channel_message_id="before")
    with con:
        con.execute("CREATE TRIGGER fail_clear BEFORE INSERT ON agent_state "
                    "WHEN NEW.key='conversation_clear_after' BEGIN SELECT RAISE(ABORT, 'clear failure'); END")
    with pytest.raises(sqlite3.IntegrityError, match="clear failure"):
        bot(path).apply_command("owner", "/clear", "clear-failure")
    assert counters(con) == (1, 1, 0)
    assert con.execute("SELECT count(*) FROM agent_state").fetchone()[0] == 0
    with con:
        con.execute("DROP TRIGGER fail_clear")
    assert bot(path).apply_command("owner", "/clear", "clear-failure")
    assert counters(con) == (1, 1, 1)


def test_command_counts_are_isolated_between_users(metrics_db):
    path, con = metrics_db
    assert bot(path).apply_command("owner", "/help", "owner-command")
    assert bot(path).apply_command("other", "/help", "other-command")
    assert bot(path).apply_command("other", "/clear", "other-clear")
    assert counters(con) == (0, 0, 1)
    assert counters(con, "other") == (0, 0, 2)
    assert StatusService(path, clock=lambda: at()).snapshot("owner").today_commands == 1
