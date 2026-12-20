import asyncio
import math
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

from src.core.embedding_service import EmbeddingService
from src.core.hybrid_retrieval import (
    CORE_BONUS,
    DEFAULT_HALF_LIFE_DAYS,
    DEFAULT_IMPORTANCE,
    DEFAULT_MODE,
    LAYER_BY_SOURCE,
    LAYERS,
    MAX_CONTENT_CHARS,
    MAX_LIMIT,
    MAX_QUERY_CHARS,
    MODES,
    MODE_WEIGHTS,
    SOURCE_TYPES,
    HybridRetriever,
)
from src.core.vector_store import EMBEDDING_DIM, VectorStore
from src.storage.db import LATEST_VERSION, connect, migrate


NOW = datetime(2026, 12, 19, 4, 0, tzinfo=timezone.utc)
MODEL = "fake-bge"


def unit(x=1.0, y=0.0):
    norm = math.sqrt(x * x + y * y)
    return [x / norm, y / norm] + [0.0] * (EMBEDDING_DIM - 2)


class FakeProvider:
    model_id = MODEL
    dimension = EMBEDDING_DIM

    def __init__(self, documents=None, queries=None):
        self.documents = documents or {}
        self.queries = queries or {}
        self.document_calls = []
        self.query_calls = []

    async def embed_documents(self, texts):
        self.document_calls.append(list(texts))
        return [list(self.documents.get(text, unit(0.0, 1.0))) for text in texts]

    async def embed_query(self, text):
        self.query_calls.append(text)
        return list(self.queries.get(text, unit()))


def run(awaitable):
    return asyncio.run(awaitable)


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "hybrid.db"
    with closing(connect(path)) as con:
        assert migrate(con) == LATEST_VERSION
    return path


def add_user(path, qq="owner"):
    with closing(connect(path)) as con, con:
        con.execute(
            "INSERT INTO users(qq,created_at) VALUES (?,?) ON CONFLICT(qq) DO NOTHING",
            (qq, NOW.isoformat()),
        )
        return con.execute("SELECT id FROM users WHERE qq=?", (qq,)).fetchone()[0]


def add_message(path, content, *, qq="owner", role="user", ts=NOW):
    user_id = add_user(path, qq)
    value = ts if isinstance(ts, str) else ts.isoformat()
    with closing(connect(path)) as con, con:
        cursor = con.execute(
            "INSERT INTO messages(user_id,role,content,ts) VALUES (?,?,?,?)",
            (user_id, role, content, value),
        )
        return cursor.lastrowid


def add_knowledge(
    path, *, summary=None, raw=None, topic=None, qq="owner", created_at=NOW,
    source_type=None, source_id=None,
):
    user_id = add_user(path, qq)
    value = created_at if isinstance(created_at, str) else created_at.isoformat()
    with closing(connect(path)) as con, con:
        cursor = con.execute(
            "INSERT INTO knowledge_notes(user_id,topic,summary,raw,created_at,source_type,source_id) "
            "VALUES (?,?,?,?,?,?,?)",
            (user_id, topic, summary, raw, value, source_type, source_id),
        )
        return cursor.lastrowid


def add_memory(
    path, content, *, kind="fact", importance=0.5, qq="owner", created_at=NOW,
    source_type=None, source_id=None, last_accessed=None, scope="user", status="active",
):
    user_id = add_user(path, qq)
    value = created_at if isinstance(created_at, str) else created_at.isoformat()
    with closing(connect(path)) as con, con:
        cursor = con.execute(
            "INSERT INTO memory_items(user_id,kind,content,importance,source_type,source_id,created_at,last_accessed,scope,status,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (user_id, kind, content, importance, source_type, source_id, value, last_accessed, scope, status, value),
        )
        return cursor.lastrowid


def set_clear_after(path, message_id, qq="owner"):
    user_id = add_user(path, qq)
    with closing(connect(path)) as con, con:
        con.execute(
            "INSERT INTO agent_state(user_id,key,value,updated_at) VALUES (?,?,?,?) "
            "ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
            (user_id, "conversation_clear_after", str(message_id), NOW.isoformat()),
        )


def service(path, provider=None):
    provider = provider or FakeProvider(queries={"semantic": unit()})
    return EmbeddingService(path, provider), provider


