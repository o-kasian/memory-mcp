import json
import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, Field, field_validator, model_validator

from db import delete_memory_vector, upsert_memory_vector
from runtime import locked_runtime_context


class CreateMemoryRequest(BaseModel):
    content: str = Field(min_length=1)
    tags: list[str] = Field(default_factory=list)
    source: str | None = None
    log_id: str | None = None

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


class CreateMemoryResponse(BaseModel):
    memory_id: str
    version: int
    created_at: str
    updated_at: str
    log_id: str | None = None


class UpdateMemoryRequest(BaseModel):
    memory_id: str = Field(min_length=1)
    content: str | None = None
    tags: list[str] | None = None
    source: str | None = None
    expected_version: int | None = Field(default=None, gt=0)

    @field_validator("tags", mode="before")
    @classmethod
    def normalize_tags(cls, value: object) -> list[str] | None:
        if value is None:
            return None
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        raise TypeError("tags must be a list of strings or a comma-separated string")

    @model_validator(mode="after")
    def validate_has_update_field(self) -> "UpdateMemoryRequest":
        if self.content is None and self.tags is None and self.source is None:
            raise ValueError("At least one of content, tags, or source must be provided.")
        return self


class UpdateMemoryResponse(BaseModel):
    memory_id: str
    version: int
    updated_at: str


class DeleteMemoryRequest(BaseModel):
    memory_id: str = Field(min_length=1)


class DeleteMemoryResponse(BaseModel):
    memory_id: str
    deleted: bool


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


def create_memory(
    content: str,
    tags: list[str] | str | None = None,
    source: str | None = None,
    log_id: str | None = None,
) -> dict:
    """Maintenance tool: create persistent memory with vector embedding."""
    request = CreateMemoryRequest(content=content, tags=tags or [], source=source, log_id=log_id)
    with locked_runtime_context() as ctx:
        embedding = ctx.embedding_provider.embed_text(request.content)
        now = _now_iso()
        memory_id = str(uuid.uuid4())

        ctx.conn.execute("BEGIN IMMEDIATE")
        try:
            ctx.conn.execute(
                """
                INSERT INTO memories(id, content, source, tags_json, version, created_at, updated_at)
                VALUES (?, ?, ?, ?, 1, ?, ?)
                """,
                (memory_id, request.content, request.source, json.dumps(request.tags), now, now),
            )
            upsert_memory_vector(ctx.conn, memory_id=memory_id, embedding=embedding)
            ctx.conn.commit()
        except Exception:
            ctx.conn.rollback()
            raise

    return CreateMemoryResponse(
        memory_id=memory_id,
        version=1,
        created_at=now,
        updated_at=now,
        log_id=request.log_id,
    ).model_dump()


def update_memory(
    memory_id: str,
    content: str | None = None,
    tags: list[str] | str | None = None,
    source: str | None = None,
    expected_version: int | None = None,
) -> dict:
    """Maintenance tool: update persistent memory with optimistic concurrency."""
    request = UpdateMemoryRequest(
        memory_id=memory_id,
        content=content,
        tags=tags,
        source=source,
        expected_version=expected_version,
    )
    with locked_runtime_context() as ctx:
        row = ctx.conn.execute(
            """
            SELECT id, content, source, tags_json, version
            FROM memories
            WHERE id = ?
            """,
            (request.memory_id,),
        ).fetchone()
        if row is None:
            raise RuntimeError(f"Memory not found: {request.memory_id}")

        current_version = int(row["version"])
        if request.expected_version is not None and request.expected_version != current_version:
            raise RuntimeError(
                f"Version mismatch for memory {request.memory_id}: "
                f"expected {request.expected_version}, found {current_version}."
            )

        current_content = str(row["content"])
        current_source = row["source"]
        current_tags = _parse_tags(row["tags_json"])

        next_content = request.content if request.content is not None else current_content
        next_source = request.source if request.source is not None else current_source
        next_tags = request.tags if request.tags is not None else current_tags

        content_changed = next_content != current_content
        source_changed = next_source != current_source
        tags_changed = next_tags != current_tags
        any_changed = content_changed or source_changed or tags_changed

        if not any_changed:
            updated_at_row = ctx.conn.execute(
                "SELECT updated_at FROM memories WHERE id = ?",
                (request.memory_id,),
            ).fetchone()
            return UpdateMemoryResponse(
                memory_id=request.memory_id,
                version=current_version,
                updated_at=str(updated_at_row["updated_at"]) if updated_at_row else _now_iso(),
            ).model_dump()

        embedding = None
        if content_changed:
            embedding = ctx.embedding_provider.embed_text(next_content)

        next_version = current_version + 1
        now = _now_iso()

        ctx.conn.execute("BEGIN IMMEDIATE")
        try:
            updated = ctx.conn.execute(
                """
                UPDATE memories
                SET content = ?, source = ?, tags_json = ?, version = ?, updated_at = ?
                WHERE id = ? AND version = ?
                """,
                (
                    next_content,
                    next_source,
                    json.dumps(next_tags),
                    next_version,
                    now,
                    request.memory_id,
                    current_version,
                ),
            )
            if updated.rowcount != 1:
                raise RuntimeError(f"Concurrent update detected for memory {request.memory_id}.")
            if content_changed and embedding is not None:
                upsert_memory_vector(ctx.conn, memory_id=request.memory_id, embedding=embedding)
            ctx.conn.commit()
        except Exception:
            ctx.conn.rollback()
            raise

    return UpdateMemoryResponse(
        memory_id=request.memory_id,
        version=next_version,
        updated_at=now,
    ).model_dump()


def delete_memory(memory_id: str) -> dict:
    """Maintenance tool: delete persistent memory and its vector."""
    request = DeleteMemoryRequest(memory_id=memory_id)
    with locked_runtime_context() as ctx:
        ctx.conn.execute("BEGIN IMMEDIATE")
        try:
            row = ctx.conn.execute(
                "SELECT id FROM memories WHERE id = ?",
                (request.memory_id,),
            ).fetchone()
            if row is None:
                ctx.conn.commit()
                return DeleteMemoryResponse(memory_id=request.memory_id, deleted=False).model_dump()

            delete_memory_vector(ctx.conn, memory_id=request.memory_id)
            ctx.conn.execute(
                "DELETE FROM memories WHERE id = ?",
                (request.memory_id,),
            )
            ctx.conn.commit()
        except Exception:
            ctx.conn.rollback()
            raise

    return DeleteMemoryResponse(memory_id=request.memory_id, deleted=True).model_dump()
