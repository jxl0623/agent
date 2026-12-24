import ast
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3

import pytest

from src.core import self_context
from src.core.conversation import ConversationService, MAX_HISTORY_CHARS
from src.core.metrics import SHANGHAI, utc_text
from src.core.self_context import FOOTER, READING_HINT_MAX_AGE, build_context_with_reading_hint, build_self_context
from src.storage.db import connect, migrate


NOW = datetime(2026, 12, 24, 15, 30, tzinfo=timezone.utc)
HEADER = '[可选分享｜'
TOPIC = '科普与天文'
SUMMARY = '仅据虚构提要记录遥远星系的观测方法，不添加其他结论。'


@pytest.fixture
def db(tmp_path):
    path = tmp_path / 'reading-hint.db'
    with closing(connect(path)) as con:
        migrate(con)
        with con:
            con.execute('INSERT INTO users(qq,created_at) VALUES (?,?)', ('owner', utc_text(NOW)))
    return path


def add_note(db, *, owner='owner', created=None, topic=TOPIC, summary=SUMMARY,
             source='news', linked=True, event_owner=None, event_type='reading', event_source='knowledge'):
    created = utc_text(NOW - timedelta(minutes=10)) if created is None else created
    with closing(connect(db)) as con, con:
        for qq in {owner, event_owner or owner}:
            con.execute('INSERT INTO users(qq,created_at) VALUES (?,?) ON CONFLICT(qq) DO NOTHING', (qq, utc_text(NOW)))
        uid = con.execute('SELECT id FROM users WHERE qq=?', (owner,)).fetchone()[0]
        note_id = con.execute(
            'INSERT INTO knowledge_notes(user_id,topic,summary,created_at,source_type,raw) VALUES (?,?,?,?,?,?)',
            (uid, topic, summary, created, source, '{"url":"https://example.org/private-reading-url-marker"}'),
        ).lastrowid
        if linked:
            event_uid = con.execute('SELECT id FROM users WHERE qq=?', (event_owner or owner,)).fetchone()[0]
            con.execute('INSERT INTO daily_events(user_id,date,type,content,source_type,source_id,ts) VALUES (?,?,?,?,?,?,?)',
                        (event_uid, NOW.astimezone(SHANGHAI).date().isoformat(), event_type,
                         'private-event-content-marker', event_source, note_id, utc_text(NOW)))
        return note_id


def put_state(db, value, *, owner='owner'):
    with closing(connect(db)) as con, con:
        con.execute('INSERT INTO agent_state(user_id,key,value,updated_at) '
                    "SELECT id,'reading_hint_offered',?,? FROM users WHERE qq=? "
                    'ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at',
                    (value, utc_text(NOW - timedelta(hours=1)), owner))


def state(db, owner='owner'):
    with closing(connect(db)) as con:
        row = con.execute('SELECT s.value,s.updated_at FROM agent_state s JOIN users u ON u.id=s.user_id '
                          "WHERE u.qq=? AND s.key='reading_hint_offered'", (owner,)).fetchone()
        return tuple(row) if row else None


def dump(db):
    with closing(connect(db)) as con:
        return list(con.iterdump())


def test_first_hint_is_bounded_and_records_only_id_and_shanghai_day(db):
    note_id = add_note(db)
    text = build_context_with_reading_hint(db, 'owner', NOW)
    assert HEADER in text and TOPIC in text and SUMMARY in text and '（2026-12-24）' in text
    assert text.startswith('[当前上下文') and '2026-12-24 星期四 23:30' in text
    assert '我的资料：尚未同步' in text and text.endswith(FOOTER) and len(text) <= 720
    assert text.index('今天和主人聊天') < text.index(HEADER) < text.index(FOOTER)
    for private in ('note_id', 'https://', 'private-reading-url-marker', 'private-event-content-marker',
                    '引用事件', '事件 #', '（来源：'):
        assert private not in text
    value, updated = state(db)
    assert json.loads(value) == {'note_id': note_id, 'date': '2026-12-24'}
    assert updated == utc_text(NOW)
    before = dump(db), db.read_bytes(), state(db)
    assert HEADER not in build_context_with_reading_hint(db, 'owner', NOW + timedelta(minutes=1))
    assert (dump(db), db.read_bytes(), state(db)) == before