def index_text(embedder, qq, source_type, source_id, text, now=NOW):
    return run(embedder.index_text(qq, source_type, source_id, text, now))


def test_constants_and_weights():
    assert MODES == ("fts", "vector", "hybrid")
    assert DEFAULT_MODE == "hybrid"
    assert DEFAULT_HALF_LIFE_DAYS == 30.0
    assert CORE_BONUS == 0.05
    assert DEFAULT_IMPORTANCE == 0.5
    assert MAX_QUERY_CHARS == 500 and MAX_LIMIT == 50 and MAX_CONTENT_CHARS == 500
    assert SOURCE_TYPES == ("message", "knowledge", "memory")
    assert LAYERS == ("core", "archive")
    assert LAYER_BY_SOURCE == {"memory": "core", "message": "archive", "knowledge": "archive"}
    assert MODE_WEIGHTS == {
        "fts": {"fts": 0.70, "vector": 0.00, "recency": 0.20, "importance": 0.10},
        "vector": {"fts": 0.00, "vector": 0.70, "recency": 0.20, "importance": 0.10},
        "hybrid": {"fts": 0.35, "vector": 0.45, "recency": 0.10, "importance": 0.10},
    }
    assert all(sum(weights.values()) == pytest.approx(1.0) for weights in MODE_WEIGHTS.values())


@pytest.mark.parametrize("kwargs", [
    {"mode": "bad"},
    {"mode": "vector"},
    {"mode": "hybrid"},
    {"mode": "fts", "half_life_days": 0},
    {"mode": "fts", "half_life_days": True},
    {"mode": "fts", "half_life_days": float("inf")},
    {"mode": "fts", "core_bonus": -0.1},
    {"mode": "fts", "core_bonus": 1.1},
    {"mode": "fts", "core_bonus": True},
    {"mode": "fts", "core_bonus": float("nan")},
    {"mode": "fts", "clock": 1},
])
def test_constructor_validation(db_path, kwargs):
    with pytest.raises(ValueError):
        HybridRetriever(db_path, **kwargs)


def test_clock_must_return_aware_datetime(db_path):
    retriever = HybridRetriever(
        db_path, mode="fts", clock=lambda: NOW.replace(tzinfo=None),
    )
    with pytest.raises(ValueError):
        run(retriever.search("owner", "query"))


@pytest.mark.parametrize("kwargs", [
    {"user_id": "", "query": "ok"},
    {"user_id": 1, "query": "ok"},
    {"user_id": "owner", "query": ""},
    {"user_id": "owner", "query": "   "},
    {"user_id": "owner", "query": 1},
    {"user_id": "owner", "query": "x" * 501},
    {"user_id": "owner", "query": "ok", "limit": 0},
    {"user_id": "owner", "query": "ok", "limit": 51},
    {"user_id": "owner", "query": "ok", "limit": True},
    {"user_id": "owner", "query": "ok", "mode": "bad"},
    {"user_id": "owner", "query": "ok", "layers": "core"},
    {"user_id": "owner", "query": "ok", "layers": ["bad"]},
    {"user_id": "owner", "query": "ok", "layers": ["core", "core"]},
    {"user_id": "owner", "query": "ok", "source_types": "message"},
    {"user_id": "owner", "query": "ok", "source_types": ["bad"]},
    {"user_id": "owner", "query": "ok", "source_types": ["message", "message"]},
    {"user_id": "owner", "query": "ok", "now": NOW.replace(tzinfo=None)},
])
def test_search_validation_precedes_embedder(db_path, kwargs):
    embedder, provider = service(db_path)
    retriever = HybridRetriever(db_path, embedder)
    with pytest.raises(ValueError):
        run(retriever.search(**kwargs))
    assert provider.query_calls == []


@pytest.mark.parametrize("filters", [
    {"layers": []},
    {"source_types": []},
    {"layers": ["core"], "source_types": ["message", "knowledge"]},
])
def test_empty_or_disjoint_filters_return_without_embedder(db_path, filters):
    embedder, provider = service(db_path)
    result = run(HybridRetriever(db_path, embedder).search(
        "owner", "semantic", now=NOW, **filters,
    ))
    assert result == []
    assert provider.query_calls == []


