import sqlite3
from dataclasses import dataclass

from embeddings import EmbeddingProvider


@dataclass(slots=True)
class RuntimeContext:
    conn: sqlite3.Connection
    embedding_provider: EmbeddingProvider
    max_search_k: int


_runtime_ctx: RuntimeContext | None = None


def set_runtime_context(ctx: RuntimeContext) -> None:
    global _runtime_ctx
    _runtime_ctx = ctx


def get_runtime_context() -> RuntimeContext:
    if _runtime_ctx is None:
        raise RuntimeError("Runtime context is not initialized.")
    return _runtime_ctx
