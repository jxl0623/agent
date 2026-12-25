import asyncio
import json
from contextlib import closing
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from test_hybrid_retrieval import (
    NOW, FakeProvider, add_knowledge, add_memory, add_message, db_path, set_clear_after, unit,
)
from test_dated_recall import records, PHOTO_QUERY, REVIEW_QUERY, STAMP
from test_context_evidence import evidence, CAPTION

from src.config import Config
from src.core.conversation import ConversationService, CORE_MEMORY_LIMIT, MAX_HISTORY_CHARS, SEARCH_LIMIT
from src.core.embedding_service import EmbeddingService
from src.core.hybrid_retrieval import CoreMemory, HybridRetriever
from src.core.memory import DuplicateMessage, MemoryStore
from src.core.retrieval import SearchService
from src.core.tooling import build_tool_loop, build_tool_registry
from src.providers.embeddings import EmbeddingError
from src.storage.db import connect
from src.tools import ToolContext
from src.tools.search_memory import SearchMemoryArgs, build_spec
from src.tools.search_knowledge import SearchKnowledgeArgs, build_spec as knowledge_spec


def run(awaitable):
    return asyncio.run(awaitable)


def snapshot(path):
    with closing(connect(path)) as con:
        return list(con.iterdump()), path.read_bytes()


def fake_retriever(*, hits=(), core=(), error=None):
    return SimpleNamespace(core_memories=Mock(return_value=list(core)),
                           search=AsyncMock(return_value=list(hits), side_effect=error))


def llm():
    return SimpleNamespace(chat_with_context=AsyncMock(return_value='离线回复'))


@pytest.mark.parametrize('enabled,mode', [(None, None), ('true', 'fts'), ('1', ' vector '), ('false', 'hybrid')])
def test_retrieval_configuration(monkeypatch, enabled, mode):
    for key, value in [('MEMORY_RETRIEVAL_ENABLED', enabled), ('MEMORY_RETRIEVAL_MODE', mode)]:
        monkeypatch.delenv(key, raising=False)
        if value is not None:
            monkeypatch.setenv(key, value)
    config = Config()
    assert config.memory_retrieval_enabled == (enabled in {'true', '1'})
    assert config.memory_retrieval_mode == (mode.strip() if mode is not None else 'hybrid')


@pytest.mark.parametrize('name,value', [('ENABLED', 'invalid'), ('ENABLED', ''), ('ENABLED', '2'),
                                       ('MODE', 'off'), ('MODE', 'HYBRID'), ('MODE', '')])
def test_invalid_retrieval_configuration(monkeypatch, name, value):
    monkeypatch.setenv('MEMORY_RETRIEVAL_' + name, value)
    with pytest.raises(ValueError):
        Config()


def test_get_message_is_owner_role_and_clear_scoped(db_path):
    ident = add_message(db_path, 'owner text')
    assistant = add_message(db_path, 'assistant text', role='assistant')
    system = add_message(db_path, 'system text', role='system')
    with closing(connect(db_path)) as con:
        store = MemoryStore(con)
        assert store.get_message('owner', ident).content == 'owner text'
        assert store.get_message('owner', assistant).role == 'assistant'
        for owner, mid, cutoff in [('other', ident, 0), ('owner', ident, ident),
                                   ('owner', system, 0), ('owner', 99999, 0)]:
            assert store.get_message(owner, mid, after_id=cutoff) is None


