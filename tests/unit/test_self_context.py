from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import sqlite3

import pytest

from src.core.metrics import utc_text
from src.core.self_context import build_self_context, FOOTER
from src.storage.db import connect, migrate


NOW = datetime(2026, 12, 24, 3, 35, tzinfo=timezone.utc)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / 'context.db'
    with closing(connect(path)) as con:
        migrate(con)
        with con:
            con.execute('INSERT INTO users(qq,created_at) VALUES (?,?)', ('owner', utc_text(NOW)))
    return path


@pytest.mark.parametrize(('hour','minute','label'), [(4,59,'凌晨'), (5,0,'早上'), (8,0,'上午'),
    (11,35,'上午'), (11,59,'上午'), (12,0,'中午'), (13,59,'中午'), (14,0,'下午'),
    (17,0,'傍晚'), (19,0,'晚上'), (22,59,'晚上'), (23,0,'深夜'), (0,30,'凌晨')])
def test_period_boundaries(db, hour, minute, label):
    local = datetime(2026, 12, 24, hour, minute, tzinfo=timezone(timedelta(hours=8)))
    result = build_self_context(db, 'owner', local)
    assert f'2026-12-24 星期四 {hour:02}:{minute:02}' in result
    assert f'UTC+08:00，{label}）' in result
    assert len(result) <= 600


def test_utc_midnight_and_missing_cache_and_read_only(db):
    before = db.read_bytes()
    result = build_self_context(db, 'owner', NOW.replace(hour=16, minute=30))
    assert '2026-12-25 星期五 00:30' in result
    assert '今天 2026-12-25，昨天 2026-12-24，明天 2026-12-26' in result
    assert '2026-12-25T00:30:00+08:00' in result
    assert '我的资料：尚未同步' in result
    assert result.endswith(FOOTER)
    assert db.read_bytes() == before


def test_profile_recent_activity_isolation_and_no_diary(db):
    profile = dict(nickname='虚构昵称', signature='', avatar_caption='蓝色图形', online=False,
                   synced_at=utc_text(NOW), qzone_name='虚构空间', qzone_description='说明',
                   qzone_posts=[dict(time=utc_text(NOW), content='虚构说说')])
    with closing(connect(db)) as con, con:
        con.execute("INSERT INTO agent_state(user_id,key,value,updated_at) VALUES (1,'self:profile',?,?)",
                    (json.dumps(profile), utc_text(NOW)))
        con.execute("INSERT INTO messages(user_id,role,content,ts) VALUES (1,'user','过去',?)",
                    (utc_text(NOW - timedelta(minutes=33)),))
        con.execute("INSERT INTO messages(user_id,role,content,ts) VALUES (1,'user','未来',?)",
                    (utc_text(NOW + timedelta(seconds=1)),))
        con.execute('INSERT INTO daily_metrics(date,user_id,user_messages,bot_messages) VALUES (?,1,3,2)', ('2026-12-24',))
        con.execute('INSERT INTO knowledge_notes(user_id,topic,created_at) VALUES (1,?,?)', ('Agent', utc_text(NOW)))
        con.execute('INSERT INTO diaries(user_id,date,content) VALUES (1,?,?)', ('2026-12-24', 'private-diary-marker'))
    result = build_self_context(db, 'owner', NOW)
    for value in ['虚构昵称', '个性签名：未设置', '蓝色图形', '离线', '虚构空间', '虚构说说', '用户 3 条 / 我 2 条', '距今33分钟', 'Agent（2026-12-24）']:
        assert value in result
    assert 'private-diary-marker' not in result
    other = build_self_context(db, 'other', NOW)
    assert '虚构昵称' not in other and '尚未同步' in other


def test_truncation_drops_posts_before_activity_and_preserves_time_and_core(db):
    profile = dict(nickname='名' * 100, signature='签' * 100, avatar_caption='图' * 150,
                   online=True, synced_at=utc_text(NOW), qzone_name='空间', qzone_description='说明',
                   qzone_posts=[dict(time=utc_text(NOW), content='说' * 300) for _ in range(2)])
    with closing(connect(db)) as con, con:
        con.execute("INSERT INTO agent_state(user_id,key,value,updated_at) VALUES (1,'self:profile',?,?)",
                    (json.dumps(profile), utc_text(NOW)))
    large = build_self_context(db, 'owner', NOW, max_chars=1000)
    core_only = large.split('关于我', 1)[0]
    smaller = build_self_context(db, 'owner', NOW, max_chars=len(large) - 180)
    assert '最近说说' not in smaller
    assert '今天和主人聊天' in smaller
    bounded = build_self_context(db, 'owner', NOW)
    assert len(bounded) <= 600 and bounded.startswith(core_only)
    for label in ['昵称：', '个性签名：', '我的头像画面：', 'QQ 在线：']:
        assert label in bounded
    assert '…' in bounded


