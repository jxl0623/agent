from __future__ import annotations

import asyncio
import math
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol


EMBEDDING_MODEL_ID = "BAAI/bge-small-zh-v1.5"
EMBEDDING_MODEL_REVISION = "7999e1d3359715c523056ef9478215996d62a620"
EMBEDDING_MODEL_SAFETENSORS_SHA256 = "354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026"
EMBEDDING_MODEL_CONFIG_SHA256 = "3853a7979202c348751b753e36f579c41d8da7d36af617d3d907e1fc9b441f2a"
EMBEDDING_DIM = 512
QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："
_REQUIRED_FILES = (
    "config.json",
    "model.safetensors",
    "tokenizer.json",
    "tokenizer_config.json",
    "vocab.txt",
    "special_tokens_map.json",
)


class EmbeddingError(RuntimeError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class EmbeddingProvider(Protocol):
    model_id: str
    dimension: int

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...
    async def embed_query(self, text: str) -> list[float]: ...


class LocalBGEEmbeddingProvider:
    model_id = EMBEDDING_MODEL_ID
    dimension = EMBEDDING_DIM

    def __init__(
        self, model_path: Path | str, *, batch_size: int = 32, max_length: int = 512,
    ):
        if not isinstance(model_path, (str, Path)) or not str(model_path).strip():
            raise ValueError("model_path must be nonempty")
        if type(batch_size) is not int or batch_size <= 0:
            raise ValueError("batch_size must be a positive integer")
        if type(max_length) is not int or max_length <= 0:
            raise ValueError("max_length must be a positive integer")
        self.model_path = Path(model_path)
        self.batch_size = batch_size
        self.max_length = max_length
        self._tokenizer = None
        self._model = None
        self._torch = None
        self._load_lock = threading.Lock()

    @staticmethod
    def _validate_text(value: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("text must be a nonempty string")
        return value

    def _load_model(self) -> None:
        if not self.model_path.is_dir() or any(
            not (self.model_path / filename).is_file() for filename in _REQUIRED_FILES
        ):
            raise EmbeddingError("model_unavailable")
        try:
            import torch
            from transformers import AutoModel, AutoTokenizer

            tokenizer = AutoTokenizer.from_pretrained(
                self.model_path, local_files_only=True,
            )
            model = AutoModel.from_pretrained(
                self.model_path, local_files_only=True,
            )
            model.to("cpu")
            model.eval()
        except Exception:
            raise EmbeddingError("model_unavailable") from None
        self._torch = torch
        self._tokenizer = tokenizer
        self._model = model

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        with self._load_lock:
            if self._model is None:
                self._load_model()

    def _embed_sync(self, texts: list[str]) -> list[list[float]]:
        self._ensure_loaded()
        try:
            vectors: list[list[float]] = []
            for start in range(0, len(texts), self.batch_size):
                batch = texts[start:start + self.batch_size]
                encoded = self._tokenizer(
                    batch,
                    padding=True,
                    truncation=True,
                    max_length=self.max_length,
                    return_tensors="pt",
                )
                with self._torch.inference_mode():
                    output = self._model(**encoded)
                    pooled = output.last_hidden_state[:, 0]
                    normalized = self._torch.nn.functional.normalize(pooled, p=2, dim=1)
                values = normalized.cpu().tolist()
                if any(
                    len(vector) != self.dimension
                    or any(not math.isfinite(float(value)) for value in vector)
                    for vector in values
                ):
                    raise EmbeddingError("invalid_embedding")
                vectors.extend([[float(value) for value in vector] for vector in values])
            return vectors
        except EmbeddingError:
            raise
        except Exception:
            raise EmbeddingError("embedding_failed") from None

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if isinstance(texts, (str, bytes)) or not isinstance(texts, Sequence):
            raise ValueError("texts must be a sequence")
        values = [self._validate_text(text) for text in texts]
        if not values:
            return []
        return await asyncio.to_thread(self._embed_sync, values)

    async def embed_query(self, text: str) -> list[float]:
        value = self._validate_text(text)
        return (await self.embed_documents([QUERY_INSTRUCTION + value]))[0]
