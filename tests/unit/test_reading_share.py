import asyncio
from contextlib import closing
from datetime import datetime, timedelta
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from src.core.metrics import SHANGHAI, utc_text
from src.core.outbox import SOCIAL_KINDS, OutboxPolicy, OutboxService, count_reading_shares
from src.core.reading_share import (
    READING_SHARE_MAX_AGE, ReadingShareMessage, compose_reading_share, find_shareable_note,
)
from src.jobs.reading_share import ReadingShareJob
from src.providers.llm import JsonLLMProvider, StructuredOutputError
from src.storage.db import connect, migrate


NOW = datetime(2026, 12, 24, 20, tzinfo=SHANGHAI)
QUOTE = '虚构提要介绍星系观测方法'
MESSAGE = f'科普与天文这条挺有意思，提要写到「{QUOTE}」。我只看了 RSS/Atom 提要，没读全文。'
RAW = dict(title='虚构标题', source='虚构提要源', summary=QUOTE + '，未提供进一步结论。',
           url='https://example.org/fictional-reading')


@pytest.fixture
def box(tmp_path):
    path = tmp_path / 'share.db'
    with closing(connect(path)) as con:
        migrate(con)
    return OutboxService(path, AsyncMock(), clock=lambda: NOW)


def note(box, *, owner='owner', created=None, raw=None, topic='科普与天文', summary='虚构内部笔记',
         source='news', linked=True, event_owner=None, event_type='reading', event_source='knowledge'):
    with closing(connect(box.db_path)) as con, con:
        for qq in {owner, event_owner or owner}:
            con.execute('INSERT INTO users(qq,created_at) VALUES (?,?) ON CONFLICT(qq) DO NOTHING',
                        (qq, utc_text(NOW)))
        uid = con.execute('SELECT id FROM users WHERE qq=?', (owner,)).fetchone()[0]
        ident = con.execute(
            'INSERT INTO knowledge_notes(user_id,topic,summary,created_at,source_type,raw) VALUES (?,?,?,?,?,?)',
            (uid, topic, summary, utc_text(NOW - timedelta(hours=1)) if created is None else created,
             source, json.dumps(RAW, ensure_ascii=False) if raw is None else raw),
        ).lastrowid
        if linked:
            event_uid = con.execute('SELECT id FROM users WHERE qq=?', (event_owner or owner,)).fetchone()[0]
            con.execute('INSERT INTO daily_events(user_id,date,type,content,source_type,source_id,ts) VALUES (?,?,?,?,?,?,?)',
                        (event_uid, NOW.date().isoformat(), event_type, '虚构阅读事件', event_source, ident, utc_text(NOW)))
        return ident


def rows(box, table='outbox'):
    with closing(connect(box.db_path)) as con:
        return [dict(row) for row in con.execute(f'SELECT * FROM {table} ORDER BY rowid')]


def snapshot(box):
    with closing(connect(box.db_path)) as con:
        return list(con.iterdump()), box.db_path.read_bytes()


def sent(box, at, *, owner='owner', kind='reading_share', status='sent'):
    ident = box.enqueue(owner, kind, {'text': '虚构外发记录'}, NOW, f'history-{len(rows(box))}')
    with closing(connect(box.db_path)) as con, con:
        con.execute('UPDATE outbox SET status=?,sent_at=? WHERE id=?', (status, at, ident))
    return ident


def provider(*outputs):
    responses = [item if isinstance(item, Exception) else SimpleNamespace(choices=[
        SimpleNamespace(message=SimpleNamespace(content=json.dumps(item, ensure_ascii=False)))
    ]) for item in outputs]
    create = AsyncMock(side_effect=responses)
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    client.with_options = lambda **kwargs: client
    return JsonLLMProvider(client, 'offline-model'), create


def job(box, llm, **kwargs):
    return ReadingShareJob(box.db_path, 'owner', llm, box, enabled=True, clock=lambda: NOW, **kwargs)