def test_tools_fts_filters_formats_and_read_only(db_path):
    old = add_message(db_path, 'quartz old')
    set_clear_after(db_path, old)
    message = add_message(db_path, 'quartz dialogue')
    memory = add_memory(db_path, 'quartz preference', kind='preference')
    knowledge = add_knowledge(db_path, summary='quartz article', topic='quartz', source_type='news', source_id=17)
    add_message(db_path, 'quartz secret', qq='other')
    add_memory(db_path, 'quartz private', qq='other')
    add_memory(db_path, 'quartz inactive', status='faded')
    add_memory(db_path, 'quartz world', scope='global')
    add_knowledge(db_path, summary='quartz hidden', qq='other')
    service = SearchService(db_path, retriever=HybridRetriever(db_path, mode='fts'))
    before = snapshot(db_path)
    hits = run(service.search_memory_hybrid('owner', 'quartz', 10, now=NOW))
    assert {hit.source for hit in hits} == {f'message:{message}', f'memory:{memory}'}
    assert next(hit for hit in hits if hit.kind).kind == 'preference'
    context = ToolContext('owner', True, NOW, dry_run=True)
    text = run(build_spec(service).handler(context, SearchMemoryArgs(query='quartz'))).content
    assert f'message:{message} | role=user | time=' in text
    assert f'memory:{memory} | kind=preference | time=' in text
    notes = run(service.search_knowledge_hybrid('owner', 'quartz', 5, now=NOW))
    assert len(notes) == 1 and notes[0].source == f'knowledge:{knowledge}'
    assert (notes[0].source_type, notes[0].source_id) == ('news', 17)
    text = run(knowledge_spec(service).handler(context, SearchKnowledgeArgs(query='quartz'))).content
    assert f'knowledge:{knowledge} | topic=quartz | source_type=news | source_id=17 | time=' in text
    assert snapshot(db_path) == before


def test_semantic_search_uses_real_service_for_all_three_sources(db_path):
    message = add_message(db_path, 'dialogue evidence')
    memory = add_memory(db_path, 'stored preference')
    knowledge = add_knowledge(db_path, summary='external excerpt', topic='astronomy')
    texts = ['dialogue evidence', 'stored preference', 'external excerpt']
    provider = FakeProvider(documents={text: unit() for text in texts})
    embedder = EmbeddingService(db_path, provider)
    run(embedder.backfill('owner', now=NOW))
    before = snapshot(db_path)
    service = SearchService(db_path, retriever=HybridRetriever(db_path, embedder, mode='hybrid'))
    assert {h.source for h in run(service.search_memory_hybrid('owner', 'semantic', 5, now=NOW))} == {
        f'message:{message}', f'memory:{memory}'}
    assert [h.source for h in run(service.search_knowledge_hybrid('owner', 'semantic', 5, now=NOW))] == [f'knowledge:{knowledge}']
    assert provider.query_calls == ['semantic', 'semantic']
    assert snapshot(db_path) == before


@pytest.mark.parametrize('method', ['search_memory_hybrid', 'search_knowledge_hybrid'])
@pytest.mark.parametrize('error', [EmbeddingError('sensitive body'), RuntimeError('sensitive query/path')])
def test_search_errors_fallback_and_redact(db_path, monkeypatch, method, error):
    add_message(db_path, 'quartz dialogue')
    add_knowledge(db_path, summary='quartz article')
    retriever = fake_retriever(error=error)
    service = SearchService(db_path, retriever=retriever)
    warning = Mock()
    monkeypatch.setattr('src.core.retrieval.logger.warning', warning)
    expected = service.search_memory('owner', 'quartz', 5, now=NOW) if 'memory' in method else service.search_knowledge('owner', 'quartz', 5)
    assert run(getattr(service, method)('owner', 'quartz', 5, now=NOW)) == expected
    warning.assert_called_once_with('[混合检索失败] error_type={}', type(error).__name__)
    retriever.search.assert_awaited_once_with(
        'owner', 'quartz', 5, source_types=('message', 'memory') if 'memory' in method else ('knowledge',),
        layers=None if 'memory' in method else ('archive',), scope='user', now=NOW,
    )


@pytest.mark.parametrize('method', ['search_memory_hybrid', 'search_knowledge_hybrid'])
def test_search_optional_empty_validation_and_cancellation(db_path, method):
    add_message(db_path, 'quartz message')
    add_knowledge(db_path, summary='quartz article')
    service = SearchService(db_path)
    legacy = service.search_memory('owner', 'quartz', 5, now=NOW) if 'memory' in method else service.search_knowledge('owner', 'quartz', 5)
    search = getattr(service, method)
    assert run(search('owner', 'quartz', 5, now=NOW)) == legacy
    retriever = fake_retriever()
    service.retriever = retriever
    assert run(search('owner', 'quartz', 5, now=NOW)) == []
    for query, limit in [(' ', 5), ('quartz', 0)]:
        assert run(search('owner', query, limit, now=NOW)) == []
    for query, limit in [(None, 5), ('quartz', True), ('quartz', -1)]:
        with pytest.raises(ValueError):
            run(search('owner', query, limit, now=NOW))
    with pytest.raises(ValueError):
        run(search('owner', 'quartz', 5, now=NOW.replace(tzinfo=None)))
    retriever.search.side_effect = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        run(search('owner', 'quartz', 5, now=NOW))


