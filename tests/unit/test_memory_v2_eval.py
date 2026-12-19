import asyncio
from collections import Counter
from contextlib import closing
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import tempfile

import pytest

import scripts.eval_memory_v2 as evaluation
from scripts.eval_memory_v2 import (
    CATEGORY_COUNTS,
    MODES,
    OWNER_USER,
    OTHER_USER,
    _effective_content,
    _grams,
    _metrics,
    _score_case,
    dataset_digest,
    load_dataset,
    report_exit_code,
    run_seed,
    seed_database,
    validate_dataset,
    write_report,
)
from src.core.embedding_service import EmbeddingService
from src.core.hybrid_retrieval import HybridHit
from src.providers.embeddings import EMBEDDING_DIM
from src.storage.db import connect


DATASET_PATH = Path(__file__).parents[1] / "eval" / "memory_v2_dataset.json"


class FakeProvider:
    model_id = "fake-memory-v2"
    dimension = EMBEDDING_DIM

    def __init__(self):
        self.document_calls = []
        self.query_calls = []

    @staticmethod
    def _vector(text):
        values = [0.0] * EMBEDDING_DIM
        compact = "".join(text.casefold().split())
        tokens = [compact[index:index + 2] for index in range(max(1, len(compact) - 1))]
        if not tokens:
            tokens = ["empty"]
        for token in tokens:
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            index = int.from_bytes(digest[:2], "big") % EMBEDDING_DIM
            values[index] += 1.0 if digest[2] % 2 else -1.0
        norm = math.sqrt(sum(value * value for value in values)) or 1.0
        return [value / norm for value in values]

    async def embed_documents(self, texts):
        self.document_calls.append(list(texts))
        return [self._vector(text) for text in texts]

    async def embed_query(self, text):
        self.query_calls.append(text)
        return self._vector(text)


def load_real_dataset():
    return load_dataset(DATASET_PATH)


def run(awaitable):
    return asyncio.run(awaitable)


def test_real_dataset_contract_and_scale():
    dataset = load_real_dataset()
    assert dataset["version"] == 1
    assert len(dataset["cases"]) == 50
    assert len(dataset["documents"]) == 92
    assert Counter(case["category"] for case in dataset["cases"]) == Counter(CATEGORY_COUNTS)
    assert sum(document["user"] == "other" for document in dataset["documents"]) >= 5

    by_key = {document["key"]: document for document in dataset["documents"]}
    indexes = {document["key"]: index for index, document in enumerate(dataset["documents"])}
    clear_index = indexes[dataset["clear_after_message_key"]]
    referenced = {case["expected_document_key"] for case in dataset["cases"]}
    referenced |= {case["contrast_document_key"] for case in dataset["cases"] if "contrast_document_key" in case}
    assert len(set(by_key) - referenced) >= 20
    assert sum(
        document["user"] == "owner" and document["source_type"] == "message"
        for document in dataset["documents"][:clear_index]
    ) >= 4

    answers = [case["expected_answer"].casefold() for case in dataset["cases"]]
    assert len(set(answers)) == 50
    assert any(
        answer in _effective_content(document).casefold()
        for document in dataset["documents"] if document["user"] == "other"
        for answer in answers
    )
    assert any(
        answer in _effective_content(document).casefold()
        for document in dataset["documents"][:clear_index]
        if document["user"] == "owner" and document["source_type"] == "message"
        for answer in answers
    )


def test_real_dataset_case_rules_and_visibility():
    dataset = load_real_dataset()
    by_key = {document["key"]: document for document in dataset["documents"]}
    indexes = {document["key"]: index for index, document in enumerate(dataset["documents"])}
    clear_index = indexes[dataset["clear_after_message_key"]]
    for case in dataset["cases"]:
        expected = by_key[case["expected_document_key"]]
        content = _effective_content(expected)
        answer = case["expected_answer"].casefold()
        query = case["query"].strip()
        assert answer in content.casefold()
        assert answer not in query.casefold()
        assert expected["user"] == "owner"
        assert expected["source_type"] == case["expected_source_type"]
        if expected["source_type"] == "message":
            assert indexes[expected["key"]] > clear_index
        visible = [
            document["key"] for document in dataset["documents"]
            if document["user"] == "owner"
            and (document["source_type"] != "message" or indexes[document["key"]] > clear_index)
            and answer in _effective_content(document).casefold()
        ]
        assert visible == [expected["key"]]
        if case["category"] == "keyword_exact":
            assert query.casefold() in content.casefold()
        elif case["category"] == "semantic_paraphrase":
            assert len(query) >= 3
            assert not (_grams(query) & _grams(content))
        elif case["category"] == "short_query":
            assert len(query) in {1, 2}
            assert query.casefold() in content.casefold()


