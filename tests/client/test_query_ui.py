from fastapi.testclient import TestClient

import client.app as client_app
from alarm_review.crip import CripError
from alarm_review.runtime import RuntimeConfig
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
    assert 'id="page-number"' in response.text
    assert 'id="page-size"' in response.text
    assert 'id="go-page"' in response.text
    assert 'id="query-notice"' in response.text
    assert 'id="preview-batch"' in response.text
    assert 'id="batch-all"' in response.text
    assert 'id="batch-preview"' in response.text


def test_static_assets_are_served():
    with TestClient(app) as client:
        assert client.get("/static/client.css").status_code == 200
        assert client.get("/static/client.js").status_code == 200


def test_favicon_is_handled_without_a_not_found_response():
    with TestClient(app) as client:
        response = client.get("/favicon.ico")
    assert response.status_code == 204


def test_crip_connection_failure_returns_stable_502_payload(monkeypatch):
    monkeypatch.setattr(
        client_app,
        "runtime_config",
        RuntimeConfig("http://crip.test", "admin", "secret", "fingerprint"),
    )

    async def fail(_query):
        raise CripError("CRIP_CONNECTION_ERROR")

    monkeypatch.setattr(client_app.query_service, "search", fail)
    with TestClient(app) as client:
        response = client.get("/api/alarms")

    assert response.status_code == 502
    assert response.json() == {
        "detail": {"code": "CRIP_UNAVAILABLE", "message": "CRIP service unavailable"}
    }


def test_query_renderer_does_not_interpolate_alarm_fields_as_html():
    source = client_app.ROOT.joinpath("static", "client.js").read_text(encoding="utf-8")
    assert "innerHTML" not in source
    assert "result.detail" in source


def test_workbench_page_has_review_controls():
    with TestClient(app) as client:
        response = client.get("/workbench")
    assert response.status_code == 200
    assert "告警复核工作台" in response.text
    assert 'id="analyze"' in response.text
    assert 'data-verdict="positive"' in response.text
    assert 'role="listbox"' in response.text
    assert 'id="human-review-status"' in response.text
    assert 'id="saved-provider"' in response.text
    assert 'id="review-key"' not in response.text
    assert 'id="review-endpoint"' not in response.text


def test_workbench_renderer_preserves_selection_and_exposes_status_markers():
    source = client_app.ROOT.joinpath("static", "workbench.js").read_text(encoding="utf-8")
    stylesheet = client_app.ROOT.joinpath("static", "workbench.css").read_text(encoding="utf-8")
    assert "selectedAlarmId" in source
    assert "selectionRevision" in source
    assert "pollGeneration" in source
    assert "requestSelectionRevision !== state.selectionRevision" in source
    assert "findNextUnfinished" in source
    assert "li.setAttribute('role', 'option')" in source
    assert "li.setAttribute('aria-selected', String(selected))" in source
    assert "followingAlarmIds" in source
    assert "focusedAlarmId" in source
    assert "focus({preventScroll: true})" in source
    assert "queue_status: 'ai_completed'" in source
    assert "queue_status: 'failed'" in source
    assert "ai_completed: 'AI 分析完成'" in source
    assert "humanReviewStatus" in source
    assert "人工复核状态：" in source
    assert '.queue-item[aria-selected="true"]' in stylesheet
    assert "当前选中" in source


def test_config_exposes_provider():
    with TestClient(app) as client:
        response = client.get("/api/config")
    assert response.status_code == 200
    assert response.json()["provider"] in {"typesafe", "alibaba"}


def test_config_reports_unconfigured_runtime(monkeypatch):
    monkeypatch.setattr(
        client_app,
        "runtime_config",
        RuntimeConfig("", "admin", "", "", ""),
    )
    with TestClient(app) as client:
        response = client.get("/api/config")
    assert response.status_code == 200
    assert response.json()["configured"] is False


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


def test_alarm_query_supports_page_parameters():
    with TestClient(app) as client:
        response = client.get("/api/alarms", params={"current": 2, "page_size": 1})
    assert response.status_code == 200
    data = response.json()
    assert data["page"] == 2
    assert data["page_size"] == 1
    assert data["total"] == 2
    assert [row["alarm_id"] for row in data["items"]] == ["demo-1002"]
    assert data["has_next"] is False


def test_query_page_exposes_detail_and_provider_configuration_fields():
    with TestClient(app) as client:
        page = client.get("/").text
    assert 'id="detail-dialog"' in page
    assert 'id="config-provider"' in page
    assert 'id="config-alibaba-key"' in page
    assert 'id="config-positive-threshold"' in page
    assert 'id="config-negative-threshold"' in page


def test_query_page_loads_dynamic_crip_options():
    source = client_app.ROOT.joinpath("static", "client.js").read_text(encoding="utf-8")
    assert "fetch('/api/options')" in source
    assert "new Option(value.name, value.id)" in source
    assert "name.startsWith(id + ':')" in source


def test_query_page_previews_and_creates_from_filters():
    source = client_app.ROOT.joinpath("static", "client.js").read_text(encoding="utf-8")
    assert "fetch('/api/batches/preview'" in source
    assert "filters: selectedFilters()" in source
    assert "fetch('/api/batches'" in source
