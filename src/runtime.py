import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock
from typing import Iterator

from db import connect_db
from embeddings import EmbeddingProvider


@dataclass(slots=True)
class RuntimeContext:
    db_path: Path
    embedding_provider: EmbeddingProvider
    max_search_k: int
    db_lock: RLock = field(default_factory=RLock)


_runtime_ctx: RuntimeContext | None = None


@dataclass(slots=True)
class LockedRuntimeContext:
    conn: sqlite3.Connection
    embedding_provider: EmbeddingProvider
    max_search_k: int


def set_runtime_context(ctx: RuntimeContext) -> None:
    global _runtime_ctx
    _runtime_ctx = ctx


def get_runtime_context() -> RuntimeContext:
    if _runtime_ctx is None:
        raise RuntimeError("Runtime context is not initialized.")
    return _runtime_ctx


@contextmanager
def locked_runtime_context() -> Iterator[LockedRuntimeContext]:
    base_ctx = get_runtime_context()
    with base_ctx.db_lock:
        conn = connect_db(base_ctx.db_path, load_vec_extension=True)
        try:
            yield LockedRuntimeContext(
                conn=conn,
                embedding_provider=base_ctx.embedding_provider,
                max_search_k=base_ctx.max_search_k,
            )
        finally:
            conn.close()
