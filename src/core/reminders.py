"""Reminder creation with stable per-user idempotency."""

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from src.core.metrics import utc_text
from src.storage.db import connect


def _content(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("content must be text")
    normalized = value.strip()
    if not 1 <= len(normalized) <= 500:
        raise ValueError("content must be 1-500 characters")
    return normalized


def _idem_key(content: str, due_at: str) -> str:
    payload = json.dumps([content, due_at], ensure_ascii=False, separators=(",", ":"))
    return sha256(payload.encode("utf-8")).hexdigest()


class ReminderStore:
    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)

    def create(
        self,
        user_id: str,
        content: str,
        due_at: datetime,
        now: datetime,
    ) -> tuple[int, bool]:
        normalized_user = str(user_id).strip()
        if not normalized_user:
            raise ValueError("user_id must not be empty")
        text = _content(content)
        due_text = utc_text(due_at)
        now_text = utc_text(now)
        if due_at.astimezone(timezone.utc) <= now.astimezone(timezone.utc):
            raise ValueError("due_at must be in the future")
        idem_key = _idem_key(text, due_text)

        with closing(connect(self.db_path)) as con:
            try:
                con.execute("BEGIN IMMEDIATE")
                con.execute(
                    "INSERT INTO users(qq, created_at) VALUES (?, ?) "
                    "ON CONFLICT(qq) DO NOTHING",
                    (normalized_user, now_text),
                )
                user = con.execute(
                    "SELECT id FROM users WHERE qq=?",
                    (normalized_user,),
                ).fetchone()
                if user is None:
                    raise RuntimeError("user upsert failed")
                cursor = con.execute(
                    "INSERT INTO reminders(user_id, content, due_at, idem_key, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(user_id, idem_key) DO NOTHING",
                    (user[0], text, due_text, idem_key, now_text, now_text),
                )
                created = cursor.rowcount == 1
                if created:
                    reminder_id = int(cursor.lastrowid)
                else:
                    existing = con.execute(
                        "SELECT id FROM reminders WHERE user_id=? AND idem_key=?",
                        (user[0], idem_key),
                    ).fetchone()
                    if existing is None:
                        raise RuntimeError("reminder lookup failed")
                    reminder_id = int(existing[0])
                con.commit()
                return reminder_id, created
            except Exception:
                con.rollback()
                raise

    def get(self, user_id: str, reminder_id: int) -> dict | None:
        with closing(connect(self.db_path)) as con:
            row = con.execute(
                "SELECT r.id, u.qq AS user_id, r.content, r.due_at, r.status, r.idem_key, "
                "r.created_at, r.updated_at, r.sent_at "
                "FROM reminders r JOIN users u ON u.id=r.user_id "
                "WHERE u.qq=? AND r.id=?",
                (str(user_id).strip(), reminder_id),
            ).fetchone()
            return dict(row) if row is not None else None
