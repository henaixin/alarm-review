import asyncio
import json

import httpx
import pytest

from alibaba import analyze, parse
from config import Config
from crip import UpstreamError


def test_alibaba_parse_json_and_invalid_box():
    content = json.dumps({
        "verdict": "positive",
        "confidence": 0.8,
        "box": {"left": 0, "top": 0, "right": 2, "bottom": 1},
    })
    result = parse({"choices": [{"message": {"content": content}}]})
    assert result["verdict"] == "positive"
    assert result["box"] is None


@pytest.mark.parametrize("content", ["{}", "not json", '{"verdict":"bad","confidence":0.5}'])
def test_alibaba_parse_rejects_invalid_result(content):
    with pytest.raises(UpstreamError, match="ALIBABA_RESPONSE_INVALID"):
        parse({"choices": [{"message": {"content": content}}]})


def test_alibaba_analyze_uses_compatible_endpoint_and_model():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        assert request.headers["Authorization"] == "Bearer key"
        return httpx.Response(200, json={"choices": [{"message": {
            "content": '{"verdict":"negative","confidence":0.9,"box":null}'
        }}]})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await analyze(
                client, Config(alibaba_model="qwen-test"), "key", b"image", "alarm"
            )

    result = asyncio.run(run())
    assert seen["model"] == "qwen-test"
    assert seen["messages"][0]["content"][1]["type"] == "image_url"
    assert result["verdict"] == "negative"


def test_alibaba_analyze_maps_network_errors_to_upstream_error():
    def handler(request):
        raise httpx.ConnectError("offline", request=request)

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as client:
            return await analyze(client, Config(), "key", b"image", "alarm")

    with pytest.raises(UpstreamError, match="ALIBABA_HTTP_NETWORK"):
        asyncio.run(run())


def test_config_rejects_unknown_provider():
    with pytest.raises(ValueError, match="Invalid review provider"):
        Config(provider="unknown")


@pytest.mark.parametrize(
    ("endpoint", "model"),
    [
        ("", "qwen-vl-max"),
        ("https://example.test/v1/chat/completions", ""),
        ("https://example.test:abc/v1/chat/completions", "qwen-vl-max"),
        ("https://example.test:70000/v1/chat/completions", "qwen-vl-max"),
        ("https://example.test/v1/chat/completions\n", "qwen-vl-max"),
        ("https://exa mple.test/v1/chat/completions", "qwen-vl-max"),
    ],
)
def test_alibaba_config_rejects_empty_endpoint_or_model(endpoint, model):
    with pytest.raises(ValueError, match="Invalid Alibaba"):
        Config(provider="alibaba", alibaba_endpoint=endpoint, alibaba_model=model)


def test_alibaba_parse_requires_explicit_box_null_or_coordinates():
    with pytest.raises(UpstreamError, match="ALIBABA_RESPONSE_INVALID"):
        parse({"choices": [{"message": {"content": '{"verdict":"positive","confidence":0.8}'}}]})


def test_environment_overrides_yaml(monkeypatch, tmp_path):
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "provider: alibaba\n"
        "alibaba:\n"
        "  endpoint: https://yaml.example/v1/chat/completions\n"
        "  model: yaml-model\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ALARM_REVIEW_CONFIG", str(config_file))
    monkeypatch.setenv("ALIBABA_MODEL", "env-model")
    monkeypatch.delenv("REVIEW_PROVIDER", raising=False)
    monkeypatch.delenv("ALIBABA_ENDPOINT", raising=False)
    config = Config()
    assert config.provider == "alibaba"
    assert config.alibaba_endpoint == "https://yaml.example/v1/chat/completions"
    assert config.alibaba_model == "env-model"