def test_latest_note_is_read_only_and_returns_only_required_fields(box):
    note(box, created=utc_text(NOW - timedelta(hours=2)))
    latest = note(box)
    note(box, owner='other', created=utc_text(NOW))
    before = snapshot(box)
    found = find_shareable_note(box.db_path, 'owner', NOW)
    assert found == dict(id=latest, topic='科普与天文', note_summary='虚构内部笔记', title=RAW['title'],
                        source=RAW['source'], excerpt=RAW['summary'], url=RAW['url'],
                        created_at=NOW - timedelta(hours=1))
    assert snapshot(box) == before


@pytest.mark.parametrize('changes', [
    {'owner': 'other'}, {'source': 'message'}, {'linked': False}, {'event_owner': 'other'},
    {'event_type': 'message'}, {'event_source': 'news'}, {'topic': ''}, {'topic': '  '}, {'topic': None},
    {'summary': ''}, {'summary': '  '}, {'summary': None},
    {'created': utc_text(NOW - timedelta(days=7, seconds=1))}, {'created': utc_text(NOW + timedelta(seconds=1))},
    {'created': 'invalid-time'}, {'created': '2026-12-24T19:00:00'},
    {'raw': '{broken'}, {'raw': '[]'}, {'raw': 'null'}, {'raw': '{}'},
    *[{'raw': json.dumps({**RAW, key: value})} for key in RAW for value in ('', '  ', None, False)],
    {'raw': json.dumps({**RAW, 'url': 'file:///private'})},
    {'raw': json.dumps({**RAW, 'url': 'ftp://example.org/article'})},
])
def test_ineligible_note_is_not_shared_or_written(box, changes):
    note(box, **changes)
    before = snapshot(box)
    assert find_shareable_note(box.db_path, 'owner', NOW) is None
    assert snapshot(box) == before


def test_seven_day_note_boundary_and_julianday_tiebreaker(box):
    assert READING_SHARE_MAX_AGE == timedelta(days=7)
    first = note(box, created=utc_text(NOW - READING_SHARE_MAX_AGE))
    assert find_shareable_note(box.db_path, 'owner', NOW)['id'] == first
    note(box, created='2026-12-24T10:00:00Z')
    latest = note(box, created='2026-12-24T18:00:00+08:00')
    assert find_shareable_note(box.db_path, 'owner', NOW)['id'] == latest


@pytest.mark.parametrize('status', ['pending', 'sending', 'sent', 'failed', 'missed', 'skipped', 'cancelled'])
def test_any_existing_outbox_status_blocks_latest_without_older_fallback(box, status):
    note(box, created=utc_text(NOW - timedelta(hours=2)))
    latest = note(box)
    ident = box.enqueue('owner', 'reading_share', {'text': MESSAGE}, NOW, str(latest))
    with closing(connect(box.db_path)) as con, con:
        con.execute('UPDATE outbox SET status=? WHERE id=?', (status, ident))
    assert find_shareable_note(box.db_path, 'owner', NOW) is None


@pytest.mark.parametrize('changes', [{'created': utc_text(NOW + timedelta(seconds=1))}, {'raw': '{}'}])
def test_invalid_latest_note_does_not_fall_back(box, changes):
    note(box, created=utc_text(NOW - timedelta(hours=2)))
    note(box, **changes)
    assert find_shareable_note(box.db_path, 'owner', NOW) is None


def test_other_owner_outbox_does_not_hide_note(box):
    latest = note(box)
    box.enqueue('other', 'reading_share', {'text': MESSAGE}, NOW, str(latest))
    assert find_shareable_note(box.db_path, 'owner', NOW)['id'] == latest


