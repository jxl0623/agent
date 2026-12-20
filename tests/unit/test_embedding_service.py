import asyncio
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

from scripts import backfill_embeddings
from src.core.embedding_service import EmbeddingService
from src.core.vector_store import EMBEDDING_DIM, VectorStore
from src.providers.embeddings import EmbeddingError
from src.storage.db import MIGRATIONS, connect, migrate


NOW = datetime(2026, 12, 19, 4, 0, tzinfo=timezone.utc)


def unit(first=1.0, second=0.0):
    return [first, second] + [0.0] * (EMBEDDING_DIM - 2)


class FakeProvider:
    model_id = "fake-model"
    dimension = EMBEDDING_DIM

    def __init__(self):
        self.document_calls = []
        self.query_calls = []
        self.fail = False
        self.invalid = False

    async def embed_documents(self, texts):
        self.document_calls.append(list(texts))
        if self.fail:
            raise RuntimeError("sensitive fixture body")
        if self.invalid:
            return [[1.0] for _ in texts]
        return [unit(0.0, 1.0) if "far" in text else unit(1.0, 0.0) for text in texts]

    async def embed_query(self, text):
        self.query_calls.append(text)
        if self.fail:
            raise RuntimeError("sensitive query")
        return [1.0] if self.invalid else unit(1.0, 0.0)


def run(awaitable):
    return asyncio.run(awaitable)


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "service.db"
    with closing(connect(path)) as con:
        migrate(con)
    return path


def test_index_text_is_idempotent_and_content_change_reembeds(db_path):
    provider = FakeProvider()
    service = EmbeddingService(db_path, provider)
    first = run(service.index_text("owner", "message", 1, "same text", NOW))
    assert first == 1
    assert run(service.index_text("owner", "message", 1, "same text", NOW + timedelta(minutes=1))) is None
    updated = run(service.index_text("owner", "message", 1, "changed text", NOW + timedelta(minutes=2)))
    assert updated == first
    assert provider.document_calls == [["same text"], ["changed text"]]
    stored = service.store.get("owner", "message", 1, model=provider.model_id)
    assert stored.updated_at == NOW + timedelta(minutes=2)


def test_index_text_rejects_naive_now_even_when_content_unchanged(db_path):
    provider = FakeProvider()
    service = EmbeddingService(db_path, provider)
    assert run(service.index_text("owner", "message", 1, "same text", NOW)) == 1
    calls = len(provider.document_calls)
    with pytest.raises(ValueError):
        run(service.index_text("owner", "message", 1, "same text", NOW.replace(tzinfo=None)))
    assert len(provider.document_calls) == calls


@pytest.mark.parametrize("text", [None, "", "   ", 1])
def test_index_text_rejects_blank_without_provider(db_path, text):
    provider = FakeProvider()
    with pytest.raises(ValueError):
        run(EmbeddingService(db_path, provider).index_text("owner", "message", 1, text, NOW))
    assert provider.document_calls == []


@pytest.mark.parametrize("invalid", [False, True])
def test_provider_failure_or_wrong_dimension_writes_nothing(db_path, invalid):
    provider = FakeProvider()
    provider.invalid = invalid
    provider.fail = not invalid
    with pytest.raises(EmbeddingError) as error:
        run(EmbeddingService(db_path, provider).index_text("owner", "message", 1, "private text", NOW))
    assert error.value.code in {"embedding_failed", "invalid_embedding"}
    assert "private text" not in str(error.value)
    assert VectorStore(db_path).count() == 0


