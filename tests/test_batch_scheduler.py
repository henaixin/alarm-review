import asyncio
import json

import httpx
import pytest

from alarm_review.batch_scheduler import BatchScheduler, RetryableAnalysisError
from alarm_review.crip import CripAdapter
from alarm_review.domain import AlarmRecord
from alarm_review.status import StatusService
from alarm_review.storage import LocalStore


@pytest.mark.anyio
async def test_scheduler_claims_each_item_once_and_respects_limit(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    batch_id = store.create_batch("自动批次")
    alarms = [AlarmRecord.from_crip({"data_id": f"a-{index}"}) for index in range(8)]
    store.add_to_batch(batch_id, alarms)
    active = 0
    peak = 0
    calls = []

    async def analyzer(alarm):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        calls.append(alarm.alarm_id)
        await asyncio.sleep(0.01)
        active -= 1
        return {"verdict": "positive"}

    scheduler = BatchScheduler(store, analyzer, concurrency=3)
    scheduler.start()
    for _ in range(100):
        if store.get_batch(batch_id)[0].status == "completed":
            break
        await asyncio.sleep(0.01)
    scheduler.stop()
    assert store.get_batch(batch_id)[0].status == "completed"
    assert sorted(calls) == [f"a-{index}" for index in range(8)]
    assert peak <= 3


@pytest.mark.anyio
async def test_scheduler_runs_batch_items_serially_and_uses_snapshot(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    batch_id = store.create_batch(
        "阈值快照批次", positive_threshold=0.95, negative_threshold=0.4
    )
    alarms = [AlarmRecord.from_crip({"data_id": f"serial-{index}"}) for index in range(3)]
    store.add_to_batch(batch_id, alarms)
    active = 0
    peak = 0
    seen_thresholds = []

    def analyzer_factory(positive, negative):
        seen_thresholds.append((positive, negative))

        async def analyzer(_alarm):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.01)
            active -= 1
            return {"verdict": "uncertain"}

        return analyzer

    scheduler = BatchScheduler(store, None, concurrency=3, analyzer_factory=analyzer_factory)
    scheduler.start()
    for _ in range(100):
        if store.get_batch(batch_id)[0].status == "completed":
            break
        await asyncio.sleep(0.01)
    scheduler.stop()

    assert store.get_batch(batch_id)[0].status == "completed"
    assert peak == 1
    assert seen_thresholds == [(0.95, 0.4)] * 3


@pytest.mark.anyio
async def test_retryable_failure_is_persisted_for_later_retry(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    batch_id = store.create_batch("重试批次")
    alarm = AlarmRecord.from_crip({"data_id": "retry-1"})
    store.add_to_batch(batch_id, [alarm])

    async def analyzer(_alarm):
        raise RetryableAnalysisError("timeout")

    scheduler = BatchScheduler(store, analyzer, concurrency=1)
    scheduler.start()
    for _ in range(100):
        item = store.get_batch_items(batch_id)[0]
        if item["status"] == "retrying":
            break
        await asyncio.sleep(0.01)
    scheduler.stop()
    item = store.get_batch_items(batch_id)[0]
    assert item["status"] == "retrying"
    assert item["attempts"] == 1


@pytest.mark.anyio
async def test_scheduler_syncs_completed_review_result(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    batch_id = store.create_batch("状态同步批次")
    alarm = AlarmRecord.from_crip({"data_id": "scheduler-sync"})
    store.add_to_batch(batch_id, [alarm])
    synced = []

    class StatusRecorder:
        async def sync_review(self, value, verdict, *, sync_key=None, origin="human"):
            synced.append((value.alarm_id, verdict))
            return {"status": "synced"}

    async def analyzer(_alarm):
        return {"verdict": "negative", "confidence": 0.2}

    scheduler = BatchScheduler(store, analyzer, status_service=StatusRecorder())
    scheduler.start()
    for _ in range(100):
        if store.get_batch(batch_id)[0].status == "completed":
            break
        await asyncio.sleep(0.01)
    scheduler.stop()

    assert synced == [("scheduler-sync", "negative")]
    assert store.latest_analysis("scheduler-sync")["result"]["verdict"] == "negative"


@pytest.mark.anyio
async def test_scheduler_resyncs_changed_analysis_verdicts(tmp_path):
    calls = []

    def handler(request):
        calls.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"ok": True})

    class Config:
        base = "http://crip.test"
        username = "admin"
        password = "secret"
        fingerprint_key = "fingerprint"

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        crip = CripAdapter(Config(), client)
        crip.token = "token"
        store = LocalStore(tmp_path / "review.sqlite3")
        alarm = AlarmRecord.from_crip({"data_id": "batch-switch"})
        store.upsert_alarm(alarm)
        status_service = StatusService(crip, store)

        for verdict in ("positive", "negative", "positive"):
            batch_id = store.create_batch(f"批次-{verdict}")
            store.add_to_batch(batch_id, [alarm])

            async def analyzer(_alarm, value=verdict):
                return {"verdict": value, "confidence": 0.9}

            scheduler = BatchScheduler(store, analyzer, status_service=status_service)
            scheduler.start()
            for _ in range(100):
                if store.get_batch(batch_id)[0].status == "completed":
                    break
                await asyncio.sleep(0.01)
            scheduler.stop()

    assert [body.get("handle_status") for path, body in calls if path.endswith("/handle")] == [1, 2, 1]
    assert store.latest_analysis(alarm.alarm_id)["result"]["verdict"] == "positive"
    assert store.get_review_sync(alarm.alarm_id)["status"] == "synced"


@pytest.mark.anyio
async def test_cancelled_running_item_discards_result(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    batch_id = store.create_batch("运行中取消")
    alarm = AlarmRecord.from_crip({"data_id": "cancel-running"})
    store.add_to_batch(batch_id, [alarm])
    started = asyncio.Event()
    release = asyncio.Event()

    async def analyzer(_alarm):
        started.set()
        await release.wait()
        return {"verdict": "positive"}

    scheduler = BatchScheduler(store, analyzer, concurrency=1)
    scheduler.start()
    await asyncio.wait_for(started.wait(), timeout=1)
    store.cancel_batch(batch_id)
    release.set()
    for _ in range(100):
        if store.get_batch(batch_id)[0].status == "cancelled":
            break
        await asyncio.sleep(0.01)
    scheduler.stop()
    assert store.get_batch_item_status(batch_id, alarm.alarm_id) == "cancelled"
    assert store.latest_analysis(alarm.alarm_id)["result"] is None
    assert store.latest_analysis(alarm.alarm_id)["status"] == "cancelled"


@pytest.mark.anyio
async def test_cancelling_batch_rejects_new_items(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    batch_id = store.create_batch("取消中追加")
    first = AlarmRecord.from_crip({"data_id": "cancel-in-flight-1"})
    second = AlarmRecord.from_crip({"data_id": "cancel-in-flight-2"})
    store.add_to_batch(batch_id, [first])
    started = asyncio.Event()
    release = asyncio.Event()

    async def analyzer(_alarm):
        started.set()
        await release.wait()
        return {"verdict": "positive"}

    scheduler = BatchScheduler(store, analyzer, concurrency=1)
    scheduler.start()
    await asyncio.wait_for(started.wait(), timeout=1)
    assert store.cancel_batch(batch_id)
    with pytest.raises(ValueError, match="BATCH_CLOSED"):
        store.add_to_batch(batch_id, [second])
    release.set()
    for _ in range(100):
        if store.get_batch(batch_id)[0].status == "cancelled":
            break
        await asyncio.sleep(0.01)
    scheduler.stop()
    assert store.get_batch_item_status(batch_id, second.alarm_id) is None


def test_cancel_requeues_no_running_result(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    batch_id = store.create_batch("取消批次")
    alarm = AlarmRecord.from_crip({"data_id": "cancel-1"})
    store.add_to_batch(batch_id, [alarm])
    assert store.cancel_batch(batch_id)
    assert store.get_batch_item_status(batch_id, "cancel-1") == "cancelled"
    assert store.get_batch(batch_id)[0].status == "cancelled"


def test_network_error_is_retryable():
    assert BatchScheduler._retryable(RuntimeError("ALIBABA_HTTP_NETWORK"))
    assert BatchScheduler._retryable(RuntimeError("CRIP_IMAGE_TRANSPORT_RemoteProtocolError"))


def test_closed_batch_rejects_new_items(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    batch_id = store.create_batch("已完成")
    alarm = AlarmRecord.from_crip({"data_id": "done-1"})
    store.add_to_batch(batch_id, [alarm])
    store.claim_next_batch_item()
    store.complete_batch_item(batch_id, alarm.alarm_id, "completed")
    with pytest.raises(ValueError, match="BATCH_CLOSED"):
        store.add_to_batch(batch_id, [AlarmRecord.from_crip({"data_id": "done-2"})])
