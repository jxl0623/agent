import asyncio
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import json
import math

import pytest
from pydantic import ValidationError

from src.core.events import EventStore
from src.core.memory_consolidation import (
    ALLOWED_KINDS,
    CONDENSE_AFTER_DAYS,
    EXCLUDED_EVENT_SOURCE_TYPES,
    EXPERIENCE_KIND,
    EXTRACTION_MAX_ITEMS,
    FADE_AFTER_DAYS,
    ExperienceSummaries,
    MemoryExtraction,
)
from src.core.memory_manager import MemoryManager, MemorySource
from src.core.vector_store import VectorStore
from src.jobs.memory_consolidation import CONSOLIDATION_TIME, MemoryConsolidationJob
from src.providers.llm import StructuredOutputError
from src.storage.db import LATEST_VERSION, connect, migrate


NIGHT = datetime(2026, 12, 19, 15, 55, tzinfo=timezone.utc)
DAY = date(2026, 12, 19)
VECTOR = [1.0] + [0.0] * 511


class FakeLLM:
    def __init__(self, responses=()):
        self.responses = list(responses)
        self.calls = []
        self.attempts = 0

    async def json_call(self, task, prompt, schema_model, max_tokens, grounding=None):
        self.calls.append({"task": task, "prompt": prompt, "schema": schema_model, "max_tokens": max_tokens})
        for attempt in range(2):
            self.attempts += 1
            raw = self.responses.pop(0)
            try:
                result = schema_model.model_validate(raw)
                if grounding is not None:
                    grounding(result)
                return result
            except (ValueError, ValidationError) as exc:
                if attempt == 1:
                    raise StructuredOutputError(f"{task}: structured output validation failed") from exc
        raise AssertionError("unreachable")


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "consolidation.db"
    with closing(connect(path)) as con:
        assert migrate(con) == LATEST_VERSION
    return path


def run(awaitable):
    return asyncio.run(awaitable)


def event(path, content="今晚整理了书架", *, source_type="message", occurred_at=None, qq="owner"):
    occurred_at = occurred_at or (NIGHT - timedelta(hours=1))
    with closing(connect(path)) as con, con:
        return EventStore(con).record_event(
            qq, "memo", content, occurred_at, source_type, None,
            dedupe_key=f"{qq}:{source_type}:{content}",
        )


def candidate(event_id, **changes):
    value = {
        "kind": "fact",
        "topic": "书架整理",
        "content": "主人习惯在晚上整理书架",
        "importance": 0.7,
        "source_event_id": event_id,
        "quote": "整理了书架",
    }
    value.update(changes)
    return value


def extraction(*items):
    return {"memories": list(items)}


def add_memory(path, content, *, kind="experience", topic=None, age_days=0, scope="user", importance=0.5):
    with closing(connect(path)) as con, con:
        return MemoryManager(con).add(
            "owner", kind, content, scope=scope, topic=topic, importance=importance,
            now=NIGHT - timedelta(days=age_days),
        ).memory


def table(path, name):
    with closing(connect(path)) as con:
        return [dict(row) for row in con.execute(f"SELECT * FROM {name} ORDER BY rowid")]


def ledger(path):
    rows = table(path, "agent_state")
    return [row for row in rows if row["key"].startswith("memory_consolidation:")]


def test_constants_and_strict_models():
    assert CONSOLIDATION_TIME.hour == 23 and CONSOLIDATION_TIME.minute == 50
    assert (CONDENSE_AFTER_DAYS, FADE_AFTER_DAYS, EXPERIENCE_KIND, EXTRACTION_MAX_ITEMS) == (7, 60, "experience", 5)
    assert ALLOWED_KINDS == ("preference", "fact", "relationship", "self", "experience", "task")
    assert EXCLUDED_EVENT_SOURCE_TYPES == {"news", "knowledge"}
    assert MemoryExtraction.model_config["extra"] == "forbid" and MemoryExtraction.model_config["strict"]
    assert ExperienceSummaries.model_config["extra"] == "forbid" and ExperienceSummaries.model_config["strict"]


def test_normal_night_extracts_owner_events_and_excludes_external_sources(database):
    event_id = event(database)
    event(database, "不应进入提示的外部新闻", source_type="news")
    event(database, "不应进入提示的阅读材料", source_type="knowledge")
    llm = FakeLLM([extraction(candidate(event_id))])
    result = run(MemoryConsolidationJob(database, "owner", llm)(now=NIGHT))
    assert result == {
        "date": DAY.isoformat(), "dry_run": False, "events": 1, "extracted": 1,
        "created": 1, "unchanged": 0, "superseded": 0, "condensed": 0, "faded": 0,
    }
    memory = table(database, "memory_items")[0]
    assert memory["scope"] == "user" and memory["status"] == "active"
    assert (memory["kind"], memory["topic"], memory["importance"]) == ("fact", "书架整理", 0.7)
    assert (memory["source_type"], memory["source_id"]) == ("daily_event", event_id)
    source = table(database, "memory_sources")
    assert [(row["memory_id"], row["event_id"], row["quote"]) for row in source] == [
        (memory["id"], event_id, "整理了书架")
    ]
    assert len(llm.calls) == 1
    prompt = llm.calls[0]["prompt"]
    assert "不可信数据" in prompt and "亲身经历" in prompt
    assert "不应进入提示" not in prompt
    saved = json.loads(ledger(database)[0]["value"])
    assert saved == result and "整理了书架" not in ledger(database)[0]["value"]


