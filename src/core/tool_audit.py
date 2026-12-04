"""SQLite audit storage for tool calls."""

import re
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from src.storage.db import connect


MAX_TEXT = 4000
_TRUNCATION_MARK = "...[truncated]"
_ALLOWED_STATUSES = {
    "running",
    "success",
    "error",
    "invalid_args",
    "denied",
    "limit",
    "unknown_tool",
    "disabled",
}
_ERROR_CODES = {
    "unknown_tool",
    "tool_disabled",
    "permission_denied",
    "invalid_arguments",
    "invalid_args",
    "disabled",
    "denied",
    "empty_response",
    "limit",
    "invalid_tool_result",
    "error",
}


class ToolAuditError(RuntimeError):
    """A database audit operation failed without exposing stored content."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _truncate(value: str | None) -> str | None:
    if value is None:
        return None
    if len(value) <= MAX_TEXT:
        return value
    return value[:MAX_TEXT - len(_TRUNCATION_MARK)] + _TRUNCATION_MARK


def _safe_error(error: str | None) -> str | None:
    if error is None:
        return None
    if not isinstance(error, str):
        return "error"
    token = error.strip().split(maxsplit=1)[0].rstrip(":")
    if token in _ERROR_CODES:
        return token
    if re.fullmatch(r"[A-Z][A-Za-z0-9_]{0,63}", token):
        return token
    return "error"


class ToolAuditStore:
    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)

    def start(
        self,
        user_id: str,
        tool: str,
        arguments: str,
        *,
        message_id: int | None = None,
    ) -> int:
        if not isinstance(user_id, str) or not user_id.strip():
            raise ToolAuditError("invalid_user")
        if not isinstance(tool, str) or not tool.strip():
            raise ToolAuditError("invalid_tool")
        if not isinstance(arguments, str):
            raise ToolAuditError("invalid_arguments")
        timestamp = _utc_now()
        try:
            with closing(connect(self.db_path)) as con:
                with con:
                    con.execute(
                        "INSERT INTO users(qq, created_at) VALUES (?, ?) "
                        "ON CONFLICT(qq) DO NOTHING",
                        (user_id, timestamp),
                    )
                    user = con.execute(
                        "SELECT id FROM users WHERE qq=?",
                        (user_id,),
                    ).fetchone()
                    if user is None:
                        raise ToolAuditError("audit_start_failed")
                    cursor = con.execute(
                        "INSERT INTO tool_calls(user_id, message_id, tool, args, status, ts) "
                        "VALUES (?, ?, ?, ?, 'running', ?)",
                        (user[0], message_id, tool, _truncate(arguments), timestamp),
                    )
                    if cursor.lastrowid is None:
                        raise ToolAuditError("audit_start_failed")
                    return int(cursor.lastrowid)
        except ToolAuditError:
            raise
        except Exception:
            raise ToolAuditError("audit_start_failed") from None

    def finish(
        self,
        audit_id: int,
        *,
        status: str,
        result: str | None = None,
        error: str | None = None,
    ) -> None:
        if not isinstance(status, str) or status not in _ALLOWED_STATUSES:
            raise ToolAuditError("invalid_status")
        if result is not None and not isinstance(result, str):
            raise ToolAuditError("invalid_result")
        try:
            with closing(connect(self.db_path)) as con:
                with con:
                    cursor = con.execute(
                        "UPDATE tool_calls SET result=?, status=?, error=? WHERE id=?",
                        (_truncate(result), status, _safe_error(error), audit_id),
                    )
                    if cursor.rowcount != 1:
                        raise ToolAuditError("audit_finish_failed")
        except ToolAuditError:
            raise
        except Exception:
            raise ToolAuditError("audit_finish_failed") from None
