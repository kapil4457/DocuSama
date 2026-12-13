"""Shared chunk model and chunker interface."""

from __future__ import annotations

import math
import uuid
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any

from document_service.intelligence.canonical.document import CanonicalDocument


def estimate_tokens(text: str) -> int:
    """Cheap conservative estimate; replace with the embedding tokenizer if needed.

    ASCII text averages ~4 chars/token in most BPE tokenizers, while
    non-ASCII scripts (CJK, Indic, Arabic, emoji) average closer to
    1 char/token — the old flat ``len/4`` undercounted those by 3-4x,
    producing chunks that overflow downstream model windows.
    """
    if not text:
        return 0
    non_ascii = sum(1 for ch in text if ord(ch) > 127)
    ascii_chars = len(text) - non_ascii
    return max(1, math.ceil(ascii_chars / 4 + non_ascii))


@dataclass(slots=True)
class DocumentChunk:
    chunk_id: str
    text: str
    chunk_type: str
    token_count: int
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def create(cls, text: str, chunk_type: str, metadata: dict[str, Any] | None = None) -> DocumentChunk:
        return cls(
            chunk_id=uuid.uuid4().hex,
            text=text,
            chunk_type=chunk_type,
            token_count=estimate_tokens(text),
            metadata=metadata or {},
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class BaseChunker(ABC):
    @abstractmethod
    def chunk_document(self, document: CanonicalDocument) -> list[DocumentChunk]:
        raise NotImplementedError
