"""Command-line entry points for the current client."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import webbrowser
from pathlib import Path

import httpx

from .mcp import McpServer, serve_stdio
from .query import AlarmQueryService
from .runtime import RuntimeConfig, create_runtime
from .typesafe import ENDPOINT

VERSION = "0.8.0"

CONFIG_TEMPLATE = """platform:
  base_url: \"http://127.0.0.1:8081\"
  username: \"admin\"
  password_env: \"CRIP_PASSWD\"

ai:
  provider: typesafe
  providers:
    typesafe:
      api_key_env: \"TYPESAFE_API_KEY\"
      model: \"jev-latest\"
      endpoint: \"https://api.apikey.fan/v1/systemone\"
    alibaba:
      api_key_env: \"ALIBABA_API_KEY\"
      model: \"qwen-vl-max\"
      endpoint: \"https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1/chat/completions\"
  positive_threshold: 0.8
  negative_threshold: 0.7

mcp:
  mode: \"stdio\"

storage:
  directory: \"%LOCALAPPDATA%/AlarmReview\"
"""


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog="AlarmReview")
    result.add_argument("--version", action="store_true")
    result.add_argument("--doctor", action="store_true")
    result.add_argument("--check-network", action="store_true", help="check CRIP reachability")
    result.add_argument("--check-ai", action="store_true", help="check AI endpoint reachability")
    result.add_argument("--mcp", action="store_true")
    result.add_argument("--init-config", action="store_true", help="create a configuration template")
    result.add_argument("--config", type=Path)
    return result


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    if args.version:
        print(f"alarm-review {VERSION}")
        return 0
    if args.init_config:
        target = args.config or default_config_path()
        return initialize_config(target)
    if not any((args.version, args.doctor, args.check_network, args.check_ai, args.mcp, args.init_config, args.config)):
        return launch_web()
    try:
        if args.config:
            config = RuntimeConfig.from_file(args.config)
        else:
            config_path = default_config_path()
            config = RuntimeConfig.from_file(config_path) if config_path.exists() else RuntimeConfig.from_env()
        if args.doctor:
            missing = [name for name, value in (("CRIP_URL", config.base), ("CRIP_USER", config.username), ("CRIP_PASSWD", config.password)) if not value]
            print(f"config=ok\ndatabase={config.database}")
            if missing:
                print("missing=" + ",".join(missing))
                return 2
            print("credentials=present")
            print(f"ai_provider={config.provider}")
            print(f"ai_configured={bool(config.provider_config().api_key)}")
            if args.check_network or args.check_ai:
                checks = asyncio.run(check_network(config, args.check_network, args.check_ai))
                for name, result in checks.items():
                    print(f"{name}={result}")
                if any(value != "reachable" for value in checks.values()):
                    return 3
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


def default_config_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "config.yaml"
    root = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".config"))
    return root / "AlarmReview" / "config.yaml"


def launch_web() -> int:
    """Start the local browser client for a double-click launch."""
    config_path = default_config_path()
    if not config_path.exists():
        initialize_config(config_path)
    os.environ["ALARM_REVIEW_CONFIG"] = str(config_path)
    import uvicorn

    from client.app import app as client_app

    url = "http://127.0.0.1:8090/"
    webbrowser.open(url)
    uvicorn.run(client_app, host="127.0.0.1", port=8090, log_level="info")
    return 0


def initialize_config(path: Path) -> int:
    if path.exists():
        print(f"config=exists\npath={path}")
        return 2
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(CONFIG_TEMPLATE, encoding="utf-8")
    print(f"config=created\npath={path}")
    return 0


async def check_network(config: RuntimeConfig, check_crip: bool, check_ai: bool) -> dict[str, str]:
    """Check configured endpoints without logging credentials or response bodies."""
    checks: dict[str, str] = {}
    async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
        if check_crip:
            try:
                response = await client.get(config.base.rstrip("/") + "/um/get_public_key")
                checks["crip_network"] = "reachable" if response.status_code < 600 else "unreachable"
            except httpx.HTTPError:
                checks["crip_network"] = "unreachable"
        if check_ai:
            try:
                endpoint = config.provider_config().endpoint or ENDPOINT
                response = await client.get(endpoint)
                checks["ai_network"] = "reachable" if response.status_code < 600 else "unreachable"
            except httpx.HTTPError:
                checks["ai_network"] = "unreachable"
    return checks