def test_search_uses_query_embedding_filters_and_user_isolation(db_path):
    provider = FakeProvider()
    service = EmbeddingService(db_path, provider)
    run(service.index_text("owner", "message", 1, "near document", NOW))
    run(service.index_text("owner", "memory", 2, "far document", NOW))
    run(service.index_text("other", "message", 99, "near private", NOW))

    hits = run(service.search("owner", "semantic query", 5))
    assert provider.query_calls == ["semantic query"]
    assert [(hit.source_type, hit.source_id) for hit in hits] == [("message", 1), ("memory", 2)]
    assert hits[0].distance < hits[1].distance
    assert [hit.source_id for hit in run(service.search(
        "owner", "semantic query", source_types=["memory"],
    ))] == [2]
    assert all(hit.source_id != 99 for hit in hits)


@pytest.mark.parametrize("query,limit,source_types", [
    ("", 5, None), ("query", 0, None), ("query", True, None),
    ("query", 5, "message"), ("query", 5, ["bad"]),
])
def test_search_validation_precedes_provider(db_path, query, limit, source_types):
    provider = FakeProvider()
    with pytest.raises(ValueError):
        run(EmbeddingService(db_path, provider).search(
            "owner", query, limit, source_types=source_types,
        ))
    assert provider.query_calls == []


def seed_sources(path):
    with closing(connect(path)) as con, con:
        con.execute("INSERT INTO users(qq,created_at) VALUES ('owner',?)", (NOW.isoformat(),))
        con.execute("INSERT INTO users(qq,created_at) VALUES ('other',?)", (NOW.isoformat(),))
        con.executemany(
            "INSERT INTO messages(user_id,role,content,ts) VALUES (?,?,?,?)",
            [
                (1, "user", "message near", NOW.isoformat()),
                (1, "assistant", "assistant far", NOW.isoformat()),
                (1, "system", "system excluded", NOW.isoformat()),
                (1, "user", "   ", NOW.isoformat()),
                (2, "user", "other private", NOW.isoformat()),
            ],
        )
        con.executemany(
            "INSERT INTO knowledge_notes(user_id,summary,raw,created_at) VALUES (?,?,?,?)",
            [
                (1, "summary near", "raw should not be used", NOW.isoformat()),
                (1, " ", "raw fallback far", NOW.isoformat()),
                (1, None, " ", NOW.isoformat()),
                (2, "other note", "other raw", NOW.isoformat()),
            ],
        )
        con.executemany(
            "INSERT INTO memory_items(user_id,kind,content,created_at) VALUES (?,?,?,?)",
            [
                (1, "fact", "memory near", NOW.isoformat()),
                (1, "fact", " ", NOW.isoformat()),
                (2, "fact", "other memory", NOW.isoformat()),
            ],
        )


def test_backfill_dry_run_batches_skips_repeats_force_and_isolates_users(db_path):
    seed_sources(db_path)
    provider = FakeProvider()
    service = EmbeddingService(db_path, provider)

    dry = run(service.backfill("owner", batch_size=2, dry_run=True, now=NOW))
    assert dry["scanned"] == 8
    assert dry["embedded"] == 0
    assert dry["would_embed"] == 5
    assert dry["skipped_blank"] == 3
    assert provider.document_calls == []
    assert service.store.count() == 0

    first = run(service.backfill("owner", batch_size=2, now=NOW))
    assert first["scanned"] == 8
    assert first["embedded"] == 5
    assert first["skipped_blank"] == 3
    assert [len(batch) for batch in provider.document_calls] == [2, 2, 1]
    flattened = [text for batch in provider.document_calls for text in batch]
    assert "summary near" in flattened and "raw fallback far" in flattened
    assert "raw should not be used" not in flattened
    assert "system excluded" not in flattened and "other private" not in flattened
    assert service.store.count(user_id="owner") == 5
    assert service.store.count(user_id="other") == 0

    calls = len(provider.document_calls)
    repeat = run(service.backfill("owner", batch_size=2, now=NOW + timedelta(minutes=1)))
    assert repeat["embedded"] == 0
    assert repeat["skipped_unchanged"] == 5
    assert len(provider.document_calls) == calls

    forced = run(service.backfill("owner", batch_size=3, force=True, now=NOW + timedelta(minutes=2)))
    assert forced["embedded"] == 5
    assert [len(batch) for batch in provider.document_calls[calls:]] == [3, 2]
    assert service.store.count(user_id="owner") == 5


