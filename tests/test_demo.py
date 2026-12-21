import csv
import hashlib
import hmac
import io
import json
from dataclasses import replace

import app as demo
import httpx
import pytest
from config import DEFAULT_ENDPOINTS, UA, Config, ProviderSettings
from crip import Crip, UpstreamError, alarm_key
from fastapi.testclient import TestClient
from models import Review
from sm2 import _G
from store import Store
from typesafe import parse

JPEG = b"\xff\xd8\xff\xda\xff\xd9"
ALARM = {
    "id": 11,
    "camera_name": "A",
    "algorithms": ["helmet"],
    "alert_type": "ppe",
    "analysis_job_name": "gate",
    "url": "/photo.jpg",
}
ANSWER = {
    "answers": {
        "target_present": {"noul": 0.97},
        "target_box": {"box": {"left": 0.1, "top": 0.2, "right": 0.5, "bottom": 0.8}},
        "scene": {"choice": "target_visible"},
    }
}


web_seen = []
web_reject_ids = []


@pytest.fixture
def web(monkeypatch, tmp_path):
    config = Config(
        password="mock-password",
        fingerprint_key="mock-fingerprint",
        providers={
            "typesafe": ProviderSettings(
                api_key="mock-key", model="jev-1.14.0", endpoint=DEFAULT_ENDPOINTS["typesafe"]
            )
        },
    )
    monkeypatch.setattr(demo, "config", config)
    monkeypatch.setattr(demo, "store", Store(tmp_path / "reviews.sqlite3"))
    monkeypatch.setattr(demo, "latest_image_keys", frozenset())

    seen = web_seen
    seen.clear()
    web_reject_ids.clear()

    def upstream(request):
        path = request.url.path
        if path == "/um/get_public_key":
            assert request.headers["user-agent"] == UA
            assert (
                request.headers["x-fingerprint"]
                == hmac.new(b"mock-fingerprint", UA.encode(), hashlib.sha256).hexdigest()
            )
            return httpx.Response(200, json={"public_key": "".join(f"{n:064x}" for n in _G)})
        if path == "/um/user/login":
            body = json.loads(request.content)
            assert body["username"] == config.username
            assert body["password"] != config.password
            return httpx.Response(200, json={"user_token": "mock-session"})
        if path == "/v1/systemone":
            assert request.headers["Authorization"] == "Bearer mock-key"
            assert "x-typesafe-key" not in request.headers
            body = json.loads(request.content)
            assert body["model"] == "jev-1.14.0"
            assert body["assets"][body["state"]["photo"]]["data_base64"]
            assert set(body["questions"]) == {"target_present", "target_box", "scene"}
            return httpx.Response(200, json=ANSWER)
        assert request.headers["Authorization"] == "Bearer mock-session"
        if path == "/photo.jpg":
            return httpx.Response(206, content=JPEG, headers={"content-type": "image/jpeg"})
        if path == "/usm/camera/list":
            assert request.url.params["page_size"] == "200"
            return httpx.Response(200, json={"data": [{"camera_name": "A"}]})
        if path == "/am/algorithm/installed/list":
            if request.method != "GET":
                return httpx.Response(405)
            return httpx.Response(
                200,
                json={
                    "data": [{"id": 1, "algorithm_name": "helmet"}, {"id": 2, "name": "vest"}],
                    "total": 2,
                },
            )
        if path == "/vam/stream/jobs":
            assert request.method == "GET" and request.url.params["page_size"] == "200"
            return httpx.Response(
                200,
                json={"result": {"data": [{"id": "j1", "job_name": "gate"}]}},
            )
        assert path == "/cb/log/search" and request.method == "POST"
        body = json.loads(request.content)
        assert body["current"] == 1
        assert body.get("log_type") in (None, "video", "image")
        assert "alert_type" not in body
        seen.append(body)
        if "algorithm_ids" in body and web_reject_ids:
            return httpx.Response(400)
        rows = [ALARM]
        return httpx.Response(
            200, json={"data": rows, "page_size": body["page_size"], "total": len(rows)}
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
    monkeypatch.setattr(demo, "client", client)
    monkeypatch.setattr(demo, "crip", Crip(config, client))
    with TestClient(demo.app) as test_client:
        yield test_client


def search(web, **filters):
    response = web.post("/api/alarms/search", json=filters)
    assert response.status_code == 200
    return response.json()["items"]


def test_health(web):
    assert web.get("/api/health").status_code == 200


def test_provider_config_masks_key_and_saves_selected_provider(web, tmp_path, monkeypatch):
    monkeypatch.setattr(
        demo, "config", replace(demo.config, config_path=tmp_path / "ai-config.json")
    )
    current = web.get("/api/config").json()
    assert current["providers"]["typesafe"]["api_key"] == "********"
    saved = web.put(
        "/api/config",
        json={
            "provider": "alibaba",
            "providers": {
                "alibaba": {
                    "api_key": "ali-key",
                    "model": "qwen-vl-max",
                    "endpoint": "https://dashscope.test",
                }
            },
        },
    )
    assert saved.status_code == 200
    assert saved.json()["provider"] == "alibaba"
    assert saved.json()["providers"]["alibaba"]["api_key"] == "********"


def test_provider_config_rejects_empty_new_key(web):
    response = web.put(
        "/api/config",
        json={
            "provider": "alibaba",
            "providers": {
                "alibaba": {
                    "api_key": "",
                    "model": "qwen-vl-max",
                    "endpoint": DEFAULT_ENDPOINTS["alibaba"],
                }
            },
        },
    )
    assert response.status_code == 422
    assert "API Key" in response.json()["detail"]
    assert "alibaba" not in demo.config.providers


def test_page(web):
    page = web.get("/")
    assert page.status_code == 200
    assert all(marker in page.text for marker in ("筛选区", "报警列表", 'id="box"'))
    assert 'id="provider-endpoint" type="url" readonly' in page.text


def test_options(web):
    data = web.get("/api/options").json()
    assert data["algorithms"] == [{"id": "1", "name": "helmet"}, {"id": "2", "name": "vest"}]
    assert data["tasks"] == [{"id": "j1", "name": "gate"}]
    assert data["cameras"] == [{"id": "A", "name": "A"}]
    assert "types" not in data


def test_log_type_only_video_image(web):
    assert all("log_type" not in b and "alert_type" not in b for b in web_seen)
    assert web.post("/api/alarms/search", json={"log_type": "ppe"}).status_code == 422
    search(web, log_type="video")
    assert web_seen[-1]["log_type"] == "video"


def test_algorithm_id_and_name_match(web):
    assert [r["key"] for r in search(web, algorithm_id="1", algorithm_name="helmet")] == ["11"]
    assert [r["key"] for r in search(web, algorithm_name="helmet")] == ["11"]
    assert search(web, algorithm_id="2", algorithm_name="vest") == []
    assert web_seen[0]["algorithm_ids"] == [1]


def test_algorithm_ids_400_falls_back_local(web):
    web_reject_ids.append(1)
    assert [r["key"] for r in search(web, algorithm_id="1", algorithm_name="helmet")] == ["11"]
    assert "algorithm_ids" in web_seen[0] and "algorithm_ids" not in web_seen[1]


def test_task_id_and_name(web):
    assert [r["key"] for r in search(web, task_name="gate")] == ["11"]
    assert search(web, task_id="zzz", task_name="other") == []
    assert web_seen[-1]["analysis_job_ids"] == ["zzz"]


def test_no_alert_type_filter(web):
    assert [r["key"] for r in search(web, alert_type="other")] == ["11"]
    assert 'id="type"' not in web.get("/").text


def test_algorithm_and_task_filters(web):
    assert len(search(web, algorithm="helmet")) == 1
    assert search(web, algorithm="vest") == []
    assert len(search(web, task="gate")) == 1
    assert search(web, task="nope") == []


def test_search_filters(web):
    rows = search(
        web,
        limit=3,
        camera="A",
        algorithm="helmet",
        start_date="2026-12-01 00:00:00",
        end_date="2026-12-03 00:00:00",
    )
    assert [row["key"] for row in rows] == ["11"]


@pytest.mark.parametrize("filters", [{"camera": "B"}, {"algorithm": "other"}, {"task": "x"}])
def test_empty(web, filters):
    assert search(web, **filters) == []


def test_image_cache(web):
    assert web.get("/api/alarms/11/image").status_code == 404
    search(web)
    assert web.get("/api/alarms/11/image").content == JPEG
    search(web, camera="B")
    assert web.get("/api/alarms/11/image").status_code == 404


def test_missing_key(web, monkeypatch):
    monkeypatch.setattr(
        demo,
        "config",
        replace(
            demo.config,
            providers={
                "typesafe": ProviderSettings(
                    model="jev-1.14.0", endpoint=DEFAULT_ENDPOINTS["typesafe"]
                )
            },
        ),
    )
    response = web.post("/api/alarms/11/analyze")
    assert response.status_code == 400
    assert response.json()["code"] == "PROVIDER_NOT_CONFIGURED"


def test_analyze_uses_saved_provider_config(web, monkeypatch):
    search(web)
    monkeypatch.setattr(
        demo, "config", replace(
            demo.config,
            providers={
                "typesafe": ProviderSettings(
                    api_key="mock-key",
                    model="jev-1.14.0",
                    endpoint=DEFAULT_ENDPOINTS["typesafe"],
                )
            },
        )
    )
    result = web.post("/api/alarms/11/analyze").json()
    assert result["verdict"] == "positive"
    assert result["box_used"]
    assert result["confidence"] == 0.97
    assert result["raw"] == ANSWER


def test_review_and_csv(web):
    search(web)
    review = web.post(
        "/api/alarms/11/review", json={"verdict": "negative", "note": "误触发"}
    ).json()
    assert search(web)[0]["review"] == review
    assert web.get("/api/reviews").json() == [review]
    text = web.get("/api/export.csv").text
    assert "11" in text and "negative" in text and "误触发" in text and "ppe" in text


@pytest.mark.parametrize(
    ("score", "verdict"), [(0.3, "negative"), (0.5, "uncertain"), (0.7, "positive")]
)
def test_thresholds(score, verdict):
    payload = {"answers": {**ANSWER["answers"], "target_present": {"noul": score}}}
    result = parse(payload, Config(positive=0.7, negative=0.3))
    assert result["verdict"] == verdict
    assert result["box_used"] == (verdict == "positive")


def test_total_and_empty_ok(web):
    data = web.post("/api/alarms/search", json={"limit": 3}).json()
    assert data["total"] == 1 and data["items"][0]["ai"] is None
    empty = web.post("/api/alarms/search", json={"camera": "none"})
    assert empty.status_code == 200 and empty.json()["items"] == []


def test_ai_persisted_and_exported(web):
    search(web, limit=3)
    web.post("/api/alarms/11/analyze", )
    item = search(web)[0]
    assert item["ai"]["verdict"] == "positive" and item["ai"]["ai_at"]
    web.post("/api/alarms/11/review", json={"verdict": "positive", "note": "ok"})
    item = search(web)[0]
    assert item["ai"]["box_used"] and item["review"]["note"] == "ok"
    row = next(csv.DictReader(io.StringIO(web.get("/api/export.csv").text.lstrip("\ufeff"))))
    assert row["ai_verdict"] == "positive" and row["verdict"] == "positive"
    assert row["camera"] == "A" and row["algorithms"] == "helmet"


def test_review_not_cached(web):
    assert web.post("/api/alarms/99/review", json={"verdict": "positive"}).status_code == 404


def test_search_snapshots_survive_overlapping_searches_and_reopen(web, monkeypatch):
    import asyncio

    first = {**ALARM, "data_id": 91}
    second = {**ALARM, "id": 12, "camera_name": "B"}

    async def run_searches():
        first_pending = asyncio.Event()
        second_pending = asyncio.Event()

        async def overlapping_search(query):
            if query.camera == "A":
                first_pending.set()
                await second_pending.wait()
                return [first], 1
            second_pending.set()
            return [second], 1

        monkeypatch.setattr(demo.crip, "search_total", overlapping_search)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=demo.app), base_url="http://test"
        ) as client:
            pending = asyncio.create_task(client.post("/api/alarms/search", json={"camera": "A"}))
            await first_pending.wait()
            other = await client.post("/api/alarms/search", json={"camera": "B"})
            return await pending, other

    first_result, second_result = asyncio.run(asyncio.wait_for(run_searches(), timeout=5))
    assert first_result.json()["items"][0]["key"] == "91"
    assert second_result.json()["items"][0]["key"] == "12"
    assert web.get("/api/reviews").json() == []
    assert len(list(csv.DictReader(io.StringIO(web.get("/api/export.csv").text)))) == 0

    monkeypatch.setattr(demo, "store", Store(demo.store.path))
    monkeypatch.setattr(demo, "latest_image_keys", frozenset())
    for key in ("91", "12"):
        reviewed = web.post(f"/api/alarms/{key}/review", json={"verdict": "negative"})
        analyzed = web.post(f"/api/alarms/{key}/analyze", )
        assert reviewed.status_code == analyzed.status_code == 200
        assert reviewed.json()["key"] == key
        assert analyzed.json()["verdict"] == "positive"

    for camera in ("A", "B"):
        item = search(web, camera=camera)[0]
        assert item["review"]["verdict"] == "negative"
        assert item["ai"]["verdict"] == "positive"


