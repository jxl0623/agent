from __future__ import annotations

import argparse
import asyncio
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
import sys

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core.embedding_service import EmbeddingService
from src.providers.embeddings import LocalBGEEmbeddingProvider
from src.storage.db import LATEST_VERSION, connect


DEFAULT_MODEL_PATH = Path(__file__).resolve().parents[1] / "data" / "models" / "bge-small-zh-v1.5"


def _source_types(value: str) -> tuple[str, ...]:
    values = tuple(item.strip() for item in value.split(",") if item.strip())
    if not values:
        raise argparse.ArgumentTypeError("source-types must not be empty")
    return values


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="Backfill local text embeddings")
    result.add_argument("--db", required=True, type=Path)
    result.add_argument("--user", required=True)
    result.add_argument(
        "--model-path", type=Path,
        default=Path(os.getenv("EMBEDDING_MODEL_PATH", str(DEFAULT_MODEL_PATH))),
    )
    result.add_argument("--batch-size", type=int, default=32)
    result.add_argument("--force", action="store_true")
    result.add_argument("--dry-run", action="store_true")
    result.add_argument(
        "--source-types", type=_source_types,
        default=("message", "knowledge", "memory"),
    )
    return result


async def _run(args) -> dict:
    provider = LocalBGEEmbeddingProvider(args.model_path, batch_size=args.batch_size)
    service = EmbeddingService(args.db, provider)
    stats = await service.backfill(
        args.user,
        source_types=args.source_types,
        batch_size=args.batch_size,
        force=args.force,
        dry_run=args.dry_run,
    )
    return {
        "model": service.model_id,
        "dimension": service.dimension,
        "dry_run": args.dry_run,
        "stats": stats,
    }


def _require_migrated(path: Path) -> None:
    if not path.is_file():
        parser().error("--db file does not exist")
    try:
        with closing(connect(path)) as con:
            versions = [row[0] for row in con.execute(
                "SELECT version FROM schema_version ORDER BY version"
            )]
            tables = {row[0] for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )}
    except sqlite3.Error:
        parser().error(f"--db must already be migrated to schema v{LATEST_VERSION}")
    if versions != list(range(1, LATEST_VERSION + 1)) or not {
        "embeddings", "embedding_vectors",
    } <= tables:
        parser().error(
            f"--db must already be migrated to schema v{LATEST_VERSION}; refusing to migrate automatically"
        )


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    if args.batch_size <= 0:
        parser().error("--batch-size must be positive")
    _require_migrated(args.db)
    print(json.dumps(asyncio.run(_run(args)), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