def test_fts_phrase_clear_boundary_roles_sources_and_origin(db_path):
    before_id = add_message(db_path, "长期记忆 清空前", ts=NOW - timedelta(hours=3))
    set_clear_after(db_path, before_id)
    after_id = add_message(db_path, "长期记忆 清空后", role="assistant", ts=NOW - timedelta(hours=2))
    add_message(db_path, "长期记忆 系统", role="system", ts=NOW - timedelta(hours=1))
    add_message(db_path, "   ", ts=NOW)
    knowledge_id = add_knowledge(
        db_path, summary="长期记忆 摘要", raw="长期记忆 原文", topic="RAG",
        source_type="message", source_id=after_id, created_at=NOW - timedelta(days=1),
    )
    raw_id = add_knowledge(
        db_path, summary=" ", raw="长期记忆 原文回退", created_at=NOW - timedelta(days=2),
    )
    memory_id = add_memory(
        db_path, "长期记忆 核心", kind="preference", importance=0.9,
        source_type="knowledge", source_id=knowledge_id, created_at=NOW - timedelta(days=3),
    )
    add_user(db_path, "other")
    add_message(db_path, "长期记忆 私有", qq="other")

    hits = run(HybridRetriever(db_path, mode="fts").search(
        "owner", "长期记忆", limit=10, now=NOW,
    ))
    keys = {(hit.source_type, hit.source_id) for hit in hits}
    assert ("message", before_id) not in keys
    assert keys == {
        ("message", after_id), ("knowledge", knowledge_id),
        ("knowledge", raw_id), ("memory", memory_id),
    }
    message = next(hit for hit in hits if hit.source_type == "message")
    knowledge = next(
        hit for hit in hits
        if hit.source_type == "knowledge" and hit.source_id == knowledge_id
    )
    raw = next(
        hit for hit in hits
        if hit.source_type == "knowledge" and hit.source_id == raw_id
    )
    memory = next(hit for hit in hits if hit.source_type == "memory")
    assert message.role == "assistant" and message.layer == "archive"
    assert knowledge.content == "长期记忆 摘要"
    assert knowledge.topic == "RAG" and knowledge.origin_type == "message" and knowledge.origin_id == after_id
    assert raw.content == "长期记忆 原文回退"
    assert memory.kind == "preference" and memory.origin_type == "knowledge"
    assert memory.layer == "core" and memory.importance == 0.9
    assert all(hit.matched_by == ("fts",) and hit.vector_score == 0 for hit in hits)


@pytest.mark.parametrize(("query", "matching", "nonmatching"), [
    ("%", "字面%符号", "字面任意符号"),
    ("_", "字面_符号", "字面X符号"),
    ("\\", "字面\\符号", "字面斜杠符号"),
])
def test_short_like_escapes_wildcards(db_path, query, matching, nonmatching):
    wanted = add_message(db_path, matching)
    add_message(db_path, nonmatching)
    hits = run(HybridRetriever(db_path, mode="fts").search(
        "owner", query, limit=10, now=NOW,
    ))
    assert [(hit.source_type, hit.source_id) for hit in hits] == [("message", wanted)]


def test_fts_rank_scores_limit_truncation_and_no_embedder(db_path):
    first = add_message(db_path, "排序词", ts=NOW)
    second = add_message(db_path, "排序词", ts=NOW - timedelta(days=1))
    third = add_message(db_path, "排序词", ts=NOW - timedelta(days=2))
    long_id = add_message(db_path, "截断测试 " + "甲" * 600, ts=NOW)
    hits = run(HybridRetriever(db_path, mode="fts").search(
        "owner", "排序词", limit=2, now=NOW,
    ))
    by_id = {hit.source_id: hit for hit in run(HybridRetriever(db_path, mode="fts").search(
        "owner", "排序词", limit=10, now=NOW,
    ))}
    assert [hit.source_id for hit in hits] == [first, second]
    assert by_id[first].fts_score == pytest.approx(1.0)
    assert by_id[second].fts_score == pytest.approx(0.5)
    assert by_id[third].fts_score == pytest.approx(1 / 3)
    long_hit = run(HybridRetriever(db_path, mode="fts").search(
        "owner", "截断测试", now=NOW,
    ))[0]
    assert long_hit.source_id == long_id
    assert len(long_hit.content) == 500 and long_hit.content.endswith("…[已截断]")


