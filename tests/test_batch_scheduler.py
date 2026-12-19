import asyncio

import pytest

from alarm_review.batch_scheduler import BatchScheduler, RetryableAnalysisError
from alarm_review.domain import AlarmRecord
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


@pytest.mark.anyio
async def test_network_failure_is_retried(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    batch_id = store.create_batch("网络重试")
    alarm = AlarmRecord.from_crip({"data_id": "network-1"})
    store.add_to_batch(batch_id, [alarm])

    async def analyzer(_alarm):
        raise RuntimeError("ALIBABA_HTTP_NETWORK")

    scheduler = BatchScheduler(store, analyzer, concurrency=1)
    scheduler.start()
    for _ in range(100):
        if store.get_batch_items(batch_id)[0]["status"] == "retrying":
            break
        await asyncio.sleep(0.01)
    scheduler.stop()
    assert store.get_batch_items(batch_id)[0]["status"] == "retrying"


def test_terminal_batch_rejects_new_items(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    batch_id = store.create_batch("已完成批次")
    alarm = AlarmRecord.from_crip({"data_id": "terminal-1"})
    store.add_to_batch(batch_id, [alarm])
    assert store.claim_next_batch_item() is not None
    store.complete_batch_item(batch_id, alarm.alarm_id, "completed")

    with pytest.raises(ValueError, match="terminal batch"):
        store.add_to_batch(batch_id, [AlarmRecord.from_crip({"data_id": "terminal-2"})])


def test_cancel_marks_running_analysis_job_terminal(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    batch_id = store.create_batch("取消 job")
    alarm = AlarmRecord.from_crip({"data_id": "cancel-job"})
    store.add_to_batch(batch_id, [alarm])
    item = store.claim_next_batch_item()
    assert item is not None
    job_id = store.save_analysis_job(alarm.alarm_id, "running")

    store.cancel_batch(batch_id)

    job = store.latest_analysis(alarm.alarm_id)
    assert job["job_id"] == job_id
    assert job["status"] == "cancelled"


def test_cancel_empty_batch_closes_and_rejects_append(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    batch_id = store.create_batch("空批次")

    assert store.cancel_batch(batch_id)
    assert store.get_batch(batch_id)[0].status == "cancelled"

    with pytest.raises(ValueError, match="terminal batch"):
        store.add_to_batch(batch_id, [AlarmRecord.from_crip({"data_id": "late-item"})])


def test_cancel_requeues_no_running_result(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    batch_id = store.create_batch("取消批次")
    alarm = AlarmRecord.from_crip({"data_id": "cancel-1"})
    store.add_to_batch(batch_id, [alarm])
    assert store.cancel_batch(batch_id)
    assert store.get_batch_item_status(batch_id, "cancel-1") == "cancelled"
    assert store.get_batch(batch_id)[0].status == "cancelled"
