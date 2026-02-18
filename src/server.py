import sys

from fastmcp import FastMCP

from config import load_settings
from db import connect_db, init_db
from embeddings import OpenAIEmbeddingProvider
from runtime import RuntimeContext, set_runtime_context
from tools import (
    ack_memory_log,
    create_memory,
    delete_memory,
    log_memory,
    search_memory,
    take_memory_log,
    update_memory,
)


def build_server() -> FastMCP:
    settings = load_settings()
    init_conn = connect_db(settings.memory_db_path)
    try:
        init_db(init_conn, embedding_dim=settings.memory_embedding_dim)
    finally:
        init_conn.close()
    embedding_provider = OpenAIEmbeddingProvider(
        api_key=settings.openai_api_key,
        base_url=settings.openai_base_url,
        model=settings.memory_embedding_model,
    )
    set_runtime_context(
        RuntimeContext(
            db_path=settings.memory_db_path,
            embedding_provider=embedding_provider,
            max_search_k=settings.memory_max_search_k,
        )
    )

    mcp = FastMCP(
        name="memory-mcp",
        instructions=(
            "Primary tools: log_memory and search_memory. "
            "Maintenance-only tools: take_memory_log, ack_memory_log, "
            "create_memory, update_memory, delete_memory."
        ),
    )

    mcp.tool(log_memory)
    mcp.tool(search_memory)
    mcp.tool(take_memory_log)
    mcp.tool(ack_memory_log)
    mcp.tool(create_memory)
    mcp.tool(update_memory)
    mcp.tool(delete_memory)
    return mcp


def main() -> None:
    try:
        server = build_server()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from exc
    server.run()


if __name__ == "__main__":
    main()
