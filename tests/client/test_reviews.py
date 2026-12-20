from fastapi.testclient import TestClient

import client.app as client_app
from alarm_review.domain import AlarmRecord
from alarm_review.storage import LocalStore


def test_review_lifecycle(tmp_path, monkeypatch):
    monkeypatch.setattr(client_app, "store", LocalStore(tmp_path / "review.sqlite3"))
    alarm = AlarmRecord.from_crip({"data_id": "data-1", "id": 7, "alert_type": "烟火"})
    client_app.store.upsert_alarm(alarm)
    with TestClient(client_app.app) as client:
        before = client.get("/api/alarms/data-1/review")
        assert before.status_code == 200
        assert before.json()["verdict"] is None
        saved = client.post(
            "/api/alarms/data-1/review",
            json={"verdict": "positive", "note": "已确认", "source": "operator"},
        )
        assert saved.status_code == 200
        assert saved.json()["verdict"] == "positive"
        assert client.get("/api/alarms/data-1/review").json()["note"] == "已确认"


def test_review_can_seed_alarm_and_reject_mismatch(tmp_path, monkeypatch):
    monkeypatch.setattr(client_app, "store", LocalStore(tmp_path / "review.sqlite3"))
    with TestClient(client_app.app) as client:
        response = client.post(
            "/api/alarms/data-2/review",
            json={"verdict": "uncertain", "alarm": {"data_id": "data-2"}},
        )
        assert response.status_code == 200
        mismatch = client.post(
            "/api/alarms/data-2/review",
            json={"verdict": "negative", "alarm": {"data_id": "other"}},
        )
        assert mismatch.status_code == 400


def test_analyze_rejects_invalid_provider_override():
    with TestClient(client_app.app) as client:
        response = client.post(
            "/api/alarms/missing/analyze",
            headers={"X-Review-Provider": "unknown"},
        )
    assert response.status_code == 400
    assert response.json()["detail"] == "INVALID_REVIEW_PROVIDER"


def test_analyze_rejects_empty_provider_override():
    with TestClient(client_app.app) as client:
        response = client.post(
            "/api/alarms/missing/analyze",
            headers={"X-Review-Provider": ""},
        )
    assert response.status_code == 400
    assert response.json()["detail"] == "INVALID_REVIEW_PROVIDER"


def test_analyze_rejects_invalid_alibaba_endpoint_override():
    with TestClient(client_app.app) as client:
        response = client.post(
            "/api/alarms/missing/analyze",
            headers={
                "X-Review-Provider": "alibaba",
                "X-Alibaba-Key": "key",
                "X-Alibaba-Endpoint": "https://example.test:70000/chat/completions",
            },
        )
    assert response.status_code == 400
    assert response.json()["detail"] == "INVALID_ALIBABA_CONFIG"


def test_analyze_requires_alibaba_key(tmp_path, monkeypatch):
    monkeypatch.setattr(client_app, "runtime_config", client_app.runtime_config.with_overrides(provider="alibaba"))
    monkeypatch.setattr(client_app, "store", LocalStore(tmp_path / "review.sqlite3"))
    client_app.store.upsert_alarm(AlarmRecord.from_crip({"data_id": "data-3", "url": "/media/a.jpg"}))
    with TestClient(client_app.app) as client:
        response = client.post(
            "/api/alarms/data-3/analyze",
            headers={"X-Review-Provider": "alibaba"},
        )
    assert response.status_code == 400
    assert response.json()["detail"] == "ALIBABA_KEY_REQUIRED"
