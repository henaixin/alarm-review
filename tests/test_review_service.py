import json

import httpx
import pytest

from alarm_review.crip import CripAdapter
from alarm_review.domain import AlarmRecord
from alarm_review.review import ReviewService
from alarm_review.status import StatusService
from alarm_review.storage import LocalStore


@pytest.mark.anyio
async def test_review_service_analyzes_and_persists(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    alarm = AlarmRecord.from_crip({"data_id": "d1", "alert_type": "烟火", "url": "/a.jpg"})
    store.upsert_alarm(alarm)
    batch_id = store.create_batch("批次")
    store.add_to_batch(batch_id, [alarm])

    async def analyzer(value):
        assert value.alarm_id == "d1"
        return {"verdict": "positive", "confidence": 0.9}

    service = ReviewService(store, analyzer)
    result = await service.analyze("d1")
    assert result["status"] == "completed"
    assert service.get_alarm("d1")["analysis"]["result"]["verdict"] == "positive"
    assert store.get_batch_item_status(batch_id, "d1") == "queued"


def test_review_service_missing_alarm(tmp_path):
    service = ReviewService(LocalStore(tmp_path / "review.sqlite3"), None)
    assert service.get_alarm("missing") is None


@pytest.mark.anyio
async def test_manual_analysis_resyncs_changed_verdicts(tmp_path):
    calls = []

    def handler(request):
        calls.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"ok": True})

    class Config:
        base = "http://crip.test"
        username = "admin"
        password = "secret"
        fingerprint_key = "fingerprint"

    verdicts = iter(("positive", "negative", "positive"))

    async def analyzer(_alarm):
        return {"verdict": next(verdicts), "confidence": 0.9}

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        crip = CripAdapter(Config(), client)
        crip.token = "token"
        store = LocalStore(tmp_path / "review.sqlite3")
        alarm = AlarmRecord.from_crip({"data_id": "manual-switch"})
        store.upsert_alarm(alarm)
        service = ReviewService(store, analyzer, status_service=StatusService(crip, store))

        for _ in range(3):
            await service.analyze(alarm.alarm_id)

    assert [body.get("handle_status") for path, body in calls if path.endswith("/handle")] == [1, 2, 1]
    assert store.latest_analysis(alarm.alarm_id)["result"]["verdict"] == "positive"
    assert store.get_review_sync(alarm.alarm_id)["status"] == "synced"


@pytest.mark.anyio
async def test_human_review_has_priority_over_later_analysis(tmp_path):
    calls = []

    def handler(request):
        calls.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"ok": True})

    class Config:
        base = "http://crip.test"
        username = "admin"
        password = "secret"
        fingerprint_key = "fingerprint"

    async def analyzer(_alarm):
        return {"verdict": "positive", "confidence": 0.9}

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        crip = CripAdapter(Config(), client)
        crip.token = "token"
        store = LocalStore(tmp_path / "review.sqlite3")
        alarm = AlarmRecord.from_crip({"data_id": "human-priority"})
        store.upsert_alarm(alarm)
        service = ReviewService(store, analyzer, status_service=StatusService(crip, store))

        await service.analyze(alarm.alarm_id)
        await service.save_review(alarm.alarm_id, "negative")
        await service.analyze(alarm.alarm_id)

    assert [body.get("handle_status") for path, body in calls if path.endswith("/handle")] == [1, 2]
    assert store.get_review(alarm.alarm_id)["verdict"] == "negative"
    assert store.get_review_sync(alarm.alarm_id)["verdict"] == "negative"