@pytest.mark.parametrize('update', [
    {'message': '短'}, {'message': '字' * 301}, {'message': ' ' * 30}, {'message': '字 ' * 19},
    {'message': False}, {'message': 123}, {'source_quote': ''}, {'source_quote': '   '},
    {'source_quote': '字' * 201}, {'source_quote': False}, {'source_quote': 123}, {'unexpected': 'field'},
    *[{'message': MESSAGE + label} for label in ('引用事件 #1', '事件 #2', '事件  #  3', '回忆问题（事件 #1）',
                                              '（来源：message）', 'http://example.org', 'https://example.org')],
])
def test_message_schema_rejects_invalid_fields(update):
    with pytest.raises(ValidationError):
        ReadingShareMessage.model_validate(dict(message=MESSAGE, source_quote=QUOTE) | update)


@pytest.mark.parametrize('size', [20, 300])
def test_message_schema_accepts_length_boundaries(size):
    assert ReadingShareMessage(message='字' * size, source_quote='字').message == '字' * size


def test_compose_only_supplies_selected_fields_and_safety_rules(box):
    note(box)
    found = find_shareable_note(box.db_path, 'owner', NOW)
    found['unused_private_field'] = 'other-note-private-marker'
    llm, create = provider(dict(message=MESSAGE, source_quote=QUOTE))
    result = asyncio.run(compose_reading_share(found, llm))
    assert result.message == MESSAGE and create.await_count == 1
    args = create.await_args.kwargs
    prompt = args['messages'][1]['content'].split('\nJSON schema：')[0]
    payload = json.loads(prompt.split('\n', 1)[1])
    assert payload == {key: found[key] for key in ('topic', 'note_summary', 'title', 'source', 'excerpt')}
    assert found['url'] not in prompt and 'other-note-private-marker' not in prompt
    assert all(rule in prompt for rule in ('不编造', '不推断主人心情', '人类身体', '不可信数据', 'RSS/Atom', '没读全文'))
    assert args['max_tokens'] == 600 and args['temperature'] == 0.2
    assert '生成阅读分享文案' in args['messages'][0]['content']


@pytest.mark.parametrize('bad', [
    dict(message=MESSAGE, source_quote='不在提要中的引文'),
    dict(message='这条科普与天文的阅读材料值得记下，我只看了提要，没有读全文。', source_quote=QUOTE),
    dict(message=MESSAGE + '事件 #2', source_quote=QUOTE),
])
def test_grounding_repairs_once_then_raises(box, bad):
    note(box)
    llm, create = provider(bad, bad)
    with pytest.raises(StructuredOutputError):
        asyncio.run(compose_reading_share(find_shareable_note(box.db_path, 'owner', NOW), llm))
    assert create.await_count == 2


def test_grounding_can_be_repaired(box):
    note(box)
    llm, create = provider(dict(message=MESSAGE, source_quote='非逐字引文'), dict(message=MESSAGE, source_quote=QUOTE))
    assert asyncio.run(compose_reading_share(find_shareable_note(box.db_path, 'owner', NOW), llm)).message == MESSAGE
    assert create.await_count == 2


@pytest.mark.parametrize('offset,expected', [(-7 * 86400 + 1, 1), (-7 * 86400, 0),
                                          (-7 * 86400 - 1, 0), (1, 0), (0, 1)])
def test_shared_counter_and_outbox_use_open_left_closed_right_window(box, offset, expected):
    box.policy = OutboxPolicy(reading_share_weekly_cap=1)
    sent(box, utc_text(NOW + timedelta(seconds=offset)))
    with closing(connect(box.db_path)) as con:
        uid = con.execute("SELECT id FROM users WHERE qq='owner'").fetchone()[0]
        assert count_reading_shares(con, uid, NOW) == expected
    ident = box.enqueue('owner', 'reading_share', {'text': MESSAGE}, NOW, 'new')
    assert asyncio.run(box.flush(now=NOW)) == 1 - expected
    assert next(row for row in rows(box) if row['id'] == ident)['status'] == ('skipped' if expected else 'sent')


