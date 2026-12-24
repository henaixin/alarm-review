import httpx
import pytest

from alarm_review.domain import AlarmRecord
from alarm_review.runtime import ProviderConfig, RuntimeConfig, create_runtime, from_environment
from alarm_review.storage import LocalStore


def test_runtime_requires_all_credentials(tmp_path, monkeypatch):
    monkeypatch.delenv("CRIP_URL", raising=False)
    monkeypatch.delenv("CRIP_USER", raising=False)
    monkeypatch.delenv("CRIP_PASSWD", raising=False)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("REVIEW_PROVIDER", raising=False)
    monkeypatch.delenv("ALIBABA_API_KEY", raising=False)
    assert from_environment(LocalStore(tmp_path / "review.sqlite3")) is None


def test_runtime_defaults_to_confirmed_review_thresholds():
    settings = RuntimeConfig("", "admin", "", "fingerprint")

    assert settings.positive == 0.8
    assert settings.negative == 0.7


@pytest.mark.parametrize("positive, negative", [(0.7, 0.7), (0.6, 0.7), (0, -0.1), (1.1, 0.7)])
def test_runtime_rejects_overlapping_or_out_of_range_thresholds(positive, negative):
    with pytest.raises(ValueError, match="Invalid review thresholds"):
        RuntimeConfig("", "admin", "", "fingerprint", positive=positive, negative=negative)


def test_runtime_reads_thresholds_from_file(tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text(
        "ai:\n  positive_threshold: 0.9\n  negative_threshold: 0.4\n",
        encoding="utf-8",
    )

    settings = RuntimeConfig.from_file(config)

    assert settings.positive == 0.9
    assert settings.negative == 0.4


def test_runtime_builds_without_network(tmp_path, monkeypatch):
    for key, value in {
        "CRIP_URL": "http://crip.test",
        "CRIP_USER": "admin",
        "CRIP_PASSWD": "secret",
        "TYPESAFE_API_KEY": "key",
    }.items():
        monkeypatch.setenv(key, value)
    runtime = from_environment(LocalStore(tmp_path / "review.sqlite3"))
    assert runtime is not None
    assert runtime.crip.config.base == "http://crip.test"


def test_runtime_builds_alibaba_analyzer_from_environment(tmp_path, monkeypatch):
    for key, value in {
        "CRIP_URL": "http://crip.test",
        "CRIP_USER": "admin",
        "CRIP_PASSWD": "secret",
        "REVIEW_PROVIDER": "alibaba",
        "ALIBABA_API_KEY": "key",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)

    runtime = from_environment(LocalStore(tmp_path / "review.sqlite3"))

    assert runtime is not None
    assert runtime.review.analyzer is not None


@pytest.mark.anyio
async def test_runtime_fetches_photo_from_alarm_image_url(tmp_path):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/media/a.jpg":
            return httpx.Response(200, content=b"\xff\xd8\xffphoto\xff\xd9", headers={"content-type": "image/jpeg"})
        return httpx.Response(200, json={"choices": [{"message": {
            "content": '{"verdict":"positive","confidence":0.8,"box":null}'
        }}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        settings = RuntimeConfig(
            "http://crip.test", "admin", "secret", "fingerprint", "",
            provider="alibaba", database=tmp_path / "review.sqlite3",
            providers={"alibaba": ProviderConfig(
                "key", "qwen-vl-max",
                "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1/chat/completions",
            )},
        )
        runtime = create_runtime(settings, client=client)
        runtime.crip.token = "token"
        runtime.review.store.upsert_alarm(
            AlarmRecord.from_crip({"data_id": "d1", "alert_type": "烟火", "url": "/media/a.jpg"})
        )

        result = await runtime.review.analyze("d1")

    assert result["status"] == "completed"
    assert calls == [
        "/media/a.jpg",
        "/compatible-mode/v1/chat/completions",
        "/gq/log/archived",
        "/gq/log/handle",
    ]
