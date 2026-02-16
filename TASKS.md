# Memory MCP Server Tasks

## 0. Project Setup

- [x] Create `pyproject.toml` for a `uv`/`uvx` runnable package.
- [x] Add base dependencies: `fastmcp`, `pydantic`, `sqlite-utils` or stdlib `sqlite3`, `openai`.
- [x] Add dev dependencies: `ruff`, `mypy` (optional but recommended).
- [x] Create package layout:
  - [x] `src/server.py`
  - [x] `src/config.py`
  - [x] `src/db.py`
  - [x] `src/tools/`

## 1. Configuration

- [x] Implement env config loader with validation.
- [x] Support:
  - [x] `MEMORY_DB_PATH`
  - [x] `OPENAI_API_KEY`
  - [x] `OPENAI_BASE_URL` (optional)
  - [x] `MEMORY_EMBEDDING_MODEL` (default `text-embedding-3-small`)
  - [x] `MEMORY_MAX_SEARCH_K`
- [x] Add startup validation errors with actionable messages.

## 2. Database & Migrations

- [x] Implement DB initialization/migration on startup.
- [x] Create `memory_log` table.
- [x] Create `memories` table.
- [x] Create required indexes:
  - [x] `idx_memory_log_status`
  - [x] `idx_memory_log_single_in_flight` (partial unique index on `status = 'in_flight'`)

## 3. Vector Storage (`sqlite-vec`)

- [x] Add `sqlite-vec` integration.
- [x] Create vector table for `memories` embeddings.
- [x] Implement insert/update/delete vector operations.
- [x] Implement cosine similarity search query helper.

## 4. Embedding Provider (OpenAI)

- [x] Define `EmbeddingProvider` interface.
- [x] Implement `OpenAIEmbeddingProvider`.
- [x] Add retry/backoff policy for transient provider errors.
- [x] Map provider errors to typed app errors:
  - [x] auth
  - [x] rate limit
  - [x] connectivity
  - [x] invalid request

## 5. MCP Tools: Primary

- [x] Implement `log_memory`.
- [x] Implement `search_memory`.
- [x] Ensure tool descriptions clearly mark these as default agent tools.
- [x] Add pydantic request/response schemas.

## 6. MCP Tools: Maintenance Queue

- [x] Implement `take_memory_log`:
  - [x] Fail if any `in_flight` row exists.
  - [x] Otherwise atomically promote oldest `pending` to `in_flight`.
- [x] Implement `ack_memory_log`:
  - [x] Require current row status = `in_flight`.
  - [x] Support terminal states: `done`, `dismissed`, `failed`.
  - [x] Require error message when acking `failed`.
  - [x] Increment attempts on `failed`.
- [ ] Ensure queue semantics are covered by tests for race conditions/transactions.

## 7. MCP Tools: Persistent Memory CRUD

- [x] Implement `create_memory`.
- [x] Implement `update_memory` with optimistic concurrency (`expected_version`).
- [x] Implement `delete_memory`.
- [x] Confirm these tools do not implicitly ack queue items.

## 8. Search Behavior

- [x] Enforce `k` bounds with `MEMORY_MAX_SEARCH_K`.
- [x] Add optional tag filtering.
- [x] Return ranked results with `score`, `content`, metadata.
- [ ] Add deterministic ordering tie-breaker.

## 9. Reliability & Safety

- [ ] Add idempotency support to `log_memory` with `idempotency_key`.
- [ ] Add structured app errors and MCP-friendly error messages.
- [ ] Add transactional boundaries for `take`/`ack`/memory writes.
- [ ] Add basic audit logging (tool call + outcome, no sensitive dumps).

## 10. Testing

- [ ] Manual smoke test script for end-to-end flow:
  - [ ] `log_memory -> take_memory_log -> create_memory -> ack_memory_log(done)`
  - [ ] `take_memory_log` blocked by existing `in_flight`
  - [ ] `search_memory` returns expected ranked records
- [ ] Add one CLI command or script to run smoke checks locally.

## 11. Developer Experience

- [ ] Add `README.md` with quickstart.
- [ ] Add `.env.example`.
- [ ] Add example `uvx` run command.
- [ ] Add maintenance script example (drain loop).

## 12. Release Readiness

- [ ] Confirm `uvx` entrypoint works from clean environment.
- [ ] Run lint/type checks in CI (tests deferred for now).
- [ ] Tag v0.1.0 once core checklist is complete.

## Decisions (Documented)

- [x] ADR-0001 vector backend = `sqlite-vec`.
- [x] ADR-0002 embedding provider = OpenAI (model via env).
- [x] ADR-0003 queue contract = `take_memory_log` + mandatory `ack_memory_log`.
