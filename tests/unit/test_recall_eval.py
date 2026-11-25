"""M1-7: actual storage retrieval, read-only sources, and honest scoring."""
import json
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from src.core.memory import MemoryStore
from src.storage.db import MIGRATIONS, connect, migrate
from scripts.eval_recall import evaluate, load_cases, run_database, run_seed, write_report

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "tests" / "eval" / "recall_cases.json"
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def make_db(path):
    con = connect(path)
    migrate(con)
    return con


def test_seed_is_repeatable_and_uses_real_retrieval():
    cases = load_cases(CASES)
    first = run_seed(cases)
    second = run_seed(cases)
    assert first["score"] == "10/10"
    assert first["passed"] is True
    assert first["mode"] == "seed"
    assert first["results"] == second["results"]
    assert all(row["retrieved_count"] > 0 for row in first["results"])


def test_wrong_answer_is_not_supplied_to_retrieval(tmp_path):
    con = make_db(tmp_path / "eval.db")
    try:
        MemoryStore(con).add_message("eval-owner", "user", "喜欢的饮品是红茶。", NOW,
                                     channel_message_id="one")
        cases = [dict(load_cases(CASES)[-1], expected_answer="不存在的答案")]
        result = evaluate(con, "eval-owner", cases)
        assert result["score"] == "0/1"
        assert result["passed"] is False
        assert result["results"][0]["retrieved_count"] == 1
        assert result["results"][0]["reason"] == "answer_not_in_evidence"
    finally:
        con.close()


def test_absent_evidence_cannot_pass_and_does_not_leak_other_user(tmp_path):
    con = make_db(tmp_path / "eval.db")
    try:
        MemoryStore(con).add_message("other-user", "user", "饮品是乌龙茶。", NOW,
                                     channel_message_id="other")
        result = evaluate(con, "eval-owner", [load_cases(CASES)[-1]])
        assert result["score"] == "0/1"
        assert result["results"][0]["reason"] == "no_evidence"
    finally:
        con.close()


def test_clear_boundary_is_respected(tmp_path):
    con = make_db(tmp_path / "eval.db")
    try:
        store = MemoryStore(con)
        mid = store.add_message("eval-owner", "user", "饮品是乌龙茶。", NOW,
                                channel_message_id="before-clear")
        with con:
            con.execute("INSERT INTO agent_state(user_id,key,value,updated_at) "
                        "SELECT id, 'conversation_clear_after', ?, 't' FROM users WHERE qq=?",
                        (str(mid), "eval-owner"))
        assert evaluate(con, "eval-owner", [load_cases(CASES)[-1]])["score"] == "0/1"
    finally:
        con.close()


def test_database_run_is_read_only_and_does_not_seed_source(tmp_path):
    path = tmp_path / "source.db"
    con = make_db(path)
    store = MemoryStore(con)
    store.add_message("owner", "user", "私聊正文不能进入报告：饮品是乌龙茶。", NOW,
                      channel_message_id="private-message")
    con.close()
    before = path.read_bytes()
    report = run_database(path, load_cases(CASES), user_id="owner")
    assert report["score"] == "1/10"
    assert report["mode"] == "database"
    assert report["passed"] is False
    assert path.read_bytes() == before
    encoded = json.dumps(report, ensure_ascii=False)
    assert "私聊正文不能进入报告" not in encoded
    assert "private-message" not in encoded
    assert '"owner"' not in encoded
    reopened = sqlite3.connect(path)
    try:
        assert reopened.execute("SELECT count(*) FROM messages").fetchone()[0] == 1
    finally:
        reopened.close()


def test_legacy_database_is_migrated_only_in_temporary_copy(tmp_path):
    path = tmp_path / "v1.db"
    con = sqlite3.connect(path)
    con.executescript(MIGRATIONS[1].read_text(encoding="utf-8"))
    con.execute("INSERT INTO schema_version VALUES (1, 't')")
    con.execute("INSERT INTO users(qq,created_at) VALUES ('owner','t')")
    con.execute("INSERT INTO messages(user_id,role,content,ts) VALUES (1,'user',?,?)",
                ("饮品是乌龙茶。", NOW.isoformat()))
    con.commit()
    con.close()
    before = path.read_bytes()
    assert run_database(path, load_cases(CASES))["score"] == "1/10"
    assert path.read_bytes() == before
    assert not list(tmp_path.glob("*.bak"))


def test_missing_database_and_ambiguous_owner_are_rejected(tmp_path):
    missing = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError):
        run_database(missing, load_cases(CASES))
    assert not missing.exists()
    path = tmp_path / "multi.db"
    con = make_db(path)
    with con:
        con.execute("INSERT INTO users(qq,created_at) VALUES ('one','t'),('two','t')")
    con.close()
    with pytest.raises(ValueError, match="user-id"):
        run_database(path, load_cases(CASES))


def test_seed_cli_writes_private_report_and_returns_threshold_status(tmp_path):
    output = tmp_path / "results" / "seed.json"
    result = subprocess.run([sys.executable, "-m", "scripts.eval_recall", "--seed",
                             "--output", str(output)], cwd=ROOT, capture_output=True)
    assert result.returncode == 0, result.stderr
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["score"] == "10/10"
    assert b"10/10" in result.stdout


def test_report_must_not_overwrite_database(tmp_path):
    path = tmp_path / "source.db"
    con = make_db(path)
    con.close()
    before = path.read_bytes()
    with pytest.raises(ValueError, match="database"):
        write_report({}, path, source_db=path)
    assert path.read_bytes() == before


def test_malformed_cases_are_rejected(tmp_path):
    path = tmp_path / "cases.json"
    path.write_text('[{"id":"incomplete"}]', encoding="utf-8")
    with pytest.raises(ValueError, match="case"):
        load_cases(path)


def test_snapshot_includes_committed_wal_rows_without_checkpointing_source(tmp_path):
    path = tmp_path / "wal.db"
    writer = make_db(path)
    try:
        writer.execute("PRAGMA wal_autocheckpoint=0")
        MemoryStore(writer).add_message("owner", "user", "饮品是乌龙茶。", NOW,
                                        channel_message_id="wal-message")
        wal_path = Path(str(path) + "-wal")
        before_main = path.read_bytes()
        before_wal = wal_path.read_bytes()
        assert run_database(path, load_cases(CASES))["score"] == "1/10"
        assert path.read_bytes() == before_main
        assert wal_path.read_bytes() == before_wal
    finally:
        writer.close()


def test_database_cli_failure_still_writes_report(tmp_path):
    path = tmp_path / "empty-evidence.db"
    con = make_db(path)
    with con:
        con.execute("INSERT INTO users(qq,created_at) VALUES ('owner','t')")
    con.close()
    output = tmp_path / "failed.json"
    result = subprocess.run([sys.executable, "-m", "scripts.eval_recall", "--db", str(path),
                             "--output", str(output)], cwd=ROOT, capture_output=True)
    assert result.returncode == 1
    assert json.loads(output.read_text(encoding="utf-8"))["score"] == "0/10"
