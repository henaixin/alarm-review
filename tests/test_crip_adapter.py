import hashlib
import hmac
import json
from types import SimpleNamespace

import httpx
import pytest

from alarm_review.crip import CripAdapter, CripError, normalize_alarm, stable_alarm_id
from alarm_review.sm2 import _G


class Config:
    base = "http://crip.test"
    username = "admin"
    password = "secret"
    fingerprint_key = "fingerprint"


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
    assert alarm.algorithm_name == "人员入侵"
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


@pytest.mark.anyio
async def test_login_retries_public_key_transport_error_before_search():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/um/get_public_key":
            if calls.count(request.url.path) == 1:
                raise httpx.RemoteProtocolError("server disconnected")
            return httpx.Response(200, json={"public_key": public_key()})
        if request.url.path == "/um/user/login":
            return httpx.Response(200, json={"user_token": "session"})
        if request.url.path == "/cb/log/search":
            return httpx.Response(200, json={"data": [{"data_id": "logged-in"}], "total": 1})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = CripAdapter(Config(), client)
        alarms, total = await adapter.search({"current": 1, "page_size": 1})

    assert calls == ["/um/get_public_key", "/um/get_public_key", "/um/user/login", "/cb/log/search"]
    assert total == 1
    assert alarms[0].alarm_id == "logged-in"


@pytest.mark.anyio
async def test_search_with_rows_and_zero_remote_total_uses_available_rows():
    def handler(request):
        return httpx.Response(200, json={"data": [{"data_id": "zero-total"}], "total": 0})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = CripAdapter(Config(), client)
        adapter.token = "token"
        alarms, total = await adapter.search({"current": 1, "page_size": 1})

    assert total == 1
    assert alarms[0].alarm_id == "zero-total"


@pytest.mark.anyio
async def test_candidate_scan_does_not_stop_on_zero_remote_total():
    requests = []

    def handler(request):
        current = int(json.loads(request.content)["current"])
        requests.append(current)
        rows = [{"data_id": "zero-total-candidate"}] if current == 1 else []
        return httpx.Response(200, json={"data": rows, "total": 0})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = CripAdapter(Config(), client)
        adapter.token = "token"
        result = await adapter.search_candidates({})

    assert requests == [1, 2]
    assert result.total == 1
    assert result.candidate_total == 1
    assert result.truncated is False


@pytest.mark.anyio
async def test_read_only_transport_error_retries_once():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.RemoteProtocolError("server disconnected")
        return httpx.Response(200, json={"data": [{"data_id": "retry-1"}], "total": 1})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = CripAdapter(Config(), client)
        adapter.token = "token"
        alarms, total = await adapter.search({"current": 1, "page_size": 50})

    assert calls == 2
    assert total == 1
    assert alarms[0].alarm_id == "retry-1"


@pytest.mark.anyio
async def test_read_only_transport_failure_returns_stable_crip_error():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        raise httpx.RemoteProtocolError("server disconnected")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = CripAdapter(Config(), client)
        adapter.token = "token"
        with pytest.raises(CripError, match="CRIP_CONNECTION_ERROR"):
            await adapter.search({"current": 1, "page_size": 50})

    assert calls == 2


@pytest.mark.anyio
async def test_status_write_transport_error_is_not_retried():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        raise httpx.RemoteProtocolError("server disconnected")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = CripAdapter(Config(), client)
        adapter.token = "token"
        alarm = normalize_alarm({"data_id": "write-1"})
        with pytest.raises(CripError, match="CRIP_CONNECTION_ERROR"):
            await adapter.update_status(alarm, handle_status=1)

    assert calls == 1


@pytest.mark.anyio
async def test_search_candidates_reads_all_pages_and_reports_metadata():
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        current = body["current"]
        if current > 3:
            return httpx.Response(200, json={"data": [], "total": 3})
        return httpx.Response(
            200,
            json={"data": [{"data_id": f"candidate-{current}"}], "total": 3},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = CripAdapter(Config(), client)
        adapter.token = "token"
        result = await adapter.search_candidates({"start_date": "2026-12-01"})

    assert [row.alarm_id for row in result.items] == [
        "candidate-1", "candidate-2", "candidate-3"
    ]
    assert result.total == 3
    assert result.candidate_total == 3
    assert result.truncated is False
    assert [request["current"] for request in requests] == [1, 2, 3]


@pytest.mark.anyio
async def test_search_candidates_marks_the_candidate_cap():
    def handler(request):
        body = json.loads(request.content)
        current = body["current"]
        return httpx.Response(
            200,
            json={"data": [{"data_id": f"candidate-{current}-1"},
                            {"data_id": f"candidate-{current}-2"}], "total": 5},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = CripAdapter(Config(), client)
        adapter.token = "token"
        result = await adapter.search_candidates({}, max_candidates=3)

    assert len(result.items) == 3
    assert result.total == 5
    assert result.candidate_total == 3
    assert result.truncated is True


@pytest.mark.anyio
async def test_search_candidates_marks_unknown_extra_candidates_as_truncated():
    def handler(request):
        current = int(json.loads(request.content)["current"])
        rows = (
            [{"data_id": "candidate-1"}, {"data_id": "candidate-2"}]
            if current == 1 else [{"data_id": "candidate-3"}] if current == 2 else []
        )
        return httpx.Response(200, json={"data": rows})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = CripAdapter(Config(), client)
        adapter.token = "token"
        result = await adapter.search_candidates({}, max_candidates=2)

    assert [alarm.alarm_id for alarm in result.items] == ["candidate-1", "candidate-2"]
    assert result.candidate_total == 2
    assert result.total == 2
    assert result.truncated is True


@pytest.mark.anyio
async def test_directory_options_are_paged_and_algorithm_name_includes_id():
    calls = {}

    def handler(request):
        calls[request.url.path] = calls.get(request.url.path, 0) + 1
        page = int(request.url.params.get("current", "1"))
        if request.url.path == "/usm/camera/list":
            return httpx.Response(
                200, json={"data": [{"camera_uuid": "cam-1", "camera_name": "大厅"}], "total": 1}
            )
        if request.url.path == "/am/algorithm/installed/list":
            return httpx.Response(
                200,
                json={"data": [{"algorithm_id": page, "name": f"算法-{page}"}], "total": 2},
            )
        if request.url.path == "/am/algorithm/library/list":
            raise AssertionError("installed algorithms should be used")
        if request.url.path == "/vam/stream/jobs":
            return httpx.Response(
                200, json={"data": [{"id": page, "name": f"任务-{page}"}], "total": 1}
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = CripAdapter(Config(), client)
        adapter.token = "token"
        from alarm_review.query import AlarmQueryService
        from alarm_review.storage import LocalStore

        service = AlarmQueryService(adapter, LocalStore(":memory:"))
        options = await service.options()
        cached_options = await service.options()

    assert [item["name"] for item in options["algorithms"]] == ["1:算法-1", "2:算法-2"]
    assert cached_options == options
    assert calls == {
        "/usm/camera/list": 1,
        "/am/algorithm/installed/list": 2,
        "/vam/stream/jobs": 1,
    }