@pytest.mark.parametrize(
    ("ids", "expected"),
    [
        ({"data_id": 9, "id": 7, "alert_id": 5}, 9),
        ({"data_id": "", "id": 7, "alert_id": 5}, 7),
        ({"data_id": None, "alert_id": "5"}, "5"),
        ({"data_id": 0, "id": 7}, 0),
    ],
)
def test_alarm_key_used_for_search_and_status(web, monkeypatch, ids, expected):
    import asyncio

    row = {**ALARM, **ids}
    if "id" not in ids:
        del row["id"]

    async def one_alarm(query):
        return [row], 1

    calls = []

    def upstream(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200)

    async def write_status():
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            crip = Crip(demo.config, client)
            crip.token = "mock-session"
            await crip.update_status(row)

    monkeypatch.setattr(demo.crip, "search_total", one_alarm)
    assert alarm_key(row) == expected
    assert search(web)[0]["key"] == str(expected)
    asyncio.run(write_status())
    assert calls == [{"snowflake_id_list": [expected], "archived": 1}]


def test_search_restores_legacy_results_by_canonical_key(web, monkeypatch):
    row = {**ALARM, "data_id": 91}
    demo.store.save("11", Review(verdict="negative", note="旧复核"), row)
    legacy_ai = demo.store.save_ai("11", {"verdict": "positive"}, row)

    async def one_alarm(query):
        return [row], 1

    monkeypatch.setattr(demo.crip, "search_total", one_alarm)
    item = search(web)[0]
    assert item["key"] == item["review"]["key"] == "91"
    assert item["review"]["note"] == "旧复核"
    assert item["ai"] == legacy_ai


