import asyncio
from datetime import datetime, timezone

import pytest

from src.core.tool_audit import ToolAuditError, ToolAuditStore
from src.storage.db import connect, migrate


def make_db(tmp_path):
    path = tmp_path / "tool-audit.db"
    with connect(path) as con:
        migrate(con)
    return path


def rows(path, query, params=()):
    with connect(path) as con:
        return con.execute(query, params).fetchall()


def test_start_finish_upserts_user_and_writes_running_then_success(tmp_path):
    path = make_db(tmp_path)
    store = ToolAuditStore(path)

    audit_id = store.start("owner", "memo_create", '{"text":"x"}')
    running = rows(path, "SELECT user_id, message_id, tool, args, status, result, error, ts FROM tool_calls")
    assert len(running) == 1
    assert tuple(running[0])[1:] == (None, "memo_create", '{"text":"x"}', "running", None, None, running[0][7])
    assert [row[0] for row in rows(path, "SELECT qq FROM users")] == ["owner"]
    assert running[0][7].endswith("Z")
    parsed = datetime.fromisoformat(running[0][7].replace("Z", "+00:00"))
    assert parsed.tzinfo == timezone.utc

    store.finish(audit_id, status="success", result="created")
    finished = rows(path, "SELECT status, result, error FROM tool_calls WHERE id=?", (audit_id,))[0]
    assert tuple(finished) == ("success", "created", None)


def test_start_upserts_existing_user_without_duplicate(tmp_path):
    path = make_db(tmp_path)
    store = ToolAuditStore(path)

    store.start("owner", "first", "{}")
    store.start("owner", "second", "{}")

    assert rows(path, "SELECT count(*) FROM users")[0][0] == 1
    assert rows(path, "SELECT count(*) FROM tool_calls")[0][0] == 2


def test_long_args_and_result_are_truncated_with_marker(tmp_path):
    path = make_db(tmp_path)
    store = ToolAuditStore(path)
    audit_id = store.start("owner", "memo_create", "A" * 5000)
    store.finish(audit_id, status="success", result="B" * 5000)

    row = rows(path, "SELECT args, result FROM tool_calls WHERE id=?", (audit_id,))[0]
    assert len(row[0]) == 4000
    assert len(row[1]) == 4000
    assert row[0].endswith("...[truncated]")
    assert row[1].endswith("...[truncated]")


def test_error_stores_only_stable_type_without_exception_body(tmp_path):
    path = make_db(tmp_path)
    store = ToolAuditStore(path)
    audit_id = store.start("owner", "memo_create", "{}")

    store.finish(audit_id, status="error", error="RuntimeError: SECRET_EXCEPTION_BODY")

    row = rows(path, "SELECT error FROM tool_calls WHERE id=?", (audit_id,))[0]
    assert row[0] == "RuntimeError"
    assert "SECRET_EXCEPTION_BODY" not in row[0]


def test_finish_updates_only_target_row(tmp_path):
    path = make_db(tmp_path)
    store = ToolAuditStore(path)
    first = store.start("owner", "first", "{}")
    second = store.start("owner", "second", "{}")

    store.finish(first, status="denied", error="permission_denied")

    records = rows(path, "SELECT id, status, error FROM tool_calls ORDER BY id")
    assert [tuple(record) for record in records] == [
        (first, "denied", "permission_denied"),
        (second, "running", None),
    ]


def test_missing_finish_row_raises_tool_audit_error(tmp_path):
    path = make_db(tmp_path)
    with pytest.raises(ToolAuditError) as error:
        ToolAuditStore(path).finish(999, status="success", result="ok")
    assert error.value.code == "audit_finish_failed"
