import asyncio
from contextlib import closing
from datetime import datetime, time, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from test_embedding_service import FakeProvider
from test_memory_consolidation import FakeLLM, candidate, event, extraction

from src.core.embedding_service import EmbeddingService
from src.core.metrics import SHANGHAI, utc_text
from src.jobs.memory_consolidation import CONSOLIDATION_TIME, MemoryConsolidationJob
from src.jobs.memory_embedding import MemoryEmbeddingJob
from src.providers.embeddings import EmbeddingError
from src.storage.db import connect, migrate


NOW = datetime(2026, 12, 19, 23, 55, tzinfo=SHANGHAI)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / 'night.db'
    with closing(connect(path)) as con:
        migrate(con)
    return path


def snapshot(path):
    with closing(connect(path)) as con:
        return list(con.iterdump()), path.read_bytes()


def test_consolidation_custom_minute_threshold_and_default(db):
    at = NOW.replace(hour=22, minute=45)
    ident = event(db, occurred_at=(at - timedelta(minutes=5)).astimezone(timezone.utc))
    llm = FakeLLM([extraction(candidate(ident))])
    task = MemoryConsolidationJob(db, 'owner', llm, consolidation_time=time(22, 45))
    before = snapshot(db)
    assert asyncio.run(task(now=at - timedelta(minutes=1))) is None
    assert snapshot(db) == before and llm.calls == []
    assert asyncio.run(task(now=at))['created'] == 1
    assert len(llm.calls) == 1 and task.consolidation_time == time(22, 45)
    assert MemoryConsolidationJob(db, 'owner', llm).consolidation_time == CONSOLIDATION_TIME == time(23, 50)


def test_explicit_yesterday_is_not_blocked_by_custom_threshold(db):
    yesterday = NOW.date() - timedelta(days=1)
    ident = event(db, occurred_at=(NOW - timedelta(days=1)).astimezone(timezone.utc))
    llm = FakeLLM([extraction(candidate(ident))])
    task = MemoryConsolidationJob(db, 'owner', llm, consolidation_time=time(22, 45))
    result = asyncio.run(task(now=NOW.replace(hour=8), run_date=yesterday))
    assert result['date'] == yesterday.isoformat() and result['created'] == 1


@pytest.mark.parametrize('value', [None, '22:45', 2245, time(22, 45, tzinfo=timezone.utc),
                                  time(22, 45, 30), time(22, 45, microsecond=1)])
def test_invalid_consolidation_time_rejected_without_files(tmp_path, value):
    with pytest.raises(ValueError, match='consolidation_time'):
        MemoryConsolidationJob(tmp_path / 'missing' / 'db', 'owner', None, consolidation_time=value)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('dry_run', [False, True])
@pytest.mark.parametrize('explicit_now', [False, True])
def test_embedding_job_forwards_backfill_parameters_and_result(tmp_path, dry_run, explicit_now):
    result = {'scanned': 3, 'would_embed': 3}
    embedder = type('Embedder', (), {'backfill': AsyncMock(return_value=result)})()
    clock = lambda: NOW
    task = MemoryEmbeddingJob(tmp_path / 'unused.db', ' owner ', embedder,
                              source_types=['memory', 'message'], batch_size=4, clock=clock)
    kwargs = {'now': NOW} if explicit_now else {}
    assert asyncio.run(task(dry_run=dry_run, **kwargs)) is result
    embedder.backfill.assert_awaited_once_with('owner', source_types=('memory', 'message'),
                                             batch_size=4, dry_run=dry_run, now=NOW)
    assert list(tmp_path.iterdir()) == []


def test_embedding_job_defaults_and_explicit_now_does_not_call_clock(tmp_path):
    def forbidden():
        raise AssertionError('clock must not run')
    embedder = type('Embedder', (), {'backfill': AsyncMock(return_value={})})()
    task = MemoryEmbeddingJob(tmp_path / 'unused', 'owner', embedder, clock=forbidden)
    assert task.source_types == ('message', 'knowledge', 'memory') and task.batch_size == 32
    assert callable(MemoryEmbeddingJob(tmp_path / 'unused', 'owner', embedder).clock)
    asyncio.run(task(now=NOW))
    embedder.backfill.assert_awaited_once_with('owner', source_types=task.source_types,
                                             batch_size=32, dry_run=False, now=NOW)