@pytest.mark.parametrize("status", [200, 500])
def test_update_status_logs_without_response_body(status, web, caplog, capsys):
    import asyncio

    body = "platform-response-marker"

    async def write_status():
        transport = httpx.MockTransport(lambda request: httpx.Response(status, text=body))
        async with httpx.AsyncClient(transport=transport) as client:
            crip = Crip(demo.config, client)
            crip.token = "mock-session"
            return await crip.update_status(ALARM)

    with caplog.at_level("INFO", logger="crip"):
        if status == 200:
            assert asyncio.run(write_status()).status_code == 200
        else:
            with pytest.raises(UpstreamError) as error:
                asyncio.run(write_status())
            assert str(error.value) == "CRIP_STATUS_FAILED /gq/log/archived HTTP 500"
    assert f"status-write /gq/log/archived archived HTTP {status}" in caplog.text
    assert body not in caplog.text
    assert capsys.readouterr().out == ""


def test_store_upsert(tmp_path):
    from models import Review

    store = Store(tmp_path / "s.sqlite3")
    store.save("k", Review(verdict="positive", note="a"))
    store.save("k", Review(verdict="negative", note="b"))
    store.save_ai("k", {"verdict": "uncertain"})
    state = store.state()["k"]
    assert state["review"]["verdict"] == "negative" and state["ai"]["verdict"] == "uncertain"
    assert len(store.list()) == 1