@pytest.mark.parametrize('query', [PHOTO_QUERY, REVIEW_QUERY, '12月24日 睡前回顾'])
def test_date_evidence_has_priority_even_if_empty(records, query):
    retriever = fake_retriever(error=AssertionError('must not search'))
    service = SearchService(records, retriever=retriever)
    assert run(service.search_memory_hybrid('owner', query, 5, now=STAMP)) == service.search_memory('owner', query, 5, now=STAMP)
    retriever.search.assert_not_awaited()
    conversation = ConversationService(records, None, 8)
    assert conversation._history('owner', query, STAMP, recall=([], [])) == conversation._history('owner', query, STAMP)


def test_message_hydration_retains_visual_caption_and_ocr(evidence):
    with closing(connect(evidence)) as con:
        message = con.execute("SELECT id FROM messages WHERE role='user'").fetchone()[0]
    hit = SimpleNamespace(source_type='message', source_id=message)
    retriever = fake_retriever(hits=[hit])
    service = SearchService(evidence, retriever=retriever)
    hits = run(service.search_memory_hybrid('owner', '菜单', 5, now=NOW))
    assert CAPTION in hits[0].content and 'OCR：菜单' in hits[0].content
    conversation = ConversationService(evidence, None, 0)
    history = conversation._history('owner', '菜单', NOW, recall=([], [hit]))
    assert CAPTION in history[0]['content'] and 'OCR：菜单' in history[0]['content']


def test_chat_core_evidence_order_dedup_clear_and_owner(db_path):
    old = add_message(db_path, 'quartz cleared')
    set_clear_after(db_path, old)
    message = add_message(db_path, 'quartz archive')
    core_id = add_memory(db_path, 'unrelated preference', kind='preference', importance=1)
    add_memory(db_path, 'another preference', importance=0.9)
    knowledge = add_knowledge(db_path, summary='quartz knowledge', topic='quartz')
    add_message(db_path, 'quartz private', qq='other')
    add_memory(db_path, 'quartz secret', qq='other')
    with closing(connect(db_path)) as con:
        MemoryStore(con).add_turn('owner', 'quartz recent', 'recent response', NOW, channel_message_id='recent')
    model = llm()
    retriever = HybridRetriever(db_path, mode='fts')
    service = ConversationService(db_path, model, 1, clock=lambda: NOW, hybrid_retriever=retriever,
                                  context_provider=lambda *_: 'fixed context')
    assert run(service.reply('owner', 'quartz', 'current')) == '离线回复'
    history = model.chat_with_context.call_args.args[1]
    joined = '\n'.join(item['content'] for item in history)
    assert history[0]['content'] == 'fixed context' and '[context_reset]' in history[1]['content']
    assert history[2]['content'].startswith('[长期记忆｜')
    assert 'unrelated preference' in history[2]['content']
    assert joined.count(f'"source": "memory:{core_id}"') == 1
    assert '混合检索到的资料' in joined and f'message:{message}' in joined
    assert joined.count('quartz recent') == 1 and history[-2]['content'] == 'quartz recent'
    assert not any(word in joined for word in ['quartz cleared', 'private', 'secret'])
    assert sum(len(item['content']) for item in history) <= MAX_HISTORY_CHARS
    assert all('quartz archive' not in item['content'] for item in history[-2:])


