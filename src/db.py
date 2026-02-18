import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Sequence

import sqlite_vec

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS memory_log (
  id TEXT PRIMARY KEY,
  content TEXT NOT NULL,
  source TEXT,
  tags_json TEXT,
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
  tags_json TEXT,
  version INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memory_vec_map (
  memory_id TEXT PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE,
  vec_rowid INTEGER NOT NULL UNIQUE
);
"""

VECTOR_TABLE_NAME = "memories_vec"


class QueueStateError(RuntimeError):
    """Raised when queue state transition is invalid."""


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def connect_db(db_path: Path, *, load_vec_extension: bool = False) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if load_vec_extension:
        _load_sqlite_vec(conn)
    return conn


def _load_sqlite_vec(conn: sqlite3.Connection) -> None:
    try:
        conn.enable_load_extension(True)
    except (AttributeError, sqlite3.OperationalError):
        # Some SQLite builds do not expose extension toggling.
        pass

    try:
        sqlite_vec.load(conn)
    except Exception as exc:  # pragma: no cover - runtime dependency behavior
        raise RuntimeError(
            "Failed to load sqlite-vec extension. Ensure `sqlite-vec` is installed "
            "and compatible with the Python sqlite3 runtime."
        ) from exc
    finally:
        try:
            conn.enable_load_extension(False)
        except (AttributeError, sqlite3.OperationalError):
            pass


def _init_vector_schema(conn: sqlite3.Connection, embedding_dim: int) -> None:
    conn.execute(
        f"CREATE VIRTUAL TABLE IF NOT EXISTS {VECTOR_TABLE_NAME} "
        f"USING vec0(embedding float[{embedding_dim}])"
    )


def init_db(conn: sqlite3.Connection, embedding_dim: int = 1536) -> None:
    conn.executescript(SCHEMA_SQL)
    _load_sqlite_vec(conn)
    _init_vector_schema(conn, embedding_dim)
    conn.commit()


def _serialize_embedding(values: Sequence[float]) -> bytes:
    return sqlite_vec.serialize_float32(list(values))


def upsert_memory_vector(conn: sqlite3.Connection, memory_id: str, embedding: Sequence[float]) -> None:
    embedding_blob = _serialize_embedding(embedding)
    row = conn.execute(
        "SELECT vec_rowid FROM memory_vec_map WHERE memory_id = ?",
        (memory_id,),
    ).fetchone()
    if row is None:
        cur = conn.execute(
            f"INSERT INTO {VECTOR_TABLE_NAME}(embedding) VALUES (?)",
            (embedding_blob,),
        )
        conn.execute(
            "INSERT INTO memory_vec_map(memory_id, vec_rowid) VALUES (?, ?)",
            (memory_id, cur.lastrowid),
        )
        return

    conn.execute(
        f"UPDATE {VECTOR_TABLE_NAME} SET embedding = ? WHERE rowid = ?",
        (embedding_blob, row["vec_rowid"]),
    )


def delete_memory_vector(conn: sqlite3.Connection, memory_id: str) -> bool:
    row = conn.execute(
        "SELECT vec_rowid FROM memory_vec_map WHERE memory_id = ?",
        (memory_id,),
    ).fetchone()
    if row is None:
        return False
    conn.execute(
        f"DELETE FROM {VECTOR_TABLE_NAME} WHERE rowid = ?",
        (row["vec_rowid"],),
    )
    conn.execute(
        "DELETE FROM memory_vec_map WHERE memory_id = ?",
        (memory_id,),
    )
    return True


def search_memory_vectors(
    conn: sqlite3.Connection,
    query_embedding: Sequence[float],
    k: int,
) -> list[tuple[str, float]]:
    query_blob = _serialize_embedding(query_embedding)
    rows = conn.execute(
        f"""
        SELECT m.memory_id AS memory_id, v.distance AS distance
        FROM {VECTOR_TABLE_NAME} AS v
        JOIN memory_vec_map AS m
          ON m.vec_rowid = v.rowid
        WHERE v.embedding MATCH ? AND k = ?
        ORDER BY v.distance ASC
        """,
        (query_blob, k),
    ).fetchall()
    return [(str(row["memory_id"]), float(row["distance"])) for row in rows]


def take_memory_log_item(conn: sqlite3.Connection) -> dict[str, Any] | None:
    now = _now_iso()
    conn.execute("BEGIN IMMEDIATE")
    try:
        in_flight = conn.execute(
            """
            SELECT id
            FROM memory_log
            WHERE status = 'in_flight'
            ORDER BY created_at ASC, id ASC
            LIMIT 1
            """
        ).fetchone()
        if in_flight is not None:
            raise QueueStateError(
                "Cannot take next memory log item while another is in_flight. "
                f"Ack it first (log_id={in_flight['id']})."
            )

        pending = conn.execute(
            """
            SELECT id
            FROM memory_log
            WHERE status = 'pending'
            ORDER BY created_at ASC, id ASC
            LIMIT 1
            """
        ).fetchone()
        if pending is None:
            conn.commit()
            return None

        log_id = str(pending["id"])
        conn.execute(
            """
            UPDATE memory_log
            SET status = 'in_flight', updated_at = ?
            WHERE id = ? AND status = 'pending'
            """,
            (now, log_id),
        )
        row = conn.execute(
            """
            SELECT id, content, source, tags_json, created_at, status
            FROM memory_log
            WHERE id = ?
            """,
            (log_id,),
        ).fetchone()
        conn.commit()
        if row is None:
            return None
        return {
            "log_id": str(row["id"]),
            "content": str(row["content"]),
            "source": row["source"],
            "tags_json": row["tags_json"],
            "created_at": str(row["created_at"]),
            "status": str(row["status"]),
        }
    except Exception:
        conn.rollback()
        raise


def ack_memory_log_item(
    conn: sqlite3.Connection,
    log_id: str,
    status: str,
    error: str | None = None,
) -> dict[str, Any]:
    allowed_statuses = {"done", "dismissed", "failed"}
    if status not in allowed_statuses:
        raise QueueStateError(f"Invalid ack status '{status}'.")
    if status == "failed" and (error is None or not error.strip()):
        raise QueueStateError("Ack status 'failed' requires a non-empty error message.")

    now = _now_iso()
    conn.execute("BEGIN IMMEDIATE")
    try:
        current = conn.execute(
            "SELECT id, status, attempts FROM memory_log WHERE id = ?",
            (log_id,),
        ).fetchone()
        if current is None:
            raise QueueStateError(f"Log item not found: {log_id}")
        if str(current["status"]) != "in_flight":
            raise QueueStateError(
                f"Cannot ack log item {log_id} with status '{current['status']}'. "
                "Only 'in_flight' items can be acked."
            )

        next_attempts = int(current["attempts"]) + 1 if status == "failed" else int(current["attempts"])
        conn.execute(
            """
            UPDATE memory_log
            SET status = ?, attempts = ?, last_error = ?, updated_at = ?
            WHERE id = ? AND status = 'in_flight'
            """,
            (status, next_attempts, error if status == "failed" else None, now, log_id),
        )
        conn.commit()
        return {
            "log_id": log_id,
            "status": status,
            "attempts": next_attempts,
            "updated_at": now,
        }
    except Exception:
        conn.rollback()
        raise