def test_negative_confidence_and_box_unused():
    payload = {"answers": {**ANSWER["answers"], "target_present": {"noul": 0.1}}}
    result = parse(payload, Config())
    assert result["verdict"] == "negative"
    assert result["confidence"] == pytest.approx(0.9)
    assert result["box"] and not result["box_used"]


def test_fingerprint_constant_default():
    from config import FINGERPRINT_SECRET

    assert Config().fingerprint_key == FINGERPRINT_SECRET


def test_typesafe_instructions_reference_state():
    import asyncio

    from typesafe import analyze

    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, json=ANSWER)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await analyze(
                client,
                Config(),
                ProviderSettings(
                    api_key="k", model="jev-1.14.0", endpoint="https://api.apikey.fan/v1/systemone"
                ),
                JPEG,
                "desc",
            )

    asyncio.run(run())
    for question in seen["questions"].values():
        assert "{alarm}" in question["instructions"] and "{photo}" in question["instructions"]
    assert seen["state"]["alarm"] == "desc"


def test_image_rejects_non_jpeg(web):
    import asyncio

    from crip import UpstreamError

    async def bad(request):
        return httpx.Response(200, content=b"nope", headers={"content-type": "image/jpeg"})

    async def run():
        client = httpx.AsyncClient(transport=httpx.MockTransport(bad))
        crip = Crip(Config(password="p"), client)
        crip.token = "t"
        await crip.image("/x.jpg")

    with pytest.raises(UpstreamError):
        asyncio.run(run())


