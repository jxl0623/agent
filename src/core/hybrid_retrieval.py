from __future__ import annotations

import hashlib
import math
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from numbers import Real
from pathlib import Path

from src.core.embedding_service import EmbeddingService
from src.storage.db import connect


MODES = ("fts", "vector", "hybrid")
DEFAULT_MODE = "hybrid"
DEFAULT_HALF_LIFE_DAYS = 30.0
CORE_BONUS = 0.05
DEFAULT_IMPORTANCE = 0.5
MAX_QUERY_CHARS = 500
MAX_LIMIT = 50
MAX_CONTENT_CHARS = 500
LAYER_BY_SOURCE = {"memory": "core", "message": "archive", "knowledge": "archive"}
SOURCE_TYPES = ("message", "knowledge", "memory")
LAYERS = ("core", "archive")
MODE_WEIGHTS = {
    "fts": {"fts": 0.70, "vector": 0.00, "recency": 0.20, "importance": 0.10},
    "vector": {"fts": 0.00, "vector": 0.70, "recency": 0.20, "importance": 0.10},
    "hybrid": {"fts": 0.35, "vector": 0.45, "recency": 0.10, "importance": 0.10},
}
_TRUNCATION_MARKER = "…[已截断]"


@dataclass(frozen=True)
class CoreMemory:
    memory_id: int
    kind: str
    content: str
    importance: float
    occurred_at: datetime
    origin_type: str | None
    origin_id: int | None


@dataclass(frozen=True)
class HybridHit:
    source_type: str
    source_id: int
    layer: str
    content: str
    occurred_at: datetime
    kind: str | None
    role: str | None
    topic: str | None
    origin_type: str | None
    origin_id: int | None
    importance: float
    mode: str
    score: float
    fts_score: float
    vector_score: float
    recency_score: float
    importance_score: float
    layer_bonus: float
    matched_by: tuple[str, ...]


@dataclass(frozen=True)
class _Candidate:
    source_type: str
    source_id: int
    layer: str
    content: str
    occurred_at: datetime
    kind: str | None
    role: str | None
    topic: str | None
    origin_type: str | None
    origin_id: int | None
    importance: float
    content_hash: str
    fts_score: float = 0.0
    vector_score: float = 0.0
    fts_matched: bool = False
    vector_matched: bool = False