def test_fts_skips_invalid_timestamps(db_path):
    add_message(db_path, "坏时间检索", ts="not-a-time")
    valid = add_message(db_path, "坏时间检索", ts=NOW)
    hits = run(HybridRetriever(db_path, mode="fts").search(
        "owner", "坏时间检索", now=NOW,
    ))
    assert [hit.source_id for hit in hits] == [valid]
    assert hits[0].occurred_at.tzinfo == timezone.utc


def test_vector_semantic_match_calls_query_once_and_filters_users_models(db_path):
    target_text = "没有关键词重合的语义条目"
    target = add_message(db_path, target_text)
    other = add_message(db_path, "另一个用户的更近内容", qq="other")
    provider = FakeProvider(
        documents={target_text: unit(0.9, 0.1), "另一个用户的更近内容": unit()},
        queries={"semantic": unit()},
    )
    embedder = EmbeddingService(db_path, provider)
    index_text(embedder, "owner", "message", target, target_text)
    index_text(embedder, "other", "message", other, "另一个用户的更近内容")
    VectorStore(db_path).upsert(
        "owner", "message", target + 100, unit(), model="other-model",
        content_hash="x", now=NOW,
    )
    provider.query_calls.clear()

    hits = run(HybridRetriever(db_path, embedder, mode="vector").search(
        "owner", "semantic", limit=5, now=NOW,
    ))
    assert [(hit.source_type, hit.source_id) for hit in hits] == [("message", target)]
    assert provider.query_calls == ["semantic"]
    assert hits[0].matched_by == ("vector",) and hits[0].fts_score == 0


def test_vector_stale_or_missing_sources_are_skipped(db_path):
    stale_text = "旧向量正文"
    stale = add_message(db_path, stale_text)
    missing_text = "将被删除"
    missing = add_memory(db_path, missing_text)
    provider = FakeProvider(
        documents={stale_text: unit(), missing_text: unit()}, queries={"semantic": unit()},
    )
    embedder = EmbeddingService(db_path, provider)
    index_text(embedder, "owner", "message", stale, stale_text)
    index_text(embedder, "owner", "memory", missing, missing_text)
    with closing(connect(db_path)) as con, con:
        con.execute("UPDATE messages SET content='正文已变化' WHERE id=?", (stale,))
        con.execute("DELETE FROM memory_items WHERE id=?", (missing,))
    provider.query_calls.clear()
    assert run(HybridRetriever(db_path, embedder, mode="vector").search(
        "owner", "semantic", limit=10, now=NOW,
    )) == []
    assert provider.query_calls == ["semantic"]


def test_stale_vector_can_still_match_fts(db_path):
    original = "原始内容"
    message_id = add_message(db_path, original)
    provider = FakeProvider(documents={original: unit()}, queries={"更新词": unit()})
    embedder = EmbeddingService(db_path, provider)
    index_text(embedder, "owner", "message", message_id, original)
    with closing(connect(db_path)) as con, con:
        con.execute("UPDATE messages SET content='更新词 新正文' WHERE id=?", (message_id,))
    hit = run(HybridRetriever(db_path, embedder).search(
        "owner", "更新词", now=NOW,
    ))[0]
    assert hit.source_id == message_id
    assert hit.matched_by == ("fts",) and hit.vector_score == 0


def test_vector_clear_boundary_does_not_starve_valid_results(db_path):
    provider = FakeProvider(queries={"semantic": unit()})
    embedder = EmbeddingService(db_path, provider)
    store = VectorStore(db_path)
    last_pre = 0
    for index in range(55):
        last_pre = add_message(db_path, f"pre-{index}", ts=NOW - timedelta(days=2))
        store.upsert(
            "owner", "message", last_pre, unit(), model=MODEL,
            content_hash=__import__("hashlib").sha256(f"pre-{index}".encode()).hexdigest(), now=NOW,
        )
    set_clear_after(db_path, last_pre)
    valid_ids = []
    for index in range(4):
        text = f"post-{index}"
        source_id = add_message(db_path, text, ts=NOW - timedelta(hours=index))
        valid_ids.append(source_id)
        store.upsert(
            "owner", "message", source_id, unit(0.8, 0.6), model=MODEL,
            content_hash=__import__("hashlib").sha256(text.encode()).hexdigest(), now=NOW,
        )
    hits = run(HybridRetriever(db_path, embedder, mode="vector").search(
        "owner", "semantic", limit=4, now=NOW,
    ))
    assert {hit.source_id for hit in hits} == set(valid_ids)
    assert len(hits) == 4 and provider.query_calls == ["semantic"]


