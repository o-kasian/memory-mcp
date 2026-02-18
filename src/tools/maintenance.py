import json
from typing import Literal

from pydantic import BaseModel, Field

from db import QueueStateError, ack_memory_log_item, take_memory_log_item
from runtime import locked_runtime_context


class TakeMemoryLogItem(BaseModel):
    log_id: str
    content: str
    source: str | None = None
    tags: list[str] = Field(default_factory=list)
    created_at: str
    status: str


class TakeMemoryLogResponse(BaseModel):
    item: TakeMemoryLogItem | None = None


class AckMemoryLogRequest(BaseModel):
    log_id: str = Field(min_length=1)
    status: Literal["done", "dismissed", "failed"]
    error: str | None = None


class AckMemoryLogResponse(BaseModel):
    log_id: str
    status: str
    attempts: int
    updated_at: str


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


def take_memory_log() -> dict:
    """Maintenance tool: take one pending log item. Fails if another is in_flight."""
    with locked_runtime_context() as ctx:
        try:
            row = take_memory_log_item(ctx.conn)
        except QueueStateError as exc:
            raise RuntimeError(str(exc)) from exc
    if row is None:
        return TakeMemoryLogResponse(item=None).model_dump()
    item = TakeMemoryLogItem(
        log_id=row["log_id"],
        content=row["content"],
        source=row["source"],
        tags=_parse_tags(row["tags_json"]),
        created_at=row["created_at"],
        status=row["status"],
    )
    return TakeMemoryLogResponse(item=item).model_dump()


def ack_memory_log(
    log_id: str,
    status: Literal["done", "dismissed", "failed"],
    error: str | None = None,
) -> dict:
    """Maintenance tool: ack currently in_flight item to terminal state."""
    request = AckMemoryLogRequest(log_id=log_id, status=status, error=error)
    with locked_runtime_context() as ctx:
        try:
            result = ack_memory_log_item(
                conn=ctx.conn,
                log_id=request.log_id,
                status=request.status,
                error=request.error,
            )
        except QueueStateError as exc:
            raise RuntimeError(str(exc)) from exc
    return AckMemoryLogResponse(**result).model_dump()
