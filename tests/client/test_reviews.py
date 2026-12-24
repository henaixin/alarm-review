import yaml
from fastapi.testclient import TestClient

import client.app as client_app
from alarm_review.domain import AlarmRecord
from alarm_review.runtime import ProviderConfig, RuntimeConfig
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


def test_review_does_not_complete_a_queued_batch_item(tmp_path, monkeypatch):
    store = LocalStore(tmp_path / "review.sqlite3")
    monkeypatch.setattr(client_app, "store", store)
    monkeypatch.setattr(client_app, "scheduler", lambda: _InactiveScheduler())
    alarm = AlarmRecord.from_crip({"data_id": "queued-review", "alert_type": "烟火"})
    store.upsert_alarm(alarm)
    batch_id = store.create_batch("自动分析")
    store.add_to_batch(batch_id, [alarm])

    with TestClient(client_app.app) as client:
        response = client.post(
            "/api/alarms/queued-review/review",
            json={"verdict": "positive", "note": "人工确认"},
        )

    assert response.status_code == 200
    assert store.get_batch_item_status(batch_id, alarm.alarm_id) == "queued"
    assert store.get_batch(batch_id)[0].status == "open"


def test_review_persists_locally_when_crip_sync_fails(tmp_path, monkeypatch):
    class FailingCrip:
        def __init__(self):
            self.fail = True

        async def update_status(self, *_args, **_kwargs):
            if self.fail:
                raise RuntimeError("temporary network failure")
            return {"updates": []}

    store = LocalStore(tmp_path / "review.sqlite3")
    monkeypatch.setattr(client_app, "store", store)
    crip = FailingCrip()
    monkeypatch.setattr(client_app, "crip_adapter", crip)
    alarm = AlarmRecord.from_crip({"data_id": "sync-failed", "alert_type": "烟火"})
    store.upsert_alarm(alarm)

    with TestClient(client_app.app) as client:
        response = client.post(
            "/api/alarms/sync-failed/review",
            json={"verdict": "positive", "note": "保留本地结果"},
        )

    assert response.status_code == 200
    assert response.json()["sync"]["status"] == "failed"
    assert store.get_review("sync-failed")["verdict"] == "positive"
    assert store.get_review_sync("sync-failed")["attempts"] == 1

    crip.fail = False
    with TestClient(client_app.app) as client:
        retried = client.post("/api/alarms/sync-failed/review/retry")

    assert retried.status_code == 200
    assert retried.json()["sync"]["status"] == "synced"
    assert store.get_review_sync("sync-failed")["attempts"] == 2


class _InactiveScheduler:
    def start(self):
        return None

    def stop(self):
        return None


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


def test_config_path_defaults_to_executable_directory(tmp_path, monkeypatch):
    monkeypatch.delenv("ALARM_REVIEW_CONFIG", raising=False)
    monkeypatch.setattr(client_app.sys, "executable", str(tmp_path / "AlarmReview.exe"))
    assert client_app.config_path() == tmp_path / "config.yaml"


def test_analyze_rejects_invalid_provider_override():
    with TestClient(client_app.app) as client:
        response = client.post(
            "/api/alarms/missing/analyze",
            headers={"X-Review-Provider": "unknown"},
        )
    assert response.status_code == 400
    assert response.json()["detail"] == "PROVIDER_OVERRIDES_DISABLED"


def test_analyze_rejects_empty_provider_override():
    with TestClient(client_app.app) as client:
        response = client.post(
            "/api/alarms/missing/analyze",
            headers={"X-Review-Provider": ""},
        )
    assert response.status_code == 400
    assert response.json()["detail"] == "PROVIDER_OVERRIDES_DISABLED"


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
    assert response.json()["detail"] == "PROVIDER_OVERRIDES_DISABLED"