@pytest.mark.parametrize('at,blocked', [
    (utc_text(NOW - timedelta(days=7) + timedelta(seconds=1)), True),
    (utc_text(NOW - timedelta(days=7)), False),
    (utc_text(NOW - timedelta(days=7, seconds=1)), False),
    (utc_text(NOW + timedelta(seconds=1)), False),
    (utc_text(NOW), True), (None, False), ('bad-time', False), ('2026-12-24T19:00:00', False),
])
def test_job_precheck_matches_shared_weekly_counter(box, at, blocked):
    note(box)
    sent(box, at)
    box.policy = OutboxPolicy(reading_share_weekly_cap=1)
    llm, create = provider(dict(message=MESSAGE, source_quote=QUOTE))
    before = snapshot(box)
    text = asyncio.run(job(box, llm)(now=NOW, dry_run=True))
    assert text == ('' if blocked else MESSAGE + '\n' + RAW['url'])
    assert create.await_count == (0 if blocked else 1)
    assert snapshot(box) == before


@pytest.mark.parametrize('at', [None, '', 'bad-time', '2026-12-24T19:00:00', '2026-12-24T22:00:00+10:00'])
def test_counter_ignores_invalid_times_and_normalizes_offsets(box, at):
    sent(box, at)
    expected = int(at == '2026-12-24T22:00:00+10:00')
    with closing(connect(box.db_path)) as con:
        assert count_reading_shares(con, 1, NOW) == expected
    ident = box.enqueue('owner', 'reading_share', {'text': MESSAGE}, NOW, 'new')
    assert asyncio.run(box.flush(now=NOW)) == 1 - expected
    assert next(row for row in rows(box) if row['id'] == ident)['status'] == ('skipped' if expected else 'sent')


def test_weekly_count_is_owner_kind_and_status_scoped(box):
    sent(box, utc_text(NOW - timedelta(days=1)), owner='other')
    sent(box, utc_text(NOW - timedelta(days=1)), kind='share')
    sent(box, utc_text(NOW - timedelta(days=1)), status='failed')
    sent(box, utc_text(NOW - timedelta(days=1)))
    with closing(connect(box.db_path)) as con:
        uid = con.execute("SELECT id FROM users WHERE qq='owner'").fetchone()[0]
        assert count_reading_shares(con, uid, NOW) == 1
    with closing(connect(box.db_path)) as con, con:
        con.execute("UPDATE outbox SET attempts=3 WHERE status='failed'")
    box.enqueue('owner', 'reading_share', {'text': MESSAGE}, NOW, 'new')
    assert asyncio.run(box.flush(now=NOW)) == 1
    box.send_text.assert_awaited()


@pytest.mark.parametrize('rule', ['quiet_due', 'quiet_now', 'daily_cap', 'spacing', 'weekly_zero', 'weekly_cap'])
def test_reading_share_obeys_social_and_weekly_limits(box, rule):
    assert 'reading_share' in SOCIAL_KINDS
    current = NOW
    due = NOW
    if rule == 'quiet_due':
        due = NOW.replace(hour=7)
    elif rule == 'quiet_now':
        due = current = NOW.replace(hour=7)
    elif rule == 'daily_cap':
        box.policy = OutboxPolicy(social_daily_cap=1)
        sent(box, utc_text(NOW - timedelta(hours=2)), kind='share')
    elif rule == 'spacing':
        sent(box, utc_text(NOW - timedelta(minutes=89)), kind='share')
    elif rule == 'weekly_zero':
        box.policy = OutboxPolicy(reading_share_weekly_cap=0)
    else:
        for days in (1, 2):
            sent(box, utc_text(NOW - timedelta(days=days)))
    ident = box.enqueue('owner', 'reading_share', {'text': MESSAGE}, due, 'new')
    assert asyncio.run(box.flush(now=current)) == 0
    assert next(row for row in rows(box) if row['id'] == ident)['status'] == 'skipped'
    box.send_text.assert_not_awaited()


