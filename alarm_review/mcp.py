"""Minimal MCP-compatible stdio server for the local review client.

The transport intentionally uses newline-delimited JSON-RPC so the executable
can be started by an Agent without opening a network port.  Business methods
are injected, which keeps the transport easy to test and replace with a full
MCP SDK later.
"""

from __future__ import annotations

import base64
import json
import sys
from typing import Any

from .query import AlarmQueryService
from .review import ReviewService
from .status import StatusService
from .storage import LocalStore

TOOL_SCHEMAS = {
    "search_alarms": {
        "description": "Search CRIP alarms and merge local review state.",
        "inputSchema": {"type": "object", "additionalProperties": True},
    },
    "get_alarm": {
        "description": "Get one normalized alarm and its latest AI result.",
        "inputSchema": {"type": "object", "required": ["alarm_id"], "properties": {"alarm_id": {"type": "string"}}},
    },
    "get_review_batch": {
        "description": "Get a persisted review batch.",
        "inputSchema": {"type": "object", "required": ["batch_id"], "properties": {"batch_id": {"type": "string"}}},
    },
    "get_alarm_image": {
        "description": "Get one alarm image as base64 JPEG data.",
        "inputSchema": {"type": "object", "required": ["alarm_id"], "properties": {"alarm_id": {"type": "string"}}},
    },
    "analyze_alarm": {
        "description": "Run the configured AI analyzer for one alarm.",
        "inputSchema": {"type": "object", "required": ["alarm_id"], "properties": {"alarm_id": {"type": "string"}}},
    },
    "submit_review": {
        "description": "Save a human review for one alarm.",
        "inputSchema": {"type": "object", "required": ["alarm_id", "verdict"], "properties": {"alarm_id": {"type": "string"}, "verdict": {"enum": ["positive", "negative", "uncertain"]}, "note": {"type": "string"}, "source": {"type": "string"}}},
    },
    "update_platform_status": {
        "description": "Update one CRIP alarm status as an Agent-authorized operation.",
        "inputSchema": {"type": "object", "required": ["alarm_id"], "properties": {
            "alarm_id": {"type": "string"},
            "degree": {"type": "integer", "minimum": 0, "maximum": 3},
            "archived": {"type": "integer", "enum": [0, 1]},
            "handle_status": {"type": "integer", "minimum": 0, "maximum": 3},
        }},
    },
}


class McpServer:
    def __init__(self, query: AlarmQueryService | None, review: ReviewService, store: LocalStore, crip=None):
        self.query = query
        self.review = review
        self.store = store
        self.crip = crip
        self.status = StatusService(crip, store) if crip is not None else None

    def tools(self) -> list[dict[str, Any]]:
        return [{"name": name, **schema} for name, schema in TOOL_SCHEMAS.items()]

    async def call(self, name: str, arguments: dict[str, Any]) -> Any:
        handlers = {
            "search_alarms": self.search_alarms,
            "get_alarm": self.get_alarm,
            "get_review_batch": self.get_review_batch,
            "get_alarm_image": self.get_alarm_image,
            "analyze_alarm": self.analyze_alarm,
            "submit_review": self.submit_review,
            "update_platform_status": self.update_platform_status,
        }
        if name not in handlers:
            raise ValueError("UNKNOWN_TOOL")
        return await handlers[name](arguments)

    async def search_alarms(self, arguments):
        if self.query is None:
            raise RuntimeError("CRIP_NOT_CONFIGURED")
        return await self.query.search(arguments)

    async def get_alarm(self, arguments):
        result = self.review.get_alarm(arguments["alarm_id"])
        if result is None:
            raise KeyError("ALARM_NOT_FOUND")
        return result

    async def get_review_batch(self, arguments):
        result = self.store.get_batch(arguments["batch_id"])
        if result is None:
            raise KeyError("BATCH_NOT_FOUND")
        batch, alarm_ids = result
        return {"batch_id": batch.batch_id, "name": batch.name, "status": batch.status, "item_count": batch.item_count, "alarm_ids": alarm_ids}

    async def get_alarm_image(self, arguments):
        if self.crip is None:
            raise RuntimeError("CRIP_NOT_CONFIGURED")
        alarm = self.store.get_alarm(arguments["alarm_id"])
        if alarm is None or not alarm.image_url:
            raise KeyError("IMAGE_NOT_FOUND")
        image = await self.crip.image(alarm.image_url)
        return {"alarm_id": alarm.alarm_id, "mime_type": "image/jpeg", "data_base64": base64.b64encode(image).decode("ascii")}

    async def analyze_alarm(self, arguments):
        return await self.review.analyze(arguments["alarm_id"])

    async def submit_review(self, arguments):
        return await self.review.save_review(
            arguments["alarm_id"],
            arguments["verdict"],
            arguments.get("note", ""),
            arguments.get("source", "mcp"),
        )

    async def update_platform_status(self, arguments):
        if self.status is None:
            raise RuntimeError("CRIP_NOT_CONFIGURED")
        alarm = self.store.get_alarm(arguments["alarm_id"])
        if alarm is None:
            raise KeyError("ALARM_NOT_FOUND")
        return await self.status.update(
            alarm,
            degree=arguments.get("degree"),
            archived=arguments.get("archived"),
            handle_status=arguments.get("handle_status"),
            source="agent",
        )

    async def handle(self, request: dict[str, Any]) -> dict[str, Any]:
        request_id = request.get("id")
        try:
            method = request.get("method")
            if method == "initialize":
                result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "alarm-review", "version": "0.1.0"}}
            elif method == "tools/list":
                result = {"tools": self.tools()}
            elif method == "tools/call":
                params = request.get("params") or {}
                value = await self.call(params["name"], params.get("arguments") or {})
                result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}], "structuredContent": value}
            else:
                raise ValueError("METHOD_NOT_FOUND")
            return {"jsonrpc": "2.0", "id": request_id, "result": result}
        except (KeyError, RuntimeError, ValueError, TypeError) as exc:
            return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32000, "message": str(exc)}}


async def serve_stdio(server: McpServer):
    for line in sys.stdin:
        if line.strip():
            response = await server.handle(json.loads(line))
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()
