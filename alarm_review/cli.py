"""Command-line entry points for the current client."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from .mcp import McpServer, serve_stdio
from .query import AlarmQueryService
from .runtime import RuntimeConfig, create_runtime

VERSION = "0.6.0"


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog="AlarmReview")
    result.add_argument("--version", action="store_true")
    result.add_argument("--doctor", action="store_true")
    result.add_argument("--mcp", action="store_true")
    result.add_argument("--config", type=Path)
    return result


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    if args.version:
        print(f"alarm-review {VERSION}")
        return 0
    try:
        config = RuntimeConfig.from_file(args.config) if args.config else RuntimeConfig.from_env()
        if args.doctor:
            missing = [name for name, value in (("CRIP_URL", config.base), ("CRIP_USER", config.username), ("CRIP_PASSWD", config.password)) if not value]
            print(f"config=ok\ndatabase={config.database}")
            if missing:
                print("missing=" + ",".join(missing))
                return 2
            print("credentials=present")
            return 0
        runtime = create_runtime(config)
        if args.mcp:
            query = AlarmQueryService(runtime.crip, runtime.review.store)
            asyncio.run(serve_stdio(McpServer(query, runtime.review, runtime.review.store, runtime.crip)))
            return 0
        parser().error("choose --doctor or --mcp")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"config=invalid: {exc}")
        return 2