def test_database_failure_keeps_time_and_logs_only_type(tmp_path, monkeypatch):
    from src.core import self_context
    logs = []
    monkeypatch.setattr(self_context.logger, 'warning', lambda fmt, name: logs.append((fmt, name)))
    path = tmp_path / 'missing.db'
    result = build_self_context(path, 'owner', NOW)
    assert '2026-12-24 星期四 11:35' in result and '上午' in result
    assert not path.exists()
    assert logs[0][1] == 'OperationalError'
    assert str(path) not in str(logs)


def test_naive_time_is_rejected_before_read(db):
    with pytest.raises(ValueError):
        build_self_context(db, 'owner', NOW.replace(tzinfo=None))



def test_last_user_message_excludes_future_at_microsecond_precision(db):
    with closing(connect(db)) as con, con:
        con.execute("INSERT INTO messages(user_id,role,content,ts) VALUES (1,'user','past',?)",
                    (utc_text(NOW - timedelta(minutes=1)),))
        con.execute("INSERT INTO messages(user_id,role,content,ts) VALUES (1,'user','future',?)",
                    (utc_text(NOW + timedelta(microseconds=1)),))
    result = build_self_context(db, 'owner', NOW)
    assert '距今1分钟' in result


def test_unknown_avatar_and_online_and_long_fields_keep_labels(db):
    profile = dict(nickname='名' * 100, signature='签' * 100, avatar_caption=None,
                   online=None, synced_at=utc_text(NOW), qzone_posts=[])
    with closing(connect(db)) as con, con:
        con.execute("INSERT INTO agent_state(user_id,key,value,updated_at) VALUES (1,'self:profile',?,?)",
                    (json.dumps(profile), utc_text(NOW)))
    normal = build_self_context(db, 'owner', NOW)
    assert '暂时没有头像描述' in normal and 'QQ 在线：未知' in normal
    compact = build_self_context(db, 'owner', NOW, max_chars=410)
    assert len(compact) <= 410
    for label in ['昵称：', '个性签名：', '我的头像画面：', 'QQ 在线：']:
        assert label in compact
    assert normal.split('关于我')[0] == compact.split('关于我')[0]


def test_budget_smaller_than_complete_time_is_rejected_without_writing(db):
    before = db.read_bytes()
    with pytest.raises(ValueError, match='complete time block'):
        build_self_context(db, 'owner', NOW, max_chars=10)
    assert db.read_bytes() == before


def test_space_is_removed_before_activity_and_core_is_last(db):
    profile = dict(nickname='名' * 100, signature='签' * 100, avatar_caption='图' * 150,
                   online=True, synced_at=utc_text(NOW), qzone_name='空间', qzone_description='说明',
                   qzone_posts=[dict(time=utc_text(NOW), content='说' * 300) for _ in range(2)])
    with closing(connect(db)) as con, con:
        con.execute("INSERT INTO agent_state(user_id,key,value,updated_at) VALUES (1,'self:profile',?,?)",
                    (json.dumps(profile), utc_text(NOW)))
    large = build_self_context(db, 'owner', NOW, max_chars=1000)
    post_lines = [line for line in large.splitlines() if '最近说说' in line]
    no_posts_budget = len(large) - sum(len(line) + 1 for line in post_lines)
    no_posts = build_self_context(db, 'owner', NOW, max_chars=no_posts_budget)
    assert '最近说说' not in no_posts and '我的空间：' in no_posts
    assert '今天和主人聊天' in no_posts
    no_space = build_self_context(db, 'owner', NOW, max_chars=no_posts_budget - 1)
    assert '我的空间：' not in no_space and '今天和主人聊天' in no_space
    time_block = large.split('关于我')[0]
    for limit in (no_posts_budget, no_posts_budget - 1, 600, 410):
        result = build_self_context(db, 'owner', NOW, max_chars=limit)
        assert len(result) <= limit and result.startswith(time_block)
        for label in ('昵称：', '个性签名：', '我的头像画面：', 'QQ 在线：'):
            assert label in result
    assert '…' in build_self_context(db, 'owner', NOW, max_chars=410)


def test_diary_mood_is_never_injected(db):
    with closing(connect(db)) as con, con:
        con.execute("INSERT INTO diaries(user_id,date,content,mood) VALUES (1,'2026-12-24',?,?)",
                    ('private-diary-content-marker', 'private-mood-marker'))
    before = db.read_bytes()
    result = build_self_context(db, 'owner', NOW)
    assert 'private-diary-content-marker' not in result
    assert 'private-mood-marker' not in result
    assert db.read_bytes() == before
