"""Memo persistence, kept separate from reminder scheduling."""

from contextlib import closing
from datetime import datetime
from pathlib import Path

from src.core.metrics import utc_text
from src.storage.db import connect


def _content(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("content must be text")
    normalized = value.strip()
    if not 1 <= len(normalized) <= 500:
        raise ValueError("content must be 1-500 characters")
    return normalized


class MemoStore:
    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)

    def add(self, user_id: str, content: str, now: datetime) -> int:
        normalized_user = str(user_id).strip()
        if not normalized_user:
            raise ValueError("user_id must not be empty")
        text = _content(content)
        timestamp = utc_text(now)
        with closing(connect(self.db_path)) as con, con:
            con.execute(
                "INSERT INTO users(qq, created_at) VALUES (?, ?) "
                "ON CONFLICT(qq) DO NOTHING",
                (normalized_user, timestamp),
            )
            cursor = con.execute(
                "INSERT INTO memos(user_id, content, created_at) "
                "SELECT id, ?, ? FROM users WHERE qq=?",
                (text, timestamp, normalized_user),
            )
            if cursor.lastrowid is None:
                raise RuntimeError("memo insert failed")
            return int(cursor.lastrowid)