def test_analyze_requires_alibaba_key(tmp_path, monkeypatch):
    monkeypatch.setattr(
        client_app,
        "runtime_config",
        RuntimeConfig(
            "", "admin", "", "", provider="alibaba",
            providers={"alibaba": ProviderConfig(
                "", "qwen-vl-max",
                "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1/chat/completions",
            )},
        ),
    )
    monkeypatch.setattr(client_app, "store", LocalStore(tmp_path / "review.sqlite3"))
    client_app.store.upsert_alarm(AlarmRecord.from_crip({"data_id": "data-3", "url": "/media/a.jpg"}))
    with TestClient(client_app.app) as client:
        response = client.post(
            "/api/alarms/data-3/analyze",
        )
    assert response.status_code == 400
    assert response.json()["detail"] == "ALIBABA_KEY_REQUIRED"


def test_config_save_preserves_blank_secrets_and_rejects_invalid_endpoint(tmp_path, monkeypatch):
    config = tmp_path / "config.yaml"
    config.write_text(
        "platform:\n  base_url: http://old\n  username: admin\n  password: old-password\n"
        "ai:\n  provider: typesafe\n  providers:\n"
        "    typesafe:\n      api_key: old-typesafe\n"
        "      model: jev-latest\n      endpoint: https://api.apikey.fan/v1/systemone\n"
        "    alibaba:\n      api_key: ''\n      model: qwen-vl-max\n"
        "      endpoint: https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1/chat/completions\n",
        encoding="utf-8",
    )
    original = {name: getattr(client_app, name) for name in
                ("config_path", "store", "runtime", "runtime_config", "review_service",
                 "crip_adapter", "query_service")}
    monkeypatch.setattr(client_app, "config_path", lambda: config)
    monkeypatch.setattr(client_app, "store", LocalStore(tmp_path / "review.sqlite3"))
    try:
        with TestClient(client_app.app) as client:
            saved = client.post("/api/config", json={
                "base_url": "http://new", "username": "admin", "provider": "alibaba",
                "providers": {"alibaba": {"model": "qwen-vl-max", "endpoint": "https://example.test/v1"}},
            })
            assert saved.status_code == 200
            settings = yaml.safe_load(config.read_text(encoding="utf-8"))
            assert settings["platform"]["password"] == "old-password"
            assert settings["ai"]["providers"]["typesafe"]["api_key"] == "old-typesafe"
            before = config.read_text(encoding="utf-8")
            rejected = client.post("/api/config", json={
                "base_url": "http://new", "username": "admin", "provider": "alibaba",
                "providers": {"alibaba": {"endpoint": "ftp://bad host/x"}},
            })
            assert rejected.status_code == 422
            assert config.read_text(encoding="utf-8") == before
    finally:
        for name, value in original.items():
            setattr(client_app, name, value)


