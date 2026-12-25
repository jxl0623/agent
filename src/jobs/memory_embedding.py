from collections.abc import Sequence
from datetime import datetime, timezone

from src.core.metrics import utc_text
from src.core.vector_store import SOURCE_TYPES


class MemoryEmbeddingJob:
    def __init__(self, db_path, owner_id, embedder, *,
                 source_types=("message", "knowledge", "memory"), batch_size=32, clock=None):
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("owner_id must be nonempty")
        if isinstance(source_types, (str, bytes)) or not isinstance(source_types, Sequence):
            raise ValueError("source_types must be a sequence")
        source_types = tuple(source_types)
        if not source_types or any(value not in SOURCE_TYPES for value in source_types):
            raise ValueError("invalid source_types")
        if len(set(source_types)) != len(source_types):
            raise ValueError("duplicate source_types")
        if type(batch_size) is not int or batch_size <= 0:
            raise ValueError("batch_size must be a positive integer")
        self.clock = clock if clock is not None else lambda: datetime.now(timezone.utc)
        if not callable(self.clock):
            raise ValueError("clock must be callable")
        self.db_path = db_path
        self.owner_id = owner_id.strip()
        self.embedder = embedder
        self.source_types = source_types
        self.batch_size = batch_size

    async def __call__(self, *, now=None, dry_run=False) -> dict:
        current = now if now is not None else self.clock()
        utc_text(current)
        return await self.embedder.backfill(
            self.owner_id, source_types=self.source_types, batch_size=self.batch_size,
            dry_run=dry_run, now=current,
        )