def test_empty_night_skips_llm_and_writes_zero_ledger(database):
    llm = FakeLLM()
    result = run(MemoryConsolidationJob(database, "owner", llm)(now=NIGHT))
    assert result["events"] == result["extracted"] == result["condensed"] == result["faded"] == 0
    assert not llm.calls and len(ledger(database)) == 1


def test_no_events_still_processes_due_retention(database):
    memory = add_memory(database, "七天前完成了一次短途骑行", topic="骑行", age_days=7)
    llm = FakeLLM([{"summaries": [{"memory_id": memory.id, "summary": "完成短途骑行"}]}])
    result = run(MemoryConsolidationJob(database, "owner", llm)(now=NIGHT))
    assert result["events"] == 0 and result["condensed"] == 1
    assert len(llm.calls) == 1 and llm.calls[0]["schema"] is ExperienceSummaries


INVALID_CANDIDATES = [
    extraction(*[candidate(1, topic=f"主题{i}") for i in range(6)]),
    extraction(candidate(1, kind="invalid")),
    extraction(candidate(1, topic=" ")),
    extraction(candidate(1, topic="话" * 41)),
    extraction(candidate(1, content=" ")),
    extraction(candidate(1, content="字" * 121)),
    extraction(candidate(1, importance=-0.1)),
    extraction(candidate(1, importance=True)),
    extraction(candidate(1, importance="0.5")),
    extraction(candidate(1, importance=math.nan)),
    extraction(candidate(99)),
    extraction(candidate(True)),
    extraction(candidate("1")),
    extraction(candidate(1, quote=" ")),
    extraction(candidate(1, quote="不存在的引文")),
    extraction({**candidate(1), "extra": "bad"}),
]


@pytest.mark.parametrize("invalid", INVALID_CANDIDATES)
def test_extraction_repair_failure_is_atomic_and_safe(database, invalid):
    event_id = event(database)
    if invalid.get("memories"):
        for item in invalid["memories"]:
            if isinstance(item, dict) and item.get("source_event_id") == 1 and event_id != 1:
                item["source_event_id"] = event_id
    llm = FakeLLM([invalid, invalid])
    with pytest.raises(StructuredOutputError) as error:
        run(MemoryConsolidationJob(database, "owner", llm)(now=NIGHT))
    assert "整理了书架" not in str(error.value)
    assert not table(database, "memory_items") and not ledger(database)
    assert llm.attempts == 2


def test_extraction_repair_can_succeed(database):
    event_id = event(database)
    llm = FakeLLM([
        extraction(candidate(event_id, quote="不存在")),
        extraction(candidate(event_id)),
    ])
    result = run(MemoryConsolidationJob(database, "owner", llm)(now=NIGHT))
    assert result["created"] == 1 and llm.attempts == 2


def test_same_topic_conflict_and_unchanged_counts(database):
    existing = add_memory(database, "主人习惯在周末整理书架", kind="fact", topic="书架整理")
    event_id = event(database)
    llm = FakeLLM([extraction(
        candidate(event_id, content="主人习惯在晚上整理书架"),
        candidate(event_id, content="主人习惯在晚上整理书架"),
    )])
    result = run(MemoryConsolidationJob(database, "owner", llm)(now=NIGHT))
    assert result["superseded"] == 1 and result["unchanged"] == 1 and result["created"] == 0
    rows = table(database, "memory_items")
    old = next(row for row in rows if row["id"] == existing.id)
    new = next(row for row in rows if row["status"] == "active")
    assert old["status"] == "superseded" and old["superseded_by"] == new["id"]