def test_chat_query_limit_empty_no_fallback_and_core_failure(db_path, monkeypatch):
    add_message(db_path, 'quartz old')
    model, retriever = llm(), fake_retriever()
    service = ConversationService(db_path, model, 0, clock=lambda: NOW, hybrid_retriever=retriever)
    run(service.reply('owner', 'quartz', 'empty'))
    assert model.chat_with_context.call_args.args[1] == []
    run(service._hybrid_recall('owner', 'q' * 600, NOW))
    retriever.core_memories.assert_called_with('owner', CORE_MEMORY_LIMIT)
    retriever.search.assert_awaited_with('owner', 'q' * 500, SEARCH_LIMIT, scope='user', now=NOW)
    warning = Mock()
    monkeypatch.setattr('src.core.conversation.logger.warning', warning)
    retriever.core_memories.side_effect = RuntimeError('sensitive core')
    run(service.reply('owner', 'quartz', 'fallback'))
    assert 'quartz old' in model.chat_with_context.call_args.args[1][0]['content']
    warning.assert_called_once_with('[混合检索失败] error_type={}', 'RuntimeError')


def test_chat_hybrid_knowledge_and_budget(db_path):
    ident = add_knowledge(db_path, summary='quartz source', topic='astronomy')
    retriever = HybridRetriever(db_path, mode='fts')
    model = llm()
    service = ConversationService(db_path, model, 0, clock=lambda: NOW, hybrid_retriever=retriever)
    run(service.reply('owner', 'quartz', 'knowledge'))
    history = model.chat_with_context.call_args.args[1]
    assert f'knowledge:{ident}' in history[0]['content'] and 'astronomy' in history[0]['content']
    core = [CoreMemory(1, 'fact', 'x' * 1000, 1, NOW, None, None)]
    hits = run(retriever.search('owner', 'quartz', 5, now=NOW))
    for size in (0, 5400, 5950, 6000, 7000):
        service.context_provider = lambda *_, n=size: 'c' * n
        bounded = service._history('owner', 'quartz', NOW, recall=(core, hits))
        assert sum(len(item['content']) for item in bounded) <= MAX_HISTORY_CHARS
        if size == 0:
            assert '…[已截断]' in bounded[0]['content']
        if size >= 5950:
            assert len(bounded) == 1


@pytest.mark.parametrize('builder', [build_tool_registry, build_tool_loop])
def test_tool_builders_forward_identical_retriever(db_path, monkeypatch, builder):
    import src.core.tooling as tooling
    retriever, search = object(), Mock()
    factory = Mock(return_value=search)
    monkeypatch.setattr(tooling, 'SearchService', factory)
    kwargs = dict(outbox=Mock(), json_llm=Mock(), memory_retriever=retriever)
    if builder is build_tool_loop:
        kwargs['provider'] = Mock()
    builder(db_path, **kwargs)
    factory.assert_called_once_with(db_path, retriever=retriever)


@pytest.mark.parametrize('failure', [False, True])
def test_media_reply_injects_or_falls_back_and_keeps_idempotency(db_path, tmp_path, monkeypatch, failure):
    from src.core.media_ingest import InboundMediaResult
    import src.core.conversation as module
    add_message(db_path, 'quartz old')
    core = [CoreMemory(99, 'fact', 'offline core', 1, NOW, None, None)]
    retriever = fake_retriever(core=core, error=EmbeddingError('private body') if failure else None)
    monkeypatch.setattr(module.InboundMediaIngestor, 'ingest', AsyncMock(return_value=InboundMediaResult('quartz', (), 0)))
    model = llm()
    service = ConversationService(db_path, model, 0, clock=lambda: NOW, hybrid_retriever=retriever)
    event = SimpleNamespace(message=[{'type': 'text', 'data': {'text': 'quartz'}}])
    kwargs = dict(vision_provider=Mock(), media_dir=tmp_path / 'media')
    assert run(service.reply_with_media(event, 'owner', 'media', **kwargs)) == '离线回复'
    history = model.chat_with_context.call_args.args[1]
    assert ('quartz old' if failure else 'offline core') in history[0]['content']
    before = snapshot(db_path)
    with pytest.raises(DuplicateMessage):
        run(service.reply_with_media(event, 'owner', 'media', **kwargs))
    assert snapshot(db_path) == before and retriever.search.await_count == 1


