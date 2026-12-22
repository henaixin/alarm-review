import hashlib
import hmac
import json
from types import SimpleNamespace

import httpx

from alarm_review.crip import CripAdapter, normalize_alarm, stable_alarm_id
from alarm_review.sm2 import _G


def public_key():
    return "".join(f"{n:064x}" for n in _G)


def test_stable_id_and_normalize_alarm():
    row = {
        "id": 7,
        "data_id": "snowflake-7",
        "alert_id": 2,
        "camera_uuid": "cam-1",
        "camera_name": "测试",
        "algorithms": [{"algorithm_id": 9, "algorithm_name": "人员入侵"}],
        "analysis_job_id": 3,
        "analysis_job_name": "任务",
        "url": "/image.jpg",
        "degree": "3",
    }
    alarm = normalize_alarm(row)
    assert stable_alarm_id(row) == "snowflake-7"
    assert alarm.alarm_id == "snowflake-7"
    assert alarm.algorithm_id == "9"
    assert alarm.task_name == "任务"
    assert alarm.degree == 3


def test_adapter_login_search_and_options():
    config = SimpleNamespace(
        password="secret", fingerprint_key="fingerprint", base="http://crip.test", username="admin"
    )

    def handler(request):
        if request.url.path == "/um/get_public_key":
            expected = hmac.new(b"fingerprint", b"alarm-review/0.2", hashlib.sha256).hexdigest()
            assert request.headers["X-Fingerprint"] == expected
            return httpx.Response(200, json={"public_key": public_key()})
        if request.url.path == "/um/user/login":
            assert json.loads(request.content)["password"] != "secret"
            return httpx.Response(200, json={"user_token": "session"})
        assert request.headers["Authorization"] == "Bearer session"
        if request.url.path == "/cb/log/search":
            assert request.content
            assert json.loads(request.content)["current"] == 3
            assert json.loads(request.content)["page_size"] == 25
            return httpx.Response(200, json={"data": [{"id": 1, "data_id": "d1", "alert_id": 2}], "total": 1})
        if request.url.path == "/usm/camera/list":
            return httpx.Response(200, json={"data": [{"camera_uuid": "c1", "camera_name": "相机"}]})
        if request.url.path == "/am/algorithm/installed/list":
            return httpx.Response(200, json={"data": [{"algorithm_id": 9, "name": "算法"}]})
        if request.url.path == "/vam/stream/jobs":
            return httpx.Response(200, json={"data": [{"id": 3, "name": "任务"}]})
        return httpx.Response(404)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = CripAdapter(config, client)
            alarms, total = await adapter.search({"current": 3, "page_size": 25})
            assert total == 1 and alarms[0].alarm_id == "d1"
            assert (await adapter.cameras())[0].id == "c1"
            assert (await adapter.algorithms())[0].name == "算法"
            assert (await adapter.tasks())[0].id == "3"

    import asyncio

    asyncio.run(run())
