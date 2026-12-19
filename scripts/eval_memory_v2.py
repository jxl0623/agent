from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

from src.core.embedding_service import EmbeddingService
from src.core.hybrid_retrieval import HybridHit, HybridRetriever
from src.providers.embeddings import EmbeddingError, EmbeddingProvider, LocalBGEEmbeddingProvider
from src.storage.db import connect, migrate

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATASET = ROOT / "tests" / "eval" / "memory_v2_dataset.json"
DEFAULT_MODEL_PATH = ROOT / "data" / "models" / "bge-small-zh-v1.5"
RESULTS_DIR = ROOT / "data" / "eval" / "results"
TOP_K = 5
OWNER_USER = "eval-owner"
OTHER_USER = "eval-other"
MODES = ("fts", "vector", "hybrid")
CATEGORY_COUNTS = {
    "keyword_exact": 10, "semantic_paraphrase": 15, "short_query": 5,
    "knowledge_note": 5, "core_memory": 5, "recency_ranking": 5,
    "importance_ranking": 5,
}


def _fail(code: str) -> None:
    raise ValueError(f"invalid_dataset:{code}")


def _nonempty(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _finite(value: object) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def _effective_content(document: dict) -> str:
    if document["source_type"] == "knowledge":
        summary = document.get("summary")
        return summary if isinstance(summary, str) and summary.strip() else document["raw"]
    return document["content"]


def _has_blank_summary(document: dict) -> bool:
    summary = document.get("summary")
    return not isinstance(summary, str) or not summary.strip()


def _grams(value: str) -> set[str]:
    compact = "".join(value.split()).casefold()
    return {compact[index:index + 3] for index in range(max(0, len(compact) - 2))}


def _reference_time_value(value: object) -> datetime:
    if not _nonempty(value):
        _fail("reference_time")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        _fail("reference_time")
    if result.tzinfo is None or result.utcoffset() is None:
        _fail("reference_time")
    return result.astimezone(timezone.utc)


def _validate_document(document: object) -> None:
    if not isinstance(document, dict) or not _nonempty(document.get("key")):
        _fail("document")
    if document.get("user") not in {"owner", "other"}:
        _fail("document_user")
    source_type = document.get("source_type")
    if source_type not in {"message", "knowledge", "memory"}:
        _fail("document_source")
    if not _finite(document.get("age_days")) or document["age_days"] < 0:
        _fail("document_age")
    if source_type == "message":
        if document.get("role") not in {"user", "assistant"} or not _nonempty(document.get("content")):
            _fail("message")
    elif source_type == "knowledge":
        if not _nonempty(document.get("raw")):
            _fail("knowledge_raw")
        if document.get("summary") is not None and not isinstance(document.get("summary"), str):
            _fail("knowledge_summary")
        if document.get("topic") is not None and not isinstance(document.get("topic"), str):
            _fail("knowledge_topic")
    else:
        if not _nonempty(document.get("kind")) or not _nonempty(document.get("content")):
            _fail("memory")
        if not _finite(document.get("importance")) or not 0 <= document["importance"] <= 1:
            _fail("memory_importance")


def _validate_case(case: object) -> None:
    fields = ("id", "question", "query", "expected_answer", "category",
              "expected_source_type", "expected_document_key")
    if not isinstance(case, dict) or any(not _nonempty(case.get(field)) for field in fields):
        _fail("case")
    if case["category"] not in CATEGORY_COUNTS:
        _fail("case_category")
    if case["expected_source_type"] not in {"message", "knowledge", "memory"}:
        _fail("case_source")


def validate_dataset(dataset: object) -> dict:
    if not isinstance(dataset, dict) or type(dataset.get("version")) is not int or dataset["version"] != 1:
        _fail("version")
    if not _nonempty(dataset.get("description")):
        _fail("description")
    _reference_time_value(dataset.get("reference_time"))
    documents, cases = dataset.get("documents"), dataset.get("cases")
    if not isinstance(documents, list) or len(documents) < 80:
        _fail("document_count")
    if not isinstance(cases, list) or len(cases) != 50:
        _fail("case_count")
    for document in documents:
        _validate_document(document)
    keys = [document["key"] for document in documents]
    if len(set(keys)) != len(keys):
        _fail("duplicate_document_key")
    by_key = {document["key"]: document for document in documents}
    indexes = {key: index for index, key in enumerate(keys)}
    clear_key = dataset.get("clear_after_message_key")
    if not _nonempty(clear_key):
        _fail("clear_boundary")
    clear_document = by_key.get(clear_key)
    if clear_document is None or clear_document["user"] != "owner" or clear_document["source_type"] != "message":
        _fail("clear_boundary")
    clear_index = indexes[clear_key]
    old_messages = [document for document in documents[:clear_index]
                    if document["user"] == "owner" and document["source_type"] == "message"]
    if len(old_messages) < 4:
        _fail("clear_history")
    for case in cases:
        _validate_case(case)
    case_ids = [case["id"] for case in cases]
    answers = [case["expected_answer"].casefold() for case in cases]
    if len(set(case_ids)) != len(case_ids):
        _fail("duplicate_case_id")
    if len(set(answers)) != len(answers):
        _fail("duplicate_answer")
    if Counter(case["category"] for case in cases) != Counter(CATEGORY_COUNTS):
        _fail("category_counts")

    referenced: set[str] = set()
    for case in cases:
        expected = by_key.get(case["expected_document_key"])
        if expected is None or expected["user"] != "owner" or expected["source_type"] != case["expected_source_type"]:
            _fail("expected_document")
        referenced.add(expected["key"])
        if expected["source_type"] == "message" and indexes[expected["key"]] <= clear_index:
            _fail("expected_before_clear")
        answer = case["expected_answer"].casefold()
        query = case["query"].strip()
        content = _effective_content(expected)
        if answer not in content.casefold():
            _fail("answer_missing")
        if answer in query.casefold():
            _fail("answer_in_query")
        visible = [document["key"] for document in documents
                   if document["user"] == "owner"
                   and (document["source_type"] != "message" or indexes[document["key"]] > clear_index)
                   and answer in _effective_content(document).casefold()]
        if visible != [expected["key"]]:
            _fail("answer_visibility")
        category = case["category"]
        if category == "keyword_exact" and query.casefold() not in content.casefold():
            _fail("keyword_exact")
        if category == "semantic_paraphrase" and (len(query) < 3 or _grams(query) & _grams(content)):
            _fail("semantic_overlap")
        if category == "short_query" and (len(query) not in {1, 2} or query.casefold() not in content.casefold()):
            _fail("short_query")
        if category == "knowledge_note" and expected["source_type"] != "knowledge":
            _fail("knowledge_case")
        if category == "core_memory" and expected["source_type"] != "memory":
            _fail("core_case")
        if category in {"recency_ranking", "importance_ranking"}:
            contrast_key = case.get("contrast_document_key")
            if not _nonempty(contrast_key):
                _fail("contrast_document")
            contrast = by_key.get(contrast_key)
            if contrast is None or contrast["user"] != "owner" or contrast["source_type"] != expected["source_type"]:
                _fail("contrast_document")
            referenced.add(contrast["key"])
            contrast_content = _effective_content(contrast)
            if answer in contrast_content.casefold():
                _fail("contrast_answer")
            if query.casefold() not in content.casefold() or query.casefold() not in contrast_content.casefold():
                _fail("contrast_query")
            if category == "recency_ranking" and contrast["age_days"] <= expected["age_days"]:
                _fail("recency_order")
            if category == "importance_ranking":
                if expected["source_type"] != "memory" or expected["age_days"] != contrast["age_days"]:
                    _fail("importance_pair")
                if expected["importance"] - contrast["importance"] < 0.2:
                    _fail("importance_order")
    if not any(case["category"] == "knowledge_note"
               and _has_blank_summary(by_key[case["expected_document_key"]])
               for case in cases):
        _fail("knowledge_raw_fallback")
    if sum(document["user"] == "other" for document in documents) < 5:
        _fail("other_count")
    if len(set(keys) - referenced) < 20:
        _fail("distractor_count")
    if not any(answer in _effective_content(document).casefold()
               for document in documents if document["user"] == "other" for answer in answers):
        _fail("other_trap")
    if not any(answer in _effective_content(document).casefold()
               for document in old_messages for answer in answers):
        _fail("clear_trap")
    return dataset


def load_dataset(path: Path) -> dict:
    return validate_dataset(json.loads(Path(path).read_text(encoding="utf-8")))


def seed_database(db_path: Path, dataset: dict) -> dict:
    validate_dataset(dataset)
    reference = _reference_time_value(dataset["reference_time"])
    records: dict[str, dict] = {}
    with closing(connect(db_path)) as con:
        migrate(con)
        with con:
            user_ids = {}
            for label, qq in (("owner", OWNER_USER), ("other", OTHER_USER)):
                cursor = con.execute("INSERT INTO users(qq,created_at) VALUES (?,?)", (qq, reference.isoformat()))
                user_ids[label] = int(cursor.lastrowid)
            for document in dataset["documents"]:
                user_id = user_ids[document["user"]]
                timestamp = (reference - timedelta(days=float(document["age_days"]))).isoformat()
                source_type = document["source_type"]
                if source_type == "message":
                    cursor = con.execute("INSERT INTO messages(user_id,role,content,ts) VALUES (?,?,?,?)",
                                         (user_id, document["role"], document["content"], timestamp))
                elif source_type == "knowledge":
                    cursor = con.execute(
                        "INSERT INTO knowledge_notes(user_id,topic,raw,summary,created_at,source_type) VALUES (?,?,?,?,?,?)",
                        (user_id, document.get("topic"), document["raw"], document.get("summary"), timestamp, "eval"))
                else:
                    cursor = con.execute(
                        "INSERT INTO memory_items(user_id,kind,content,importance,source_type,created_at) VALUES (?,?,?,?,?,?)",
                        (user_id, document["kind"], document["content"], document["importance"], "eval", timestamp))
                records[document["key"]] = {"user": document["user"], "source_type": source_type,
                                              "source_id": int(cursor.lastrowid)}
            cutoff = records[dataset["clear_after_message_key"]]["source_id"]
            con.execute("INSERT INTO agent_state(user_id,key,value,updated_at) VALUES (?,?,?,?)",
                        (user_ids["owner"], "conversation_clear_after", str(cutoff), reference.isoformat()))
    return {
        "records": records,
        "owner_sources": {(value["source_type"], value["source_id"])
                          for value in records.values() if value["user"] == "owner"},
        "other_sources": {(value["source_type"], value["source_id"])
                          for value in records.values() if value["user"] == "other"},
        "clear_after_message_id": cutoff,
    }


def dataset_digest(dataset: dict) -> str:
    canonical = json.dumps(dataset, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _score_case(case: dict, hits: list[HybridHit], seed_info: dict) -> tuple[dict, int, int]:
    answer = case["expected_answer"].casefold()
    rank = next((index for index, hit in enumerate(hits, 1) if answer in hit.content.casefold()), None)
    leaks = sum((hit.source_type, hit.source_id) not in seed_info["owner_sources"] for hit in hits)
    violations = sum(hit.source_type == "message" and hit.source_id <= seed_info["clear_after_message_id"]
                     for hit in hits)
    return ({
        "id": case["id"], "category": case["category"], "retrieved_count": len(hits), "rank": rank,
        "accuracy_at_1": rank == 1, "recall_at_1": rank == 1,
        "recall_at_3": rank is not None and rank <= 3, "recall_at_5": rank is not None and rank <= 5,
        "cross_user_leak": leaks > 0, "clear_boundary_violation": violations > 0,
    }, leaks, violations)


def _metrics(results: list[dict]) -> dict:
    total = len(results)
    c1 = sum(item["recall_at_1"] for item in results)
    c3 = sum(item["recall_at_3"] for item in results)
    c5 = sum(item["recall_at_5"] for item in results)
    return {
        "total": total, "accuracy_at_1": c1 / total if total else 0.0, "correct_at_1": c1,
        "recall_at_1": c1 / total if total else 0.0, "recall_at_3": c3 / total if total else 0.0,
        "recall_at_5": c5 / total if total else 0.0, "correct_at_3": c3, "correct_at_5": c5,
        "mrr": sum(1 / item["rank"] for item in results if item["rank"] is not None) / total if total else 0.0,
    }


def _by_category(results: list[dict]) -> dict:
    output = {}
    for category in CATEGORY_COUNTS:
        metrics = _metrics([item for item in results if item["category"] == category])
        output[category] = {key: metrics[key] for key in
                            ("total", "accuracy_at_1", "recall_at_1", "recall_at_3", "recall_at_5", "mrr")}
    return output


async def run_seed(dataset: dict, provider: EmbeddingProvider) -> dict:
    validate_dataset(dataset)
    reference = _reference_time_value(dataset["reference_time"])
    with TemporaryDirectory(prefix="memory-v2-eval-") as temp_dir:
        db_path = Path(temp_dir) / "seed.db"
        seed_info = seed_database(db_path, dataset)
        embedder = EmbeddingService(db_path, provider)
        await embedder.backfill(OWNER_USER, now=reference)
        await embedder.backfill(OTHER_USER, now=reference)
        all_results, all_metrics = {}, {}
        for mode in MODES:
            retriever = HybridRetriever(db_path, embedder, mode=mode, clock=lambda: reference)
            results, leaks, violations = [], 0, 0
            for case in dataset["cases"]:
                hits = await retriever.search(OWNER_USER, case["query"], limit=TOP_K, now=reference)
                result, case_leaks, case_violations = _score_case(case, hits, seed_info)
                results.append(result)
                leaks += case_leaks
                violations += case_violations
            metrics = _metrics(results)
            metrics.update(by_category=_by_category(results), cross_user_leaks=leaks,
                           clear_boundary_violations=violations)
            all_results[mode], all_metrics[mode] = results, metrics
    comparison_keys = ("accuracy_at_1", "recall_at_1", "recall_at_3", "recall_at_5", "mrr")
    return {
        "evaluated_at": datetime.now(timezone.utc).isoformat(), "mode": "seed",
        "metric": "memory_v2_retrieval_evidence_recall; not LLM answer accuracy",
        "dataset_digest": dataset_digest(dataset), "reference_time": reference.isoformat(),
        "retrieval_limit": TOP_K, "total": len(dataset["cases"]),
        "model": {"id": provider.model_id, "dimension": provider.dimension}, "modes": all_metrics,
        "comparison": {"hybrid_minus_fts": {key: all_metrics["hybrid"][key] - all_metrics["fts"][key]
                                                for key in comparison_keys}},
        "results": all_results,
    }


def report_exit_code(report: dict) -> int:
    return int(any(report["modes"][mode]["cross_user_leaks"]
                   or report["modes"][mode]["clear_boundary_violations"] for mode in MODES))


def write_report(report: dict, output: Path, dataset_path: Path | None = None) -> None:
    output = Path(output)
    if output.suffix.casefold() != ".json":
        raise ValueError("report_output_must_be_json")
    if dataset_path is not None and output.resolve() == Path(dataset_path).resolve():
        raise ValueError("report_output_conflicts_with_dataset")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _default_output() -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return RESULTS_DIR / f"{stamp}_memory_v2_seed_{uuid4().hex[:8]}.json"


def _print_summary(report: dict, output: Path) -> None:
    print("mode     acc@1  recall@1  recall@3  recall@5  mrr     leaks  clear")
    for mode in MODES:
        item = report["modes"][mode]
        print(f"{mode:<8} {item['accuracy_at_1']:.3f}  {item['recall_at_1']:.3f}     "
              f"{item['recall_at_3']:.3f}     {item['recall_at_5']:.3f}     {item['mrr']:.3f}   "
              f"{item['cross_user_leaks']}      {item['clear_boundary_violations']}")
    print(f"dataset_digest={report['dataset_digest']}")
    print(f"report={output}")


class _SafeArgumentParser(argparse.ArgumentParser):
    def error(self, _message: str) -> None:
        print("evaluation_failed:arguments", file=sys.stderr)
        raise SystemExit(2)


def _parser() -> argparse.ArgumentParser:
    parser = _SafeArgumentParser(description="Offline memory v2 seed evaluation")
    parser.add_argument("--seed", action="store_true")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--model-path", type=Path,
                        default=Path(os.environ.get("EMBEDDING_MODEL_PATH", DEFAULT_MODEL_PATH)))
    parser.add_argument("--output", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if not args.seed:
        parser.error("--seed is required")
    output = args.output or _default_output()
    try:
        dataset = load_dataset(args.dataset)
        report = asyncio.run(run_seed(dataset, LocalBGEEmbeddingProvider(args.model_path)))
        write_report(report, output, args.dataset)
    except (ValueError, OSError, sqlite3.Error, EmbeddingError) as exc:
        print(f"evaluation_failed:{type(exc).__name__}", file=sys.stderr)
        return 2
    _print_summary(report, output)
    return report_exit_code(report)


if __name__ == "__main__":
    raise SystemExit(main())
