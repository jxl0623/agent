"""Read-only retrieval services for messages and knowledge notes."""

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import sqlite3
from pathlib import Path

from src.core.memory import MemoryStore
from src.core.metrics import utc_text
from src.utils.logger import logger
from src.storage.db import connect

_MAX_CONTENT = 500


@dataclass(frozen=True)
class MemoryHit:
    source: str
    role: str
    content: str
    occurred_at: datetime
    kind: str | None = None


@dataclass(frozen=True)
class KnowledgeHit:
    source: str
    topic: str | None
    content: str
    created_at: datetime
    source_type: str | None
    source_id: int | None


def _as_utc(timestamp: datetime) -> datetime:
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(timezone.utc)


def _utc_datetime(value: str) -> datetime:
    return _as_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))


def _truncate(value: str | None) -> str:
    text = value or ""
    if len(text) <= _MAX_CONTENT:
        return text
    marker = "…[已截断]"
    return text[:_MAX_CONTENT - len(marker)] + marker


def _validate_search(query: str, limit: int) -> str:
    if not isinstance(query, str):
        raise ValueError("query must be text")
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
        raise ValueError("limit must be a nonnegative integer")
    return query.strip()


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _phrase(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


class SearchService:
    def __init__(self, db_path: Path | str, *, retriever=None):
        self.db_path = Path(db_path)
        self.retriever = retriever

    @staticmethod
    def _clear_after(con: sqlite3.Connection, user_id: str) -> int:
        row = con.execute(
            "SELECT s.value FROM agent_state s JOIN users u ON u.id=s.user_id "
            "WHERE u.qq=? AND s.key='conversation_clear_after'",
            (str(user_id).strip(),),
        ).fetchone()
        return int(row[0]) if row is not None else 0

    def search_memory(self, user_id: str, query: str, limit: int, *, now: datetime | None = None) -> list[MemoryHit]:
        query = _validate_search(query, limit)
        if not query or limit == 0:
            return []
        with closing(connect(self.db_path)) as con:
            after_id = self._clear_after(con, user_id)
            store = MemoryStore(con)
            messages = store.dated_evidence(user_id, query, limit, after_id, now or datetime.now(timezone.utc))
            if messages is None:
                messages = store.search(user_id, query, limit, after_id=after_id)
            return [
                MemoryHit(
                    source=f"message:{message.id}",
                    role=message.role,
                    content=_truncate(store.context_content(message)),
                    occurred_at=_as_utc(message.ts),
                )
                for message in messages
                if message.role in {"user", "assistant"}
            ]

    def search_knowledge(self, user_id: str, query: str, limit: int) -> list[KnowledgeHit]:
        query = _validate_search(query, limit)
        if not query or limit == 0:
            return []
        escaped_user = str(user_id).strip()
        with closing(connect(self.db_path)) as con:
            if len(query) < 3:
                pattern = f"%{_escape_like(query)}%"
                rows = con.execute(
                    "SELECT n.id, n.topic, n.summary, n.raw, n.created_at, "
                    "n.source_type, n.source_id "
                    "FROM knowledge_notes n JOIN users u ON u.id=n.user_id "
                    "WHERE u.qq=? AND (n.summary LIKE ? ESCAPE '\\' "
                    "OR n.raw LIKE ? ESCAPE '\\') "
                    "ORDER BY n.created_at DESC, n.id DESC LIMIT ?",
                    (escaped_user, pattern, pattern, limit),
                ).fetchall()
            else:
                rows = con.execute(
                    "SELECT n.id, n.topic, n.summary, n.raw, n.created_at, "
                    "n.source_type, n.source_id "
                    "FROM knowledge_notes_fts JOIN knowledge_notes n ON n.id=knowledge_notes_fts.rowid "
                    "JOIN users u ON u.id=n.user_id "
                    "WHERE u.qq=? AND knowledge_notes_fts MATCH ? "
                    "ORDER BY bm25(knowledge_notes_fts), n.created_at DESC, n.id DESC LIMIT ?",
                    (escaped_user, _phrase(query), limit),
                ).fetchall()
            return [
                KnowledgeHit(
                    source=f"knowledge:{row['id']}",
                    topic=row['topic'],
                    content=_truncate(row['summary'] or row['raw']),
                    created_at=_utc_datetime(row['created_at']),
                    source_type=row['source_type'],
                    source_id=int(row['source_id']) if row['source_id'] is not None else None,
                )
                for row in rows
            ]

    async def search_memory_hybrid(self, user_id, query, limit, *, now=None) -> list[MemoryHit]:
        query = _validate_search(query, limit)
        now = now if now is not None else datetime.now(timezone.utc)
        utc_text(now)
        if not query or limit == 0:
            return []
        if self.retriever is None:
            return self.search_memory(user_id, query, limit, now=now)
        try:
            with closing(connect(self.db_path)) as con:
                cutoff = self._clear_after(con, user_id)
                dated = MemoryStore(con).dated_evidence(str(user_id), query, limit, cutoff, now)
            if dated is not None:
                return self.search_memory(user_id, query, limit, now=now)
            hits = await self.retriever.search(
                str(user_id), query, limit, source_types=("message", "memory"),
                layers=None, scope="user", now=now,
            )
            result = []
            with closing(connect(self.db_path)) as con:
                cutoff = self._clear_after(con, user_id)
                store = MemoryStore(con)
                for hit in hits:
                    if hit.source_type == "message":
                        message = store.get_message(str(user_id), hit.source_id, after_id=cutoff)
                        if message is None:
                            continue
                        result.append(MemoryHit(
                            source=f"message:{message.id}", role=message.role,
                            content=_truncate(store.context_content(message)), occurred_at=_as_utc(message.ts),
                        ))
                    elif hit.source_type == "memory":
                        result.append(MemoryHit(
                            source=f"memory:{hit.source_id}", role=hit.kind or "memory", kind=hit.kind,
                            content=_truncate(hit.content), occurred_at=_as_utc(hit.occurred_at),
                        ))
                    if len(result) >= limit:
                        break
            return result
        except Exception as exc:
            logger.warning("[混合检索失败] error_type={}", type(exc).__name__)
            return self.search_memory(user_id, query, limit, now=now)

    async def search_knowledge_hybrid(self, user_id, query, limit, *, now=None) -> list[KnowledgeHit]:
        query = _validate_search(query, limit)
        now = now if now is not None else datetime.now(timezone.utc)
        utc_text(now)
        if not query or limit == 0:
            return []
        if self.retriever is None:
            return self.search_knowledge(user_id, query, limit)
        try:
            hits = await self.retriever.search(
                str(user_id), query, limit, source_types=("knowledge",),
                layers=("archive",), scope="user", now=now,
            )
            return [KnowledgeHit(
                source=f"knowledge:{hit.source_id}", topic=hit.topic, content=_truncate(hit.content),
                created_at=_as_utc(hit.occurred_at), source_type=hit.origin_type, source_id=hit.origin_id,
            ) for hit in hits[:limit]]
        except Exception as exc:
            logger.warning("[混合检索失败] error_type={}", type(exc).__name__)
            return self.search_knowledge(user_id, query, limit)
