import asyncio
import math
from pathlib import Path
from types import SimpleNamespace

import pytest
import torch

from src.config import Config, ROOT_DIR
from src.providers.embeddings import (
    EMBEDDING_DIM,
    EMBEDDING_MODEL_CONFIG_SHA256,
    EMBEDDING_MODEL_ID,
    EMBEDDING_MODEL_REVISION,
    EMBEDDING_MODEL_SAFETENSORS_SHA256,
    QUERY_INSTRUCTION,
    EmbeddingError,
    LocalBGEEmbeddingProvider,
)


_REQUIRED = (
    "config.json", "model.safetensors", "tokenizer.json",
    "tokenizer_config.json", "vocab.txt", "special_tokens_map.json",
)


def run(awaitable):
    return asyncio.run(awaitable)


def fake_model_dir(tmp_path):
    path = tmp_path / "model"
    path.mkdir()
    for filename in _REQUIRED:
        (path / filename).write_text("fixture", encoding="utf-8")
    return path


def test_embedding_constants_are_pinned():
    assert EMBEDDING_MODEL_ID == "BAAI/bge-small-zh-v1.5"
    assert EMBEDDING_MODEL_REVISION == "7999e1d3359715c523056ef9478215996d62a620"
    assert EMBEDDING_DIM == 512
    assert QUERY_INSTRUCTION
    assert len(EMBEDDING_MODEL_SAFETENSORS_SHA256) == 64
    assert len(EMBEDDING_MODEL_CONFIG_SHA256) == 64


@pytest.mark.parametrize("path", ["", "   ", None])
def test_constructor_rejects_bad_model_path(path):
    with pytest.raises(ValueError):
        LocalBGEEmbeddingProvider(path)


@pytest.mark.parametrize("field,value", [
    ("batch_size", 0), ("batch_size", -1), ("batch_size", True),
    ("max_length", 0), ("max_length", -1), ("max_length", True),
])
def test_constructor_rejects_invalid_limits(tmp_path, field, value):
    kwargs = {field: value}
    with pytest.raises(ValueError):
        LocalBGEEmbeddingProvider(tmp_path, **kwargs)


@pytest.mark.parametrize("texts", [None, "text", b"text", [""], ["   "], [1], ["ok", None]])
def test_document_input_validation_does_not_load_model(tmp_path, texts, monkeypatch):
    provider = LocalBGEEmbeddingProvider(tmp_path)
    monkeypatch.setattr(provider, "_load_model", lambda: pytest.fail("must stay lazy"))
    with pytest.raises(ValueError):
        run(provider.embed_documents(texts))


def test_empty_document_list_is_valid_and_lazy(tmp_path, monkeypatch):
    provider = LocalBGEEmbeddingProvider(tmp_path)
    monkeypatch.setattr(provider, "_load_model", lambda: pytest.fail("must stay lazy"))
    assert run(provider.embed_documents([])) == []


@pytest.mark.parametrize("value", [None, "", "  ", 1])
def test_query_input_validation(value, tmp_path):
    with pytest.raises(ValueError):
        run(LocalBGEEmbeddingProvider(tmp_path).embed_query(value))


def test_missing_local_model_is_safe_and_never_calls_hub(tmp_path, monkeypatch):
    import huggingface_hub

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", lambda *a, **k: pytest.fail("network forbidden"))
    provider = LocalBGEEmbeddingProvider(tmp_path / "missing")
    with pytest.raises(EmbeddingError) as error:
        run(provider.embed_documents(["fixture text"]))
    assert error.value.code == "model_unavailable"
    assert str(tmp_path) not in str(error.value)


def test_lazy_loading_cls_pooling_normalization_batching_and_query_prefix(tmp_path, monkeypatch):
    provider = LocalBGEEmbeddingProvider(fake_model_dir(tmp_path), batch_size=1, max_length=17)
    loads = []
    tokenized = []

    class Tokenizer:
        def __call__(self, texts, **kwargs):
            tokenized.append((list(texts), kwargs))
            return {"input_ids": torch.ones((len(texts), 2), dtype=torch.long)}

    class Model:
        def __call__(self, **encoded):
            count = encoded["input_ids"].shape[0]
            hidden = torch.zeros((count, 2, EMBEDDING_DIM), dtype=torch.float32)
            hidden[:, 0, 0] = 3.0
            hidden[:, 0, 1] = 4.0
            hidden[:, 1, 0] = 1000.0
            return SimpleNamespace(last_hidden_state=hidden)

    def load():
        loads.append(True)
        provider._torch = torch
        provider._tokenizer = Tokenizer()
        provider._model = Model()

    monkeypatch.setattr(provider, "_load_model", load)
    vectors = run(provider.embed_documents(["first", "second"]))
    query = run(provider.embed_query("query"))

    assert len(loads) == 1
    assert len(tokenized) == 3
    assert all(call[1]["max_length"] == 17 and call[1]["truncation"] for call in tokenized)
    assert tokenized[-1][0] == [QUERY_INSTRUCTION + "query"]
    for vector in [*vectors, query]:
        assert len(vector) == EMBEDDING_DIM
        assert vector[:3] == pytest.approx([0.6, 0.8, 0.0])
        assert math.sqrt(sum(value * value for value in vector)) == pytest.approx(1.0)


def test_config_embedding_path_default_and_override(monkeypatch, tmp_path):
    monkeypatch.delenv("EMBEDDING_MODEL_PATH", raising=False)
    assert Config().embedding_model_path == ROOT_DIR / "data" / "models" / "bge-small-zh-v1.5"
    monkeypatch.setenv("EMBEDDING_MODEL_PATH", str(tmp_path))
    assert Config().embedding_model_path == tmp_path
