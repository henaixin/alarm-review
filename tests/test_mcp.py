import asyncio

from alarm_review.domain import AlarmRecord
from alarm_review.mcp import McpServer
from alarm_review.review import ReviewService
from alarm_review.storage import LocalStore


def server(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    store.upsert_alarm(AlarmRecord.from_crip({"data_id": "d1", "alert_type": "烟火"}))
    return McpServer(None, ReviewService(store), store), store


def test_tool_schemas_and_batch(tmp_path):
    mcp, store = server(tmp_path)
    assert {tool["name"] for tool in mcp.tools()} == {
        "search_alarms", "get_alarm", "get_review_batch", "get_alarm_image", "analyze_alarm",
        "submit_review", "update_platform_status",
    }
    batch_id = store.create_batch("mcp")
    store.add_to_batch(batch_id, [AlarmRecord.from_crip({"data_id": "d1"})])
    result = asyncio.run(mcp.call("get_review_batch", {"batch_id": batch_id}))
    assert result["alarm_ids"] == ["d1"]


def test_json_rpc_tools_list(tmp_path):
    mcp, _ = server(tmp_path)
    result = asyncio.run(mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}))
    assert result["result"]["tools"]