def test_same_note_not_reoffered_next_day_but_new_day_and_new_note_can_be_offered(db):
    first = add_note(db)
    assert HEADER in build_context_with_reading_hint(db, 'owner', NOW)
    next_day = NOW + timedelta(hours=1)
    assert HEADER not in build_context_with_reading_hint(db, 'owner', next_day)
    assert json.loads(state(db)[0]) == {'note_id': first, 'date': '2026-12-24'}
    second = add_note(db, created=utc_text(next_day - timedelta(minutes=1)), summary='新的虚构书评笔记，记录提要提出的问题。')
    text = build_context_with_reading_hint(db, 'owner', next_day)
    assert HEADER in text and '新的虚构书评笔记' in text
    assert json.loads(state(db)[0]) == {'note_id': second, 'date': '2026-12-25'}
    assert state(db)[1] == utc_text(next_day)


def test_new_note_on_same_day_is_not_offered(db):
    add_note(db)
    assert HEADER in build_context_with_reading_hint(db, 'owner', NOW)
    previous = state(db)
    add_note(db, created=utc_text(NOW + timedelta(minutes=1)))
    before = dump(db)
    assert HEADER not in build_context_with_reading_hint(db, 'owner', NOW + timedelta(minutes=2))
    assert state(db) == previous and dump(db) == before


@pytest.mark.parametrize('changes', [
    {'created': utc_text(NOW - timedelta(hours=24, microseconds=1))},
    {'created': utc_text(NOW + timedelta(microseconds=1))},
    {'linked': False}, {'owner': 'other'}, {'source': 'message'},
    {'topic': ''}, {'topic': '   '}, {'topic': None},
    {'summary': ''}, {'summary': '   '}, {'summary': None},
    {'event_owner': 'other'}, {'event_type': 'message'}, {'event_source': 'news'},
])
def test_ineligible_notes_do_not_offer_or_write(db, changes):
    add_note(db, **changes)
    before = dump(db), db.read_bytes()
    assert build_context_with_reading_hint(db, 'owner', NOW) == build_self_context(db, 'owner', NOW)
    assert state(db) is None and (dump(db), db.read_bytes()) == before


def test_exactly_twenty_four_hours_old_is_eligible(db):
    assert READING_HINT_MAX_AGE == timedelta(hours=24)
    add_note(db, created=utc_text(NOW - READING_HINT_MAX_AGE))
    assert HEADER in build_context_with_reading_hint(db, 'owner', NOW)


@pytest.mark.parametrize('value', [
    None, '', '{broken', 'null', '[]', '123', '"state"', '{}',
    '{"note_id":1}', '{"date":"2026-12-24"}',
    '{"note_id":true,"date":"2026-12-24"}',
    '{"note_id":"1","date":"2026-12-24"}',
    '{"note_id":1.0,"date":"2026-12-24"}',
    '{"note_id":1,"date":123}', '{"note_id":1,"date":"20261224"}',
    '{"note_id":1,"date":"2026-02-30"}',
])
def test_malformed_state_is_treated_as_absent_and_replaced(db, value):
    note_id = add_note(db)
    put_state(db, value)
    assert HEADER in build_context_with_reading_hint(db, 'owner', NOW)
    assert json.loads(state(db)[0]) == {'note_id': note_id, 'date': '2026-12-24'}


def test_other_owner_state_does_not_suppress_current_owner(db):
    note_id = add_note(db)
    add_note(db, owner='other')
    put_state(db, json.dumps({'note_id': note_id, 'date': '2026-12-24'}), owner='other')
    previous = state(db, 'other')
    assert HEADER in build_context_with_reading_hint(db, 'owner', NOW)
    assert state(db, 'other') == previous


def test_latest_note_uses_julianday_and_id_tiebreaker(db):
    add_note(db, created='2026-12-24T22:00:00+08:00', summary='较早的虚构阅读摘要。')
    add_note(db, created='2026-12-24T15:00:00Z', summary='同一时刻编号较小的虚构阅读摘要。')
    latest = add_note(db, created='2026-12-24T15:00:00+00:00', summary='同一时刻编号较大的虚构阅读摘要。')
    text = build_context_with_reading_hint(db, 'owner', NOW)
    assert '同一时刻编号较大的' in text and '笔记摘录：「较早的' not in text
    assert json.loads(state(db)[0])['note_id'] == latest


def test_does_not_fall_back_to_older_note_when_latest_is_in_future(db):
    add_note(db)
    add_note(db, created=utc_text(NOW + timedelta(minutes=1)))
    assert HEADER not in build_context_with_reading_hint(db, 'owner', NOW)
    assert state(db) is None