def test_rehydration_filters_stale_foreign_system_and_unknown_hits(db_path):
    cleared = add_message(db_path, 'cleared')
    set_clear_after(db_path, cleared)
    foreign = add_message(db_path, 'foreign', qq='other')
    system = add_message(db_path, 'internal', role='system')
    good = add_message(db_path, 'valid message')
    hits = [SimpleNamespace(source_type='message', source_id=i) for i in (cleared, foreign, system, 999, good)]
    hits.append(SimpleNamespace(source_type='unknown', source_id=1))
    retriever = fake_retriever(hits=hits)
    service = SearchService(db_path, retriever=retriever)
    result = run(service.search_memory_hybrid('owner', 'valid', 10, now=NOW))
    assert [h.source for h in result] == [f'message:{good}']
    conversation = ConversationService(db_path, None, 0)
    history = conversation._history('owner', 'valid', NOW, recall=([], hits))
    assert len(history) == 2
    records = [json.loads(line) for line in history[1]['content'].splitlines()[1:]]
    assert len(records) == 1 and records[0]['source'] == f'message:{good}'


def test_core_and_search_memory_are_deduplicated(db_path):
    ident = add_memory(db_path, 'quartz preference')
    retriever = HybridRetriever(db_path, mode='fts')
    service = ConversationService(db_path, None, 0, hybrid_retriever=retriever)
    recall = run(service._hybrid_recall('owner', 'quartz', NOW))
    assert any(hit.source_id == ident for hit in recall[1])
    history = service._history('owner', 'quartz', NOW, recall=recall)
    assert len(history) == 1 and history[0]['content'].startswith('[长期记忆｜')
    assert history[0]['content'].count(f'memory:{ident}') == 1


def test_chat_semantic_retrieval_real_embedding_service(db_path):
    ident = add_message(db_path, 'completely different dialogue')
    add_memory(db_path, 'unrelated preference')
    add_knowledge(db_path, summary='unrelated excerpt', topic='literature')
    texts = ['completely different dialogue', 'unrelated preference', 'unrelated excerpt']
    provider = FakeProvider(documents={text: unit() for text in texts})
    embedder = EmbeddingService(db_path, provider)
    run(embedder.backfill('owner', now=NOW))
    model = llm()
    service = ConversationService(db_path, model, 0, clock=lambda: NOW,
                                  hybrid_retriever=HybridRetriever(db_path, embedder, mode='hybrid'))
    run(service.reply('owner', 'semantic', 'semantic-chat'))
    joined = '\n'.join(item['content'] for item in model.chat_with_context.call_args.args[1])
    assert '[长期记忆｜' in joined and '混合检索到的资料' in joined
    assert f'message:{ident}' in joined and 'unrelated excerpt' in joined
    assert provider.query_calls == ['semantic']


@pytest.mark.parametrize('error', [EmbeddingError('secret body'), RuntimeError('secret query')])
def test_chat_search_failure_is_redacted_and_falls_back(db_path, monkeypatch, error):
    add_message(db_path, 'quartz old')
    model, retriever = llm(), fake_retriever(error=error)
    warning = Mock()
    monkeypatch.setattr('src.core.conversation.logger.warning', warning)
    service = ConversationService(db_path, model, 0, clock=lambda: NOW, hybrid_retriever=retriever)
    assert run(service.reply('owner', 'quartz', 'error')) == '离线回复'
    assert 'quartz old' in model.chat_with_context.call_args.args[1][0]['content']
    warning.assert_called_once_with('[混合检索失败] error_type={}', type(error).__name__)


def test_query_failure_during_hydration_falls_back(db_path, monkeypatch):
    ident = add_message(db_path, 'quartz old')
    retriever = fake_retriever(hits=[SimpleNamespace(source_type='message', source_id=ident)])
    monkeypatch.setattr(MemoryStore, 'get_message', Mock(side_effect=RuntimeError('secret path')))
    warning = Mock()
    monkeypatch.setattr('src.core.retrieval.logger.warning', warning)
    service = SearchService(db_path, retriever=retriever)
    result = run(service.search_memory_hybrid('owner', 'quartz', 5, now=NOW))
    assert len(result) == 1 and result[0].source == f'message:{ident}'
    warning.assert_called_once_with('[混合检索失败] error_type={}', 'RuntimeError')