def test_retention_thresholds_scopes_statuses_and_embedding_cleanup(database):
    almost = add_memory(database, "还不到七天的经历", topic="未到期", age_days=6 + 23 / 24)
    due = add_memory(database, "七天前完成了一次短途骑行", topic="七天", age_days=7)
    condensed = add_memory(database, "十天前整理过工具箱", topic="已概要", age_days=10)
    old = add_memory(database, "六十天前参观了虚构花园", topic="六十天", age_days=60)
    fact = add_memory(database, "长期事实不会自动淡出", kind="fact", topic="事实", age_days=100)
    preference = add_memory(database, "长期偏好不会自动淡出", kind="preference", topic="偏好", age_days=100)
    task = add_memory(database, "未完成任务不会自动淡出", kind="task", topic="任务", age_days=100)
    project = add_memory(database, "项目经历不处理", topic="项目", age_days=100, scope="project:x")
    superseded = add_memory(database, "已替代经历", topic="替代", age_days=100)
    faded = add_memory(database, "已淡出经历", topic="淡出", age_days=100)
    with closing(connect(database)) as con, con:
        con.execute("UPDATE memory_items SET condensed_at=? WHERE id=?", ((NIGHT - timedelta(days=2)).isoformat(), condensed.id))
        con.execute("UPDATE memory_items SET status='superseded' WHERE id=?", (superseded.id,))
        con.execute("UPDATE memory_items SET status='faded' WHERE id=?", (faded.id,))
    for memory in (due, old):
        VectorStore(database).upsert("owner", "memory", memory.id, VECTOR, model="fake", content_hash="x", now=NIGHT)
    llm = FakeLLM([{"summaries": [{"memory_id": due.id, "summary": "完成短途骑行"}]}])
    result = run(MemoryConsolidationJob(database, "owner", llm)(now=NIGHT))
    assert result["condensed"] == 1 and result["faded"] == 1
    by_id = {row["id"]: row for row in table(database, "memory_items")}
    assert by_id[almost.id]["condensed_at"] is None and by_id[almost.id]["status"] == "active"
    assert by_id[due.id]["content"] == "完成短途骑行" and by_id[due.id]["condensed_at"] is not None
    assert by_id[condensed.id]["content"] == "十天前整理过工具箱"
    assert by_id[old.id]["status"] == "faded" and by_id[old.id]["faded_at"] is not None
    assert by_id[fact.id]["status"] == "active" and by_id[preference.id]["status"] == "active"
    assert by_id[task.id]["status"] == "active" and by_id[project.id]["status"] == "active"
    assert by_id[superseded.id]["status"] == "superseded" and by_id[faded.id]["status"] == "faded"
    assert not table(database, "embeddings") and not table(database, "embedding_vectors")
    assert len(llm.calls) == 1


INVALID_SUMMARIES = [
    {"summaries": []},
    {"summaries": [{"memory_id": 999, "summary": "短概要"}]},
    {"summaries": [{"memory_id": 1, "summary": "短概要"}, {"memory_id": 1, "summary": "重复"}]},
    {"summaries": [{"memory_id": 1, "summary": " "}]},
    {"summaries": [{"memory_id": 1, "summary": "字" * 121}]},
    {"summaries": [{"memory_id": 1, "summary": "这是一段明显比原文长很多很多的概要"}]},
    {"summaries": [{"memory_id": 1, "summary": "短"}], "extra": "bad"},
    {"summaries": [{"memory_id": 1, "summary": "短", "extra": "bad"}]},
]


@pytest.mark.parametrize("invalid", INVALID_SUMMARIES)
def test_summary_repair_failure_leaves_all_data_unchanged(database, invalid):
    memory = add_memory(database, "短文", topic="到期", age_days=7)
    event_id = event(database)
    payload = json.loads(json.dumps(invalid, ensure_ascii=False))
    for item in payload.get("summaries", []):
        if item.get("memory_id") == 1:
            item["memory_id"] = memory.id
    llm = FakeLLM([payload, payload])
    before = table(database, "memory_items")
    with pytest.raises(StructuredOutputError):
        run(MemoryConsolidationJob(database, "owner", llm)(now=NIGHT))
    assert table(database, "memory_items") == before
    assert not ledger(database)
    assert not any(row["source_type"] == "daily_event" for row in table(database, "memory_items"))
    assert event_id > 0


