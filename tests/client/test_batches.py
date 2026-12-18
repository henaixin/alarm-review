from fastapi.testclient import TestClient

import client.app as client_app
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
