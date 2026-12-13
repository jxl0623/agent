"""Reminder creation with stable per-user idempotency."""

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from src.core.metrics import utc_text
from src.core.outbox import OutboxService, reminder_key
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

    def set_status(
        self,
        user_id: str,
        reminder_id: int,
        status: str,
        now: datetime,
        *,
        expected: tuple[str, ...],
    ) -> bool:
        if status not in {"cancelled", "done"} or not expected:
            raise ValueError("invalid reminder transition")
        placeholders = ",".join("?" for _ in expected)
        with closing(connect(self.db_path)) as con, con:
            result = con.execute(
                f"UPDATE reminders SET status=?, updated_at=? WHERE id=? "
                f"AND user_id=(SELECT id FROM users WHERE qq=?) AND status IN ({placeholders})",
                (status, utc_text(now), reminder_id, str(user_id).strip(), *expected),
            )
            return result.rowcount == 1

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


class ReminderService:
    def __init__(self, store: ReminderStore, outbox: OutboxService):
        self.store = store
        self.outbox = outbox

    def create(
        self,
        user_id: str,
        content: str,
        due_at: datetime,
        now: datetime,
    ) -> tuple[int, bool]:
        reminder_id, created = self.store.create(user_id, content, due_at, now)
        reminder = self.store.get(user_id, reminder_id)
        if reminder is None:
            raise RuntimeError("created reminder could not be loaded")
        if reminder["status"] == "pending":
            due = datetime.fromisoformat(reminder["due_at"].replace("Z", "+00:00"))
            key = reminder_key(str(reminder_id), due)
            self.outbox.enqueue(
                user_id,
                "reminder",
                {"text": "提醒：" + reminder["content"], "reminder_id": reminder_id},
                due,
                key,
            )
            current = self.store.get(user_id, reminder_id)
            if current is not None and current["status"] != "pending":
                self.outbox.cancel(user_id, "reminder", key)
        return reminder_id, created

    def _cancel_pending_outbox(self, reminder: dict) -> bool:
        due = datetime.fromisoformat(reminder["due_at"].replace("Z", "+00:00"))
        key = reminder_key(str(reminder["id"]), due)
        status = self.outbox.get_status(reminder["user_id"], "reminder", key)
        if status in {"sending", "sent"}:
            return False
        if status in {"pending", "failed"}:
            if self.outbox.cancel(reminder["user_id"], "reminder", key):
                return True
            status = self.outbox.get_status(reminder["user_id"], "reminder", key)
            if status in {"pending", "failed", "sending", "sent"}:
                return False
        return True

    def cancel(self, user_id: str, reminder_id: int, now: datetime) -> bool:
        reminder = self.store.get(user_id, reminder_id)
        if reminder is None or reminder["status"] != "pending":
            return False
        if not self._cancel_pending_outbox(reminder):
            return False
        return self.store.set_status(
            user_id, reminder_id, "cancelled", now, expected=("pending",)
        )

    def complete(self, user_id: str, reminder_id: int, now: datetime) -> bool:
        reminder = self.store.get(user_id, reminder_id)
        if reminder is None or reminder["status"] not in {"pending", "sent"}:
            return False
        if reminder["status"] == "pending" and not self._cancel_pending_outbox(reminder):
            return False
        return self.store.set_status(
            user_id,
            reminder_id,
            "done",
            now,
            expected=(reminder["status"],),
        )