@pytest.mark.parametrize("kwargs", [
    {"user_id": "", "batch_size": 1},
    {"user_id": "owner", "batch_size": 0},
    {"user_id": "owner", "batch_size": True},
    {"user_id": "owner", "source_types": []},
    {"user_id": "owner", "source_types": ["bad"]},
    {"user_id": "owner", "source_types": ["message", "message"]},
    {"user_id": "owner", "force": 1},
    {"user_id": "owner", "dry_run": 1},
    {"user_id": "owner", "now": NOW.replace(tzinfo=None)},
])
def test_backfill_validation(db_path, kwargs):
    provider = FakeProvider()
    with pytest.raises(ValueError):
        run(EmbeddingService(db_path, provider).backfill(**kwargs))
    assert provider.document_calls == []


def test_script_requires_explicit_db():
    with pytest.raises(SystemExit):
        backfill_embeddings.main(["--user", "owner", "--dry-run"])


def test_backfill_script_refuses_unmigrated_database_without_changing_it(tmp_path):
    path = tmp_path / "v8.db"
    with closing(connect(path)) as con:
        for version in range(1, 9):
            con.executescript(MIGRATIONS[version].read_text(encoding="utf-8"))
            con.execute(
                "INSERT INTO schema_version(version,applied_at) VALUES (?,?)",
                (version, NOW.isoformat()),
            )
            con.commit()
    before = path.read_bytes()
    for extra in ([], ["--dry-run"]):
        with pytest.raises(SystemExit):
            backfill_embeddings.main(["--db", str(path), "--user", "owner", *extra])
        assert path.read_bytes() == before
        assert list(tmp_path.glob("v8.db.*.bak")) == []
        with closing(connect(path)) as con:
            assert con.execute("SELECT max(version) FROM schema_version").fetchone()[0] == 8
            assert con.execute(
                "SELECT count(*) FROM sqlite_master WHERE name='embeddings'"
            ).fetchone()[0] == 0


def test_backfill_script_dry_run_does_not_load_model_or_write(db_path, monkeypatch, capsys):
    seed_sources(db_path)
    before = db_path.read_bytes()
    monkeypatch.setattr(
        "src.providers.embeddings.LocalBGEEmbeddingProvider._load_model",
        lambda self: pytest.fail("dry-run must not load model"),
    )
    assert backfill_embeddings.main([
        "--db", str(db_path), "--user", "owner", "--dry-run",
        "--model-path", str(db_path.parent / "missing-model"),
    ]) == 0
    assert db_path.read_bytes() == before
    output = capsys.readouterr().out
    assert '"dry_run": true' in output
    assert '"would_embed": 5' in output
    assert "message near" not in output


def test_backfill_memory_only_scans_active_rows(db_path):
    with closing(connect(db_path)) as con, con:
        con.execute("INSERT INTO users(qq,created_at) VALUES ('owner',?)", (NOW.isoformat(),))
        uid = con.execute("SELECT id FROM users WHERE qq='owner'").fetchone()[0]
        for status, content in [
            ("active", "active memory"),
            ("superseded", "superseded memory"),
            ("faded", "faded memory"),
        ]:
            con.execute(
                "INSERT INTO memory_items(user_id,kind,content,importance,created_at,scope,status,updated_at) "
                "VALUES (?,?,?,?,?,'user',?,?)",
                (uid, "experience", content, 0.5, NOW.isoformat(), status, NOW.isoformat()),
            )
    provider = FakeProvider()
    service = EmbeddingService(db_path, provider)
    result = run(service.backfill("owner", source_types=("memory",), now=NOW))
    assert result["scanned"] == result["embedded"] == 1
    assert provider.document_calls == [["active memory"]]
    assert service.store.count(user_id="owner", source_type="memory") == 1
