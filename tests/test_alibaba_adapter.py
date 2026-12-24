import base64
import json

import httpx
import pytest

from alarm_review.alibaba import AlibabaAdapter, parse_result
from alarm_review.crip import CripError
from alarm_review.domain import AlarmRecord


def test_parse_result_accepts_json_and_discards_invalid_box():
    payload = {"choices": [{"message": {"content": json.dumps({
        "verdict": "positive", "confidence": 0.8,
        "box": {"left": 0, "top": 0, "right": 2, "bottom": 1},
    })}}]}

    result = parse_result(payload)

    assert result["verdict"] == "positive"
    assert result["box"] is None
    assert not result["box_used"]


@pytest.mark.parametrize(
    ("verdict", "confidence", "expected"),
    [("positive", 0.8, "positive"), ("negative", 0.3, "negative"),
     ("positive", 0.75, "uncertain")],
)
def test_parse_result_applies_review_thresholds(verdict, confidence, expected):
    payload = {"choices": [{"message": {"content": json.dumps({
        "verdict": verdict, "confidence": confidence, "box": None,
    })}}]}

    assert parse_result(payload)["verdict"] == expected


@pytest.mark.parametrize("confidence", [0.9, 0.5, 0.25, 0.1])
def test_parse_result_preserves_explicit_uncertain_verdict(confidence):
    payload = {"choices": [{"message": {"content": json.dumps({
        "verdict": "uncertain", "confidence": confidence, "box": None,
    })}}]}

    result = parse_result(payload)

    assert result["verdict"] == "uncertain"
    assert result["target_score"] is None


@pytest.mark.parametrize("content", ["{}", "not json", '{"verdict":"bad","confidence":0.5}'])
def test_parse_result_rejects_invalid_response(content):
    with pytest.raises(CripError, match="ALIBABA_RESPONSE_INVALID"):
        parse_result({"choices": [{"message": {"content": content}}]})


@pytest.mark.anyio
async def test_adapter_builds_compatible_request_and_parses_response():
    seen = {}

    def handler(request):
        seen["headers"] = request.headers
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {
            "content": '{"verdict":"negative","confidence":0.9,"box":null}'
        }}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = AlibabaAdapter(client, "key", "http://alibaba.test/v1/chat/completions", "qwen-test")
        alarm = AlarmRecord.from_crip({"data_id": "d1", "alert_type": "烟火"})

        async def photo_provider(_):
            return b"image"

        result = await adapter.analyzer(photo_provider)(alarm)

    assert seen["headers"]["authorization"] == "Bearer key"
    assert seen["body"]["model"] == "qwen-test"
    image_url = seen["body"]["messages"][0]["content"][1]["image_url"]["url"]
    assert image_url == "data:image/jpeg;base64," + base64.b64encode(b"image").decode()
    assert result["verdict"] == "negative"


@pytest.mark.anyio
async def test_adapter_maps_transport_errors():
    def handler(request):
        raise httpx.ConnectError("offline", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = AlibabaAdapter(client, "key", "http://alibaba.test", "qwen-test")
        alarm = AlarmRecord.from_crip({"data_id": "d1", "alert_type": "烟火"})

        async def photo_provider(_):
            return b"image"

        with pytest.raises(CripError, match="ALIBABA_HTTP_NETWORK"):
            await adapter.analyzer(photo_provider)(alarm)