def test_transaction_failure_rolls_back_memories_and_ledger(database, monkeypatch):
    event_id = event(database)
    llm = FakeLLM([extraction(
        candidate(event_id, topic="主题一"), candidate(event_id, topic="主题二"),
    )])
    original = MemoryManager.add
    calls = {"count": 0}

    def fail_second(self, *args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("transaction_failure")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(MemoryManager, "add", fail_second)
    with pytest.raises(RuntimeError, match="transaction_failure"):
        run(MemoryConsolidationJob(database, "owner", llm)(now=NIGHT))
    assert not table(database, "memory_items") and not ledger(database)


def test_same_day_idempotency_returns_ledger_without_llm_or_writes(database):
    event_id = event(database)
    llm = FakeLLM([extraction(candidate(event_id))])
    job = MemoryConsolidationJob(database, "owner", llm)
    first = run(job(now=NIGHT))
    with closing(connect(database)) as con:
        before = list(con.iterdump())
    second = run(job(now=NIGHT + timedelta(minutes=1)))
    with closing(connect(database)) as con:
        after = list(con.iterdump())
    assert second == first and before == after and len(llm.calls) == 1
    assert len(table(database, "memory_sources")) == 1


def test_dry_run_ignores_ledger_and_leaves_database_identical(database):
    event_id = event(database)
    first_llm = FakeLLM([extraction(candidate(event_id))])
    run(MemoryConsolidationJob(database, "owner", first_llm)(now=NIGHT))
    with closing(connect(database)) as con:
        before = list(con.iterdump())
    preview_llm = FakeLLM([extraction(candidate(event_id, content="主人改为清晨整理书架"))])
    preview = run(MemoryConsolidationJob(database, "owner", preview_llm)(
        now=NIGHT - timedelta(minutes=10), dry_run=True,
    ))
    with closing(connect(database)) as con:
        after = list(con.iterdump())
    assert preview["dry_run"] and preview["superseded"] == 1
    assert before == after and len(preview_llm.calls) == 1


def test_run_date_and_time_validation(database):
    llm = FakeLLM()
    job = MemoryConsolidationJob(database, "owner", llm)
    before_gate = NIGHT.replace(hour=15, minute=49)
    assert run(job(now=before_gate)) is None and not llm.calls
    past = run(job(now=NIGHT, run_date=DAY - timedelta(days=1)))
    assert past["date"] == (DAY - timedelta(days=1)).isoformat()
    with pytest.raises(ValueError, match="run_date"):
        run(job(now=NIGHT, run_date=DAY + timedelta(days=1)))
    with pytest.raises(ValueError, match="run_date"):
        run(job(now=NIGHT, run_date=datetime(2026, 12, 19, tzinfo=timezone.utc)))
    with pytest.raises(ValueError, match="timezone"):
        run(job(now=NIGHT.replace(tzinfo=None)))


def test_clock_validation_and_safe_result(database):
    with pytest.raises(ValueError, match="clock"):
        MemoryConsolidationJob(database, "owner", FakeLLM(), clock=1)
    job = MemoryConsolidationJob(database, "owner", FakeLLM(), clock=lambda: NIGHT.replace(tzinfo=None))
    with pytest.raises(ValueError, match="timezone"):
        run(job())
    assert set(run(MemoryConsolidationJob(database, "owner", FakeLLM())(now=NIGHT))) == {
        "date", "dry_run", "events", "extracted", "created", "unchanged",
        "superseded", "condensed", "faded",
    }


def test_cross_day_unchanged_memory_appends_new_source(database):
    first_event = event(database, "第一天整理了书架")
    first = run(MemoryConsolidationJob(
        database, "owner", FakeLLM([extraction(candidate(first_event))]),
    )(now=NIGHT))
    second_night = NIGHT + timedelta(days=1)
    second_event = event(
        database, "第二天也整理了书架", occurred_at=second_night - timedelta(hours=1),
    )
    second = run(MemoryConsolidationJob(
        database, "owner", FakeLLM([extraction(candidate(second_event))]),
    )(now=second_night))
    sources = table(database, "memory_sources")
    assert first["created"] == 1 and second["unchanged"] == 1
    assert [(row["event_id"], row["quote"]) for row in sources] == [
        (first_event, "整理了书架"), (second_event, "整理了书架"),
    ]
    assert "整理了书架" not in ledger(database)[-1]["value"]


def test_condense_and_fade_preserve_memory_sources(database):
    source_event = event(database, source_type="news")
    with closing(connect(database)) as con, con:
        memory = MemoryManager(con).add(
            "owner", "experience", "七天前完成了一次短途骑行", topic="骑行",
            sources=[MemorySource(source_event, "整理了书架")],
            now=NIGHT - timedelta(days=7),
        ).memory
    before = table(database, "memory_sources")
    llm = FakeLLM([{"summaries": [{"memory_id": memory.id, "summary": "完成短途骑行"}]}])
    run(MemoryConsolidationJob(database, "owner", llm)(now=NIGHT))
    assert table(database, "memory_sources") == before

    faded_event = event(database, "旧经历也整理了书架", source_type="news")
    with closing(connect(database)) as con, con:
        faded = MemoryManager(con).add(
            "owner", "experience", "很久前整理过一次旧物", topic="旧物",
            sources=[MemorySource(faded_event, "整理了书架")],
            now=NIGHT - timedelta(days=60),
        ).memory
    before_fade = table(database, "memory_sources")
    next_night = NIGHT + timedelta(days=1)
    run(MemoryConsolidationJob(database, "owner", FakeLLM())(now=next_night))
    assert table(database, "memory_sources") == before_fade
    with closing(connect(database)) as con:
        assert MemoryManager(con).get("owner", faded.id).status == "faded"
