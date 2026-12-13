"""Batching, validation and normalization around an embedding provider."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from document_service.chunking.base import DocumentChunk
from document_service.embeddings.base import BaseEmbeddingProvider


class EmbeddingManager:
    def __init__(
        self,
        provider: BaseEmbeddingProvider,
        batch_size: int = 32,
        max_workers: int = 1,
    ) -> None:
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        self.provider = provider
        self.batch_size = batch_size
        # Parallel batch submission is only enabled for providers that
        # declare themselves thread-safe (remote HTTP providers).
        self.max_workers = max(1, int(max_workers)) if getattr(provider, "supports_parallel", False) else 1

    @property
    def dimension(self) -> int:
        return self.provider.dimension

    def _embed_batch_validated(self, batch: list[str]) -> list[list[float]]:
        batch_vectors = self.provider.embed_documents(batch)
        if len(batch_vectors) != len(batch):
            raise RuntimeError("Embedding provider returned a different number of vectors than inputs")
        out = []
        for vector in batch_vectors:
            if len(vector) != self.dimension:
                raise ValueError(
                    f"Embedding dimension mismatch: expected {self.dimension}, got {len(vector)}"
                )
            out.append([float(value) for value in vector])
        return out

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        batches = [texts[start:start + self.batch_size] for start in range(0, len(texts), self.batch_size)]
        if not batches:
            return []
        if self.max_workers > 1 and len(batches) > 1:
            # Futures are collected in submission order, so the returned
            # vector order always matches the input order.
            with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
                batch_results = list(pool.map(self._embed_batch_validated, batches))
        else:
            batch_results = [self._embed_batch_validated(batch) for batch in batches]
        vectors: list[list[float]] = []
        for batch_vectors in batch_results:
            vectors.extend(batch_vectors)
        return vectors

    def embed_chunks(self, chunks: list[DocumentChunk]) -> list[list[float]]:
        return self.embed_texts([chunk.text for chunk in chunks])

    def embed_query(self, query: str) -> list[float]:
        vector = self.provider.embed_query(query)
        if len(vector) != self.dimension:
            raise ValueError(
                f"Query embedding dimension mismatch: expected {self.dimension}, got {len(vector)}"
            )
        return [float(value) for value in vector]
