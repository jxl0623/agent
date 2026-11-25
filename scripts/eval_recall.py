"""M1 keyword evidence recall, using read-only snapshots or explicit seed data.

This evaluates MemoryStore.search, not model answer accuracy or natural-language
query extraction. Expected answers are only used AFTER retrieval for scoring.
No network calls and no writes/migrations/seeding on the source database.
"""
import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from uuid import uuid4

from src.core.memory import MemoryStore
from src.storage.db import DEFAULT_DB, connect, migrate

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CASES = ROOT / "tests" / "eval" / "recall_cases.json"
RESULTS_DIR = ROOT / "data" / "eval" / "results"
RECALL_LIMIT = 5


def load_cases(path: Path) -> list[dict]:
    cases = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(cases, list) or len(cases) != 10:
        raise ValueError("case file must contain exactly 10 cases")
    ids = set()
    for case in cases:
        if not isinstance(case, dict):
            raise ValueError("invalid case")
        for field in ("id", "question", "query", "expected_answer", "category", "source_message"):
            if not isinstance(case.get(field), str) or not case[field].strip():
                raise ValueError("case fields must be nonempty strings")
        source = case.get("source")
        if not isinstance(source, dict) or source.get("kind") not in {"seed", "owner_test_sanitized"}:
            raise ValueError("invalid case source")
        if not source.get("reference") or case["id"] in ids:
            raise ValueError("case source or id is invalid")
        if case["expected_answer"].casefold() in case["query"].casefold():
            raise ValueError("case query must not contain the expected answer")
        ids.add(case["id"])
    return cases


def evaluate(con: sqlite3.Connection, user_id: str, cases: list[dict]) -> dict:
    store = MemoryStore(con)
    row = con.execute(
        "SELECT s.value FROM agent_state s JOIN users u ON u.id=s.user_id "
        "WHERE u.qq=? AND s.key='conversation_clear_after'", (user_id,),
    ).fetchone()
    cutoff = int(row[0]) if row else 0
    results = []
    for case in cases:
        evidence = store.search(user_id, case["query"], RECALL_LIMIT, after_id=cutoff)
        matched = any(case["expected_answer"].casefold() in item.content.casefold()
                      for item in evidence)
        results.append({
            "id": case["id"], "category": case["category"],
            "source_kind": case["source"]["kind"],
            "retrieved_count": len(evidence), "correct": matched,
            "reason": "answer_in_evidence" if matched else
                      "answer_not_in_evidence" if evidence else "no_evidence",
        })
    correct = sum(item["correct"] for item in results)
    return {
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
        "metric": "keyword_evidence_recall; not LLM answer accuracy",
        "case_digest": hashlib.sha256(json.dumps(cases, ensure_ascii=False,
                                                  sort_keys=True).encode("utf-8")).hexdigest(),
        "retrieval_limit": RECALL_LIMIT, "clear_boundary_respected": True,
        "total": len(cases), "correct": correct, "score": f"{correct}/{len(cases)}",
        "passed": bool(cases) and correct * 10 >= len(cases) * 8,
        "results": results,
    }


def run_seed(cases: list[dict]) -> dict:
    """Use a new temporary database every time; never seed the real database."""
    with TemporaryDirectory(prefix="m1-recall-seed-") as tmp:
        with closing(connect(Path(tmp) / "seed.db")) as con:
            migrate(con)
            store = MemoryStore(con)
            base = datetime(2026, 1, 1, tzinfo=timezone.utc)
            for index, case in enumerate(cases):
                store.add_message(
                    "eval-owner", "user", case["source_message"],
                    base + timedelta(seconds=index), channel_message_id=case["id"],
                )
            report = evaluate(con, "eval-owner", cases)
    report["mode"] = "seed"
    report["data_note"] = "3 sanitized fictional owner-test facts + 7 synthetic seed facts"
    return report


def run_database(path: Path, cases: list[dict], user_id: str | None = None) -> dict:
    """Snapshot a read-only source, and run migrations only on that snapshot."""
    path = Path(path).resolve(strict=True)
    with TemporaryDirectory(prefix="m1-recall-db-") as tmp:
        snapshot = Path(tmp) / "snapshot.db"
        # Use SQLite backup to include committed WAL rows in a consistent snapshot.
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as source:
            source.execute("PRAGMA query_only=ON")
            with closing(sqlite3.connect(snapshot)) as target:
                source.backup(target)
        with closing(connect(snapshot)) as con:
            migrate(con)
            if user_id is None:
                users = con.execute("SELECT qq FROM users").fetchall()
                if len(users) != 1:
                    raise ValueError("provide --user-id for an empty or multi-user database")
                user_id = users[0][0]
            con.execute("PRAGMA query_only=ON")
            report = evaluate(con, user_id, cases)
    report["mode"] = "database"
    report["data_note"] = "read-only source snapshot; no seed insertion; clear boundary respected"
    return report


def write_report(report: dict, output: Path, source_db: Path | None = None) -> None:
    output = Path(output).resolve()
    if output.suffix.lower() != ".json" or (source_db and output == Path(source_db).resolve()):
        raise ValueError("report must be JSON and must not overwrite a database")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--seed", action="store_true", help="temporary synthetic corpus")
    group.add_argument("--db", type=Path, help="read-only source database; defaults to data/agent.db")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--user-id", help="required for a multi-user database; never written in reports")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        cases = load_cases(args.cases)
        source = None if args.seed else (args.db or DEFAULT_DB)
        output = args.output or RESULTS_DIR / (
            datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") +
            ("_seed_" if args.seed else "_database_") + uuid4().hex[:8] + ".json"
        )
        if output.resolve() == args.cases.resolve():
            raise ValueError("report must not overwrite the case file")
        report = run_seed(cases) if args.seed else run_database(source, cases, args.user_id)
        write_report(report, output, source_db=source)
        print(f"{report['mode']}: {report['score']} "
              f"({'PASS' if report['passed'] else 'FAIL'}); keyword evidence recall")
        print(f"report: {output}")
        return 0 if report["passed"] else 1
    except (ValueError, OSError, sqlite3.Error) as exc:
        # Avoid echoing arbitrary input, user ids or database contents in errors.
        print(f"Evaluation error: {type(exc).__name__}; check inputs and database schema.")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