def test_hint_clips_topic_and_summary_with_ellipsis_and_stays_under_160(db):
    add_note(db, topic='科' * 40, summary='读' * 100)
    text = build_context_with_reading_hint(db, 'owner', NOW)
    hint = text[text.index(HEADER):text.index(FOOTER)].strip()
    assert '主题「' + '科' * 15 + '…」' in hint
    assert '笔记摘录：「' + '读' * 59 + '…」' in hint
    assert len(hint) <= 160 and len(text) <= 720


def test_default_budget_keeps_hint_with_about_550_chars_of_base_context(db):
    note_id = add_note(db)
    profile = dict(nickname='虚构昵称', signature='签' * 30, avatar_caption='图' * 60, online=True,
                   synced_at=utc_text(NOW), qzone_name='虚构空间', qzone_description='说明',
                   qzone_posts=[dict(time=utc_text(NOW), content='虚构说说' * 10)])
    with closing(connect(db)) as con, con:
        con.execute("INSERT INTO agent_state(user_id,key,value,updated_at) VALUES (1,'self:profile',?,?)",
                    (json.dumps(profile), utc_text(NOW)))
    base = build_self_context(db, 'owner', NOW)
    assert 540 <= len(base) <= 570
    text = build_context_with_reading_hint(db, 'owner', NOW)
    assert HEADER in text and TOPIC in text and SUMMARY in text
    assert text.replace(text[text.index(HEADER):text.index(FOOTER)], '') == base
    assert 600 < len(text) <= 720
    assert json.loads(state(db)[0]) == {'note_id': note_id, 'date': '2026-12-24'}
    assert state(db)[1] == utc_text(NOW)


def test_hint_is_dropped_before_posts_space_recent_and_core(db):
    add_note(db)
    profile = dict(nickname='虚构昵称', signature='签名', avatar_caption='蓝色图案', online=True,
                   synced_at=utc_text(NOW), qzone_name='虚构空间', qzone_description='说明',
                   qzone_posts=[dict(time=utc_text(NOW), content='虚构说说')])
    with closing(connect(db)) as con, con:
        con.execute("INSERT INTO agent_state(user_id,key,value,updated_at) VALUES (1,'self:profile',?,?)",
                    (json.dumps(profile), utc_text(NOW)))
    base = build_self_context(db, 'owner', NOW, max_chars=1200)
    assert all(label in base for label in ('最近说说', '我的空间', '今天和主人聊天', '昵称：'))
    before = dump(db), db.read_bytes()
    for budget in (len(base), len(base) - 1, 410):
        text = build_context_with_reading_hint(db, 'owner', NOW, max_chars=budget)
        assert text == build_self_context(db, 'owner', NOW, max_chars=budget)
        assert HEADER not in text and len(text) <= budget
        assert text.startswith(base.split('关于我')[0])
        assert all(label in text for label in ('昵称：', '个性签名：', '我的头像画面：', 'QQ 在线：'))
        assert state(db) is None and (dump(db), db.read_bytes()) == before
    full = build_context_with_reading_hint(db, 'owner', NOW, max_chars=1200)
    assert HEADER in full and full.endswith(FOOTER)


@pytest.mark.parametrize('mode', ['connect', 'statement'])
def test_state_write_failure_returns_hint_and_logs_only_exception_type(db, monkeypatch, mode):
    add_note(db)
    logs = []
    monkeypatch.setattr(self_context.logger, 'warning', lambda template, name: logs.append((template, name)))
    if mode == 'connect':
        def fail(*args, **kwargs):
            raise OSError('private-write-error-marker')
        monkeypatch.setattr(self_context, 'connect', fail)
        expected = 'OSError'
    else:
        with closing(connect(db)) as con:
            con.execute("CREATE TRIGGER reject_hint BEFORE INSERT ON agent_state WHEN NEW.key='reading_hint_offered' "
                        "BEGIN SELECT RAISE(ABORT,'private-write-error-marker'); END")
        expected = 'IntegrityError'
    before = dump(db)
    assert HEADER in build_context_with_reading_hint(db, 'owner', NOW)
    assert state(db) is None and dump(db) == before
    assert logs == [('[阅读提示状态写入失败] error_type={}', expected)]
    assert 'private-write-error-marker' not in str(logs) and SUMMARY not in str(logs)