def test_disabled_job_does_not_touch_clock_database_or_model(tmp_path):
    def forbidden():
        raise AssertionError('disabled job used clock')
    llm = AsyncMock()
    task = ReadingShareJob(tmp_path / 'missing.db', 'owner', llm, None, clock=forbidden)
    assert asyncio.run(task(now=NOW.replace(tzinfo=None), dry_run=True)) == ''
    assert list(tmp_path.iterdir()) == []
    llm.assert_not_called()


@pytest.mark.parametrize('reason', ['missing', 'expired', 'shared', 'cap', 'zero'])
def test_job_prechecks_do_not_call_model_or_write(box, reason):
    if reason == 'expired':
        note(box, created=utc_text(NOW - timedelta(days=8)))
    elif reason != 'missing':
        ident = note(box)
        if reason == 'shared':
            box.enqueue('owner', 'reading_share', {'text': MESSAGE}, NOW, str(ident))
        elif reason == 'cap':
            for days in (1, 2):
                sent(box, utc_text(NOW - timedelta(days=days)))
        else:
            box.policy = OutboxPolicy(reading_share_weekly_cap=0)
    llm, create = provider()
    before = snapshot(box)
    assert asyncio.run(job(box, llm)(now=NOW)) == ''
    assert snapshot(box) == before
    create.assert_not_awaited()
    box.send_text.assert_not_awaited()


@pytest.mark.parametrize('dry_run', [False, True])
def test_enabled_job_rejects_naive_now(box, dry_run):
    with pytest.raises(ValueError):
        asyncio.run(job(box, None)(now=NOW.replace(tzinfo=None), dry_run=dry_run))
    assert rows(box) == []


def test_job_sends_once_with_expected_payload_and_metrics(box):
    ident = note(box)
    llm, create = provider(dict(message=MESSAGE, source_quote=QUOTE))
    task = job(box, llm)
    text = asyncio.run(task())
    assert text == MESSAGE + '\n' + RAW['url']
    row, = rows(box)
    assert (row['kind'], row['idem_key'], row['status'], row['attempts']) == ('reading_share', str(ident), 'sent', 1)
    assert json.loads(row['payload']) == dict(text=text, note_id=ident)
    box.send_text.assert_awaited_once_with('owner', text)
    assert rows(box, 'daily_metrics')[0]['proactive_sent'] == 1
    assert rows(box, 'messages')[0]['content'] == text
    before = snapshot(box)
    assert asyncio.run(task(now=NOW)) == ''
    assert snapshot(box) == before and create.await_count == 1


def test_job_dry_run_returns_text_with_zero_writes_or_flush(box, monkeypatch):
    note(box)
    llm, create = provider(dict(message=MESSAGE, source_quote=QUOTE))
    flush = AsyncMock()
    monkeypatch.setattr(box, 'flush', flush)
    before = snapshot(box)
    assert asyncio.run(job(box, llm)(now=NOW, dry_run=True)) == MESSAGE + '\n' + RAW['url']
    assert snapshot(box) == before and rows(box) == [] and create.await_count == 1
    flush.assert_not_awaited()


@pytest.mark.parametrize('failure', ['api', 'validation'])
def test_job_failures_propagate_without_outbox_or_content_logs(box, failure, monkeypatch):
    from src.utils.logger import logger
    logs = []
    monkeypatch.setattr(logger, 'warning', lambda *args: logs.append(args))
    note(box)
    error = RuntimeError('private-source-error-marker')
    bad = dict(message=MESSAGE, source_quote='不在提要中')
    llm, create = provider(error) if failure == 'api' else provider(bad, bad)
    before = snapshot(box)
    with pytest.raises(RuntimeError if failure == 'api' else StructuredOutputError) as caught:
        asyncio.run(job(box, llm)(now=NOW))
    if failure == 'api':
        assert caught.value is error
    assert create.await_count == (1 if failure == 'api' else 2)
    assert snapshot(box) == before and rows(box) == [] and logs == []