@pytest.mark.parametrize('changes', [
    {'owner_id': ''}, {'owner_id': '  '}, {'owner_id': None}, {'owner_id': False}, {'owner_id': 7},
    {'source_types': 'memory'}, {'source_types': b'memory'}, {'source_types': None}, {'source_types': []},
    {'source_types': {'memory'}}, {'source_types': ['other']}, {'source_types': ['memory', 'memory']},
    {'source_types': [False]}, {'batch_size': 0}, {'batch_size': -1}, {'batch_size': True},
    {'batch_size': 1.5}, {'batch_size': '32'}, {'clock': 1},
])
def test_embedding_job_rejects_invalid_parameters_without_files(tmp_path, changes):
    kwargs = dict(owner_id='owner', embedder=None) | changes
    with pytest.raises(ValueError):
        MemoryEmbeddingJob(tmp_path / 'unused', **kwargs)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('dry_run', [False, True])
def test_embedding_job_naive_time_is_rejected_before_backfill(tmp_path, dry_run):
    embedder = type('Embedder', (), {'backfill': AsyncMock()})()
    task = MemoryEmbeddingJob(tmp_path / 'unused', 'owner', embedder)
    with pytest.raises(ValueError):
        asyncio.run(task(now=NOW.replace(tzinfo=None), dry_run=dry_run))
    embedder.backfill.assert_not_awaited()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('error', [EmbeddingError('model_unavailable'), ValueError('invalid parameter')])
def test_embedding_job_does_not_swallow_backfill_error(tmp_path, error):
    embedder = type('Embedder', (), {'backfill': AsyncMock(side_effect=error)})()
    with pytest.raises(type(error)) as caught:
        asyncio.run(MemoryEmbeddingJob(tmp_path / 'unused', 'owner', embedder)(now=NOW))
    assert caught.value is error and list(tmp_path.iterdir()) == []


def seed_consolidated_sources(path):
    for owner in ('owner', 'other'):
        ident = event(path, qq=owner)
        result = asyncio.run(MemoryConsolidationJob(
            path, owner, FakeLLM([extraction(candidate(ident))]),
        )(now=NOW))
        assert result['created'] == 1
        with closing(connect(path)) as con, con:
            uid = con.execute('SELECT id FROM users WHERE qq=?', (owner,)).fetchone()[0]
            con.execute('INSERT INTO messages(user_id,role,content,ts) VALUES (?,?,?,?)',
                        (uid, 'user', owner + ' fictional message', utc_text(NOW)))
            con.execute('INSERT INTO knowledge_notes(user_id,topic,summary,raw,created_at) VALUES (?,?,?,?,?)',
                        (uid, '虚构主题', owner + ' fictional knowledge', '{}', utc_text(NOW)))


@pytest.mark.parametrize('types', [('message',), ('knowledge',), ('memory',), ('message', 'knowledge', 'memory')])
def test_consolidation_then_embedding_is_scoped_idempotent_and_dry_run_read_only(db, types):
    seed_consolidated_sources(db)
    provider = FakeProvider()
    service = EmbeddingService(db, provider)
    task = MemoryEmbeddingJob(db, 'owner', service, source_types=types, batch_size=2)
    before = snapshot(db)
    preview = asyncio.run(task(now=NOW, dry_run=True))
    assert preview['would_embed'] == len(types) and preview['embedded'] == 0
    assert provider.document_calls == [] and snapshot(db) == before
    assert service.store.count() == 0
    result = asyncio.run(task(now=NOW))
    assert result['embedded'] == len(types) and set(result['by_source']) == set(types)
    assert all(value['embedded'] == 1 for value in result['by_source'].values())
    assert service.store.count(user_id='owner') == len(types) and service.store.count(user_id='other') == 0
    with closing(connect(db)) as con:
        records = con.execute('SELECT source_type,source_id FROM embeddings ORDER BY source_type').fetchall()
        assert {row['source_type'] for row in records} == set(types)
        assert con.execute('SELECT count(*) FROM embedding_vectors').fetchone()[0] == len(types)
        for row in records:
            assert service.store.get('owner', row['source_type'], row['source_id'], model=provider.model_id) is not None
    calls = len(provider.document_calls)
    before = snapshot(db)
    repeat = asyncio.run(task(now=NOW + timedelta(minutes=1)))
    assert repeat['skipped_unchanged'] == len(types) and repeat['embedded'] == 0
    assert len(provider.document_calls) == calls and snapshot(db) == before
    assert all('other' not in text for batch in provider.document_calls for text in batch)


def test_embedding_job_delegates_invalid_dry_run_to_real_service(db):
    provider = FakeProvider()
    with pytest.raises(ValueError, match='dry_run'):
        asyncio.run(MemoryEmbeddingJob(db, 'owner', EmbeddingService(db, provider))(now=NOW, dry_run=1))
    assert provider.document_calls == []
