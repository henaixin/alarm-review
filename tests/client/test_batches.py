from fastapi.testclient import TestClient

import client.app as client_app
from alarm_review.domain import AlarmRecord
from alarm_review.storage import LocalStore


def test_batch_lifecycle(tmp_path, monkeypatch):
    monkeypatch.setattr(client_app, "store", LocalStore(tmp_path / "review.sqlite3"))
    with TestClient(client_app.app) as client:
        created = client.post("/api/batches", json={"name": "第一批"})
        assert created.status_code == 201
        batch_id = created.json()["batch_id"]
        added = client.post(
            f"/api/batches/{batch_id}/items",
            json={"alarms": [{"alarm_id": "data-1", "created_at": "2026-12-18"}]},
        )
        assert added.status_code == 200
        assert added.json()["alarm_ids"] == ["data-1"]
        fetched = client.get(f"/api/batches/{batch_id}")
        assert fetched.status_code == 200
        assert fetched.json()["item_count"] == 1


def test_batch_missing_is_404(tmp_path, monkeypatch):
    monkeypatch.setattr(client_app, "store", LocalStore(tmp_path / "review.sqlite3"))
    with TestClient(client_app.app) as client:
        response = client.get("/api/batches/missing")
    assert response.status_code == 404


def test_batch_validation_returns_client_errors(tmp_path, monkeypatch):
    monkeypatch.setattr(client_app, "store", LocalStore(tmp_path / "review.sqlite3"))
    with TestClient(client_app.app) as client:
        blank = client.post("/api/batches", json={"name": "   "})
        assert blank.status_code == 422
        batch_id = client.post("/api/batches", json={"name": "有效批次"}).json()["batch_id"]
        missing_id = client.post(
            f"/api/batches/{batch_id}/items", json={"alarms": [{"alert_type": "无标识"}]}
        )
    assert missing_id.status_code == 422


def test_batch_rejects_malformed_nested_alarm_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(client_app, "store", LocalStore(tmp_path / "review.sqlite3"))
    with TestClient(client_app.app) as client:
        batch_id = client.post("/api/batches", json={"name": "有效批次"}).json()["batch_id"]
        for field, value in (("camera", "bad"), ("algorithm", [1]), ("task", 42)):
            response = client.post(
                f"/api/batches/{batch_id}/items",
                json={"alarms": [{"alarm_id": field, field: value}]},
            )
            assert response.status_code == 422


def test_batch_submission_preserves_saved_alarm_image(tmp_path, monkeypatch):
    store = LocalStore(tmp_path / "review.sqlite3")
    monkeypatch.setattr(client_app, "store", store)
    store.upsert_alarm(AlarmRecord.from_crip({"data_id": "image-1", "url": "/media/image.jpg"}))
    with TestClient(client_app.app) as client:
        batch_id = client.post("/api/batches", json={"name": "图片批次"}).json()["batch_id"]
        response = client.post(
            f"/api/batches/{batch_id}/items",
            json={"alarms": [{"alarm_id": "image-1", "created_at": "2026-12-19"}]},
        )
    assert response.status_code == 200
    assert store.get_alarm("image-1").image_url == "/media/image.jpg"