@pytest.mark.parametrize(("filters", "expected_type"), [
    ({"source_types": ["memory"]}, "memory"),
    ({"layers": ["core"]}, "memory"),
    ({"layers": ["archive"], "source_types": ["knowledge", "memory"]}, "knowledge"),
])
def test_vector_source_and_layer_filters(db_path, filters, expected_type):
    message = add_message(db_path, "message text")
    knowledge = add_knowledge(db_path, summary="knowledge text")
    memory = add_memory(db_path, "memory text")
    documents = {"message text": unit(), "knowledge text": unit(), "memory text": unit()}
    provider = FakeProvider(documents=documents, queries={"semantic": unit()})
    embedder = EmbeddingService(db_path, provider)
    for source_type, source_id, text in (
        ("message", message, "message text"),
        ("knowledge", knowledge, "knowledge text"),
        ("memory", memory, "memory text"),
    ):
        index_text(embedder, "owner", source_type, source_id, text)
    provider.query_calls.clear()
    hits = run(HybridRetriever(db_path, embedder, mode="vector").search(
        "owner", "semantic", limit=10, now=NOW, **filters,
    ))
    assert {hit.source_type for hit in hits} == {expected_type}


def test_vector_no_vectors_returns_empty_but_encodes_once(db_path):
    embedder, provider = service(db_path)
    hits = run(HybridRetriever(db_path, embedder, mode="vector").search(
        "owner", "semantic", now=NOW,
    ))
    assert hits == [] and provider.query_calls == ["semantic"]


def test_hybrid_merges_evidence_and_score_formula(db_path):
    text = "混合证据文本"
    memory_id = add_memory(
        db_path, text, importance=0.8, created_at=NOW - timedelta(days=30),
    )
    provider = FakeProvider(documents={text: unit()}, queries={"混合证据": unit()})
    embedder = EmbeddingService(db_path, provider)
    index_text(embedder, "owner", "memory", memory_id, text)
    provider.query_calls.clear()
    hit = run(HybridRetriever(
        db_path, embedder, half_life_days=30, core_bonus=0.05,
    ).search("owner", "混合证据", now=NOW))[0]
    assert hit.matched_by == ("fts", "vector")
    assert hit.fts_score == pytest.approx(1.0)
    assert hit.vector_score == pytest.approx(1.0)
    assert hit.recency_score == pytest.approx(0.5)
    assert hit.importance_score == pytest.approx(0.8)
    assert hit.layer_bonus == pytest.approx(0.05)
    assert hit.score == pytest.approx(0.35 + 0.45 + 0.05 + 0.08 + 0.05)
    assert provider.query_calls == ["混合证据"]


def test_modes_and_per_call_override_produce_expected_differences(db_path):
    lexical = add_message(db_path, "模式差异关键词")
    semantic_text = "完全不同字面"
    semantic = add_memory(db_path, semantic_text)
    provider = FakeProvider(
        documents={"模式差异关键词": unit(0.0, 1.0), semantic_text: unit()},
        queries={"模式差异": unit()},
    )
    embedder = EmbeddingService(db_path, provider)
    index_text(embedder, "owner", "message", lexical, "模式差异关键词")
    index_text(embedder, "owner", "memory", semantic, semantic_text)
    retriever = HybridRetriever(db_path, embedder)
    fts = run(retriever.search("owner", "模式差异", mode="fts", now=NOW))
    vector = run(retriever.search("owner", "模式差异", mode="vector", now=NOW))
    hybrid = run(retriever.search("owner", "模式差异", mode="hybrid", now=NOW))
    assert [(hit.source_type, hit.source_id) for hit in fts] == [("message", lexical)]
    assert vector[0].source_id == semantic
    assert {(hit.source_type, hit.source_id) for hit in hybrid} == {
        ("message", lexical), ("memory", semantic),
    }
    assert all(hit.mode == "fts" for hit in fts)
    assert all(hit.mode == "vector" for hit in vector)
    assert all(hit.mode == "hybrid" for hit in hybrid)
    assert provider.query_calls == ["模式差异", "模式差异"]


