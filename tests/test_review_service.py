import pytest

from alarm_review.domain import AlarmRecord
from alarm_review.review import ReviewService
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
    assert store.get_batch_item_status(batch_id, "d1") == "ai_completed"


def test_review_service_missing_alarm(tmp_path):
    service = ReviewService(LocalStore(tmp_path / "review.sqlite3"), None)
    assert service.get_alarm("missing") is None