def test_hint_query_failure_falls_back_without_writing_or_logging_content(db, monkeypatch):
    add_note(db)
    with closing(connect(db)) as con:
        con.execute('DROP TABLE daily_events')
    logs = []
    monkeypatch.setattr(self_context.logger, 'warning', lambda template, name: logs.append((template, name)))
    before = dump(db), db.read_bytes()
    assert build_context_with_reading_hint(db, 'owner', NOW) == build_self_context(db, 'owner', NOW)
    assert (dump(db), db.read_bytes()) == before and state(db) is None
    assert logs == [('[阅读提示读取失败] error_type={}', 'OperationalError')]
    assert SUMMARY not in str(logs) and str(db) not in str(logs)


def test_state_transaction_uses_begin_immediate_then_ensures_owner(db, monkeypatch):
    add_note(db)
    statements = []
    real_connect = self_context.connect

    def traced(path):
        con = real_connect(path)
        con.set_trace_callback(statements.append)
        return con

    monkeypatch.setattr(self_context, 'connect', traced)
    assert HEADER in build_context_with_reading_hint(db, 'owner', NOW)
    begin = statements.index('BEGIN IMMEDIATE')
    owner = next(i for i, sql in enumerate(statements) if sql.startswith('INSERT INTO users'))
    offered = next(i for i, sql in enumerate(statements) if sql.startswith('INSERT INTO agent_state'))
    assert begin < owner < offered and statements[-1] == 'COMMIT'


def test_original_builder_is_still_read_only_and_never_reads_hint_state(db, monkeypatch):
    add_note(db)
    put_state(db, '{malformed')
    real_connect = sqlite3.connect
    reads = []

    def traced(*args, **kwargs):
        con = real_connect(*args, **kwargs)
        con.set_trace_callback(reads.append)
        return con

    monkeypatch.setattr(self_context.sqlite3, 'connect', traced)
    before = db.read_bytes()
    text = build_self_context(db, 'owner', NOW)
    assert HEADER not in text and db.read_bytes() == before
    assert all('reading_hint_offered' not in sql for sql in reads)
    assert not any(sql.startswith(('INSERT', 'UPDATE', 'BEGIN')) for sql in reads)


@pytest.mark.parametrize('created', ['invalid-created-time', '2026-12-24T15:00:00'])
def test_invalid_note_timestamp_is_not_offered_or_written(db, monkeypatch, created):
    add_note(db, created=created)
    logs = []
    monkeypatch.setattr(self_context.logger, 'warning', lambda template, name: logs.append((template, name)))
    assert HEADER not in build_context_with_reading_hint(db, 'owner', NOW)
    assert state(db) is None
    assert ('[阅读提示读取失败] error_type={}', 'ValueError') in logs
    assert created not in str(logs)


def test_naive_now_and_impossible_budget_fail_before_state_write(db):
    add_note(db)
    before = dump(db), db.read_bytes()
    for now, budget in ((NOW.replace(tzinfo=None), 600), (NOW, 10)):
        with pytest.raises(ValueError):
            build_context_with_reading_hint(db, 'owner', now, max_chars=budget)
        assert (dump(db), db.read_bytes()) == before and state(db) is None


def test_bot_context_provider_calls_new_builder_and_conversation_injects_it(db):
    tree = ast.parse((Path(__file__).resolve().parents[2] / 'bot_main.py').read_text(encoding='utf-8'))
    call = next(node for node in ast.walk(tree) if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name) and node.func.id == 'ConversationService'
                and any(keyword.arg == 'context_provider' for keyword in node.keywords))
    expression = next(keyword.value for keyword in call.keywords if keyword.arg == 'context_provider')
    provider = eval(compile(ast.Expression(body=expression), '<bot-context-provider>', 'eval'), {
        'DEFAULT_DB': db, 'build_context_with_reading_hint': build_context_with_reading_hint,
    })
    note_id = add_note(db)
    service = ConversationService(db, None, 4, context_provider=provider)
    history = service._history('owner', '固定虚构对话', NOW)
    assert history[0]['role'] == 'system' and HEADER in history[0]['content']
    assert sum(len(item['content']) for item in history) <= MAX_HISTORY_CHARS
    assert json.loads(state(db)[0]) == {'note_id': note_id, 'date': '2026-12-24'}
    assert HEADER not in service._history('owner', '再次对话', NOW)[0]['content']
