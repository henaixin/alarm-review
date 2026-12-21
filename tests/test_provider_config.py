import asyncio
import json

import httpx

from config import DEFAULT_ENDPOINTS, Config, ProviderSettings
from typesafe import questions_for


def test_old_configuration_is_not_loaded():
    config = Config.from_document(
        {"ai": {"api_key": "old-key", "model": "old-model", "alibaba": {"api_key": "old"}}}
    )
    assert config.providers == {}
    assert not config.provider_settings()


def test_provider_configuration_is_isolated():
    config = Config(
        providers={
            "typesafe": ProviderSettings("type-key", "jev-latest", DEFAULT_ENDPOINTS["typesafe"]),
            "alibaba": ProviderSettings("ali-key", "qwen-vl-max", DEFAULT_ENDPOINTS["alibaba"]),
        },
        selected_provider="typesafe",
    )
    assert config.provider_settings().api_key == "type-key"
    assert config.provider_settings("alibaba").api_key == "ali-key"
    assert config.provider_settings("typesafe").api_key != config.provider_settings(
        "alibaba"
    ).api_key


def test_typesafe_model_controls_questions():
    assert "target_box" not in questions_for("jev-latest")
    assert "target_box" in questions_for("jev-1.14.0")
    assert "target_box" not in questions_for("jev-1.13.0")
    for question in questions_for("jev-latest").values():
        if question["type"] == "choice":
            assert question.get("criteria")


def test_alibaba_request_uses_saved_provider_endpoint():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {"answers": {"target_present": {"noul": 0.8}}}
                            )
                        }
                    }
                ]
            },
        )

    async def run():
        from typesafe import analyze

        provider = ProviderSettings("ali-key", "qwen-vl-max", "https://alibaba.test")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await analyze(client, Config(), provider, b"image", "alarm", "alibaba")

    result = asyncio.run(run())
    assert seen["model"] == "qwen-vl-max"
    assert seen["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/jpeg")
    assert result["verdict"] == "positive"
