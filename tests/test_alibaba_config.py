from pathlib import Path

import pytest

from alarm_review.runtime import RuntimeConfig


@pytest.mark.parametrize("endpoint", [
    "",
    "ftp://example.test/model",
    "https://example.test:abc/v1/chat/completions",
    "https://example.test:70000/v1/chat/completions",
    "https://example.test/v1/chat/completions\n",
    "https://exa mple.test/v1/chat/completions",
])
def test_alibaba_config_rejects_invalid_endpoint(endpoint):
    with pytest.raises(ValueError, match="Invalid Alibaba endpoint"):
        RuntimeConfig("", "admin", "", "", "", provider="alibaba",
                      alibaba_key="key", alibaba_endpoint=endpoint)


def test_config_rejects_unknown_provider():
    with pytest.raises(ValueError, match="Invalid review provider"):
        RuntimeConfig("", "admin", "", "", "", provider="unknown")


def test_alibaba_config_rejects_model_control_character():
    with pytest.raises(ValueError, match="Invalid Alibaba model"):
        RuntimeConfig("", "admin", "", "", "", provider="alibaba",
                      alibaba_key="key", alibaba_model="qwen\x01model",
                      alibaba_endpoint="https://example.test/v1")


def test_alibaba_config_rejects_endpoint_userinfo_and_backslash():
    for endpoint in ("https://user:pass@example.test/model", "https://host\\@evil.test/model"):
        with pytest.raises(ValueError, match="Invalid Alibaba endpoint"):
            RuntimeConfig("", "admin", "", "", "", provider="alibaba",
                          alibaba_key="key", alibaba_endpoint=endpoint)


def test_environment_overrides_yaml_for_provider_values(tmp_path, monkeypatch):
    config = tmp_path / "config.yaml"
    config.write_text(
        "ai:\n"
        "  provider: alibaba\n"
        "  providers:\n"
        "    alibaba:\n"
        "      api_key: yaml-key\n"
        "      endpoint: https://yaml.example/v1/chat/completions\n"
        "      model: qwen-vl-max\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ALIBABA_API_KEY", "env-key")
    monkeypatch.setenv("ALIBABA_MODEL", "qwen-vl-plus")
    settings = RuntimeConfig.from_file(Path(config))

    assert settings.provider == "alibaba"
    assert settings.alibaba_key == "yaml-key"
    assert settings.alibaba_endpoint == "https://yaml.example/v1/chat/completions"
    assert settings.alibaba_model == "qwen-vl-max"


def test_alibaba_uses_qwen_default_endpoint(tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text(
        "ai:\n"
        "  provider: alibaba\n"
        "  providers:\n"
        "    alibaba:\n"
        "      api_key: key\n"
        "      model: qwen-vl-max\n",
        encoding="utf-8",
    )

    settings = RuntimeConfig.from_file(config)

    assert settings.provider_config().endpoint == (
        "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1/chat/completions"
    )


def test_typesafe_remains_default_without_provider_setting(monkeypatch):
    monkeypatch.delenv("REVIEW_PROVIDER", raising=False)
    settings = RuntimeConfig.from_env()
    assert settings.provider == "typesafe"