def test_config_read_returns_saved_alibaba_endpoint_and_model(tmp_path, monkeypatch):
    config = tmp_path / "config.yaml"
    config.write_text(
        "platform:\n  base_url: http://crip\n  username: admin\n  password: pass\n"
        "ai:\n  provider: alibaba\n  positive_threshold: 0.9\n  negative_threshold: 0.4\n  providers:\n"
        "    alibaba:\n      api_key: secret\n"
        "      endpoint: https://example.test/v1\n      model: qwen-vl-max\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(client_app, "config_path", lambda: config)
    monkeypatch.setattr(client_app, "runtime_config", client_app.RuntimeConfig.from_file(config))
    with TestClient(client_app.app) as client:
        response = client.get("/api/config")
    assert response.status_code == 200
    assert response.json()["providers"]["alibaba"]["endpoint"] == "https://example.test/v1"
    assert response.json()["providers"]["alibaba"]["model"] == "qwen-vl-max"
    assert response.json()["positive_threshold"] == 0.9
    assert response.json()["negative_threshold"] == 0.4


def test_config_save_persists_thresholds_and_reopens_them(tmp_path, monkeypatch):
    config = tmp_path / "config.yaml"
    original = {
        name: getattr(client_app, name)
        for name in ("config_path", "store", "runtime", "runtime_config", "review_service",
                     "crip_adapter", "query_service")
    }
    monkeypatch.setattr(client_app, "config_path", lambda: config)
    monkeypatch.setattr(client_app, "store", LocalStore(tmp_path / "reviews.sqlite3"))
    try:
        with TestClient(client_app.app) as client:
            saved = client.post("/api/config", json={
                "base_url": "http://crip",
                "username": "admin",
                "password": "pass",
                "provider": "typesafe",
                "positive_threshold": 0.9,
                "negative_threshold": 0.4,
            })

        assert saved.status_code == 200
        settings = RuntimeConfig.from_file(config)
        assert (settings.positive, settings.negative) == (0.9, 0.4)
    finally:
        for name, value in original.items():
            setattr(client_app, name, value)


def test_config_save_preserves_api_key_env(tmp_path, monkeypatch):
    config = tmp_path / "config.yaml"
    config.write_text(
        "platform:\n  base_url: http://crip\n  username: admin\n  password: pass\n"
        "ai:\n  provider: typesafe\n  providers:\n"
        "    typesafe:\n      api_key_env: TYPESAFE_API_KEY\n"
        "      model: jev-latest\n      endpoint: https://api.apikey.fan/v1/systemone\n"
        "    alibaba:\n      api_key: ''\n      model: qwen-vl-max\n"
        "      endpoint: https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1/chat/completions\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("TYPESAFE_API_KEY", "typesafe-env-key")
    original = {name: getattr(client_app, name) for name in
                ("config_path", "store", "runtime", "runtime_config", "review_service",
                 "crip_adapter", "query_service")}
    monkeypatch.setattr(client_app, "config_path", lambda: config)
    monkeypatch.setattr(client_app, "store", LocalStore(tmp_path / "review.sqlite3"))
    try:
        with TestClient(client_app.app) as client:
            response = client.post("/api/config", json={
                "base_url": "http://crip", "username": "admin", "provider": "typesafe",
                "providers": {
                    "typesafe": {"model": "jev-1.14.0", "endpoint": "https://api.apikey.fan/v1/systemone"},
                    "alibaba": {"model": "qwen-vl-max", "endpoint": "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1/chat/completions"},
                },
            })
        assert response.status_code == 200
        assert response.json()["configured"] is True
        saved = yaml.safe_load(config.read_text(encoding="utf-8"))
        typesafe = saved["ai"]["providers"]["typesafe"]
        assert typesafe["api_key_env"] == "TYPESAFE_API_KEY"
        assert "api_key" not in typesafe
        assert typesafe["model"] == "jev-1.14.0"
        assert RuntimeConfig.from_file(config).provider_config().api_key == "typesafe-env-key"
    finally:
        for name, value in original.items():
            setattr(client_app, name, value)


def test_config_save_reports_unconfigured_when_provider_key_is_empty(tmp_path, monkeypatch):
    config = tmp_path / "config.yaml"
    original = {name: getattr(client_app, name) for name in
                ("config_path", "store", "runtime", "runtime_config", "review_service",
                 "crip_adapter", "query_service")}
    monkeypatch.setattr(client_app, "config_path", lambda: config)
    monkeypatch.setattr(client_app, "store", LocalStore(tmp_path / "reviews.sqlite3"))
    try:
        with TestClient(client_app.app) as client:
            response = client.post("/api/config", json={
                "base_url": "http://crip.test", "username": "admin", "password": "secret",
                "provider": "typesafe",
                "providers": {
                    "typesafe": {"model": "jev-latest", "endpoint": "https://api.apikey.fan/v1/systemone"},
                    "alibaba": {"model": "qwen-vl-max", "endpoint": "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1/chat/completions"},
                },
            })
        assert response.status_code == 200
        assert response.json()["configured"] is False
    finally:
        for name, value in original.items():
            setattr(client_app, name, value)
