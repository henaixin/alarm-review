from fastapi.testclient import TestClient

from client.app import app


def test_query_page_is_utf8_and_has_selection_controls():
    with TestClient(app) as client:
        response = client.get("/")
    assert response.status_code == 200
    assert "告警查询与选择" in response.text
    assert 'id="select-all"' in response.text


def test_alarm_query_filters_stable_schema():
    with TestClient(app) as client:
        response = client.get("/api/alarms", params={"algorithm_id": "alg-2"})
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 1
    row = data["items"][0]
    assert row["alarm_id"] == "demo-1002"
    assert set(row["local_status"]) == {"ai", "human_review"}
