import json
from pathlib import Path

import httpx
import pytest

from alarm_review.domain import AlarmRecord
from alarm_review.runtime import RuntimeConfig
from alarm_review.typesafe import TypeSafeAdapter, error_summary


def test_runtime_reads_only_provider_map(tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text(
        "ai:\n"
        "  provider: alibaba\n"
        "  api_key: legacy\n"
        "  alibaba:\n    key: legacy\n"
        "  providers:\n"
        "    typesafe:\n"
        "      api_key: ts-key\n"
        "      model: jev-1.13.0\n"
        "      endpoint: https://typesafe.example/v1\n"
        "    alibaba:\n"
        "      api_key: ali-key\n"
        "      model: qwen-vl-plus\n"
        "      endpoint: https://alibaba.example/v1\n",
        encoding="utf-8",
    )

    settings = RuntimeConfig.from_file(config)

    assert settings.providers["typesafe"].api_key == "ts-key"
    assert settings.providers["alibaba"].api_key == "ali-key"
    assert settings.typesafe_key == "ts-key"
    assert settings.alibaba_key == "ali-key"


def test_legacy_provider_config_is_unconfigured(tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text("ai:\n  api_key: legacy\n  model: jev-1.14.0\n", encoding="utf-8")

    settings = RuntimeConfig.from_file(config)

    assert settings.provider_config().api_key == ""
    assert settings.providers == {}


def test_provider_switch_does_not_reuse_another_provider_key(tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text(
        "ai:\n"
        "  provider: alibaba\n"
        "  providers:\n"
        "    typesafe:\n"
        "      api_key: type-safe-key\n"
        "      model: jev-latest\n"
        "      endpoint: https://typesafe.example/v1\n"
        "    alibaba:\n"
        "      api_key: ''\n"
        "      model: qwen-vl-max\n"
        "      endpoint: https://alibaba.example/v1\n",
        encoding="utf-8",
    )

    settings = RuntimeConfig.from_file(config)

    assert settings.provider_config("typesafe").api_key == "type-safe-key"
    assert settings.provider_config("alibaba").api_key == ""
    assert settings.provider_config().api_key == ""


def test_typesafe_error_summary_is_safe():
    summary = error_summary(401, {"code": "AUTH_FAILED", "message": "Bearer secret-key"})

    assert summary == "TYPESAFE_HTTP_401"
    assert "AUTH_FAILED" not in summary
    assert "secret-key" not in summary


def test_provider_endpoints_are_read_only_in_connection_page():
    page = (Path(__file__).parents[1] / "client" / "static" / "index.html").read_text(encoding="utf-8")

    assert 'id="config-typesafe-endpoint" readonly' in page
    assert 'id="config-alibaba-endpoint" readonly' in page


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("model", "question_ids"),
    [
        ("jev-latest", {"target_present"}),
        ("jev-1.13.0", {"target_present"}),
        ("jev-1.14.0", {"target_present", "target_box"}),
    ],
)
async def test_typesafe_questions_follow_model_capability(model, question_ids):
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"answers": {"target_present": {"noul": 0.8}}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = TypeSafeAdapter(client, "secret", endpoint="https://typesafe.example", model=model)
        alarm = AlarmRecord.from_crip({"data_id": "a1", "alert_type": "fire"})
        await adapter.analyzer(lambda _: _photo())(alarm)

    assert seen["model"] == model
    assert set(seen["questions"]) == question_ids
    assert all(question["type"] != "choice" for question in seen["questions"].values())
    assert all(
        question["type"] != "choice" or question.get("criteria")
        for question in seen["questions"].values()
    )


async def _photo():
    return b"image"