def test_recency_importance_layer_bonus_clamp_future_and_defaults(db_path):
    future_message = add_message(db_path, "共同排序", ts=NOW + timedelta(days=1))
    old_message = add_message(db_path, "共同排序", ts=NOW - timedelta(days=30))
    knowledge = add_knowledge(db_path, summary="共同排序", created_at=NOW)
    high = add_memory(db_path, "共同排序", importance=3.0, created_at=NOW)
    low = add_memory(db_path, "共同排序", importance=-2.0, created_at=NOW)
    invalid = add_memory(db_path, "共同排序", importance=float("inf"), created_at=NOW)
    hits = run(HybridRetriever(db_path, mode="fts").search(
        "owner", "共同排序", limit=10, now=NOW,
    ))
    by_key = {(hit.source_type, hit.source_id): hit for hit in hits}
    assert by_key[("message", future_message)].recency_score == pytest.approx(1.0)
    assert by_key[("message", old_message)].recency_score == pytest.approx(0.5)
    assert by_key[("message", future_message)].importance == DEFAULT_IMPORTANCE
    assert by_key[("knowledge", knowledge)].importance == DEFAULT_IMPORTANCE
    assert by_key[("memory", high)].importance == 1.0
    assert by_key[("memory", low)].importance == 0.0
    assert by_key[("memory", invalid)].importance == DEFAULT_IMPORTANCE
    assert by_key[("memory", high)].layer_bonus == CORE_BONUS
    assert by_key[("message", future_message)].layer_bonus == 0.0


def test_same_conditions_core_bonus_ranks_core_first_and_layers_filter(db_path):
    message = add_message(db_path, "层次排序", ts=NOW)
    memory = add_memory(db_path, "层次排序", importance=0.5, created_at=NOW)
    all_hits = run(HybridRetriever(db_path, mode="fts").search(
        "owner", "层次排序", limit=10, now=NOW,
    ))
    assert all_hits[0].source_type == "memory" and all_hits[0].source_id == memory
    archive = run(HybridRetriever(db_path, mode="fts").search(
        "owner", "层次排序", layers=["archive"], now=NOW,
    ))
    core = run(HybridRetriever(db_path, mode="fts").search(
        "owner", "层次排序", layers=["core"], now=NOW,
    ))
    assert [(hit.source_type, hit.source_id) for hit in archive] == [("message", message)]
    assert [(hit.source_type, hit.source_id) for hit in core] == [("memory", memory)]


def test_tie_break_is_deterministic(db_path):
    message = add_message(db_path, "并列检索", ts=NOW)
    knowledge = add_knowledge(db_path, summary="并列检索", created_at=NOW)
    hits = run(HybridRetriever(db_path, mode="fts", core_bonus=0).search(
        "owner", "并列检索", limit=10, now=NOW,
    ))
    assert [(hit.source_type, hit.source_id) for hit in hits] == [
        ("knowledge", knowledge), ("message", message),
    ]


def test_core_memories_sort_filter_truncate_and_do_not_call_embedder(db_path):
    high_old = add_memory(
        db_path, "高优先" + "甲" * 600, importance=2.0,
        created_at=NOW - timedelta(days=1), source_type="message", source_id=7,
        last_accessed="2020-01-01T00:00:00+00:00",
    )
    high_new = add_memory(db_path, "高优先新", importance=1.0, created_at=NOW)
    low = add_memory(db_path, "低优先", importance=-1.0, created_at=NOW)
    add_memory(db_path, " ", importance=1.0)
    add_memory(db_path, "坏时间", importance=1.0, created_at="bad")
    add_memory(db_path, "他人", qq="other", importance=1.0)
    embedder, provider = service(db_path)
    retriever = HybridRetriever(db_path, embedder)
    memories = retriever.core_memories("owner", limit=3)
    assert [item.memory_id for item in memories] == [high_new, high_old, low]
    assert memories[1].importance == 1.0
    assert len(memories[1].content) == 500 and memories[1].content.endswith("…[已截断]")
    assert memories[1].origin_type == "message" and memories[1].origin_id == 7
    assert provider.query_calls == [] and provider.document_calls == []
    with closing(connect(db_path)) as con:
        assert con.execute(
            "SELECT last_accessed FROM memory_items WHERE id=?", (high_old,),
        ).fetchone()[0] == "2020-01-01T00:00:00+00:00"