def test_real_dataset_ranking_pairs_and_raw_fallback():
    dataset = load_real_dataset()
    by_key = {document["key"]: document for document in dataset["documents"]}
    raw_fallbacks = 0
    for case in dataset["cases"]:
        expected = by_key[case["expected_document_key"]]
        if case["category"] == "knowledge_note" and not (expected.get("summary") or "").strip():
            raw_fallbacks += 1
        if case["category"] not in {"recency_ranking", "importance_ranking"}:
            continue
        contrast = by_key[case["contrast_document_key"]]
        assert case["query"].casefold() in _effective_content(expected).casefold()
        assert case["query"].casefold() in _effective_content(contrast).casefold()
        assert case["expected_answer"].casefold() not in _effective_content(contrast).casefold()
        if case["category"] == "recency_ranking":
            assert contrast["age_days"] > expected["age_days"]
        else:
            assert expected["source_type"] == contrast["source_type"] == "memory"
            assert expected["age_days"] == contrast["age_days"]
            assert expected["importance"] - contrast["importance"] >= 0.2
    assert raw_fallbacks >= 1


def mutation(name):
    dataset = deepcopy(load_real_dataset())
    if name == "case_count":
        dataset["cases"].pop()
    elif name == "duplicate_id":
        dataset["cases"][1]["id"] = dataset["cases"][0]["id"]
    elif name == "category_count":
        dataset["cases"][0]["category"] = "short_query"
    elif name == "answer_in_query":
        dataset["cases"][0]["query"] += dataset["cases"][0]["expected_answer"]
    elif name == "answer_missing":
        dataset["cases"][0]["expected_answer"] = "虚构缺失答案"
    elif name == "before_clear":
        dataset["cases"][0]["expected_document_key"] = "msg-old-001"
    elif name == "semantic_overlap":
        dataset["cases"][10]["query"] = "晚上需要"
    elif name == "contrast_missing":
        dataset["cases"][40].pop("contrast_document_key")
    elif name == "recency_order":
        expected = next(item for item in dataset["documents"] if item["key"] == "msg-rec-001-new")
        contrast = next(item for item in dataset["documents"] if item["key"] == "msg-rec-001-old")
        contrast["age_days"] = expected["age_days"]
    elif name == "duplicate_answer":
        dataset["cases"][1]["expected_answer"] = dataset["cases"][0]["expected_answer"]
    return dataset


@pytest.mark.parametrize("name", [
    "case_count", "duplicate_id", "category_count", "answer_in_query", "answer_missing",
    "before_clear", "semantic_overlap", "contrast_missing", "recency_order", "duplicate_answer",
])
def test_load_dataset_rejects_invalid_contract_without_echo(name):
    dataset = mutation(name)
    with pytest.raises(ValueError) as exc_info:
        validate_dataset(dataset)
    message = str(exc_info.value)
    assert message.startswith("invalid_dataset:")
    for case in dataset.get("cases", [])[:3]:
        assert case.get("query", "") not in message
        assert case.get("expected_answer", "") not in message


def test_validate_dataset_hardens_keys_and_requires_raw_fallback():
    dataset = load_real_dataset()
    bad = deepcopy(dataset)
    bad["version"] = True
    with pytest.raises(ValueError, match="invalid_dataset:version"):
        validate_dataset(bad)

    bad = deepcopy(dataset)
    bad["clear_after_message_key"] = ["bad"]
    with pytest.raises(ValueError, match="invalid_dataset:clear_boundary"):
        validate_dataset(bad)

    bad = deepcopy(dataset)
    for case in bad["cases"]:
        if case["category"] == "recency_ranking":
            case["contrast_document_key"] = {"bad": 1}
            break
    with pytest.raises(ValueError, match="invalid_dataset:contrast_document"):
        validate_dataset(bad)

    bad = deepcopy(dataset)
    for document in bad["documents"]:
        if document.get("source_type") == "knowledge" and not (document.get("summary") or "").strip():
            document["summary"] = document["raw"]
    with pytest.raises(ValueError, match="invalid_dataset:knowledge_raw_fallback"):
        validate_dataset(bad)


