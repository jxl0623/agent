from __future__ import annotations

import hashlib
import math
from collections.abc import Sequence
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from src.core.vector_store import SOURCE_TYPES, VectorHit, VectorStore
from src.providers.embeddings import EMBEDDING_DIM, EmbeddingError, EmbeddingProvider
from src.storage.db import connect


class EmbeddingService:
    def __init__(self, db_path: Path | str, provider: EmbeddingProvider):
        if not isinstance(provider.model_id, str) or not provider.model_id.strip():
            raise ValueError("provider.model_id must be nonempty")
        if type(provider.dimension) is not int or provider.dimension != EMBEDDING_DIM:
            raise ValueError(f"provider.dimension must be {EMBEDDING_DIM}")
        self.db_path = Path(db_path)
        self.provider = provider
        self.store = VectorStore(db_path)

    @property
    def model_id(self) -> str:
        return self.provider.model_id

    @property
    def dimension(self) -> int:
        return self.provider.dimension

    @staticmethod
    def _text(value: str, name: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} must be a nonempty string")
        return value

    @staticmethod
    def _hash(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    @staticmethod
    def _vector(value: Sequence[float]) -> list[float]:
        if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
            raise EmbeddingError("invalid_embedding")
        if len(value) != EMBEDDING_DIM:
            raise EmbeddingError("invalid_embedding")
        result: list[float] = []
        for item in value:
            if isinstance(item, bool):
                raise EmbeddingError("invalid_embedding")
            try:
                number = float(item)
            except (TypeError, ValueError):
                raise EmbeddingError("invalid_embedding") from None
            if not math.isfinite(number):
                raise EmbeddingError("invalid_embedding")
            result.append(number)
        return result

    async def _documents(self, texts: list[str]) -> list[list[float]]:
        try:
            vectors = await self.provider.embed_documents(texts)
        except EmbeddingError:
            raise
        except Exception:
            raise EmbeddingError("embedding_failed") from None
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise EmbeddingError("invalid_embedding")
        return [self._vector(vector) for vector in vectors]

    async def index_text(
        self, user_id, source_type, source_id, text, now,
    ) -> int | None:
        text = self._text(text, "text")
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        content_hash = self._hash(text)
        existing = self.store.get(
            user_id, source_type, source_id, model=self.model_id,
        )
        if existing is not None and existing.content_hash == content_hash:
            return None
        vector = (await self._documents([text]))[0]
        return self.store.upsert(
            user_id, source_type, source_id, vector,
            model=self.model_id, content_hash=content_hash, now=now,
        )

    async def search(
        self, user_id, query, limit: int = 5, *,
        source_types: Sequence[str] | None = None,
    ) -> list[VectorHit]:
        query = self._text(query, "query")
        if type(limit) is not int or limit <= 0:
            raise ValueError("limit must be a positive integer")
        if source_types is not None:
            if isinstance(source_types, (str, bytes)) or not isinstance(source_types, Sequence):
                raise ValueError("source_types must be a sequence")
            if any(value not in SOURCE_TYPES for value in source_types):
                raise ValueError("invalid source_type")
            if not source_types:
                return []
        try:
            vector = await self.provider.embed_query(query)
        except EmbeddingError:
            raise
        except Exception:
            raise EmbeddingError("embedding_failed") from None
        return self.store.search(
            user_id, self._vector(vector), limit,
            model=self.model_id, source_types=source_types,
        )

    def _source_rows(self, user_id: str, source_types: tuple[str, ...]):
        with closing(connect(self.db_path)) as con:
            user = con.execute("SELECT id FROM users WHERE qq=?", (user_id,)).fetchone()
            if user is None:
                return []
            internal_user_id = user[0]
            rows: list[tuple[str, int, str | None]] = []
            if "message" in source_types:
                rows.extend(
                    ("message", row["id"], row["content"])
                    for row in con.execute(
                        "SELECT id,content FROM messages "
                        "WHERE user_id=? AND role IN ('user','assistant') ORDER BY id",
                        (internal_user_id,),
                    )
                )
            if "knowledge" in source_types:
                for row in con.execute(
                    "SELECT id,summary,raw FROM knowledge_notes WHERE user_id=? ORDER BY id",
                    (internal_user_id,),
                ):
                    summary = row["summary"]
                    content = summary if isinstance(summary, str) and summary.strip() else row["raw"]
                    rows.append(("knowledge", row["id"], content))
            if "memory" in source_types:
                rows.extend(
                    ("memory", row["id"], row["content"])
                    for row in con.execute(
                        "SELECT id,content FROM memory_items WHERE user_id=? AND status='active' ORDER BY id",
                        (internal_user_id,),
                    )
                )
            return rows

    async def backfill(
        self, user_id: str, *,
        source_types=("message", "knowledge", "memory"),
        batch_size: int = 32, force: bool = False, dry_run: bool = False,
        now: datetime | None = None,
    ) -> dict:
        user_id = self._text(user_id, "user_id").strip()
        if isinstance(source_types, (str, bytes)) or not isinstance(source_types, Sequence):
            raise ValueError("source_types must be a sequence")
        normalized_types = tuple(source_types)
        if not normalized_types or any(value not in SOURCE_TYPES for value in normalized_types):
            raise ValueError("invalid source_types")
        if len(set(normalized_types)) != len(normalized_types):
            raise ValueError("duplicate source_types")
        if type(batch_size) is not int or batch_size <= 0:
            raise ValueError("batch_size must be a positive integer")
        if not isinstance(force, bool) or not isinstance(dry_run, bool):
            raise ValueError("force and dry_run must be bool")
        current = now if now is not None else datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")

        stats = {
            "scanned": 0,
            "embedded": 0,
            "skipped_unchanged": 0,
            "skipped_blank": 0,
            "would_embed": 0,
            "by_source": {
                source_type: {
                    "scanned": 0, "embedded": 0,
                    "skipped_unchanged": 0, "skipped_blank": 0,
                    "would_embed": 0,
                }
                for source_type in normalized_types
            },
        }
        pending: list[tuple[str, int, str, str]] = []
        for source_type, source_id, content in self._source_rows(user_id, normalized_types):
            stats["scanned"] += 1
            stats["by_source"][source_type]["scanned"] += 1
            if not isinstance(content, str) or not content.strip():
                stats["skipped_blank"] += 1
                stats["by_source"][source_type]["skipped_blank"] += 1
                continue
            content_hash = self._hash(content)
            existing = self.store.get(
                user_id, source_type, source_id, model=self.model_id,
            )
            if not force and existing is not None and existing.content_hash == content_hash:
                stats["skipped_unchanged"] += 1
                stats["by_source"][source_type]["skipped_unchanged"] += 1
                continue
            if dry_run:
                stats["would_embed"] += 1
                stats["by_source"][source_type]["would_embed"] += 1
                continue
            pending.append((source_type, source_id, content, content_hash))

        for start in range(0, len(pending), batch_size):
            batch = pending[start:start + batch_size]
            vectors = await self._documents([item[2] for item in batch])
            for (source_type, source_id, _content, content_hash), vector in zip(batch, vectors):
                self.store.upsert(
                    user_id, source_type, source_id, vector,
                    model=self.model_id, content_hash=content_hash, now=current,
                )
                stats["embedded"] += 1
                stats["by_source"][source_type]["embedded"] += 1
        return stats