@pytest.mark.parametrize(("user_id", "limit"), [
    ("", 5), (1, 5), ("owner", 0), ("owner", 51), ("owner", True),
])
def test_core_memories_validation(db_path, user_id, limit):
    with pytest.raises(ValueError):
        HybridRetriever(db_path, mode="fts").core_memories(user_id, limit)


def snapshot(path):
    with closing(connect(path)) as con:
        result = {}
        for table in (
            "users", "messages", "agent_state", "knowledge_notes", "memory_items",
            "embeddings", "daily_events", "outbox",
        ):
            columns = [row[1] for row in con.execute(f"PRAGMA table_info({table})")]
            order = " ORDER BY rowid" if table not in {"agent_state"} else " ORDER BY user_id,key"
            result[table] = (
                tuple(columns),
                [tuple(row) for row in con.execute(f"SELECT * FROM {table}{order}")],
            )
        result["embedding_vectors_count"] = con.execute(
            "SELECT count(*) FROM embedding_vectors"
        ).fetchone()[0]
        return result


def test_all_modes_and_core_memories_are_read_only(db_path):
    message_text = "只读检索内容"
    message = add_message(db_path, message_text)
    knowledge = add_knowledge(db_path, summary=message_text)
    memory = add_memory(
        db_path, message_text, last_accessed="2020-01-01T00:00:00+00:00",
    )
    provider = FakeProvider(
        documents={message_text: unit()}, queries={"只读检索": unit()},
    )
    embedder = EmbeddingService(db_path, provider)
    for source_type, source_id in (
        ("message", message), ("knowledge", knowledge), ("memory", memory),
    ):
        index_text(embedder, "owner", source_type, source_id, message_text)
    before = snapshot(db_path)
    retriever = HybridRetriever(db_path, embedder)
    for mode in MODES:
        assert run(retriever.search("owner", "只读检索", mode=mode, now=NOW))
    assert retriever.core_memories("owner")
    assert snapshot(db_path) == before

@pytest.mark.parametrize("mode", ["fts", "vector", "hybrid"])
def test_memory_search_filters_status_scope_and_user_in_all_modes(db_path, mode):
    active = add_memory(db_path, "作用域线索 当前用户有效记忆")
    superseded = add_memory(db_path, "作用域线索 已替代记忆", status="superseded")
    faded = add_memory(db_path, "作用域线索 已淡出记忆", status="faded")
    project = add_memory(db_path, "作用域线索 项目范围记忆", scope="project:x")
    other = add_memory(db_path, "作用域线索 其他用户记忆", qq="other")
    embedder, _provider = service(db_path, FakeProvider(queries={"作用域线索": unit()}))
    for qq, memory_id, content in [
        ("owner", active, "作用域线索 当前用户有效记忆"),
        ("owner", superseded, "作用域线索 已替代记忆"),
        ("owner", faded, "作用域线索 已淡出记忆"),
        ("owner", project, "作用域线索 项目范围记忆"),
        ("other", other, "作用域线索 其他用户记忆"),
    ]:
        index_text(embedder, qq, "memory", memory_id, content)
    retriever = HybridRetriever(db_path, embedder if mode != "fts" else None, mode=mode)
    default_hits = run(retriever.search(
        "owner", "作用域线索", mode=mode, source_types=["memory"], now=NOW,
    ))
    project_hits = run(retriever.search(
        "owner", "作用域线索", mode=mode, source_types=["memory"], scope="project:x", now=NOW,
    ))
    assert [hit.source_id for hit in default_hits] == [active]
    assert [hit.source_id for hit in project_hits] == [project]
    assert [item.memory_id for item in retriever.core_memories("owner")] == [active]
    assert [item.memory_id for item in retriever.core_memories("owner", scope="project:x")] == [project]


def test_memory_scope_validation_precedes_embedder(db_path):
    embedder, provider = service(db_path)
    retriever = HybridRetriever(db_path, embedder)
    for scope in ("", "   ", None, 1):
        with pytest.raises(ValueError):
            run(retriever.search("owner", "query", scope=scope, now=NOW))
    with pytest.raises(ValueError):
        retriever.core_memories("owner", scope=" ")
    assert provider.query_calls == []
