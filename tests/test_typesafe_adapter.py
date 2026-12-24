import io
import json

import httpx
import pytest
from PIL import Image

from alarm_review.domain import AlarmRecord
from alarm_review.typesafe import TypeSafeAdapter, normalize_photo, parse_result


def photo():
    buffer = io.BytesIO()
    Image.new("RGB", (1920, 1080), "white").save(buffer, "PNG")
    return buffer.getvalue()


def test_normalize_photo_clamps_dimensions():
    normalized = Image.open(io.BytesIO(normalize_photo(photo())))
    assert max(normalized.size) == 1280


@pytest.mark.parametrize(
    ("score", "expected"),
    [(0.8, "positive"), (0.7, "negative"), (0.75, "uncertain")],
)
def test_parse_result_uses_thresholds_at_both_boundaries(score, expected):
    result = parse_result({"answers": {"target_present": {"noul": score}}})
    assert result["verdict"] == expected


@pytest.mark.parametrize("positive, negative", [(0.7, 0.7), (0.6, 0.7), (-0.1, 0.7), (1.1, 0.7)])
def test_parse_result_rejects_invalid_thresholds(positive, negative):
    with pytest.raises(ValueError, match="Invalid review thresholds"):
        parse_result(
            {"answers": {"target_present": {"noul": 0.8}}},
            positive=positive,
            negative=negative,
        )


@pytest.mark.anyio
async def test_adapter_builds_request_and_parses_response():
    def handler(request):
        assert request.headers["authorization"] == "Bearer key"
        assert json.loads(request.content)["assets"]
        return httpx.Response(200, json={"answers": {"target_present": {"noul": 0.1}}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    adapter = TypeSafeAdapter(client, "key", endpoint="http://typesafe.test")
    alarm = AlarmRecord.from_crip({"data_id": "d1", "alert_type": "烟火"})
    result = await adapter.analyzer(lambda _: _photo())(alarm)
    assert result["verdict"] == "negative"
    await client.aclose()


async def _photo():
    return photo()
