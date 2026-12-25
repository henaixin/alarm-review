from fastapi.testclient import TestClient

import client.app as client_app
from alarm_review.domain import AlarmRecord
from alarm_review.runtime import RuntimeConfig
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


def test_batch_item_endpoint_reports_cross_batch_exclusion(tmp_path, monkeypatch):
    store = LocalStore(tmp_path / "review.sqlite3")
    monkeypatch.setattr(client_app, "store", store)

    class NoopScheduler:
        def start(self):
            pass

        def stop(self):
            pass

        async def enqueue(self):
            pass

    monkeypatch.setattr(client_app, "scheduler", lambda: NoopScheduler())
    first = store.create_batch("占用告警")
    store.add_to_batch(first, [AlarmRecord.from_crip({"data_id": "occupied"})])
    second = store.create_batch("重复告警")

    with TestClient(client_app.app) as client:
        response = client.post(
            f"/api/batches/{second}/items",
            json={"alarms": [{"alarm_id": "occupied"}]},
        )

    assert response.status_code == 200
    assert response.json()["added_count"] == 0
    assert response.json()["excluded_count"] == 1
    assert response.json()["excluded"][0]["reason"] == "active_batch"


def test_batch_preview_and_create_uses_all_filter_matches(tmp_path, monkeypatch):
    monkeypatch.setattr(client_app, "store", LocalStore(tmp_path / "review.sqlite3"))
    with TestClient(client_app.app) as client:
        preview = client.post("/api/batches/preview", json={"filters": {}})
        assert preview.status_code == 200
        assert preview.json()["matched_count"] == 2
        assert preview.json()["preview_count"] == 2

        created = client.post("/api/batches", json={"name": "全部告警", "filters": {}})

    assert created.status_code == 201
    data = created.json()
    assert data["matched_count"] == 2
    assert data["added_count"] == 2
    assert data["excluded_count"] == 0
    saved = client_app.store.get_batch(data["batch_id"])
    assert saved[0].filters == {}
    assert saved[0].matched_count == 2
    assert saved[0].added_count == 2


def test_batch_preview_uses_the_complete_candidate_path(tmp_path, monkeypatch):
    monkeypatch.setattr(client_app, "store", LocalStore(tmp_path / "review.sqlite3"))
    records = [AlarmRecord.from_crip({"data_id": f"candidate-{index}"}) for index in range(60)]

    async def candidates(_filters):
        return {
            "items": records,
            "matched_count": 60,
            "candidate_count": 60,
            "truncated": False,
        }

    monkeypatch.setattr(client_app, "_load_batch_candidates", candidates)
    with TestClient(client_app.app) as client:
        response = client.post("/api/batches/preview", json={"filters": {}})

    assert response.status_code == 200
    assert response.json()["matched_count"] == 60
    assert response.json()["candidate_count"] == 60
    assert response.json()["preview_count"] == 50


def test_batch_create_rejects_truncated_filter_result(tmp_path, monkeypatch):
    store = LocalStore(tmp_path / "review.sqlite3")
    monkeypatch.setattr(client_app, "store", store)

    async def truncated_candidates(_filters):
        return {"items": [], "matched_count": 10001, "candidate_count": 10000, "truncated": True}

    monkeypatch.setattr(client_app, "_load_batch_candidates", truncated_candidates)
    with TestClient(client_app.app) as client:
        response = client.post("/api/batches", json={"name": "超限批次", "filters": {}})

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "BATCH_QUERY_TRUNCATED"
    assert store.latest_batch() is None


def test_new_batches_capture_current_global_thresholds(tmp_path, monkeypatch):
    store = LocalStore(tmp_path / "review.sqlite3")
    monkeypatch.setattr(client_app, "store", store)
    monkeypatch.setattr(
        client_app,
        "runtime_config",
        RuntimeConfig("", "admin", "", "fingerprint", positive=0.9, negative=0.4),
    )

    with TestClient(client_app.app) as client:
        first = client.post("/api/batches", json={"name": "旧阈值"})
        monkeypatch.setattr(
            client_app,
            "runtime_config",
            RuntimeConfig("", "admin", "", "fingerprint", positive=0.85, negative=0.5),
        )
        second = client.post("/api/batches", json={"name": "新阈值"})

    assert (first.json()["positive_threshold"], first.json()["negative_threshold"]) == (0.9, 0.4)
    assert (second.json()["positive_threshold"], second.json()["negative_threshold"]) == (0.85, 0.5)