def test_row_matches_dict_algorithms():
    from crip import row_matches
    from models import Search

    row = {"algorithms": [{"algorithm_id": 7, "algorithm_name": "smoke"}]}
    assert row_matches(row, Search(algorithm_id="7"))
    assert row_matches(row, Search(algorithm_name="smoke"))
    assert not row_matches(row, Search(algorithm_id="8", algorithm_name="fire"))


def test_update_status_uses_snowflake_id_list():
    import asyncio

    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append((request.url.path, body))
        return httpx.Response(
            200, json={"snowflake_id_list": body["snowflake_id_list"], "counts": 1}
        )

    async def go():
        c = Crip(Config(password="p"), httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        c.token = "t"
        return await c.update_status(
            {"id": 7, "alert_id": 5, "data_id": 9}, degree=None, archived=1
        )

    assert asyncio.run(go()).status_code == 200
    assert calls == [("/gq/log/archived", {"snowflake_id_list": [9], "archived": 1})]


def test_update_status_writes_handle_status_for_degree():
    import asyncio

    calls = []

    def handler(request):
        calls.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, text="ok")

    async def go():
        c = Crip(Config(password="p"), httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        c.token = "t"
        return await c.update_status({"data_id": 9}, degree=1)

    assert asyncio.run(go()).status_code == 200
    assert calls == [
        ("/gq/log/archived", {"snowflake_id_list": [9], "archived": 1}),
        ("/gq/log/handle", {"snowflake_id_list": [9], "handle_status": 1}),
    ]


def test_update_status_prefers_id_over_alert_id():
    import asyncio

    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, text="ok")

    async def go():
        c = Crip(Config(password="p"), httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        c.token = "t"
        return await c.update_status({"id": 7, "alert_id": 5}, degree=1, path="/gq/log/archived")

    assert asyncio.run(go()).status_code == 200
    assert bodies[0]["snowflake_id_list"] == [7]


def test_update_status_uses_data_id_when_present():
    import asyncio

    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, text="ok")

    async def go():
        c = Crip(Config(password="p"), httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        c.token = "t"
        return await c.update_status(
            {"id": 7, "alert_id": 5, "data_id": 9}, degree=1, path="/gq/log/archived"
        )

    assert asyncio.run(go()).status_code == 200
    assert bodies[0]["snowflake_id_list"] == [9]


def test_search_total_alert_id_prefers_id():
    import asyncio

    from models import Search

    rows = [
        {"id": 8, "alert_id": 7, "algorithms": ["helmet"]},
        {"id": 7, "alert_id": 5, "algorithms": ["helmet"]},
    ]

    def handler(request):
        return httpx.Response(200, json={"data": rows, "page_size": 200, "total": 2})

    async def go():
        c = Crip(Config(password="p"), httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        c.token = "t"
        return await c.search_total(Search(limit=5), alert_id="7")

    matches, total = asyncio.run(go())
    assert [row["id"] for row in matches] == [7]
    assert total == 2


def test_ai_review_pick_algorithm():
    import ai_review

    args = ai_review.parser().parse_args([])
    assert ai_review.pick_algorithm([{"id": "1", "name": "烟火检测"}], args) == ("1", "烟火检测")
    assert ai_review.pick_algorithm([{"id": "2", "name": "x"}], args) == (None, None)


def _jpeg(width, height):
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (200, 60, 30)).save(buffer, "JPEG")
    return buffer.getvalue()


def test_normalize_photo_clamps_pixel_window():
    import io

    from PIL import Image
    from typesafe import MAX_SIDE, MIN_SIDE, normalize_photo

    for width, height in ((1920, 1080), (480, 270), (900, 900)):
        photo = normalize_photo(_jpeg(width, height))
        size = Image.open(io.BytesIO(photo)).size
        assert max(size) <= MAX_SIDE and min(size) >= MIN_SIDE
        assert photo.startswith(b"\xff\xd8\xff") and photo.endswith(b"\xff\xd9")


def test_normalize_photo_passes_undecodable_through():
    from typesafe import normalize_photo

    assert normalize_photo(JPEG) == JPEG


def test_image_retries_transport_error():
    import asyncio

    attempts = []

    def handler(request):
        attempts.append(request.url.path)
        if len(attempts) == 1:
            raise httpx.RemoteProtocolError("Server disconnected without sending a response.")
        return httpx.Response(200, content=JPEG, headers={"content-type": "image/jpeg"})

    async def go():
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        crip = Crip(Config(password="p"), client)
        crip.token = "t"
        try:
            return await crip.image("/photo.jpg")
        finally:
            await client.aclose()

    assert asyncio.run(go()) == JPEG
    assert attempts == ["/photo.jpg", "/photo.jpg"]
