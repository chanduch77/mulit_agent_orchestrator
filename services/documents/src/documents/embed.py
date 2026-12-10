"""Embeddings + reranking behind small interfaces. Local: open-source ONNX models via fastembed (no
API key, runs on CPU). AWS: Titan Text Embeddings V2 + Cohere Rerank on Bedrock (docs/RAG_SPEC.md) -
swap the implementation by config; keep the dimension in step with the migration's vector column."""
from __future__ import annotations

import threading
from typing import Protocol


class Embedder(Protocol):
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class Reranker(Protocol):
    def scores(self, query: str, docs: list[str]) -> list[float]: ...


class FastEmbedEmbedder:
    def __init__(self, model: str, dim: int, cache_dir: str | None = None) -> None:
        from fastembed import TextEmbedding

        self.dim = dim
        self._model = TextEmbedding(model_name=model, cache_dir=cache_dir)
        self._lock = threading.Lock()

    def embed(self, texts: list[str]) -> list[list[float]]:
        with self._lock:
            vecs = [v.tolist() for v in self._model.embed(texts, batch_size=32)]
        if vecs and len(vecs[0]) != self.dim:
            raise ValueError(f"embedding model returned {len(vecs[0])} dims, schema expects {self.dim}")
        return vecs

    def embed_query(self, text: str) -> list[float]:
        with self._lock:
            return [float(x) for x in next(iter(self._model.query_embed(text)))]


class FastEmbedReranker:
    def __init__(self, model: str, cache_dir: str | None = None) -> None:
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self._model = TextCrossEncoder(model_name=model, cache_dir=cache_dir)
        self._lock = threading.Lock()

    def scores(self, query: str, docs: list[str]) -> list[float]:
        if not docs:
            return []
        with self._lock:
            return [float(s) for s in self._model.rerank(query, docs)]


def vector_literal(v: list[float]) -> str:
    """pgvector text format, bound as a parameter and cast with ::vector."""
    return "[" + ",".join(f"{x:.7f}" for x in v) + "]"
