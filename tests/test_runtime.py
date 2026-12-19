from alarm_review.runtime import from_environment
from alarm_review.storage import LocalStore


def test_runtime_requires_all_credentials(tmp_path, monkeypatch):
    monkeypatch.delenv("CRIP_URL", raising=False)
    monkeypatch.delenv("CRIP_USER", raising=False)
    monkeypatch.delenv("CRIP_PASSWD", raising=False)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("REVIEW_PROVIDER", raising=False)
    monkeypatch.delenv("ALIBABA_API_KEY", raising=False)
    assert from_environment(LocalStore(tmp_path / "review.sqlite3")) is None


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
