from fastapi.testclient import TestClient

import client.app as client_app
from alarm_review.domain import AlarmRecord
from alarm_review.storage import LocalStore


def test_workbench_reads_latest_batch(tmp_path, monkeypatch):
    store = LocalStore(tmp_path / "review.sqlite3")
    monkeypatch.setattr(client_app, "store", store)
    alarm = AlarmRecord.from_crip({"data_id": "d1", "alert_type": "烟火", "url": "/a.jpg"})
    batch_id = store.create_batch("待复核")
    store.add_to_batch(batch_id, [alarm])
    with TestClient(client_app.app) as client:
        response = client.get("/api/review-workbench")
    assert response.status_code == 200
    assert response.json()["batch_id"] == batch_id
    assert response.json()["items"][0]["alarm_id"] == "d1"


def test_workbench_missing_batch_is_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(client_app, "store", LocalStore(tmp_path / "review.sqlite3"))
    with TestClient(client_app.app) as client:
        response = client.get("/api/review-workbench", params={"batch_id": "missing"})
    assert response.status_code == 200
    assert response.json() == {"batch_id": None, "items": []}


def test_workbench_can_open_requested_alarm(tmp_path, monkeypatch):
    store = LocalStore(tmp_path / "review.sqlite3")
    monkeypatch.setattr(client_app, "store", store)
    alarm = AlarmRecord.from_crip({"data_id": "direct-1", "alert_type": "烟火"})
    store.upsert_alarm(alarm)
    with TestClient(client_app.app) as client:
        response = client.get("/api/review-workbench", params={"alarm_id": "direct-1"})
    assert response.status_code == 200
    assert response.json()["items"][0]["alarm_id"] == "direct-1"
    assert response.json()["items"][0]["queue_status"] == "not_queued"


def test_workbench_finds_alarm_in_older_batch(tmp_path, monkeypatch):
    store = LocalStore(tmp_path / "review.sqlite3")
    monkeypatch.setattr(client_app, "store", store)
    old_alarm = AlarmRecord.from_crip({"data_id": "old-1", "alert_type": "烟火"})
    new_alarm = AlarmRecord.from_crip({"data_id": "new-1", "alert_type": "入侵"})
    old_batch = store.create_batch("旧批次")
    store.add_to_batch(old_batch, [old_alarm])
    new_batch = store.create_batch("新批次")
    store.add_to_batch(new_batch, [new_alarm])
    with TestClient(client_app.app) as client:
        response = client.get("/api/review-workbench", params={"alarm_id": "old-1"})
    data = response.json()
    assert data["batch_id"] == old_batch
    assert data["items"][0]["queue_status"] == "failed_final"


def test_workbench_exposes_ai_human_and_crip_statuses(tmp_path, monkeypatch):
    store = LocalStore(tmp_path / "review.sqlite3")
    monkeypatch.setattr(client_app, "store", store)
    alarm = AlarmRecord.from_crip({"data_id": "status-1", "alert_type": "烟火"})
    store.upsert_alarm(alarm)
    store.save_review(alarm.alarm_id, "positive", "人工确认")

    with TestClient(client_app.app) as client:
        response = client.get("/api/review-workbench", params={"alarm_id": alarm.alarm_id})

    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["ai_status"] == "queued"
    assert item["local_status"]["human_review"] == "completed"
    assert item["crip_sync_status"] == "pending"
    assert item["crip_sync_error"] is None