def test_digest_uses_canonical_json():
    dataset = load_real_dataset()
    expected = hashlib.sha256(json.dumps(
        dataset, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()
    assert dataset_digest(dataset) == expected


def test_seed_database_maps_both_users_and_boundary(tmp_path):
    dataset = load_real_dataset()
    db_path = tmp_path / "seed.db"
    info = seed_database(db_path, dataset)
    assert info["owner_sources"]
    assert info["other_sources"]
    assert info["records"][dataset["clear_after_message_key"]]["source_id"] == info["clear_after_message_id"]
    with closing(connect(db_path)) as con:
        assert con.execute("SELECT count(*) FROM users").fetchone()[0] == 2
        cutoff = con.execute(
            "SELECT value FROM agent_state s JOIN users u ON u.id=s.user_id "
            "WHERE u.qq=? AND s.key='conversation_clear_after'", (OWNER_USER,),
        ).fetchone()[0]
        assert int(cutoff) == info["clear_after_message_id"]


def test_backfill_indexes_other_user_for_real_isolation(tmp_path):
    dataset = load_real_dataset()
    db_path = tmp_path / "seed.db"
    seed_database(db_path, dataset)
    provider = FakeProvider()
    service = EmbeddingService(db_path, provider)
    run(service.backfill(OWNER_USER))
    run(service.backfill(OTHER_USER))
    assert service.store.count(user_id=OWNER_USER, model=provider.model_id) > 0
    assert service.store.count(user_id=OTHER_USER, model=provider.model_id) >= 5


def test_run_seed_report_is_complete_reproducible_and_metrics_match():
    dataset = load_real_dataset()
    first = run(run_seed(dataset, FakeProvider()))
    second = run(run_seed(dataset, FakeProvider()))
    assert first["total"] == 50
    assert first["retrieval_limit"] == 5
    assert first["dataset_digest"] == dataset_digest(dataset)
    assert set(first["modes"]) == set(MODES)
    assert set(first["results"]) == set(MODES)
    for mode in MODES:
        assert len(first["results"][mode]) == 50
        recalculated = _metrics(first["results"][mode])
        for key, value in recalculated.items():
            assert first["modes"][mode][key] == pytest.approx(value)
        assert first["modes"][mode]["cross_user_leaks"] == 0
        assert first["modes"][mode]["clear_boundary_violations"] == 0
        assert set(first["modes"][mode]["by_category"]) == set(CATEGORY_COUNTS)
        for category in CATEGORY_COUNTS:
            category_results = [item for item in first["results"][mode] if item["category"] == category]
            category_metrics = _metrics(category_results)
            for key in ("total", "accuracy_at_1", "recall_at_1", "recall_at_3", "recall_at_5", "mrr"):
                assert first["modes"][mode]["by_category"][category][key] == pytest.approx(category_metrics[key])
    for key in ("accuracy_at_1", "recall_at_1", "recall_at_3", "recall_at_5", "mrr"):
        assert first["comparison"]["hybrid_minus_fts"][key] == pytest.approx(
            first["modes"]["hybrid"][key] - first["modes"]["fts"][key]
        )
    assert first["dataset_digest"] == second["dataset_digest"]
    assert first["modes"] == second["modes"]
    assert first["comparison"] == second["comparison"]
    assert first["results"] == second["results"]


def make_hit(source_type, source_id, content):
    return HybridHit(
        source_type=source_type, source_id=source_id,
        layer="archive" if source_type != "memory" else "core",
        content=content, occurred_at=evaluation._reference_time_value("2026-01-01T00:00:00Z"),
        kind=None, role="user" if source_type == "message" else None, topic=None,
        origin_type=None, origin_id=None, importance=0.5, mode="hybrid", score=1.0,
        fts_score=1.0, vector_score=0.0, recency_score=1.0,
        importance_score=0.5, layer_bonus=0.0, matched_by=("fts",),
    )


def test_safety_counters_and_exit_code_detect_leaks(tmp_path):
    case = load_real_dataset()["cases"][0]
    info = {"owner_sources": {("message", 10)}, "clear_after_message_id": 5}
    result, leaks, violations = _score_case(case, [
        make_hit("message", 99, "unmapped"),
        make_hit("message", 4, "old"),
        make_hit("message", 10, case["expected_answer"]),
    ], info)
    assert leaks == 2
    assert violations == 1
    assert result["cross_user_leak"] is True
    assert result["clear_boundary_violation"] is True
    report = {"modes": {mode: {"cross_user_leaks": 0, "clear_boundary_violations": 0} for mode in MODES}}
    assert report_exit_code(report) == 0
    report["modes"]["vector"]["cross_user_leaks"] = 1
    assert report_exit_code(report) == 1
    output = tmp_path / "unsafe-report.json"
    write_report(report, output)
    assert output.exists()


def test_report_contains_no_dataset_text_or_user_identifiers():
    dataset = load_real_dataset()
    report = run(run_seed(dataset, FakeProvider()))
    serialized = json.dumps(report, ensure_ascii=False)
    assert OWNER_USER not in serialized and OTHER_USER not in serialized
    for document in dataset["documents"]:
        assert document["key"] not in serialized
        assert _effective_content(document) not in serialized
        if document.get("topic"):
            assert document["topic"] not in serialized
    for case in dataset["cases"]:
        assert case["question"] not in serialized
        assert case["query"] not in serialized
        assert case["expected_answer"] not in serialized


def test_write_report_guards_and_writes_json(tmp_path):
    report = {"safe": True}
    output = tmp_path / "report.json"
    write_report(report, output, DATASET_PATH)
    assert json.loads(output.read_text(encoding="utf-8")) == report
    assert output.read_bytes().endswith(b"\n")
    with pytest.raises(ValueError, match="report_output_must_be_json"):
        write_report(report, tmp_path / "report.txt", DATASET_PATH)
    with pytest.raises(ValueError, match="report_output_conflicts_with_dataset"):
        write_report(report, DATASET_PATH, DATASET_PATH)


def test_cli_requires_seed_and_rejects_db(capsys):
    with pytest.raises(SystemExit) as missing:
        evaluation.main([])
    assert missing.value.code == 2
    with pytest.raises(SystemExit) as unknown:
        evaluation.main(["--db", "private-input.db"])
    assert unknown.value.code == 2
    captured = capsys.readouterr()
    assert "private-input.db" not in captured.err
    assert "evaluation_failed:arguments" in captured.err


def test_cli_missing_model_returns_two_without_report(tmp_path):
    output = tmp_path / "missing.json"
    assert evaluation.main([
        "--seed", "--model-path", str(tmp_path / "absent-model"), "--output", str(output),
    ]) == 2
    assert not output.exists()


def test_cli_with_fake_provider_writes_report(monkeypatch, tmp_path):
    output = tmp_path / "report.json"
    monkeypatch.setattr(evaluation, "LocalBGEEmbeddingProvider", lambda _path: FakeProvider())
    assert evaluation.main(["--seed", "--output", str(output)]) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["total"] == 50


def test_run_seed_temp_directory_is_removed(monkeypatch, tmp_path):
    created = []

    def temporary_directory(*, prefix):
        directory = tempfile.TemporaryDirectory(prefix=prefix, dir=tmp_path)
        created.append(Path(directory.name))
        return directory

    monkeypatch.setattr(evaluation, "TemporaryDirectory", temporary_directory)
    run(run_seed(load_real_dataset(), FakeProvider()))
    assert created and all(not path.exists() for path in created)


def test_script_has_no_formal_database_or_network_path():
    source = Path(evaluation.__file__).read_text(encoding="utf-8")
    assert "DEFAULT_DB" not in source
    assert "data/agent.db" not in source.replace("\\", "/")
    assert "requests" not in source and "aiohttp" not in source and "httpx" not in source
