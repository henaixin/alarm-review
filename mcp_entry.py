"""Start the local MCP stdio server."""

import asyncio

from alarm_review.mcp import McpServer, serve_stdio
from alarm_review.query import AlarmQueryService
from alarm_review.runtime import create_runtime


def main():
    runtime = create_runtime()
    store = runtime.review.store
    query = AlarmQueryService(runtime.crip, store)
    asyncio.run(serve_stdio(McpServer(query, runtime.review, store, runtime.crip)))


if __name__ == "__main__":
    main()
