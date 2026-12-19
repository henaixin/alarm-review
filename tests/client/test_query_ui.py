from fastapi.testclient import TestClient

from client.app import app


def test_query_page_is_utf8_and_has_selection_controls():
    with TestClient(app) as client:
        response = client.get("/")
    assert response.status_code == 200
    assert "告警查询与选择" in response.text
    assert 'id="select-all"' in response.text
    assert 'id="start-date"' in response.text
    assert 'id="task"' in response.text
    assert 'id="degree"' in response.text


def test_static_assets_are_served():
    with TestClient(app) as client:
        assert client.get("/static/client.css").status_code == 200
        assert client.get("/static/client.js").status_code == 200


def test_workbench_page_has_review_controls():
    with TestClient(app) as client:
        response = client.get("/workbench")
    assert response.status_code == 200
    assert "告警复核工作台" in response.text
    assert 'id="analyze"' in response.text
    assert 'data-verdict="positive"' in response.text
    assert 'id="review-provider"' in response.text
    assert 'id="review-endpoint"' in response.text


def test_config_exposes_provider():
    with TestClient(app) as client:
        response = client.get("/api/config")
    assert response.status_code == 200
    assert response.json()["provider"] in {"typesafe", "alibaba"}


def test_alarm_query_filters_stable_schema():
    with TestClient(app) as client:
        response = client.get("/api/alarms", params={"algorithm_id": "alg-2"})
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 1
    row = data["items"][0]
    assert row["alarm_id"] == "demo-1002"
    assert set(row["local_status"]) == {"ai", "human_review"}


def test_alarm_query_supports_platform_and_date_filters():
    with TestClient(app) as client:
        response = client.get(
            "/api/alarms",
            params={"start_date": "2026-12-18 09:29", "degree": 3, "archived": 0},
        )
    assert response.status_code == 200
    assert [row["alarm_id"] for row in response.json()["items"]] == ["demo-1001"]
