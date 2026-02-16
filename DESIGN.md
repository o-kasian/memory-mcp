# Memory MCP Server Design

## 1. Goals

- Build a local-first MCP server for agent memory using Python and FastMCP.
- Keep runtime usage simple: agents should primarily use:
  - `log_memory`
  - `search_memory`
- Support maintenance workflows that convert logged notes into curated persistent memory.
- Avoid external infrastructure: no standalone DB server, no hosted vector DB.
- Run easily via `uvx`.

## 2. Non-Goals (v1)

- Multi-tenant authentication/authorization.
- Distributed deployment.
- Perfect autonomous memory curation (human or scheduled maintenance remains expected).

## 3. High-Level Architecture

- Language/runtime: Python 3.11+.
- MCP framework: FastMCP.
- Storage: SQLite (single local file, embedded).
- Vector search:
  - v1 decision: `sqlite-vec` in SQLite.
- Embeddings:
  - v1 decision: OpenAI embeddings API.
  - Default model: `text-embedding-3-small`.
  - Model is configurable via environment variable.
  - Future option: local embedding provider through a pluggable interface.

Two logical subsystems:

1. Capture Log (`memory_log`)
- Append-only log entries from `log_memory`.
- Designed for low friction and reliability.
- Drained by maintenance flow.

2. Persistent Search Memory (`memories`)
- Curated memory records with embeddings.
- Queried by `search_memory`.

## 4. Tool Surface

### Primary tools (agent-facing, normal usage)

1. `log_memory`
- Purpose: quickly record candidate memory for later processing.
- Input:
  - `content: str`
  - `source: str | None` (optional origin/context)
  - `tags: list[str] | None`
- Behavior:
  - Insert into `memory_log` with status `pending`.
  - Return `log_id`.

2. `search_memory`
- Purpose: retrieve relevant persistent memories.
- Input:
  - `query: str`
  - `k: int = 5`
  - `tags: list[str] | None` (optional filter)
- Behavior:
  - Embed query.
  - Vector similarity search over `memories`.
  - Return ranked list with score and metadata.

### Maintenance tools (operator/maintenance use)

3. `take_memory_log`
- Purpose: take exactly one pending log item for processing.
- Required semantics:
  - Before taking new work, check whether any log item has `status = in_flight`.
  - If an `in_flight` item exists, return an error instructing caller to ack first.
  - Otherwise atomically move oldest `pending` item to `in_flight` and return it.
- Output:
  - `None` if no pending items.
  - else `log_id`, `content`, `tags`, `source`, `created_at`, `status`.

4. `ack_memory_log`
- Purpose: finalize currently taken log item.
- Input:
  - `log_id: str`
  - `status: str` (`done` | `dismissed` | `failed`)
  - `error: str | None` (required when `status = failed`)
- Required semantics:
  - Only allowed when referenced row is currently `in_flight`.
  - Transition to terminal status (`done`, `dismissed`, or `failed`).
  - Increment `attempts` when acking as `failed`.

5. `create_memory`
- Purpose: create curated persistent memory from log or operator input.
- Input:
  - `content: str`
  - `tags: list[str] | None`
  - `source: str | None`
  - `log_id: str | None` (if created from log)
- Behavior:
  - Generate embedding.
  - Insert into `memories`.
  - Does not change log queue status directly; queue finalization must go through `ack_memory_log`.

6. `update_memory`
- Purpose: modify existing memory safely.
- Input:
  - `memory_id: str`
  - `content: str | None`
  - `tags: list[str] | None`
  - `source: str | None`
  - `expected_version: int | None`
- Behavior:
  - Apply updates with optimistic concurrency (`version` check when provided).
  - Recompute embedding when `content` changes.
  - Increment version.

7. `delete_memory`
- Purpose: delete persistent memory.
- Input:
  - `memory_id: str`
- Behavior:
  - Remove row and vector entry.

## 5. Maintenance Workflow

Intended flow:

1. Agent calls `log_memory` during normal operation.
2. Later, maintenance task runs:
   - Call `take_memory_log` to claim one entry.
   - Decide whether to persist.
   - If yes: call `create_memory(...)`, then `ack_memory_log(log_id, status="done")`.
   - If no: call `ack_memory_log(log_id, status="dismissed")`.
   - On processing failure: call `ack_memory_log(log_id, status="failed", error=...)`.
3. Repeat until no pending entries.

This keeps agent runtime simple while allowing controlled curation.

