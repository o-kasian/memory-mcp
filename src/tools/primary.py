import json
import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, Field, field_validator

from db import search_memory_vectors
from runtime import locked_runtime_context


class LogMemoryRequest(BaseModel):
    content: str = Field(min_length=1)
    source: str | None = None
    tags: list[str] = Field(default_factory=list)

    @field_validator("tags", mode="before")
    @classmethod
    def normalize_tags(cls, value: object) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        raise TypeError("tags must be a list of strings or a comma-separated string")


class LogMemoryResponse(BaseModel):
    log_id: str
    status: str
    created_at: str


class SearchMemoryRequest(BaseModel):
    query: str = Field(min_length=1)
    k: int = Field(default=5, gt=0)
    tags: list[str] = Field(default_factory=list)

    @field_validator("tags", mode="before")
    @classmethod
    def normalize_tags(cls, value: object) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        raise TypeError("tags must be a list of strings or a comma-separated string")


class SearchResultItem(BaseModel):
    memory_id: str
    content: str
    tags: list[str]
    source: str | None = None
    score: float
    updated_at: str


class SearchMemoryResponse(BaseModel):
    query: str
    k: int
    results: list[SearchResultItem]


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _parse_tags(tags_json: str | None) -> list[str]:
    if not tags_json:
        return []
    try:
        parsed = json.loads(tags_json)
    except json.JSONDecodeError:
        return []
    if isinstance(parsed, list):
        return [str(item) for item in parsed]
    return []


def log_memory(
    content: str,
    source: str | None = None,
    tags: list[str] | str | None = None,
) -> dict:
    """Primary agent tool: log candidate memory for later maintenance processing."""
    request = LogMemoryRequest(content=content, source=source, tags=tags or [])
    now = _now_iso()
    log_id = str(uuid.uuid4())
    with locked_runtime_context() as ctx:
        with ctx.conn:
            ctx.conn.execute(
                """
                INSERT INTO memory_log(
                  id, content, source, tags_json, status, attempts, last_error,
                  idempotency_key, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'pending', 0, NULL, NULL, ?, ?)
                """,
                (
                    log_id,
                    request.content,
                    request.source,
                    json.dumps(request.tags),
                    now,
                    now,
                ),
            )

    return LogMemoryResponse(log_id=log_id, status="pending", created_at=now).model_dump()


def search_memory(
    query: str,
    k: int = 5,
    tags: list[str] | str | None = None,
) -> dict:
    """Primary agent tool: search persistent memory using semantic similarity."""
    request = SearchMemoryRequest(query=query, k=k, tags=tags or [])
    with locked_runtime_context() as ctx:
        requested_k = min(request.k, ctx.max_search_k)
        overfetch_k = requested_k if not request.tags else min(requested_k * 5, ctx.max_search_k)
        query_embedding = ctx.embedding_provider.embed_text(request.query)
        vector_rows = search_memory_vectors(ctx.conn, query_embedding=query_embedding, k=overfetch_k)

        if not vector_rows:
            return SearchMemoryResponse(query=request.query, k=requested_k, results=[]).model_dump()

        score_map = {memory_id: 1.0 - distance for memory_id, distance in vector_rows}
        ordered_ids = [memory_id for memory_id, _ in vector_rows]
        placeholders = ",".join(["?"] * len(ordered_ids))
        memory_rows = ctx.conn.execute(
            f"""
            SELECT id, content, source, tags_json, updated_at
            FROM memories
            WHERE id IN ({placeholders})
            """,
            tuple(ordered_ids),
        ).fetchall()

        by_id = {str(row["id"]): row for row in memory_rows}
        tag_filter = set(request.tags)
        results: list[SearchResultItem] = []

        for memory_id in ordered_ids:
            row = by_id.get(memory_id)
            if row is None:
                continue
            memory_tags = _parse_tags(row["tags_json"])
            if tag_filter and not (set(memory_tags) & tag_filter):
                continue
            results.append(
                SearchResultItem(
                    memory_id=memory_id,
                    content=str(row["content"]),
                    tags=memory_tags,
                    source=row["source"],
                    score=score_map[memory_id],
                    updated_at=str(row["updated_at"]),
                )
            )
            if len(results) >= requested_k:
                break

    return SearchMemoryResponse(query=request.query, k=requested_k, results=results).model_dump()
