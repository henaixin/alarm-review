import json

import httpx
import pytest

from alarm_review.crip import CripAdapter
from alarm_review.query import AlarmQueryService
from alarm_review.storage import LocalStore


class Config:
    base = "http://crip.test"
    username = "admin"
    password = "secret"
    fingerprint_key = "fingerprint"


@pytest.mark.anyio
async def test_search_returns_stable_schema_and_persists(tmp_path):
    def handler(request):
        assert request.headers["authorization"] == "Bearer token"
        return httpx.Response(
            200,
            json={
                "data": [{
                    "id": 7, "data_id": "snowflake-7", "camera_uuid": "cam-1",
                    "camera_name": "大厅", "algorithms": ["烟火"],
                    "analysis_job_id": 2, "analysis_job_name": "任务",
                    "alert_type": "烟火", "degree": 3, "handle_status": 0,
                    "archived": 0, "url": "/image.jpg",
                }],
                "total": 9,
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    adapter = CripAdapter(Config(), client)
    adapter.token = "token"
    store = LocalStore(tmp_path / "review.sqlite3")
    result = await AlarmQueryService(adapter, store).search({"current": 2, "page_size": 1})
    assert result["total"] == 9
    assert result["page"] == 2
    assert result["items"][0]["alarm_id"] == "snowflake-7"
    assert result["items"][0]["local_status"]["human_review"] == "pending"
    assert store.get_batch("missing") is None
    await client.aclose()


@pytest.mark.anyio
async def test_search_service_paginates_the_full_candidate_set(tmp_path):
    def handler(request):
        current = int(json.loads(request.content)["current"])
        if current > 3:
            return httpx.Response(200, json={"data": [], "total": 3})
        return httpx.Response(
            200,
            json={
                "data": [{
                    "data_id": f"page-{current}",
                    "camera_uuid": "cam-1",
                    "camera_name": "大厅",
                }],
                "total": 3,
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    adapter = CripAdapter(Config(), client)
    adapter.token = "token"
    store = LocalStore(tmp_path / "review.sqlite3")

    result = await AlarmQueryService(adapter, store).search({"current": 2, "page_size": 1})

    assert result["items"][0]["alarm_id"] == "page-2"
    assert result["total"] == 3
    assert result["candidate_total"] == 3
    assert result["total_pages"] == 3
    assert result["has_next"] is True
    assert result["truncated"] is False
    await client.aclose()
