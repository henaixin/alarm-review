import json

import httpx
import pytest

from alarm_review.crip import CripAdapter
from alarm_review.domain import AlarmRecord
from alarm_review.status import StatusService
from alarm_review.storage import LocalStore


class Config:
    base = "http://crip.test"
    username = "admin"
    password = "secret"
    fingerprint_key = "fingerprint"


@pytest.mark.anyio
async def test_agent_status_update_uses_data_id_and_audits(tmp_path):
    def handler(request):
        assert request.headers["authorization"] == "Bearer token"
        assert request.url.path == "/gq/log/handle"
        assert json.loads(request.content)["snowflake_id_list"] == ["snowflake-7"]
        return httpx.Response(200, json={"ok": True})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    crip = CripAdapter(Config(), client)
    crip.token = "token"
    store = LocalStore(tmp_path / "review.sqlite3")
    alarm = AlarmRecord.from_crip({"id": 7, "data_id": "snowflake-7"})
    result = await StatusService(crip, store).update(alarm, degree=1)
    assert result["alarm_id"] == "snowflake-7"
    with store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0] == 1
    await client.aclose()


@pytest.mark.anyio
async def test_status_requires_agent_source(tmp_path):
    with pytest.raises(ValueError):
        await StatusService(None, LocalStore(tmp_path / "review.sqlite3")).update(
            AlarmRecord.from_crip({"data_id": "d1"}), degree=1, source="client"
        )


@pytest.mark.anyio
async def test_review_sync_maps_verdicts_and_is_idempotent(tmp_path):
    calls = []

    def handler(request):
        calls.append((request.url.path, json.loads(request.content), request.headers["idempotency-key"]))
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        crip = CripAdapter(Config(), client)
        crip.token = "token"
        store = LocalStore(tmp_path / "review.sqlite3")
        alarm = AlarmRecord.from_crip({"data_id": "review-1"})
        store.upsert_alarm(alarm)
        store.save_review(alarm.alarm_id, "positive")
        service = StatusService(crip, store)

        first = await service.sync_review(alarm, "positive")
        second = await service.sync_review(alarm, "positive")

    assert first["status"] == "synced"
    assert second["status"] == "synced"
    assert first["attempts"] == 1
    assert len(calls) == 2
    assert calls[0][0] == "/gq/log/archived"
    assert calls[0][1] == {"snowflake_id_list": ["review-1"], "archived": 1}
    assert calls[1][0] == "/gq/log/handle"
    assert calls[1][1] == {"snowflake_id_list": ["review-1"], "handle_status": 1}
    assert calls[0][2] == calls[1][2]


@pytest.mark.anyio
async def test_uncertain_review_remains_unprocessed(tmp_path):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        crip = CripAdapter(Config(), client)
        crip.token = "token"
        store = LocalStore(tmp_path / "review.sqlite3")
        alarm = AlarmRecord.from_crip({"data_id": "review-uncertain"})
        store.upsert_alarm(alarm)
        store.save_review(alarm.alarm_id, "uncertain")

        sync = await StatusService(crip, store).sync_review(alarm, "uncertain")

    assert sync["status"] == "not_required"
    assert sync["attempts"] == 0
    assert calls == []


@pytest.mark.anyio
async def test_failed_review_sync_can_retry_without_losing_review(tmp_path):
    attempts = 0
    calls = []

    def handler(request):
        nonlocal attempts
        attempts += 1
        calls.append((request.url.path, json.loads(request.content)))
        if attempts == 1:
            raise httpx.ConnectError("offline", request=request)
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        crip = CripAdapter(Config(), client)
        crip.token = "token"
        store = LocalStore(tmp_path / "review.sqlite3")
        alarm = AlarmRecord.from_crip({"data_id": "review-retry"})
        store.upsert_alarm(alarm)
        store.save_review(alarm.alarm_id, "negative")
        service = StatusService(crip, store)

        failed = await service.sync_review(alarm, "negative")
        succeeded = await service.sync_review(alarm, "negative")

    assert failed["status"] == "failed"
    assert failed["attempts"] == 1
    assert succeeded["status"] == "synced"
    assert succeeded["attempts"] == 2
    assert store.get_review(alarm.alarm_id)["verdict"] == "negative"
    assert calls[-1] == (
        "/gq/log/handle",
        {"snowflake_id_list": ["review-retry"], "handle_status": 2},
    )


@pytest.mark.anyio
async def test_switching_verdict_back_resynchronizes_the_current_state(tmp_path):
    calls = []

    def handler(request):
        calls.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        crip = CripAdapter(Config(), client)
        crip.token = "token"
        store = LocalStore(tmp_path / "review.sqlite3")
        alarm = AlarmRecord.from_crip({"data_id": "review-switch"})
        store.upsert_alarm(alarm)
        service = StatusService(crip, store)

        for verdict in ("positive", "negative", "positive"):
            store.save_review(alarm.alarm_id, verdict)
            await service.sync_review(alarm, verdict)

    assert [path for path, _ in calls] == [
        "/gq/log/archived", "/gq/log/handle",
        "/gq/log/handle",
        "/gq/log/handle",
    ]
    assert calls[-1] == (
        "/gq/log/handle",
        {"snowflake_id_list": ["review-switch"], "handle_status": 1},
    )
    assert store.get_review(alarm.alarm_id)["verdict"] == "positive"
    assert store.get_review_sync(alarm.alarm_id)["status"] == "synced"


@pytest.mark.anyio
async def test_stale_analysis_sync_is_discarded_after_newer_analysis(tmp_path):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        crip = CripAdapter(Config(), client)
        crip.token = "token"
        store = LocalStore(tmp_path / "review.sqlite3")
        alarm = AlarmRecord.from_crip({"data_id": "stale-analysis"})
        store.upsert_alarm(alarm)
        store.save_analysis_job(
            alarm.alarm_id, "completed", result={"verdict": "negative"}, job_id="newer-job"
        )

        result = await StatusService(crip, store).sync_review(
            alarm,
            "positive",
            sync_key=store.analysis_sync_key(alarm.alarm_id, "older-job"),
            origin="analysis",
        )

    assert result["status"] == "superseded"
    assert calls == []
