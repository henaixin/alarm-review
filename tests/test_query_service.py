import asyncio
import json

import httpx
import pytest

from alarm_review.crip import CripAdapter
from alarm_review.domain import AlarmRecord
from alarm_review.query import AlarmQueryService
from alarm_review.storage import LocalStore


class Config:
    base = "http://crip.test"
    username = "admin"
    password = "secret"
    fingerprint_key = "fingerprint"


@pytest.mark.anyio
async def test_search_returns_stable_schema_and_persists(tmp_path):
    requests = []

    def handler(request):
        assert request.headers["authorization"] == "Bearer token"
        requests.append(json.loads(request.content))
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
    assert requests == [{"current": 2, "page_size": 1}]
    assert store.get_batch("missing") is None
    await client.aclose()


@pytest.mark.anyio
async def test_search_response_does_not_expose_zero_total_with_rows(tmp_path):
    def handler(request):
        return httpx.Response(200, json={"data": [{"data_id": "visible"}], "total": 0})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = CripAdapter(Config(), client)
        adapter.token = "token"
        result = await AlarmQueryService(
            adapter, LocalStore(tmp_path / "review.sqlite3")
        ).search({"current": 1, "page_size": 50})

    assert result["total"] == 1
    assert result["total_pages"] == 1
    assert result["has_next"] is False
    assert [item["alarm_id"] for item in result["items"]] == ["visible"]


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


@pytest.mark.anyio
async def test_query_page_cache_avoids_duplicate_remote_requests_and_invalidates(tmp_path):
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={"data": [{"data_id": f"cached-{calls}"}], "total": 1},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = CripAdapter(Config(), client)
        adapter.token = "token"
        service = AlarmQueryService(adapter, LocalStore(tmp_path / "review.sqlite3"))
        first = await service.search({"current": 1, "page_size": 1})
        second = await service.search({"current": 1, "page_size": 1})
        service.invalidate_cache()
        third = await service.search({"current": 1, "page_size": 1})

    assert calls == 2
    assert first["items"][0]["alarm_id"] == "cached-1"
    assert second["items"][0]["alarm_id"] == "cached-1"
    assert third["items"][0]["alarm_id"] == "cached-2"


@pytest.mark.anyio
async def test_concurrent_identical_queries_share_one_remote_request(tmp_path):
    class SlowCrip:
        calls = 0

        async def search(self, _query):
            self.calls += 1
            await asyncio.sleep(0.01)
            return [AlarmRecord.from_crip({"data_id": "single-flight"})], 1

    crip = SlowCrip()
    service = AlarmQueryService(crip, LocalStore(tmp_path / "review.sqlite3"))
    results = await asyncio.gather(
        *(service.search({"current": 1, "page_size": 1}) for _ in range(5))
    )

    assert crip.calls == 1
    assert all(result["items"][0]["alarm_id"] == "single-flight" for result in results)


@pytest.mark.anyio
async def test_human_review_filter_scans_candidates_and_reads_reviews_in_bulk(tmp_path):
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "data": [{"data_id": "reviewed"}, {"data_id": "pending"}],
                "total": 2,
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = CripAdapter(Config(), client)
        adapter.token = "token"
        store = LocalStore(tmp_path / "review.sqlite3")
        reviewed = AlarmRecord.from_crip({"data_id": "reviewed"})
        pending = AlarmRecord.from_crip({"data_id": "pending"})
        store.upsert_alarms([reviewed, pending])
        store.save_review("reviewed", "positive")
        result = await AlarmQueryService(adapter, store).search(
            {"human_review": "pending", "current": 1, "page_size": 50}
        )

    assert calls == [{"current": 1, "page_size": 200}]
    assert result["total"] == 1
    assert result["candidate_total"] == 2
    assert [item["alarm_id"] for item in result["items"]] == ["pending"]
