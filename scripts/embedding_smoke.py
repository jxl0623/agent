from __future__ import annotations

import argparse
import asyncio
from contextlib import closing
from datetime import datetime, timezone
import math
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core.embedding_service import EmbeddingService
from src.providers.embeddings import EMBEDDING_DIM, LocalBGEEmbeddingProvider
from src.storage.db import connect, migrate


DEFAULT_MODEL_PATH = Path(__file__).resolve().parents[1] / "data" / "models" / "bge-small-zh-v1.5"


def _dot(left, right):
    return sum(a * b for a, b in zip(left, right))


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="Offline local embedding smoke test")
    result.add_argument(
        "--model-path", type=Path,
        default=Path(os.getenv("EMBEDDING_MODEL_PATH", str(DEFAULT_MODEL_PATH))),
    )
    return result


async def _run(model_path: Path) -> dict:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    provider = LocalBGEEmbeddingProvider(model_path, batch_size=3)
    documents = await provider.embed_documents([
        "机器学习模型需要高质量数据。",
        "训练人工智能系统离不开可靠的数据集。",
        "今天适合整理房间和清洗餐具。",
    ])
    repeated = await provider.embed_documents(["机器学习模型需要高质量数据。"])
    norms = [math.sqrt(_dot(vector, vector)) for vector in documents]
    finite = all(math.isfinite(value) for vector in documents for value in vector)
    repeat_delta = max(abs(a - b) for a, b in zip(documents[0], repeated[0]))
    similar = _dot(documents[0], documents[1])
    unrelated = _dot(documents[0], documents[2])
    assert provider.dimension == EMBEDDING_DIM
    assert all(len(vector) == EMBEDDING_DIM for vector in documents)
    assert finite and all(abs(norm - 1.0) < 1e-5 for norm in norms)
    assert repeat_delta < 1e-7
    assert similar > unrelated

    with TemporaryDirectory(prefix="embedding-smoke-") as temp_dir:
        db_path = Path(temp_dir) / "smoke.db"
        with closing(connect(db_path)) as con:
            migrate(con)
        service = EmbeddingService(db_path, provider)
        await service.index_text("offline-owner", "memory", 1, "机器学习模型需要高质量数据。", datetime.now(timezone.utc))
        await service.index_text("offline-owner", "memory", 2, "今天适合整理房间和清洗餐具。", datetime.now(timezone.utc))
        hits = await service.search("offline-owner", "人工智能训练需要什么数据", limit=2)
        assert [hit.source_id for hit in hits] == [1, 2]

    return {
        "model": provider.model_id,
        "model_path": str(model_path),
        "dimension": provider.dimension,
        "finite": finite,
        "norm_min": min(norms),
        "norm_max": max(norms),
        "repeat_max_abs_delta": repeat_delta,
        "similar_cosine": similar,
        "unrelated_cosine": unrelated,
        "vector_search_first_source_id": hits[0].source_id,
    }


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    metrics = asyncio.run(_run(args.model_path))
    for key, value in metrics.items():
        print(f"{key}={value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