## 6. Reliability Model

Do not use naive "read then immediate delete" as sole mechanism.

Use queue-like states in `memory_log`:

- `pending`
- `in_flight`
- `done`
- `failed`
- `dismissed`

Queue contract (single in-flight item):

- At most one row may be `in_flight` at any time.
- `take_memory_log` must fail when an `in_flight` row exists.
- Client must call `ack_memory_log` before taking another item.

Fields:

- `attempts` counter.
- `last_error` for diagnostics.

Idempotency:

- Allow optional `idempotency_key` in `log_memory`.
- Deduplicate by `(idempotency_key)` when provided.

## 7. Data Model (SQLite)

```sql
CREATE TABLE IF NOT EXISTS memory_log (
  id TEXT PRIMARY KEY,
  content TEXT NOT NULL,
  source TEXT,
  tags_json TEXT, -- JSON array
  status TEXT NOT NULL DEFAULT 'pending',
  attempts INTEGER NOT NULL DEFAULT 0,
  last_error TEXT,
  idempotency_key TEXT UNIQUE,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memory_log_status ON memory_log(status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_memory_log_single_in_flight
  ON memory_log(status)
  WHERE status = 'in_flight';

CREATE TABLE IF NOT EXISTS memories (
  id TEXT PRIMARY KEY,
  content TEXT NOT NULL,
  source TEXT,
  tags_json TEXT, -- JSON array
  version INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
```

Vector storage options:

- `sqlite-vec` table:
  - `memories_vec(memory_id, embedding)`

## 8. Search Semantics

- Similarity metric: cosine similarity.
- Default `k = 5` with max cap (e.g. 50).
- Optional metadata filters:
  - Tag intersection filter.
  - Source filter (future).
- Return payload:
  - `memory_id`
  - `content`
  - `tags`
  - `source`
  - `score`
  - `updated_at`

## 9. Configuration

Proposed environment variables:

- `MEMORY_DB_PATH` (default: `./data/memory.db`)
- `OPENAI_API_KEY` (required for embeddings)
- `OPENAI_BASE_URL` (optional; default OpenAI endpoint)
- `MEMORY_EMBEDDING_MODEL` (default: `text-embedding-3-small`)
- `MEMORY_MAX_SEARCH_K` (default: `50`)

Embedding dimension is derived from the selected embedding model
(for v1 supported models: `text-embedding-3-small` and `text-embedding-3-large`).

## 10. API/Tool Descriptions Guidance

Tool descriptions should explicitly state:

- `log_memory` and `search_memory` are the normal agent tools.
- Other tools are maintenance/operator tools.
- `take_memory_log` and `ack_memory_log` are queue-maintenance tools, not general retrieval APIs.

This should be repeated in server-level description so clients understand intended usage.

## 11. Error Handling

- Validate inputs and return explicit errors.
- Embedding failures:
  - For `create_memory`/`update_memory`: fail operation with actionable message.
  - For `search_memory`: return typed error (embedding provider unavailable).
  - Distinguish auth, rate-limit, and connectivity errors from provider API responses.
- Maintenance failures:
  - Increment attempts and set status `failed` with `last_error` after threshold.

## 12. Security & Privacy (Local-First)

- Data remains local in SQLite/vector files.
- No external network requirement for storage.
- Embedding generation uses external OpenAI API calls in v1.
- Document this clearly for operators because memory text is sent to embedding provider.

## 13. Milestones

1. Skeleton server
- FastMCP app with placeholder tools and pydantic schemas.

2. SQLite log + persistent metadata
- Implement `log_memory`, `take_memory_log`, `ack_memory_log`, basic `create/update/delete`.

3. Embeddings + search
- Model wrapper + `sqlite-vec` integration + `search_memory`.

4. Reliability hardening
- Queue invariants, retries, failed queue handling, idempotency.

5. DX polish
- `uvx` entrypoint, docs, example maintenance script.

## 14. Open Decisions

- None for v1 at this time.

## 15. Scale Assumptions (v1)

- Baseline project size: ~1,000 persistent memories.
- Practical upper bound target for v1: ~10,000 persistent memories.
- Design choices prioritize simplicity and local reliability over extreme-scale indexing.

## 16. ADR References

- `docs/adr/0001-vector-backend-sqlite-vec.md`
- `docs/adr/0002-embedding-provider-openai.md`
- `docs/adr/0003-memory-log-take-ack.md`

---

This document is the implementation contract for v1.
