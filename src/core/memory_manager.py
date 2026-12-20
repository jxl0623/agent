from __future__ import annotations

import math
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from numbers import Real

from src.core.metrics import utc_text


STATUSES = ("active", "superseded", "faded")
MAX_KIND_CHARS = 40
MAX_SCOPE_CHARS = 64
MAX_TOPIC_CHARS = 64
MAX_CONTENT_CHARS = 2000


@dataclass(frozen=True)
class MemoryRecord:
    id: int
    scope: str
    kind: str
    topic: str | None
    content: str
    importance: float
    status: str
    source_type: str | None
    source_id: int | None
    created_at: datetime
    updated_at: datetime | None
    superseded_by: int | None
    condensed_at: datetime | None
    faded_at: datetime | None


@dataclass(frozen=True)
class MemorySource:
    event_id: int
    quote: str


@dataclass(frozen=True)
class MemoryMutation:
    memory: MemoryRecord
    action: str
    superseded_id: int | None = None


def _text(value: object, name: str, maximum: int | None = None) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be nonempty")
    result = value.strip()
    if maximum is not None and len(result) > maximum:
        raise ValueError(f"{name} is too long")
    return result


def _optional_text(value: object, name: str, maximum: int | None = None) -> str | None:
    if value is None:
        return None
    return _text(value, name, maximum)