def _nonempty(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be nonempty")
    return value.strip()


def _finite(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"{name} must be finite")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite")
    return result


def _aware(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if result.tzinfo is None or result.utcoffset() is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def _importance(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        return DEFAULT_IMPORTANCE
    result = float(value)
    if not math.isfinite(result):
        return DEFAULT_IMPORTANCE
    return min(1.0, max(0.0, result))


def _truncate(value: str) -> str:
    if len(value) <= MAX_CONTENT_CHARS:
        return value
    return value[:MAX_CONTENT_CHARS - len(_TRUNCATION_MARKER)] + _TRUNCATION_MARKER


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _phrase(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _sequence(
    value: Sequence[str] | None, *, name: str, allowed: tuple[str, ...],
) -> tuple[str, ...] | None:
    if value is None:
        return None
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence")
    result = tuple(value)
    if any(not isinstance(item, str) or item not in allowed for item in result):
        raise ValueError(f"invalid {name}")
    if len(set(result)) != len(result):
        raise ValueError(f"duplicate {name}")
    return result


class HybridRetriever:
    def __init__(
        self,
        db_path: Path | str,
        embedder: EmbeddingService | None = None,
        *,
        mode: str = DEFAULT_MODE,
        clock: Callable[[], datetime] | None = None,
        half_life_days: float = DEFAULT_HALF_LIFE_DAYS,
        core_bonus: float = CORE_BONUS,
    ):
        if mode not in MODES:
            raise ValueError("invalid mode")
        if mode != "fts" and embedder is None:
            raise ValueError("embedder is required")
        half_life = _finite(half_life_days, "half_life_days")
        if half_life <= 0:
            raise ValueError("half_life_days must be positive")
        bonus = _finite(core_bonus, "core_bonus")
        if not 0.0 <= bonus <= 1.0:
            raise ValueError("core_bonus must be between 0 and 1")
        if clock is not None and not callable(clock):
            raise ValueError("clock must be callable")
        self.db_path = Path(db_path)
        self.embedder = embedder
        self.mode = mode
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.half_life_days = half_life
        self.core_bonus = bonus

    @staticmethod
    def _clear_after(con, user_id: str) -> int:
        row = con.execute(
            "SELECT s.value FROM agent_state s JOIN users u ON u.id=s.user_id "
            "WHERE u.qq=? AND s.key='conversation_clear_after'",
            (user_id,),
        ).fetchone()
        if row is None:
            return 0
        try:
            return max(0, int(row[0]))
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _allowed_sources(
        layers: tuple[str, ...] | None, source_types: tuple[str, ...] | None,
    ) -> tuple[str, ...]:
        allowed = set(SOURCE_TYPES if source_types is None else source_types)
        if layers is not None:
            allowed &= {
                source_type
                for source_type, layer in LAYER_BY_SOURCE.items()
                if layer in layers
            }
        return tuple(source_type for source_type in SOURCE_TYPES if source_type in allowed)

    @staticmethod
    def _candidate(source_type: str, row) -> _Candidate | None:
        occurred_at = _timestamp(row["occurred_at"])
        if occurred_at is None:
            return None
        if source_type == "knowledge":
            summary = row["summary"]
            raw = row["raw"]
            content = summary if isinstance(summary, str) and summary.strip() else raw
        else:
            content = row["content"]
        if not isinstance(content, str) or not content.strip():
            return None
        importance = _importance(row["importance"]) if source_type == "memory" else DEFAULT_IMPORTANCE
        return _Candidate(
            source_type=source_type,
            source_id=int(row["id"]),
            layer=LAYER_BY_SOURCE[source_type],
            content=_truncate(content),
            occurred_at=occurred_at,
            kind=row["kind"] if source_type == "memory" else None,
            role=row["role"] if source_type == "message" else None,
            topic=row["topic"] if source_type == "knowledge" else None,
            origin_type=row["origin_type"] if source_type != "message" else None,
            origin_id=int(row["origin_id"]) if source_type != "message" and row["origin_id"] is not None else None,
            importance=importance,
            content_hash=_hash(content),
        )

    @staticmethod
    def _select_columns(source_type: str) -> str:
        if source_type == "message":
            return (
                "m.id,m.content,m.ts AS occurred_at,m.role,NULL AS topic,NULL AS summary," 
                "NULL AS raw,NULL AS kind,NULL AS importance,NULL AS origin_type,NULL AS origin_id"
            )
        if source_type == "knowledge":
            return (
                "n.id,NULL AS content,n.created_at AS occurred_at,NULL AS role,n.topic,n.summary,n.raw," 
                "NULL AS kind,NULL AS importance,n.source_type AS origin_type,n.source_id AS origin_id"
            )
        return (
            "m.id,m.content,m.created_at AS occurred_at,NULL AS role,NULL AS topic,NULL AS summary," 
            "NULL AS raw,m.kind,m.importance,m.source_type AS origin_type,m.source_id AS origin_id"
        )

    def _fts_candidates(
        self, con, user_id: str, query: str, candidate_limit: int,
        source_types: tuple[str, ...], clear_after: int, scope: str,
    ) -> dict[tuple[str, int], _Candidate]:
        result: dict[tuple[str, int], _Candidate] = {}
        use_like = len(query) < 3
        pattern = f"%{_escape_like(query)}%"
        phrase = _phrase(query)
        for source_type in source_types:
            columns = self._select_columns(source_type)
            if source_type == "message":
                if use_like:
                    sql = (
                        f"SELECT {columns} FROM messages m JOIN users u ON u.id=m.user_id "
                        "WHERE u.qq=? AND m.id>? AND m.role IN ('user','assistant') "
                        "AND trim(m.content)<>'' AND m.content LIKE ? ESCAPE '\\' "
                        "ORDER BY m.ts DESC,m.id DESC LIMIT ?"
                    )
                    params = (user_id, clear_after, pattern, candidate_limit)
                else:
                    sql = (
                        f"SELECT {columns} FROM messages_fts JOIN messages m ON m.id=messages_fts.rowid "
                        "JOIN users u ON u.id=m.user_id WHERE u.qq=? AND m.id>? "
                        "AND m.role IN ('user','assistant') AND trim(m.content)<>'' "
                        "AND messages_fts MATCH ? ORDER BY bm25(messages_fts),m.ts DESC,m.id DESC LIMIT ?"
                    )
                    params = (user_id, clear_after, phrase, candidate_limit)
            elif source_type == "knowledge":
                if use_like:
                    sql = (
                        f"SELECT {columns} FROM knowledge_notes n JOIN users u ON u.id=n.user_id "
                        "WHERE u.qq=? AND ((n.summary IS NOT NULL AND trim(n.summary)<>'' "
                        "AND n.summary LIKE ? ESCAPE '\\') OR ((n.summary IS NULL OR trim(n.summary)='') "
                        "AND n.raw LIKE ? ESCAPE '\\')) ORDER BY n.created_at DESC,n.id DESC LIMIT ?"
                    )
                    params = (user_id, pattern, pattern, candidate_limit)
                else:
                    sql = (
                        f"SELECT {columns} FROM knowledge_notes_fts JOIN knowledge_notes n "
                        "ON n.id=knowledge_notes_fts.rowid JOIN users u ON u.id=n.user_id "
                        "WHERE u.qq=? AND knowledge_notes_fts MATCH ? "
                        "ORDER BY bm25(knowledge_notes_fts),n.created_at DESC,n.id DESC LIMIT ?"
                    )
                    params = (user_id, phrase, candidate_limit)
            else:
                if use_like:
                    sql = (
                        f"SELECT {columns} FROM memory_items m JOIN users u ON u.id=m.user_id "
                        "WHERE u.qq=? AND m.scope=? AND m.status='active' AND trim(m.content)<>'' "
                        "AND m.content LIKE ? ESCAPE '\\' ORDER BY m.created_at DESC,m.id DESC LIMIT ?"
                    )
                    params = (user_id, scope, pattern, candidate_limit)
                else:
                    sql = (
                        f"SELECT {columns} FROM memory_items_fts JOIN memory_items m "
                        "ON m.id=memory_items_fts.rowid JOIN users u ON u.id=m.user_id "
                        "WHERE u.qq=? AND m.scope=? AND m.status='active' AND trim(m.content)<>'' "
                        "AND memory_items_fts MATCH ? ORDER BY bm25(memory_items_fts),m.created_at DESC,m.id DESC LIMIT ?"
                    )
                    params = (user_id, scope, phrase, candidate_limit)
            for rank, row in enumerate(con.execute(sql, params).fetchall()):
                candidate = self._candidate(source_type, row)
                if candidate is not None:
                    result[(source_type, candidate.source_id)] = replace(
                        candidate, fts_score=1.0 / (1.0 + rank), fts_matched=True,
                    )
        return result

    def _source_candidate(
        self, con, user_id: str, source_type: str, source_id: int, clear_after: int, scope: str,
    ) -> _Candidate | None:
        columns = self._select_columns(source_type)
        if source_type == "message":
            row = con.execute(
                f"SELECT {columns} FROM messages m JOIN users u ON u.id=m.user_id "
                "WHERE u.qq=? AND m.id=? AND m.id>? AND m.role IN ('user','assistant') "
                "AND trim(m.content)<>''",
                (user_id, source_id, clear_after),
            ).fetchone()
        elif source_type == "knowledge":
            row = con.execute(
                f"SELECT {columns} FROM knowledge_notes n JOIN users u ON u.id=n.user_id "
                "WHERE u.qq=? AND n.id=?",
                (user_id, source_id),
            ).fetchone()
        else:
            row = con.execute(
                f"SELECT {columns} FROM memory_items m JOIN users u ON u.id=m.user_id "
                "WHERE u.qq=? AND m.id=? AND m.scope=? AND m.status='active' AND trim(m.content)<>''",
                (user_id, source_id, scope),
            ).fetchone()
        return self._candidate(source_type, row) if row is not None else None

    async def _vector_candidates(
        self, con, user_id: str, query: str, candidate_limit: int,
        source_types: tuple[str, ...], clear_after: int, scope: str,
    ) -> dict[tuple[str, int], _Candidate]:
        total = con.execute(
            "SELECT count(*) FROM embeddings e JOIN users u ON u.id=e.user_id "
            f"WHERE u.qq=? AND e.model=? AND e.source_type IN ({','.join('?' for _ in source_types)})",
            (user_id, self.embedder.model_id, *source_types),
        ).fetchone()[0]
        hits = await self.embedder.search(
            user_id, query, limit=max(total, 1), source_types=source_types,
        )
        result: dict[tuple[str, int], _Candidate] = {}
        for hit in hits:
            candidate = self._source_candidate(
                con, user_id, hit.source_type, hit.source_id, clear_after, scope,
            )
            if candidate is None or candidate.content_hash != hit.content_hash:
                continue
            result[(hit.source_type, hit.source_id)] = replace(
                candidate, vector_score=min(1.0, max(0.0, 1.0 - hit.distance)),
                vector_matched=True,
            )
            if len(result) >= candidate_limit:
                break
        return result

    async def search(
        self,
        user_id: str,
        query: str,
        limit: int = 5,
        *,
        mode: str | None = None,
        layers: Sequence[str] | None = None,
        source_types: Sequence[str] | None = None,
        scope: str = "user",
        now: datetime | None = None,
    ) -> list[HybridHit]:
        user_id = _nonempty(user_id, "user_id")
        query = _nonempty(query, "query")
        if len(query) > MAX_QUERY_CHARS:
            raise ValueError("query is too long")
        if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
            raise ValueError("limit must be between 1 and 50")
        effective_mode = self.mode if mode is None else mode
        if effective_mode not in MODES:
            raise ValueError("invalid mode")
        if effective_mode != "fts" and self.embedder is None:
            raise ValueError("embedder is required")
        normalized_layers = _sequence(layers, name="layers", allowed=LAYERS)
        normalized_sources = _sequence(source_types, name="source_types", allowed=SOURCE_TYPES)
        scope = _nonempty(scope, "scope")
        current = _aware(now if now is not None else self.clock(), "now")
        if normalized_layers == () or normalized_sources == ():
            return []
        allowed_sources = self._allowed_sources(normalized_layers, normalized_sources)
        if not allowed_sources:
            return []
        candidate_limit = max(limit * 5, 50)

        with closing(connect(self.db_path)) as con:
            clear_after = self._clear_after(con, user_id)
            fts = (
                self._fts_candidates(
                    con, user_id, query, candidate_limit, allowed_sources, clear_after, scope,
                )
                if effective_mode in {"fts", "hybrid"}
                else {}
            )
            vector = (
                await self._vector_candidates(
                    con, user_id, query, candidate_limit, allowed_sources, clear_after, scope,
                )
                if effective_mode in {"vector", "hybrid"}
                else {}
            )

        candidates = dict(fts)
        for key, candidate in vector.items():
            if key in candidates:
                candidates[key] = replace(
                    candidates[key], vector_score=candidate.vector_score,
                    vector_matched=True,
                )
            else:
                candidates[key] = candidate

        weights = MODE_WEIGHTS[effective_mode]
        results: list[HybridHit] = []
        for candidate in candidates.values():
            matched_by = tuple(
                evidence
                for evidence, score in (
                    ("fts", candidate.fts_matched), ("vector", candidate.vector_matched),
                )
                if score > 0.0
            )
            if not matched_by:
                continue
            age_seconds = max(0.0, (current - candidate.occurred_at).total_seconds())
            recency_score = 0.5 ** (
                age_seconds / (self.half_life_days * 86400.0)
            )
            layer_bonus = self.core_bonus if candidate.layer == "core" else 0.0
            score = (
                weights["fts"] * candidate.fts_score
                + weights["vector"] * candidate.vector_score
                + weights["recency"] * recency_score
                + weights["importance"] * candidate.importance
                + layer_bonus
            )
            results.append(HybridHit(
                source_type=candidate.source_type,
                source_id=candidate.source_id,
                layer=candidate.layer,
                content=candidate.content,
                occurred_at=candidate.occurred_at,
                kind=candidate.kind,
                role=candidate.role,
                topic=candidate.topic,
                origin_type=candidate.origin_type,
                origin_id=candidate.origin_id,
                importance=candidate.importance,
                mode=effective_mode,
                score=score,
                fts_score=candidate.fts_score,
                vector_score=candidate.vector_score,
                recency_score=recency_score,
                importance_score=candidate.importance,
                layer_bonus=layer_bonus,
                matched_by=matched_by,
            ))
        results.sort(key=lambda hit: (
            -hit.score, -hit.occurred_at.timestamp(), hit.source_type, hit.source_id,
        ))
        return results[:limit]

    def core_memories(
        self, user_id: str, limit: int = 5, *, scope: str = "user",
    ) -> list[CoreMemory]:
        user_id = _nonempty(user_id, "user_id")
        scope = _nonempty(scope, "scope")
        if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
            raise ValueError("limit must be between 1 and 50")
        with closing(connect(self.db_path)) as con:
            rows = con.execute(
                "SELECT m.id,m.kind,m.content,m.importance,m.source_type,m.source_id,m.created_at "
                "FROM memory_items m JOIN users u ON u.id=m.user_id "
                "WHERE u.qq=? AND m.scope=? AND m.status='active' AND trim(m.content)<>''",
                (user_id, scope),
            ).fetchall()
        memories = []
        for row in rows:
            occurred_at = _timestamp(row["created_at"])
            if occurred_at is None:
                continue
            memories.append(CoreMemory(
                memory_id=int(row["id"]),
                kind=row["kind"],
                content=_truncate(row["content"]),
                importance=_importance(row["importance"]),
                occurred_at=occurred_at,
                origin_type=row["source_type"],
                origin_id=int(row["source_id"]) if row["source_id"] is not None else None,
            ))
        memories.sort(key=lambda item: (
            -item.importance, -item.occurred_at.timestamp(), -item.memory_id,
        ))
        return memories[:limit]
