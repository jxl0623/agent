"""Status queries use temporary databases and an injected clock."""

from datetime import date, datetime, timezone
from unittest.mock import Mock

import pytest

from src.core.conversation import ConversationService
from src.core.memory import MemoryStore
from src.core.status import StatusService
from src.storage.db import connect, migrate


@pytest.fixture
def status_db(tmp_path):
    path = tmp_path / "status.db"
    con = connect(path)
    migrate(con)
    yield path, con
    con.close()


def service(path, now="2026-11-25T04:00:00+00:00"):
    return StatusService(path, clock=lambda: datetime.fromisoformat(now))


def test_empty_status_does_not_create_user_or_metrics(status_db):
    path, con = status_db
    before = list(con.iterdump())
    status = service(path).snapshot("owner")
    assert status.total_messages == 0
    assert status.last_conversation_at is None
    assert status.local_date == date(2026, 11, 25)
    assert status.today_user_messages == status.today_bot_messages == 0
    text = service(path).render("owner")
    assert "最后对话：暂无" in text
    assert "今日命令计数：0" in text
    assert "业务调度：未启用" in text
    assert "outbox：未启用" in text
    assert list(con.iterdump()) == before


def test_status_counts_are_isolated_and_exclude_system_from_last_conversation(status_db):
    path, con = status_db
    store = MemoryStore(con)
    timestamp = datetime(2026, 11, 25, 2, tzinfo=timezone.utc)
    store.add_turn("owner", "secret-user-body", "secret-bot-body", timestamp, channel_message_id="owner-1")
    store.add_turn("other", "other-body", "other-reply", timestamp, channel_message_id="other-1")
    store.add_message("owner", "system", "internal-body", datetime(2026, 11, 25, 3, tzinfo=timezone.utc))
    status = service(path).snapshot("owner")
    assert status.total_messages == 3
    assert status.last_conversation_at == timestamp
    assert status.today_user_messages == status.today_bot_messages == 1
    text = service(path).render("owner")
    assert "消息总数：3" in text
    assert "2026-11-25 10:00:00" in text
    assert "今日（2026-11-25，Asia/Shanghai）：用户 1 条，助手 1 条" in text
    for private in ("secret-user-body", "secret-bot-body", "other-body", "internal-body", "owner"):
        assert private not in text


@pytest.mark.parametrize("now, expected", [
    ("2026-11-24T15:59:59+00:00", (1, 1)),
    ("2026-11-24T16:00:00+00:00", (1, 2)),
    ("2026-11-25T16:00:00+00:00", (0, 1)),
])
def test_shanghai_day_uses_half_open_boundaries(status_db, now, expected):
    path, con = status_db
    store = MemoryStore(con)
    for index, (role, ts) in enumerate([
        ("user", "2026-11-24T15:59:59.999999+00:00"),
        ("assistant", "2026-11-24T15:59:59.999999+00:00"),
        ("user", "2026-11-24T16:00:00+00:00"),
        ("assistant", "2026-11-25T15:59:59.999999+00:00"),
        ("assistant", "2026-11-25T16:00:00+00:00"),
        ("assistant", "2026-11-25T01:00:00+00:00"),
    ]):
        store.add_message("owner", role, "body", datetime.fromisoformat(ts), channel_message_id=f"boundary-{index}")
    status = service(path, now).snapshot("owner")
    assert (status.today_user_messages, status.today_bot_messages) == expected


def test_clear_does_not_reduce_status_totals(status_db):
    path, con = status_db
    MemoryStore(con).add_turn("owner", "body", "reply", datetime(2026, 11, 25, tzinfo=timezone.utc), channel_message_id="clear-1")
    before = service(path).snapshot("owner")
    ConversationService(path, Mock(), 4).clear("owner")
    assert service(path).snapshot("owner") == before


def test_status_rejects_naive_clock(status_db):
    path, _ = status_db
    with pytest.raises(ValueError, match="timezone"):
        StatusService(path, clock=lambda: datetime(2026, 11, 25)).snapshot("owner")

def test_empty_status_includes_zero_monitoring_lines(status_db):
    path, _ = status_db
    status = service(path).snapshot('owner')
    assert status.today_llm_calls == 0
    assert status.today_prompt_tokens == status.today_completion_tokens == 0
    assert status.outbox_pending == status.outbox_sending == status.outbox_failed == 0
    assert status.failed_jobs_24h == status.running_jobs == 0
    assert status.latest_backup_date is None
    text = service(path).render('owner')
    assert '今日 LLM：调用 0 次，提示 0 / 补全 0 tokens' in text
    assert 'outbox 队列：待发 0 / 发送中 0 / 失败 0' in text
    assert '任务（近 24 小时）：失败 0 / 运行中 0' in text
    assert '最近备份：暂无' in text


def test_status_monitoring_counts_are_read_only_and_do_not_leak_content(status_db):
    path, con = status_db
    con.executemany(
        'INSERT INTO llm_usage(ts,date,kind,task,model,prompt_tokens,completion_tokens,total_tokens,latency_ms) '
        'VALUES (?,?,?,?,?,?,?,?,?)',
        [
            ('t', '2026-11-25', 'chat', None, 'private-model-name', 10, 4, 14, 5),
            ('t', '2026-11-25', 'json', 'private-task', 'm', None, 3, None, None),
            ('t', '2026-11-24', 'vision', None, 'm', 99, 99, 198, 5),
        ],
    )
    con.execute("INSERT INTO users(qq,created_at) VALUES ('owner','t')")
    for status in ('pending', 'sending', 'failed', 'sent'):
        con.execute(
            'INSERT INTO outbox(user_id,kind,payload,due_at,status,idem_key) VALUES (1,?,?,?,?,?)',
            ('share', '{"text":"private-outbox-body"}', 't', status, status),
        )
    con.executemany(
        'INSERT INTO job_runs(job,run_date,status,started_at,finished_at,error) VALUES (?,?,?,?,?,?)',
        [
            ('failed-new', '2026-11-25', 'failed', '2026-11-25T03:00:00.000000Z', 't', 'PrivateError'),
            ('failed-old', '2026-11-24', 'failed', '2026-11-24T03:00:00.000000Z', 't', 'OldError'),
            ('running', '2026-11-25', 'running', '2026-11-25T02:00:00.000000Z', None, None),
            ('daily_backup', '2026-11-24', 'success', 't', 't', None),
            ('daily_backup', '2026-11-25', 'success', 't', 't', None),
        ],
    )
    con.commit()
    before = list(con.iterdump())
    status = service(path).snapshot('owner')
    assert (status.today_llm_calls, status.today_prompt_tokens, status.today_completion_tokens) == (2, 10, 7)
    assert (status.outbox_pending, status.outbox_sending, status.outbox_failed) == (1, 1, 1)
    assert (status.failed_jobs_24h, status.running_jobs) == (1, 1)
    assert status.latest_backup_date == date(2026, 11, 25)
    text = service(path).render('owner')
    assert '最近备份：2026-11-25' in text
    for private in ('private-model-name', 'private-task', 'private-outbox-body', 'PrivateError'):
        assert private not in text
    assert list(con.iterdump()) == before