def _importance(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError("importance must be a finite number between 0 and 1")
    result = float(value)
    if not math.isfinite(result) or not 0.0 <= result <= 1.0:
        raise ValueError("importance must be a finite number between 0 and 1")
    return result


def _source_id(value: object) -> int | None:
    if value is None:
        return None
    if type(value) is not int or value <= 0:
        raise ValueError("source_id must be a positive integer")
    return value


def _now(value: datetime | None) -> datetime:
    result = value if value is not None else datetime.now(timezone.utc)
    if not isinstance(result, datetime) or result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("now must be UTC aware")
    if result.utcoffset() != timedelta(0):
        raise ValueError("now must be UTC aware")
    return result.astimezone(timezone.utc)


def _stored_time(value: object) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError("stored timestamp is invalid")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("stored timestamp is invalid")
    return result.astimezone(timezone.utc)


def _normalized_content(value: str) -> str:
    return " ".join(value.split()).casefold()


class MemoryManager:
    def __init__(self, con: sqlite3.Connection):
        self.con = con

    @staticmethod
    def _record(row: sqlite3.Row) -> MemoryRecord:
        return MemoryRecord(
            id=int(row["id"]),
            scope=row["scope"],
            kind=row["kind"],
            topic=row["topic"],
            content=row["content"],
            importance=float(row["importance"]),
            status=row["status"],
            source_type=row["source_type"],
            source_id=int(row["source_id"]) if row["source_id"] is not None else None,
            created_at=_stored_time(row["created_at"]),
            updated_at=_stored_time(row["updated_at"]),
            superseded_by=int(row["superseded_by"]) if row["superseded_by"] is not None else None,
            condensed_at=_stored_time(row["condensed_at"]),
            faded_at=_stored_time(row["faded_at"]),
        )

    @staticmethod
    def _user_id(con: sqlite3.Connection, user_id: str) -> int | None:
        row = con.execute("SELECT id FROM users WHERE qq=?", (user_id,)).fetchone()
        return int(row[0]) if row is not None else None

    def _active(self, user_id: str, memory_id: int, scope: str):
        return self.con.execute(
            "SELECT m.* FROM memory_items m JOIN users u ON u.id=m.user_id "
            "WHERE u.qq=? AND m.id=? AND m.scope=? AND m.status='active'",
            (user_id, memory_id, scope),
        ).fetchone()

    def _delete_embeddings(self, internal_user_id: int, memory_id: int) -> None:
        self.con.execute(
            "DELETE FROM embeddings WHERE user_id=? AND source_type='memory' AND source_id=?",
            (internal_user_id, memory_id),
        )

    def _validate_sources(
        self, user_id: str, sources: Sequence[MemorySource] | None,
    ) -> tuple[MemorySource, ...]:
        if sources is None:
            return ()
        try:
            normalized = tuple(sources)
        except TypeError:
            raise ValueError("sources must be a sequence") from None
        event_ids: set[int] = set()
        for source in normalized:
            if not isinstance(source, MemorySource):
                raise ValueError("sources must contain MemorySource values")
            if type(source.event_id) is not int or source.event_id <= 0:
                raise ValueError("source event_id must be a positive integer")
            if not isinstance(source.quote, str) or not source.quote.strip():
                raise ValueError("source quote must be nonempty")
            if source.event_id in event_ids:
                raise ValueError("source event_id must be unique")
            event_ids.add(source.event_id)
            row = self.con.execute(
                "SELECT e.content FROM daily_events e JOIN users u ON u.id=e.user_id "
                "WHERE u.qq=? AND e.id=?",
                (user_id, source.event_id),
            ).fetchone()
            if row is None:
                raise ValueError("source event does not belong to user")
            if source.quote not in row["content"]:
                raise ValueError("source quote must be copied verbatim from event")
        return normalized

    def _add_sources(
        self, memory_id: int, sources: tuple[MemorySource, ...], timestamp: str,
    ) -> None:
        for source in sources:
            self.con.execute(
                "INSERT INTO memory_sources(memory_id,event_id,quote,created_at) "
                "VALUES (?,?,?,?) ON CONFLICT(memory_id,event_id) DO NOTHING",
                (memory_id, source.event_id, source.quote, timestamp),
            )

    def add(
        self, user_id: str, kind: str, content: str, *, scope: str = "user",
        topic: str | None = None, importance: float = 0.5,
        source_type: str | None = None, source_id: int | None = None,
        sources: Sequence[MemorySource] | None = None, now: datetime | None = None,
    ) -> MemoryMutation:
        user_id = _text(user_id, "user_id")
        kind = _text(kind, "kind", MAX_KIND_CHARS)
        content = _text(content, "content", MAX_CONTENT_CHARS)
        scope = _text(scope, "scope", MAX_SCOPE_CHARS)
        topic = _optional_text(topic, "topic", MAX_TOPIC_CHARS)
        importance = _importance(importance)
        source_type = _optional_text(source_type, "source_type")
        source_id = _source_id(source_id)
        normalized_sources = self._validate_sources(user_id, sources)
        if normalized_sources:
            canonical = ("daily_event", normalized_sources[0].event_id)
            if source_type is None and source_id is None:
                source_type, source_id = canonical
            elif (source_type, source_id) != canonical:
                raise ValueError("source_type/source_id must match the first memory source")
        current = _now(now)
        timestamp = utc_text(current)

        self.con.execute(
            "INSERT INTO users(qq,created_at) VALUES (?,?) ON CONFLICT(qq) DO NOTHING",
            (user_id, timestamp),
        )
        internal_user_id = self._user_id(self.con, user_id)
        assert internal_user_id is not None
        if topic is not None:
            existing = self.con.execute(
                "SELECT m.* FROM memory_items m JOIN users u ON u.id=m.user_id "
                "WHERE u.qq=? AND m.scope=? AND m.kind=? AND m.topic=? AND m.status='active'",
                (user_id, scope, kind, topic),
            ).fetchone()
        else:
            existing = None
            for row in self.con.execute(
                "SELECT m.* FROM memory_items m JOIN users u ON u.id=m.user_id "
                "WHERE u.qq=? AND m.scope=? AND m.kind=? AND m.status='active' ORDER BY m.id",
                (user_id, scope, kind),
            ):
                if _normalized_content(row["content"]) == _normalized_content(content):
                    existing = row
                    break
        if existing is not None and _normalized_content(existing["content"]) == _normalized_content(content):
            self._add_sources(int(existing["id"]), normalized_sources, timestamp)
            return MemoryMutation(self._record(existing), "unchanged")

        superseded_id = None
        if existing is not None:
            superseded_id = int(existing["id"])
            self.con.execute(
                "UPDATE memory_items SET status='superseded',updated_at=? WHERE id=?",
                (timestamp, superseded_id),
            )
            self._delete_embeddings(internal_user_id, superseded_id)

        cursor = self.con.execute(
            "INSERT INTO memory_items(user_id,kind,content,importance,source_type,source_id,created_at," 
            "scope,topic,status,updated_at) VALUES (?,?,?,?,?,?,?,?,?,'active',?)",
            (internal_user_id, kind, content, importance, source_type, source_id, timestamp,
             scope, topic, timestamp),
        )
        memory_id = int(cursor.lastrowid)
        self._add_sources(memory_id, normalized_sources, timestamp)
        if superseded_id is not None:
            self.con.execute(
                "UPDATE memory_items SET superseded_by=? WHERE id=?",
                (memory_id, superseded_id),
            )
        memory = self.get(user_id, memory_id, scope=scope)
        assert memory is not None
        return MemoryMutation(
            memory,
            "superseded" if superseded_id is not None else "created",
            superseded_id,
        )

    def update(
        self, user_id: str, memory_id: int, *, scope: str = "user",
        content: str | None = None, importance: float | None = None,
        now: datetime | None = None,
    ) -> MemoryMutation:
        user_id = _text(user_id, "user_id")
        scope = _text(scope, "scope", MAX_SCOPE_CHARS)
        if type(memory_id) is not int or memory_id <= 0:
            raise ValueError("memory_id must be a positive integer")
        if content is None and importance is None:
            raise ValueError("content or importance is required")
        normalized_content = _text(content, "content", MAX_CONTENT_CHARS) if content is not None else None
        normalized_importance = _importance(importance) if importance is not None else None
        current = _now(now)
        row = self._active(user_id, memory_id, scope)
        if row is None:
            raise LookupError("memory not found")
        content_changed = (
            normalized_content is not None
            and _normalized_content(normalized_content) != _normalized_content(row["content"])
        )
        importance_changed = (
            normalized_importance is not None
            and normalized_importance != float(row["importance"])
        )
        if not content_changed and not importance_changed:
            return MemoryMutation(self._record(row), "unchanged")
        timestamp = utc_text(current)
        self.con.execute(
            "UPDATE memory_items SET content=?,importance=?,updated_at=? WHERE id=?",
            (
                normalized_content if content_changed else row["content"],
                normalized_importance if importance_changed else row["importance"],
                timestamp,
                memory_id,
            ),
        )
        if content_changed:
            self._delete_embeddings(int(row["user_id"]), memory_id)
        memory = self.get(user_id, memory_id, scope=scope)
        assert memory is not None
        return MemoryMutation(memory, "updated")

    def delete(
        self, user_id: str, memory_id: int, *, scope: str = "user",
        now: datetime | None = None,
    ) -> bool:
        user_id = _text(user_id, "user_id")
        scope = _text(scope, "scope", MAX_SCOPE_CHARS)
        if type(memory_id) is not int or memory_id <= 0:
            raise ValueError("memory_id must be a positive integer")
        _now(now)
        row = self.con.execute(
            "SELECT m.id,m.user_id FROM memory_items m JOIN users u ON u.id=m.user_id "
            "WHERE u.qq=? AND m.id=? AND m.scope=?",
            (user_id, memory_id, scope),
        ).fetchone()
        if row is None:
            return False
        self._delete_embeddings(int(row["user_id"]), memory_id)
        self.con.execute("DELETE FROM memory_sources WHERE memory_id=?", (memory_id,))
        self.con.execute("DELETE FROM memory_items WHERE id=?", (memory_id,))
        return True

    def get(
        self, user_id: str, memory_id: int, *, scope: str = "user",
    ) -> MemoryRecord | None:
        user_id = _text(user_id, "user_id")
        scope = _text(scope, "scope", MAX_SCOPE_CHARS)
        if type(memory_id) is not int or memory_id <= 0:
            raise ValueError("memory_id must be a positive integer")
        row = self.con.execute(
            "SELECT m.* FROM memory_items m JOIN users u ON u.id=m.user_id "
            "WHERE u.qq=? AND m.id=? AND m.scope=?",
            (user_id, memory_id, scope),
        ).fetchone()
        return None if row is None else self._record(row)

    def list(
        self, user_id: str, *, scope: str = "user", status: str | None = "active",
        kind: str | None = None, limit: int = 50,
    ) -> list[MemoryRecord]:
        user_id = _text(user_id, "user_id")
        scope = _text(scope, "scope", MAX_SCOPE_CHARS)
        if status is not None and status not in STATUSES:
            raise ValueError("invalid status")
        kind = _optional_text(kind, "kind", MAX_KIND_CHARS)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        clauses = ["u.qq=?", "m.scope=?"]
        params: list[object] = [user_id, scope]
        if status is not None:
            clauses.append("m.status=?")
            params.append(status)
        if kind is not None:
            clauses.append("m.kind=?")
            params.append(kind)
        params.append(limit)
        rows = self.con.execute(
            "SELECT m.* FROM memory_items m JOIN users u ON u.id=m.user_id WHERE "
            + " AND ".join(clauses)
            + " ORDER BY m.created_at DESC,m.id DESC LIMIT ?",
            params,
        ).fetchall()
        return [self._record(row) for row in rows]
